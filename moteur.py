"""Moteur de nettoyage de DVR analogiques.

Principe : le bruit analogique change à chaque image, la scène non. Pour chaque
image on recale donc ses voisines dessus (flux optique), puis on fusionne :
  - luminance : moyenne pondérée, chaque voisine ne compte que là où elle colle ;
  - couleur   : médiane, qui élimine taches et traînées arc-en-ciel ;
  - noirs     : la couleur y est refaite en basse résolution sur plus d'images ;
  - parasites : une zone abîmée sur une seule image, ou une barre de bruit, est reprise des voisines ;
  - vagues    : une teinte qui ondule d'une image à l'autre est ramenée à celle du consensus.
Viennent ensuite un lissage qui respecte les contours, l'agrandissement et une
netteté bridée pour ne pas créer de halos.
"""
from __future__ import annotations

import ctypes
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from pathlib import Path

import cv2
import numpy as np
from numba import njit

from ia import Indisponible, Interrompu, moteur_ia
from textes import Traduite, t

cv2.setNumThreads(1)  # le parallélisme se fait par image, pas dans OpenCV
JOURNAL = Path(__file__).with_name("journal.txt")
SANS_FENETRE = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class Annule(Exception):
    """Traitement arrêté par l'utilisateur."""


class Erreur(Traduite, RuntimeError):
    """Erreur à montrer ; `detail` ne va que dans le journal."""

    def __init__(self, cle, detail="", **v):
        super().__init__(cle, **v)
        self.detail = detail


class EchecEncodeur(Erreur):
    """ffmpeg n'a pas pu encoder : un autre réglage peut marcher."""


# --------------------------------------------------------------------------
# Réglages
# --------------------------------------------------------------------------
@dataclass
class Reglages:
    rayon: int = 2            # images voisines utilisées de chaque côté (0 à 4)
    bruit: float = 50         # force de la fusion temporelle (0-100)
    couleur: float = 60       # nettoyage des taches de couleur (0-100)
    sombre: float = 70        # moirage de couleur dans les zones sombres (0-100)
    lissage: float = 35       # lissage des surfaces (0-100)
    nettete: float = 35       # netteté après agrandissement (0-100)
    saturation: float = 100   # 100 = inchangé
    parasites: bool = True    # répare les zones abîmées sur une seule image
    recadrer: bool = True     # enlève les bandes noires
    auto: bool = False        # le rendu est choisi pour chaque vidéo (film.py) ; le moteur l'ignore
    hauteur: int = 1080       # hauteur de sortie, 0 = taille d'origine
    format: str = "auto"      # "auto", "4:3" ou "16:9"
    codec: str = "h264"       # "h264" ou "hevc"
    ia: bool = False          # agrandissement par IA
    dose_ia: float = 60       # part de l'IA dans les contours (0-100)
    qualite: int = 18         # plus petit = meilleur et plus lourd


PROFILS = {
    "leger": dict(rayon=1, bruit=35, couleur=40, sombre=40, lissage=15, nettete=30),
    "equilibre": dict(rayon=2, bruit=50, couleur=60, sombre=70, lissage=35, nettete=35),
    "lisse": dict(rayon=3, bruit=75, couleur=85, sombre=100, lissage=65, nettete=40),
}


# --------------------------------------------------------------------------
# ffmpeg
# --------------------------------------------------------------------------
def outil(nom: str) -> str:
    livre = Path(__file__).parent / "ffmpeg" / f"{nom}.exe"  # version portable
    chemin = str(livre) if livre.exists() else shutil.which(nom)
    if not chemin:
        raise Erreur("erreur.outil", nom=nom)
    return chemin


@dataclass
class Infos:
    chemin: str
    largeur: int
    hauteur: int
    ips: str
    duree: float
    images: int
    entrelace: bool
    son: bool
    pixel: float = 0.0    # largeur / hauteur d'un pixel écrite dans le fichier ; 0 : rien d'écrit
    pleine: bool = False  # niveaux 0-255 (AVI des casques type EV800DM) au lieu de 16-235

    @property
    def ips_num(self) -> float:
        n, d = self.ips.split("/")
        return float(n) / float(d)


def analyser(chemin: str) -> Infos:
    r = subprocess.run(
        [outil("ffprobe"), "-v", "error", "-show_streams", "-show_format", "-of", "json", chemin],
        capture_output=True, text=True, encoding="utf-8", errors="replace", creationflags=SANS_FENETRE)
    try:
        d = json.loads(r.stdout or "{}")
    except json.JSONDecodeError:
        d = {}
    video = next((s for s in d.get("streams", []) if s.get("codec_type") == "video"), None)
    if r.returncode or video is None:
        raise Erreur("erreur.illisible", r.stderr.strip()[:300], nom=Path(chemin).name)
    ips = video.get("avg_frame_rate", "0/0")
    if ips.startswith("0/") or ips.endswith("/0"):
        ips = video.get("r_frame_rate", "30/1")
    duree = float(d["format"].get("duration") or video.get("duration") or 0)
    n, den = map(float, ips.split("/"))
    a, _, b = video.get("sample_aspect_ratio", "").partition(":")
    pixel = int(a) / int(b) if a.isdigit() and b.isdigit() and int(a) and int(b) else 0.0
    return Infos(chemin, int(video["width"]) & ~1, int(video["height"]) & ~1, ips, duree,
                 max(1, round(duree * n / den)),
                 video.get("field_order") in ("tt", "bb", "tb", "bt"),
                 any(s.get("codec_type") == "audio" for s in d["streams"]),
                 pixel, video.get("color_range") == "pc")


def _filtre_entree(infos: Infos, zone) -> str:
    x, y, w, h = zone
    f = ["bwdif=mode=send_frame"] if infos.entrelace else []
    # fps= : garantit une cadence constante, donc un son synchronisé
    f += [f"fps={infos.ips}", f"crop={w}:{h}:{x}:{y}"]
    f.append("format=yuv420p")
    return ",".join(f)


def _arrondir_debut(debut):
    # se placer tout près de 0 fait renvoyer zéro image à ffmpeg sur certains AVI
    return debut if debut >= 0.25 else 0.0


def _depuis(chemin, debut):
    """Options d'entrée pour partir de `debut`, et ce qu'il reste à retirer une fois l'image décodée.

    Un .ts n'a pas d'index : ffmpeg y arrive en retard et répète la première image. On vise donc plus tôt.
    """
    avance = min(debut, 3.0) if Path(chemin).suffix.lower() in (".ts", ".m2ts", ".mts") else 0.0
    return (["-ss", f"{debut - avance:.4f}"] if debut > avance else []), avance


def lire_images(infos: Infos, zone, debut=0.0, nombre=None, arret=None, etat=None):
    """Itère sur les images sous forme (Y, U, V) uint8, chrominance demi-taille."""
    _, _, w, h = zone
    saut, reste = _depuis(infos.chemin, debut)
    cmd = [outil("ffmpeg"), "-v", "error", "-nostdin", *saut, "-i", infos.chemin,
           *(["-ss", f"{reste:.4f}"] if reste else []), "-map", "0:v:0", "-vf", _filtre_entree(infos, zone)]
    if nombre:
        cmd += ["-frames:v", str(nombre)]
    cmd += ["-f", "rawvideo", "-"]
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                         bufsize=w * h * 6, creationflags=SANS_FENETRE)
    taille, ny, nc = w * h * 3 // 2, w * h, w * h // 4
    try:
        while not (arret and arret.is_set()):
            b = p.stdout.read(taille)
            if len(b) < taille:
                if etat is not None:
                    etat["code"] = p.wait()  # non nul : la lecture s'est arrêtée sur une erreur
                break
            a = np.frombuffer(b, np.uint8)
            yield (a[:ny].reshape(h, w), a[ny:ny + nc].reshape(h // 2, w // 2),
                   a[ny + nc:].reshape(h // 2, w // 2))
    finally:
        p.kill()
        p.stdout.close()
        p.wait()


# --------------------------------------------------------------------------
# Analyse du cadre : bandes noires
# --------------------------------------------------------------------------
def _segments(profil, seuil):
    """Plus long segment continu où profil > seuil."""
    meilleur, debut = (0, 0), None
    for i, v in enumerate(list(profil > seuil) + [False]):
        if v and debut is None:
            debut = i
        elif not v and debut is not None:
            if i - debut > meilleur[1] - meilleur[0]:
                meilleur = (debut, i)
            debut = None
    return meilleur


def detecter_zone(infos: Infos, echantillons=24):
    """Rectangle (x, y, l, h) de l'image analogique, sans les bandes noires."""
    plein = (0, 0, infos.largeur, infos.hauteur)
    zones = []
    instants = [infos.duree * (i + 0.5) / echantillons for i in range(echantillons)]
    with ThreadPoolExecutor(8) as pool:
        for vues in pool.map(lambda t: list(lire_images(infos, plein, t, 1)), instants):
            if not vues:
                continue
            y = vues[0][0]
            clair = (y > 28).astype(np.float32)
            x0, x1 = _segments(clair.mean(0), 0.30)
            if x1 - x0 < infos.largeur * 0.3:
                continue
            y0, y1 = _segments(clair[:, x0:x1].mean(1), 0.30)
            if y1 - y0 >= infos.hauteur * 0.3:
                zones.append((x0, y0, x1, y1))
    if len(zones) < 3:
        return plein
    # Une scène sombre rétrécit la zone vue sur une image : on garde le bord
    # le plus fréquent, à 2 px près.
    def mode(vals):
        return int(np.median([v for v in vals if abs(v - max(
            vals, key=lambda c: sum(abs(c - o) <= 2 for o in vals))) <= 2]))
    x0, y0, x1, y1 = (mode([z[k] for z in zones]) for k in range(4))
    if x0 <= 4 and y0 <= 4 and x1 >= infos.largeur - 4 and y1 >= infos.hauteur - 4:
        return plein
    x0, y0 = (x0 + 1) // 2 * 2, (y0 + 1) // 2 * 2
    w, h = (x1 - x0) & ~1, (y1 - y0) & ~1
    return (x0, y0, w, h) if w >= 64 and h >= 64 else plein


# --------------------------------------------------------------------------
# Noyaux de calcul
# --------------------------------------------------------------------------
@njit(cache=True, nogil=True, fastmath=True, inline="always")
def _bilineaire(p, x, y):
    h, w = p.shape
    x, y = min(max(x, np.float32(0)), np.float32(w - 1)), min(max(y, np.float32(0)), np.float32(h - 1))
    c, l = np.int32(x), np.int32(y)
    a, b = x - np.float32(c), y - np.float32(l)
    d, e = min(c + 1, w - 1), min(l + 1, h - 1)
    un = np.float32(1)
    return (un - b) * ((un - a) * p[l, c] + a * p[l, d]) + b * ((un - a) * p[e, c] + a * p[e, d])


@njit(cache=True, nogil=True, fastmath=True)
def _voisine(y, doux, u, v, flux, ref, vy, ey, vu, vv):
    """Amène une voisine sur l'image : plans décalés, et écart moyen avec elle autour de chaque pixel.

    Tout en un passage : relire l'image à chaque opération coûtait plus cher que le calcul.
    """
    f = np.float32
    _decaler(y, flux, vy)
    h, w = y.shape
    # moyenne 5 x 5 de l'écart, bords en miroir ; `lignes` ne garde que ce qui sert
    lignes, brut = np.empty((5, w), f), np.empty(w + 4, f)
    for i in range(h + 2):
        if i < h:
            for j in range(w):
                brut[j + 2] = abs(_bilineaire(doux, f(j) + flux[i, j, 0], f(i) + flux[i, j, 1]) - ref[i, j])
            brut[0], brut[1], brut[w + 2], brut[w + 3] = brut[3], brut[2], brut[w + 1], brut[w]
            for j in range(w):
                lignes[i % 5, j] = brut[j] + brut[j + 1] + brut[j + 2] + brut[j + 3] + brut[j + 4]
        o = i - 2
        if o >= 0:
            a, b, d, e = o - 2, o - 1, o + 1, o + 2
            a, b = -a - 1 if a < 0 else a, -b - 1 if b < 0 else b
            d, e = 2 * h - 1 - d if d >= h else d, 2 * h - 1 - e if e >= h else e
            la, lb, lc, ld, le = lignes[a % 5], lignes[b % 5], lignes[o % 5], lignes[d % 5], lignes[e % 5]
            for j in range(w):
                ey[o, j] = (la[j] + lb[j] + lc[j] + ld[j] + le[j]) * f(0.04)
            for j in range(w):
                x, z = f(j) + flux[o, j, 0], f(o) + flux[o, j, 1]
                if x < 0 or x > w - 1 or z < 0 or z > h - 1:
                    ey[o, j] = f(1e3)
    for i in range(h // 2):
        for j in range(w // 2):
            x = f(j) + f(0.125) * (flux[2 * i, 2 * j, 0] + flux[2 * i, 2 * j + 1, 0]
                                   + flux[2 * i + 1, 2 * j, 0] + flux[2 * i + 1, 2 * j + 1, 0])
            z = f(i) + f(0.125) * (flux[2 * i, 2 * j, 1] + flux[2 * i, 2 * j + 1, 1]
                                   + flux[2 * i + 1, 2 * j, 1] + flux[2 * i + 1, 2 * j + 1, 1])
            vu[i, j], vv[i, j] = _bilineaire(u, x, z), _bilineaire(v, x, z)


@njit(cache=True, nogil=True, fastmath=True)
def _fusion_luma(centre, voisins, ecarts, bruit, sigma, ec):
    """Moyenne pondérée des voisines ; remplit aussi `ec`, l'écart en multiples du bruit, à la taille de la couleur.

    sigma nul : la luminance ne change pas.
    """
    f = np.float32
    n, h, w = voisins.shape
    sortie, p, e = np.empty((h, w), f), np.empty(w, f), np.empty(w, f)
    k = f(-1.0 / (2 * sigma * sigma)) if sigma > 0 else f(-1e6)
    ec[:] = 0
    for i in range(h):
        s, br = sortie[i], bruit[i]
        s[:], p[:] = centre[i], 1
        for v in range(n):
            ev, vv, demi = ecarts[v, i], voisins[v, i], ec[v, i // 2]
            for j in range(w):
                e[j] = ev[j] / br[j]
            for j in range(w // 2):
                demi[j] += f(0.25) * (e[2 * j] + e[2 * j + 1])
            for j in range(w):
                # exponentielle, précise à mieux que 1/10000 et calculée huit pixels à la fois
                x = max(e[j] * e[j] * k, f(-40)) * f(1 / 256)
                q = f(1) + x + f(0.5) * x * x
                q *= q; q *= q; q *= q; q *= q; q *= q; q *= q; q *= q; q *= q
                s[j] += vv[j] * q
                p[j] += q
        for j in range(w):
            s[j] /= p[j]
    return sortie


@njit(cache=True, nogil=True, fastmath=True)
def _voisine_sombre(petit, flux, doux, noyau, confiance, u, v, poids, utile):
    """Pendant de _voisine au quart de la taille : couleur décalée et confiance restante."""
    f = np.float32
    h, w = doux.shape
    y, t, d = np.empty((h, w), f), np.empty((h, w), f), np.empty((h, w), f)
    for i in range(h):
        for j in range(w):
            a, b = f(j) + flux[i, j, 0], f(i) + flux[i, j, 1]
            y[i, j] = _bilineaire(petit[0], a, b)
            if utile:
                u[i, j], v[i, j] = _bilineaire(petit[1], a, b), _bilineaire(petit[2], a, b)
    r = len(noyau) // 2
    for i in range(h):  # flou, bords en miroir sans répéter le dernier pixel
        t[i] = 0
        for k in range(-r, r + 1):
            l = abs(i + k)
            l, c = 2 * h - 2 - l if l >= h else l, noyau[k + r]
            for j in range(w):
                t[i, j] += c * y[l, j]
    for i in range(h):
        for j in range(w):
            if r <= j < w - r:
                s = f(0)
                for k in range(-r, r + 1):
                    s += noyau[k + r] * t[i, j + k]
            else:
                s = f(0)
                for k in range(-r, r + 1):
                    l = abs(j + k)
                    s += noyau[k + r] * t[i, 2 * w - 2 - l if l >= w else l]
            d[i, j] = abs(s - doux[i, j])
    for i in range(h):
        a, b = max(i - 1, 0), min(i + 1, h - 1)
        for j in range(w):
            g, e = max(j - 1, 0), min(j + 1, w - 1)
            m = (d[a, g] + d[a, j] + d[a, e] + d[i, g] + d[i, j] + d[i, e] + d[b, g] + d[b, j] + d[b, e]) / f(45)
            x, z = f(j) + flux[i, j, 0], f(i) + flux[i, j, 1]
            q = f(0) if x < 0 or x > w - 1 or z < 0 or z > h - 1 else np.exp(-m * m)
            confiance[i, j] = min(confiance[i, j], q)
            if utile:
                poids[i, j] = confiance[i, j]


@njit(cache=True, nogil=True, fastmath=True)
def _placer(n, m):
    """Pour chaque pixel agrandi : premier des quatre pixels lus, poids bicubiques et poids linéaire."""
    pos, poids, part = np.empty(m, np.int32), np.empty((m, 4), np.float32), np.empty(m, np.float32)
    for i in range(m):
        x = (i + 0.5) * n / m - 0.5
        c = np.floor(x)
        a, A = x - c, -0.75
        pos[i], part[i] = int(c) - 1, a
        poids[i, 0] = ((A * (a + 1) - 5 * A) * (a + 1) + 8 * A) * (a + 1) - 4 * A
        poids[i, 1] = ((A + 2) * a - (A + 3)) * a * a + 1
        poids[i, 2] = ((A + 2) * (1 - a) - (A + 3)) * (1 - a) * (1 - a) + 1
        poids[i, 3] = 1 - poids[i, 0] - poids[i, 1] - poids[i, 2]
    return pos, poids, part


@njit(cache=True, nogil=True, fastmath=True)
def _agrandir(p, force, noyau, trame, sortie):
    """Agrandit, accentue et passe en 8 bits, ligne par ligne pour rester dans le cache du processeur.

    L'accentuation est bornée aux valeurs déjà présentes autour, avec un peu de marge : contours plus nets
    sans halo ni aspect « peinture ».
    """
    f = np.float32
    (h, w), (H, L) = p.shape, sortie.shape
    px, kx, ax = _placer(w, L)
    py, ky, ay = _placer(h, H)
    r = len(noyau) // 2
    n = 2 * r + 1
    grand, bas, haut = np.empty((4, L), f), np.empty((4, L), f), np.empty((4, L), f)
    lu = np.full(4, -1, np.int32)
    haute, basse, hautes = np.empty((n, L), f), np.empty((n, L), f), np.empty((n, L), f)
    mini, maxi, ligne, net = np.empty(w, f), np.empty(w, f), np.empty(L + 2 * r, f), np.empty(L, f)
    for i in range(H + r):
        if i < H:
            for k in range(4):
                l = min(max(py[i] + k, 0), h - 1)
                if lu[l % 4] == l:
                    continue
                lu[l % 4] = l
                s, g, b0, h0 = p[l], grand[l % 4], bas[l % 4], haut[l % 4]
                s0, s1 = p[max(l - 1, 0)], p[min(l + 1, h - 1)]
                for j in range(w):
                    a, b = max(j - 1, 0), min(j + 1, w - 1)
                    mini[j] = min(s[a], s[j], s[b], s0[a], s0[j], s0[b], s1[a], s1[j], s1[b])
                    maxi[j] = max(s[a], s[j], s[b], s0[a], s0[j], s0[b], s1[a], s1[j], s1[b])
                for j in range(L):
                    c = px[j]
                    c0, c1, c2, c3 = max(c, 0), min(max(c + 1, 0), w - 1), min(c + 2, w - 1), min(c + 3, w - 1)
                    g[j] = kx[j, 0] * s[c0] + kx[j, 1] * s[c1] + kx[j, 2] * s[c2] + kx[j, 3] * s[c3]
                    b0[j] = mini[c1] + ax[j] * (mini[c2] - mini[c1])
                    h0[j] = maxi[c1] + ax[j] * (maxi[c2] - maxi[c1])
            q = [min(max(py[i] + k, 0), h - 1) % 4 for k in range(4)]
            g0, g1, g2, g3 = grand[q[0]], grand[q[1]], grand[q[2]], grand[q[3]]
            b1, b2, h1, h2 = bas[q[1]], bas[q[2]], haut[q[1]], haut[q[2]]
            y, b, m = haute[i % n], basse[i % n], hautes[i % n]
            k0, k1, k2, k3, a = ky[i, 0], ky[i, 1], ky[i, 2], ky[i, 3], ay[i]
            for j in range(L):
                y[j] = k0 * g0[j] + k1 * g1[j] + k2 * g2[j] + k3 * g3[j]
                b[j] = b1[j] + a * (b2[j] - b1[j])
                m[j] = h1[j] + a * (h2[j] - h1[j])
        o = i - r
        if o < 0:
            continue
        ligne[:] = 0
        for k in range(-r, r + 1):
            l = abs(o + k)
            s, c = haute[(2 * H - 2 - l if l >= H else l) % n], noyau[k + r]
            for j in range(L):
                ligne[j + r] += c * s[j]
        for j in range(r):
            ligne[j], ligne[L + r + j] = ligne[2 * r - j], ligne[L + r - 2 - j]
        net[:] = 0
        for k in range(n):
            c = noyau[k]
            for j in range(L):
                net[j] += c * ligne[j + k]
        y, b, m, tr, s8 = haute[o % n], basse[o % n], hautes[o % n], trame[o], sortie[o]
        for j in range(L):
            x = y[j] + force * (y[j] - net[j])
            x = f(0.75) * min(max(x, b[j]), m[j]) + f(0.25) * x + tr[j]
            s8[j] = np.uint8(min(max(x, f(0)), f(255)))


@njit(cache=True, nogil=True, fastmath=True)
def _fusion_chroma(centre, voisins, ecarts, seuil, dose):
    """Médiane temporelle parmi les voisins fiables, mélangée selon `dose`."""
    n, h, w = voisins.shape
    sortie = np.empty((h, w), np.float32)
    t = np.empty(n + 1, np.float32)
    for i in range(h):
        for j in range(w):
            c = centre[i, j]
            t[0] = c
            m = 1
            for v in range(n):
                if ecarts[v, i, j] < seuil:
                    x = voisins[v, i, j]
                    a = m - 1
                    while a >= 0 and t[a] > x:
                        t[a + 1] = t[a]
                        a -= 1
                    t[a + 1] = x
                    m += 1
            # moyenne des valeurs centrales : robuste comme une médiane, moins bruitée
            bas = m // 4
            s = np.float32(0.0)
            for a in range(bas, m - bas):
                s += t[a]
            sortie[i, j] = c + dose * (s / (m - 2 * bas) - c)
    return sortie


_local = threading.local()


def _tampon(nom, forme):
    """Tableau de travail réutilisé par le thread : évite les allocations, lentes sous Windows."""
    d = _local.__dict__.setdefault("tampons", {})
    if nom not in d or d[nom].shape != forme:
        d[nom] = np.empty(forme, np.float32)
    return d[nom]


def _boite(a, r):
    return cv2.blur(a, (2 * r + 1, 2 * r + 1), borderType=cv2.BORDER_REFLECT)


@njit(cache=True, nogil=True, fastmath=True)
def _sommer(p, i, r, colonnes, ligne, sortie):
    """Moyenne carrée de rayon r centrée sur la ligne i, bords en miroir ; `colonnes` glisse d'une ligne à l'autre."""
    h, w = p.shape
    if i == 0:
        colonnes[:] = 0
        for k in range(-r, r + 1):
            l = -k - 1 if k < 0 else k
            for j in range(w):
                colonnes[j] += p[l, j]
    else:
        a, b = i + r, i - r - 1
        a, b = 2 * h - 1 - a if a >= h else a, -b - 1 if b < 0 else b
        for j in range(w):
            colonnes[j] += p[a, j] - p[b, j]
    for j in range(w):
        ligne[j + r] = colonnes[j]
    for j in range(r):
        ligne[r - 1 - j], ligne[w + r + j] = ligne[r + j], ligne[w + r - 1 - j]
    n = np.float32(1 / (2 * r + 1) ** 2)
    sortie[:] = 0
    for k in range(2 * r + 1):
        for j in range(w):
            sortie[j] += ligne[j + k]
    for j in range(w):
        sortie[j] *= n


@njit(cache=True, nogil=True, fastmath=True)
def _lisser_en(p, r, eps, a, b, sortie):
    f = np.float32
    h, w = p.shape
    # au centre de la plage : les carrés restent petits, donc précis
    c1, c2, ligne = np.empty(w, np.float64), np.empty(w, np.float64), np.empty(w + 2 * r, f)
    x1, x2 = np.empty(w, f), np.empty(w, f)
    for i in range(h):
        for j in range(w):
            sortie[i, j] = (p[i, j] - f(128)) * (p[i, j] - f(128))
    for i in range(h):
        _sommer(p, i, r, c1, ligne, x1)
        _sommer(sortie, i, r, c2, ligne, x2)
        for j in range(w):
            m = x1[j] - f(128)
            var = x2[j] - m * m
            a[i, j] = var / (var + eps[i, j])
            b[i, j] = x1[j] * (f(1) - a[i, j])
    for i in range(h):
        _sommer(a, i, r, c1, ligne, x1)
        _sommer(b, i, r, c2, ligne, x2)
        for j in range(w):
            sortie[i, j] = x1[j] * p[i, j] + x2[j]


def _lisser(p, r, eps):
    """Lisse les surfaces et garde les contours (filtre guidé par l'image elle-même).

    `eps` est la variance en dessous de laquelle un détail compte comme du bruit.
    """
    if np.ndim(eps) == 0:
        eps, valeur = _tampon("eps", p.shape), eps
        eps[:] = valeur
    sortie = np.empty(p.shape, np.float32)
    _lisser_en(p, r, eps, _tampon("lisser_a", p.shape), _tampon("lisser_b", p.shape), sortie)
    return sortie


@njit(cache=True, nogil=True)
def _bruit_par_niveau(ref, ecarts):
    """Médiane des écarts pour 16 niveaux de gris (-1 si trop peu de pixels)."""
    n, h, w = ecarts.shape
    histo = np.zeros((16, 256), np.int64)
    for i in range(0, h, 3):
        for j in range(0, w, 3):
            e = ecarts[0, i, j]
            for v in range(1, n):
                e = min(e, ecarts[v, i, j])
            histo[min(max(int(ref[i, j]) // 16, 0), 15), min(int(e * 16), 255)] += 1
    med = np.full(16, -1.0, np.float32)
    for b in range(16):
        total, cumul = histo[b].sum(), 0
        if total > 150:
            for k in range(256):
                cumul += histo[b, k]
                if 2 * cumul >= total:
                    med[b] = (k + 0.5) / 16
                    break
    return med


def carte_bruit(ref, ecarts):
    """Niveau de bruit de chaque pixel, mesuré selon la luminosité.

    Le bruit analogique est bien plus fort dans les zones sombres. Pour chaque
    niveau de gris on prend l'écart médian avec la voisine la plus proche.
    """
    med = _bruit_par_niveau(ref, ecarts)
    ok = med >= 0
    if not ok.any():
        return np.full(ref.shape, 1.5, np.float32)
    centres, vals = np.arange(16)[ok] * 16 + 8, med[ok]
    # plafond : lors d'un mouvement violent l'écart vient de la scène, pas du bruit
    table = np.interp(np.arange(256), centres, np.clip(vals, 0.8, 6.0)).astype(np.float32)
    table = cv2.GaussianBlur(table[None], (0, 0), 8)[0]
    return cv2.LUT(np.clip(ref, 0, 255).astype(np.uint8), table)


def _resserrer(p, force):
    """Raidit les transitions de couleur, étalées par la faible bande passante."""
    noyau = np.ones((5, 9), np.uint8)
    net = p + force * (p - cv2.GaussianBlur(p, (0, 0), sigmaX=3.0, sigmaY=1.5))
    return np.clip(net, cv2.erode(p, noyau), cv2.dilate(p, noyau))


@njit(cache=True, nogil=True, fastmath=True)
def _fusion_longue(u, v, poids, su, sv, instable):
    """Moyenne temporelle robuste de la couleur ; la première image est celle du centre.

    `poids` dit si la luminance colle. Deux passes écartent ensuite les couleurs
    éloignées du consensus. `instable` reçoit la variance de la couleur dans le temps.
    """
    n, h, w = u.shape
    for i in range(h):
        for j in range(w):
            mu = mv = p = np.float32(0.0)
            for k in range(n):
                q = poids[k, i, j]
                mu += q * u[k, i, j]
                mv += q * v[k, i, j]
                p += q
            mu /= p
            mv /= p
            var = np.float32(0.0)
            for k in range(n):
                var += poids[k, i, j] * ((u[k, i, j] - mu) ** 2 + (v[k, i, j] - mv) ** 2)
            var /= p
            for _ in range(2):
                a = b = p = np.float32(0.0)
                for k in range(n):
                    d = (u[k, i, j] - mu) ** 2 + (v[k, i, j] - mv) ** 2
                    q = poids[k, i, j] / (np.float32(1.0) + d / (var + np.float32(4.0)))
                    a += q * u[k, i, j]
                    b += q * v[k, i, j]
                    p += q
                mu, mv = a / p, b / p
            su[i, j], sv[i, j], instable[i, j] = mu, mv, var


def _mouchetures(y):
    """Pixels noirs et blancs mêlés par paquets : le récepteur a décroché. Rend leur carte et leur part.

    Il faut les deux à la fois : un point lumineux ou une branche ne sont que clairs ou que sombres.
    """
    m = cv2.medianBlur(y, 5)
    clair, noir = cv2.compare(cv2.subtract(y, m), 40, cv2.CMP_GT), cv2.compare(cv2.subtract(m, y), 40, cv2.CMP_GT)
    paquet = cv2.min(cv2.blur(clair, (17, 9)), cv2.blur(noir, (17, 9))) > 4
    return ((clair | noir) > 0) & paquet, float(paquet.mean())


def _remous(y, lisse):
    """Force du grain fin, en carte réduite : les barres de bruit y ressortent."""
    h, w = y.shape
    return cv2.blur(cv2.resize(cv2.absdiff(y, lisse).astype(np.float32), (w // 16, h // 4), interpolation=cv2.INTER_AREA), (5, 3))


def _teinte(y, u, v):
    """Teinte locale, au huitième de la taille et étalée en largeur : les vagues de couleur y ressortent."""
    h, w = y.shape
    y, u, v = (cv2.resize(p, (w // 2, h // 2), interpolation=cv2.INTER_AREA) for p in (y, u, v))
    return y, cv2.blur(u, (5, 3)), cv2.blur(v, (5, 3))


def _extremes(y, taille, marge):
    """Plus petite et plus grande valeur autour de chaque pixel, écartées de `marge`."""
    noyau = np.ones(taille, np.uint8)
    return cv2.subtract(cv2.erode(y, noyau), marge), cv2.add(cv2.dilate(y, noyau), marge)


def _pour_flux(y):
    # assez flou pour que le recalage suive la scène et non le moirage
    return np.clip(cv2.GaussianBlur(y, (0, 0), 2.2), 0, 255).astype(np.uint8)


class Image:
    """Une image source et ses versions préparées, partagées entre threads."""
    __slots__ = ("y", "u", "v", "doux", "flou8", "suiv", "prec", "petit", "psuiv", "pprec", "vif", "bleue", "taches", "abime", "serre", "large", "remous", "bas")

    def __init__(self, yuv):
        self.taches, self.abime = _mouchetures(yuv[0])
        lisse = cv2.medianBlur(yuv[0], 3)
        self.remous = _remous(yuv[0], lisse)
        self.y, self.u, self.v = (p.astype(np.float32) for p in yuv)
        self.doux = cv2.GaussianBlur(self.y, (0, 0), 1.3)
        # extrêmes autour de chaque pixel, de près et de loin, pour reconnaître les points isolés
        self.serre = _extremes(yuv[0], (3, 5), 15)
        self.large = _extremes(lisse, (9, 13), 20)
        self.flou8 = _pour_flux(self.y)
        self.suiv = self.prec = None  # flux vers l'image suivante / précédente
        self.reduire()

    def reduire(self):
        """Version au quart (y, u, v), pour la couleur des zones sombres."""
        h, w = self.y.shape
        self.petit = tuple(cv2.resize(p, (w // 4, h // 4), interpolation=cv2.INTER_AREA)
                           for p in (self.y, self.u, self.v))
        self.bas = _teinte(*self.petit)
        # intensité moyenne de la couleur : presque nulle quand le récepteur a perdu la couleur
        _, u, v = self.petit
        self.vif = float((cv2.absdiff(u, 128) + cv2.absdiff(v, 128)).mean())
        # écran bleu uni du récepteur sans signal, même sur une partie de l'image
        fort = u > 160
        n = np.count_nonzero(fort)
        self.bleue = n > 0.2 * u.size and np.count_nonzero(
            fort & (abs(u - np.median(u[fort])) < 4) & (abs(v - np.median(v[fort])) < 4)) > 0.9 * n
        self.psuiv = self.pprec = None


def _flux(a: Image, b: Image):
    if not hasattr(_local, "dis"):
        _local.dis = cv2.DISOpticalFlow_create(cv2.DISOPTICAL_FLOW_PRESET_FAST)
        _local.dis.setFinestScale(1)
        _local.dis.setPatchStride(5)
        _local.dis.setGradientDescentIterations(8)
        _local.dis.setVariationalRefinementIterations(2)
    return _local.dis.calc(a.flou8, b.flou8, None)


def lier(a: Image, b: Image):
    """Calcule les flux entre deux images consécutives, dans les deux sens."""
    a.suiv, b.prec = _flux(a, b), _flux(b, a)
    a.psuiv, b.pprec = _petit_flux(a.suiv), _petit_flux(b.prec)


def _petit_flux(f):
    h, w = f.shape[:2]
    return cv2.resize(f, (w // 4, h // 4), interpolation=cv2.INTER_AREA) * 0.25


@njit(cache=True, nogil=True, fastmath=True)
def _decaler(src, flux, sortie):
    """Décale `src` selon `flux`, interpolation bicubique (Catmull-Rom)."""
    h, w = src.shape
    f = np.float32
    un, deux, trois, quatre, cinq, demi, zero = f(1), f(2), f(3), f(4), f(5), f(0.5), f(0)
    xm, ym = f(w - 1), f(h - 1)
    for i in range(h):
        for j in range(w):
            x = min(max(f(j) + flux[i, j, 0], zero), xm)
            y = min(max(f(i) + flux[i, j, 1], zero), ym)
            c, l = np.int32(x), np.int32(y)
            a, b = x - f(c), y - f(l)
            a0, a1 = demi * a * ((deux - a) * a - un), demi * (a * a * (trois * a - cinq) + deux)
            a2, a3 = demi * a * ((quatre - trois * a) * a + un), demi * a * a * (a - un)
            b0, b1 = demi * b * ((deux - b) * b - un), demi * (b * b * (trois * b - cinq) + deux)
            b2, b3 = demi * b * ((quatre - trois * b) * b + un), demi * b * b * (b - un)
            if 0 < c < w - 2 and 0 < l < h - 2:  # presque toujours : aucun bord à surveiller
                l0, l2, l3, c0, c2, c3 = l - 1, l + 1, l + 2, c - 1, c + 1, c + 2
                sortie[i, j] = (
                    b0 * (a0 * src[l0, c0] + a1 * src[l0, c] + a2 * src[l0, c2] + a3 * src[l0, c3])
                    + b1 * (a0 * src[l, c0] + a1 * src[l, c] + a2 * src[l, c2] + a3 * src[l, c3])
                    + b2 * (a0 * src[l2, c0] + a1 * src[l2, c] + a2 * src[l2, c2] + a3 * src[l2, c3])
                    + b3 * (a0 * src[l3, c0] + a1 * src[l3, c] + a2 * src[l3, c2] + a3 * src[l3, c3]))
                continue
            c0, c2, c3 = max(c - 1, 0), min(c + 1, w - 1), min(c + 2, w - 1)
            l0, l2, l3 = max(l - 1, 0), min(l + 1, h - 1), min(l + 2, h - 1)
            sortie[i, j] = (
                b0 * (a0 * src[l0, c0] + a1 * src[l0, c] + a2 * src[l0, c2] + a3 * src[l0, c3])
                + b1 * (a0 * src[l, c0] + a1 * src[l, c] + a2 * src[l, c2] + a3 * src[l, c3])
                + b2 * (a0 * src[l2, c0] + a1 * src[l2, c] + a2 * src[l2, c2] + a3 * src[l2, c3])
                + b3 * (a0 * src[l3, c0] + a1 * src[l3, c] + a2 * src[l3, c2] + a3 * src[l3, c3]))
    return sortie


_grilles = {}


def _grille(h, w):
    if (h, w) not in _grilles:
        _grilles[h, w] = np.dstack(np.meshgrid(np.arange(w, dtype=np.float32),
                                               np.arange(h, dtype=np.float32)))
    return _grilles[h, w]


def _suspecte(c: Image, avant: Image, apres: Image):
    """Tri rapide, en petit : des lignes entières diffèrent-elles des voisines ?"""
    p = [cv2.resize(x.doux, (80, 60), interpolation=cv2.INTER_AREA) for x in (c, avant, apres)]
    noyau = np.ones((5, 7), np.uint8)  # tolère un déplacement de quelques cases
    e = [np.maximum(cv2.erode(o, noyau) - p[0], p[0] - cv2.dilate(o, noyau)) for o in p[1:]]
    trous = np.abs(p[0] - p[1]), np.abs(p[0] - p[2]), np.abs(p[1] - p[2])
    dehors = np.minimum(*e) > 4
    seule = (np.minimum(trous[0], trous[1]) > 12) & (trous[2] < 0.6 * np.minimum(trous[0], trous[1]))
    return bool(((dehors | seule).mean(1) > 0.15).any())


def _reparer(images, i):
    """Répare les bandes abîmées sur une seule image (décrochage, neige), ou l'image entière si elle est détruite.

    Un parasite analogique couvre des lignes entières et n'existe que sur une
    image. On ne touche donc à rien si le mouvement est rapide, si les deux
    voisines ne concordent pas nettement, ou si la zone n'est pas une bande.
    """
    c = images[i]
    # une voisine elle-même détruite ne sert à rien : prendre la suivante
    ja = i - 2 if i > 1 and images[i - 1].abime > 0.2 > images[i - 2].abime else i - 1
    jb = i + 2 if i < len(images) - 2 and images[i + 1].abime > 0.2 > images[i + 2].abime else i + 1
    avant, apres, part = images[ja], images[jb], (i - ja) / (jb - ja)
    h, w = c.y.shape
    f = _flux(avant, apres)  # sans passer par l'image du milieu, peut-être abîmée
    mouvement = np.percentile(np.abs(f[::8, ::8]), 90)
    # en vol rapide, seule une image très différente de ses voisines vaut la peine d'être refaite
    p = [x.petit[0] for x in (c, avant, apres)]
    # (un simple éclair de lumière la change aussi, mais sans pixels décrochés)
    detruite = c.abime > 0.12 and (cv2.min(cv2.absdiff(p[0], p[1]), cv2.absdiff(p[0], p[2])) > 25).mean() > 0.3
    if mouvement > (60 if detruite else 14):
        return c
    g = _grille(h, w)
    # position intermédiaire : valable pour un mouvement modéré et régulier
    rm = lambda im, m: cv2.remap(im, m, None, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    f = rm(f, g - part * f)
    m0, m1 = g - part * f, g + (1 - part) * f
    a, b = rm(avant.doux, m0), rm(apres.doux, m1)
    accord = _boite(np.abs(a - b), 4)
    ecart = _boite(np.minimum(np.abs(c.doux - a), np.abs(c.doux - b)), 4)
    if detruite and ((ecart > 25) & (accord < 0.6 * ecart)).mean() > 0.4:
        masque = np.ones((h, w), np.float32)  # image détruite : même approximatives, les voisines valent mieux
    else:
        suspect = (ecart > 14) & (accord < 0.35 * ecart)
        # proportion de la ligne touchée, la bande devant faire quelques lignes
        lignes = cv2.blur(suspect.mean(1).astype(np.float32)[:, None], (1, 5))[:, 0]
        bande = lignes > 0.30
        if mouvement > 14 or not bande.any() or np.median(accord) > 5:
            return c
        bande = cv2.dilate(bande.astype(np.float32)[:, None], np.ones((9, 1), np.uint8))
        masque = np.repeat(cv2.GaussianBlur(bande, (1, 13), 2).reshape(h, 1), w, 1)
        masque *= np.clip(2 - accord / 8, 0, 1)  # jamais là où les voisines divergent
    # une voisine mouchetée au même endroit compte peu
    qa, qb = (1.02 - cv2.min(_boite(rm(x.taches.astype(np.float32), m), 1) * 3, 1) for x, m in ((avant, m0), (apres, m1)))
    r = Image.__new__(Image)
    r.y = c.y + masque * ((qa * rm(avant.y, m0) + qb * rm(apres.y, m1)) / (qa + qb) - c.y)
    petit = lambda m: cv2.resize(m, (w // 2, h // 2), interpolation=cv2.INTER_AREA)
    p0, p1, mc, qa, qb = petit(m0) * 0.5 - 0.25, petit(m1) * 0.5 - 0.25, petit(masque), petit(qa), petit(qb)
    r.u = c.u + mc * ((qa * rm(avant.u, p0) + qb * rm(apres.u, p1)) / (qa + qb) - c.u)
    r.v = c.v + mc * ((qa * rm(avant.v, p0) + qb * rm(apres.v, p1)) / (qa + qb) - c.v)
    r.taches, r.abime = _mouchetures(np.clip(r.y, 0, 255).astype(np.uint8))
    y8 = np.clip(r.y, 0, 255).astype(np.uint8)
    r.remous = _remous(y8, cv2.medianBlur(y8, 3))
    r.doux = cv2.GaussianBlur(r.y, (0, 0), 1.3)
    r.flou8 = _pour_flux(r.y)
    r.prec, r.suiv = _flux(r, images[i - 1]), _flux(r, images[i + 1])
    r.reduire()
    r.pprec, r.psuiv = _petit_flux(r.prec), _petit_flux(r.suiv)
    return r


@njit(cache=True, nogil=True, fastmath=True)
def _alentour(p, abime, y, x):
    """Moyenne des pixels valables autour de (y, x), cherchés plus loin s'il en manque."""
    h, w = p.shape
    for rayon, pas in ((3, 1), (15, 3), (63, 9)):
        s, n = np.float32(0), 0
        for a in range(max(0, y - rayon), min(h, y + rayon + 1), pas):
            for b in range(max(0, x - rayon), min(w, x + rayon + 1), pas):
                if abime[a, b] == 0:
                    s += p[a, b]
                    n += 1
        if n > 5:
            return s / np.float32(n)
    return p[y, x]


@njit(cache=True, nogil=True, fastmath=True)
def _prendre(p, y, x):
    """Valeur de `p` à une position non entière (bilinéaire)."""
    h, w = p.shape
    y, x = min(max(y, np.float32(0)), np.float32(h - 1.001)), min(max(x, np.float32(0)), np.float32(w - 1.001))
    a, b = int(y), int(x)
    dy, dx = y - np.float32(a), x - np.float32(b)
    haut = p[a, b] + dx * (p[a, b + 1] - p[a, b])
    bas = p[a + 1, b] + dx * (p[a + 1, b + 1] - p[a + 1, b])
    return haut + dy * (bas - haut)


@njit(cache=True, nogil=True, fastmath=True)
def _croire(p, abime, oy, taches, flux, y, x):
    """Confiance dans une voisine : autour d'ici, retrouve-t-elle les pixels valables, sans être abîmée ?"""
    h, w = p.shape
    dy, dx = int(np.rint(flux[y, x, 1])), int(np.rint(flux[y, x, 0]))
    if not (1 <= y + dy < h - 1 and 1 <= x + dx < w - 1):
        return np.float32(0)
    sales = 0
    for a in range(y + dy - 1, y + dy + 2):
        for b in range(x + dx - 1, x + dx + 2):
            sales += taches[a, b]
    for rayon, pas in ((3, 1), (15, 3)):
        s, n = np.float32(0), 0
        for a in range(max(0, y - rayon, -dy), min(h, y + rayon + 1, h - dy), pas):
            for b in range(max(0, x - rayon, -dx), min(w, x + rayon + 1, w - dx), pas):
                if abime[a, b] == 0:
                    s += abs(p[a, b] - oy[a + dy, b + dx])
                    n += 1
        if n > 5:
            d = s / np.float32(25 * n)
            return np.exp(-d * d) * np.float32(1 - 0.11 * sales)
    return np.float32(0.05)


@njit(cache=True, nogil=True, fastmath=True)
def _refaire(y, u, v, points, bave, dy, dc, voisines, sy, su, sv):
    """Remplit les pixels marqués : `points` en luminosité, `bave` en couleur (`dy`, `dc` : dosages adoucis)."""
    h, w = y.shape
    for a in range(h):
        for b in range(w):
            if dy[a, b] < 0.02:
                continue
            autour = _alentour(y, points, a, b)
            s, n = np.float32(0.1) * autour, np.float32(0.1)
            for oy, _, _, taches, f in voisines:
                q = _croire(y, points, oy, taches, f, a, b)
                if q > 0:
                    s += q * _prendre(oy, a + f[a, b, 1], b + f[a, b, 0])
                    n += q
            sy[a, b] += dy[a, b] * (s / n - y[a, b])
    demi = np.float32(0.5)
    for a in range(u.shape[0]):
        for b in range(u.shape[1]):
            if dc[a, b] < 0.02:
                continue
            aa, bb = min(2 * a, h - 1), min(2 * b, w - 1)
            n = np.float32(0.2)
            s, t = n * _alentour(u, bave, a, b), n * _alentour(v, bave, a, b)
            for oy, ou, ov, taches, f in voisines:
                q = _croire(y, points, oy, taches, f, aa, bb)
                if q > 0:
                    m, k = a + demi * f[aa, bb, 1], b + demi * f[aa, bb, 0]
                    s += q * _prendre(ou, m, k)
                    t += q * _prendre(ov, m, k)
                    n += q
            su[a, b] += dc[a, b] * (s / n - u[a, b])
            sv[a, b] += dc[a, b] * (t / n - v[a, b])


def _barres(images, i, c: Image):
    """Barres de bruit de cette image et de ses quatre voisines : {indice: masque en pleine taille}. Vide si celle-ci n'en a pas.

    Une barre est un grain bien plus fort qu'au même endroit sur les autres images, étalé sur la largeur. Un feuillage
    ou un grillage, présent aussi à côté, n'en est pas une.
    """
    a, b = max(0, i - 3), min(len(images), i + 4)
    tous = [c.remous if k == i else images[k].remous for k in range(a, b)]
    if len(tous) < 4 or c.remous.max() < 5:
        return {}
    normal = 2 * np.median([cv2.dilate(x, np.ones((5, 3), np.uint8)) for x in tous], axis=0) + 2.5
    masques = {}
    for k in sorted(range(max(a, i - 2), min(b, i + 3)), key=lambda k: k != i):
        m = (tous[k - a] > normal).astype(np.float32)
        # sur les lignes touchées, le seuil baisse : le milieu ou les bouts d'une barre sont souvent plus pâles
        m = (tous[k - a] > 0.75 * normal) * (cv2.blur(m.mean(1)[:, None], (1, 5)) > 0.10).astype(np.float32)
        if k == i and not 0 < m.mean() < 0.5:  # au-delà, c'est toute l'image qui est perdue
            return {}
        m = cv2.dilate(m, np.ones((5, 3), np.uint8))
        masques[k] = cv2.resize(m, c.y.shape[::-1], interpolation=cv2.INTER_NEAREST).astype(np.uint8) * 255
    return masques


def _flux_sain(f, barre):
    """Remplace le mouvement mesuré dans la barre, faussé par le bruit, par celui de ses alentours."""
    h, w = barre.shape
    sain = cv2.resize((barre == 0).astype(np.float32), (w // 8, h // 8), interpolation=cv2.INTER_AREA)
    petit = cv2.resize(f, (w // 8, h // 8), interpolation=cv2.INTER_AREA) * sain[..., None]
    k = (31, 21)
    flou = cv2.blur(petit, k) / (cv2.blur(sain, k) + 1e-3)[..., None]
    return np.where(barre[..., None] > 0, cv2.resize(flou, (w, h), interpolation=cv2.INTER_LINEAR), f)


def _demoucheter(images, i, c: Image):
    """Refait les pixels noirs ou blancs semés par un décrochage, d'après les voisines et leur entourage.

    Garde ce qui ressemble à un vrai détail : texte incrusté (immobile), lumière ou branche (présente aussi
    à peu près au même endroit sur une voisine).
    """
    barres = _barres(images, i, c)
    barre = barres.get(i)
    if barre is None and np.count_nonzero(c.taches) < 40:
        return c
    y8 = np.clip(c.y, 0, 255).astype(np.uint8)
    points = c.taches.astype(np.uint8) * 255  # 0 ou 255, comme inRange
    for o in (images[i - 1], images[i + 1]):
        points = cv2.bitwise_and(points, cv2.bitwise_not(cv2.inRange(y8, *o.large)))
    if barre is not None:
        points |= barre
    if cv2.countNonZero(points) < 40:
        return c
    # texte incrusté : retrouvé, à un ou deux pixels près, sur les images proches
    vus = np.zeros(y8.shape, np.uint8)
    for o in images[max(0, i - 3):i] + images[i + 1:i + 4]:
        vus += (cv2.inRange(y8, *o.serre) & o.taches.astype(np.uint8))
    points[cv2.dilate(vus, np.ones((3, 3), np.uint8)) > 1] = 0
    # un chiffre qui vient de changer n'est pas encore revu : on ne touche à rien près d'un texte établi
    h, w = y8.shape
    m = max(3, w // 60)
    texte = cv2.compare(cv2.blur((vus > 1).astype(np.uint8) * 255, (2 * m + 1, m | 1)), 38, cv2.CMP_GT)
    points[cv2.dilate(texte, np.ones((m | 1, 2 * m + 1), np.uint8)) > 0] = 0
    if barre is not None:  # dans une barre tout est à refaire, sauf un texte bien établi
        barre[cv2.dilate((vus > 3).astype(np.uint8), np.ones((3, 3), np.uint8)) > 0] = 0
        points |= barre
    if cv2.countNonZero(points) < 40:
        return c
    points = cv2.dilate(points, np.ones((3, 5), np.uint8))
    # la couleur bave bien plus loin que le pixel abîmé
    bave = cv2.resize(cv2.dilate(points, np.ones((5, 13), np.uint8)), (w // 2, h // 2), interpolation=cv2.INTER_AREA)
    bave = cv2.compare(bave, 76, cv2.CMP_GT)
    dy, dc = (cv2.GaussianBlur(x.astype(np.float32) / 255, (k, k), 0) for x, k in ((points, 3), (bave, 5)))
    r = Image.__new__(Image)
    for nom in ("suiv", "prec", "psuiv", "pprec", "taches", "abime", "remous"):
        setattr(r, nom, getattr(c, nom))
    r.y, r.u, r.v = c.y.copy(), c.u.copy(), c.v.copy()
    voisines = [(i - 1, c.prec), (i + 1, c.suiv)]
    if barre is not None:
        r.prec, r.suiv = _flux_sain(c.prec, barre), _flux_sain(c.suiv, barre)
        voisines = [(i - 1, r.prec), (i + 1, r.suiv)]
        if 1 < i < len(images) - 2:  # la barre a pu toucher une voisine au même endroit : en prendre deux de plus
            g = _grille(h, w)
            for (_, f), pas, loin in zip(voisines[:], (images[i - 1].prec, images[i + 1].suiv), (i - 2, i + 2)):
                voisines.append((loin, f + cv2.remap(pas, g + f, None, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)))
    sales = [images[k].taches | (barres[k] > 0) if k in barres else images[k].taches for k, _ in voisines]
    _refaire(c.y, c.u, c.v, points, bave, dy, dc,
             tuple((images[k].y, images[k].u, images[k].v, s, f) for (k, f), s in zip(voisines, sales)), r.y, r.u, r.v)
    r.doux = cv2.GaussianBlur(r.y, (0, 0), 1.3)
    r.flou8 = c.flou8
    liens = r.psuiv, r.pprec
    r.reduire()
    r.psuiv, r.pprec = liens
    return r


def _sans_couleur(images, i):
    """L'image est-elle grise alors que ses proches voisines ne le sont pas ?"""
    x = images[i].vif
    return x < 5 and max((o.vif for o in images if not o.bleue), default=0) > 2.5 * x + 4


def _recolorer(images, i, c: Image, grises):
    """Rend sa couleur à une image grise, en suivant la scène jusqu'aux images colorées les plus proches."""
    y0, _, _ = c.petit
    h, w = y0.shape
    g, doux = _grille(h, w), cv2.GaussianBlur(y0, (0, 0), 1.0)
    su, sv, instable = (np.empty((h, w), np.float32) for _ in range(3))
    us, vs, poids, cotes = [], [], [], []
    for sens, cote in ((-1, "pprec"), (1, "psuiv")):
        f, trouvees = None, 0
        for k in range(1, len(images)):
            j = i + sens * k
            if not 0 <= j < len(images) or trouvees == 3:
                break
            pas = getattr(images[j - sens] if k > 1 else c, cote)
            f = pas if f is None else f + cv2.remap(pas, g + f, None, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
            if grises[j]:
                continue
            trouvees += 1
            if trouvees == 1:
                cotes.append(k)
            yo, uo, vo = (cv2.remap(x, g + f, None, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
                          for x in images[j].petit)
            q = np.exp(-(_boite(cv2.absdiff(cv2.GaussianBlur(yo, (0, 0), 1.0), doux), 1) / 8.0) ** 2) + 0.02
            us.append(uo)
            vs.append(vo)
            poids.append(q / k)
    _fusion_longue(np.stack(us), np.stack(vs), np.stack(poids).astype(np.float32), su, sv, instable)
    # les bandes de couleur fausse varient beaucoup d'une image à l'autre et n'ont pas à se propager
    force = _boite((su - 128) ** 2 + (sv - 128) ** 2, 2)
    garde = np.clip(1.5 * force / (force + _boite(instable, 2) + 1), 0, 1)
    su, sv = garde * (su - 128), garde * (sv - 128)
    # couleur d'un seul côté : elle s'en va peu à peu au lieu de sauter
    dose = 1.0 if len(cotes) == 2 else max(0.0, 1 - (cotes[0] - 1) / 4)
    r = Image.__new__(Image)
    for nom in ("y", "doux", "flou8", "suiv", "prec", "psuiv", "pprec"):
        setattr(r, nom, getattr(c, nom))
    r.taches, r.abime = c.taches, c.abime
    H, W = c.u.shape
    r.u, r.v = (128 + dose * cv2.resize(x, (W, H), interpolation=cv2.INTER_LINEAR) for x in (su, sv))
    r.petit, r.vif, r.bleue, r.remous = (y0, 128 + dose * su, 128 + dose * sv), c.vif, False, c.remous
    r.bas = _teinte(*r.petit)
    return r


def _rayon_sombre(r: Reglages):
    """Images voisines utilisées de chaque côté pour la couleur des noirs."""
    return 3 + round(3 * r.sombre / 100) if r.sombre > 0 else 0


def _guider(p, guide, r, eps):
    """Lisse `p` sans déborder des contours de `guide`."""
    mg, mp = _boite(guide, r), _boite(p, r)
    a = (_boite(guide * p, r) - mg * mp) / (_boite(guide * guide, r) - mg * mg + eps)
    b = mp - a * mg
    return _boite(a, r) * guide + _boite(b, r)


def _couleur_sombre(images, i, c: Image, u, v, r: Reglages, grises):
    """Refait la couleur des zones sombres, où le bruit radio passe pour de la couleur.

    La vraie couleur y est faible et étalée : on la reprend au quart de la taille,
    sur davantage d'images, puis on ne l'atténue que là où elle change sans cesse.
    """
    s = r.sombre / 100
    y0 = c.petit[0]
    h, w = y0.shape
    # au centre, la couleur déjà nettoyée : si le suivi décroche, rien n'est perdu
    u0, v0 = (cv2.resize(p, (w, h), interpolation=cv2.INTER_AREA) for p in (u, v))
    ombre = np.clip((95 - cv2.GaussianBlur(y0, (0, 0), 1.0)) / 50, 0, 1)
    ombre = ombre * ombre * (3 - 2 * ombre)
    if ombre.max() <= 0:
        return u, v
    us, vs, poids = (_tampon(x, (2 * _rayon_sombre(r) + 1, h, w)) for x in ("us", "vs", "poids"))
    us[0], vs[0], poids[0] = u0, v0, 1
    n = 1
    g, doux = _grille(h, w), cv2.GaussianBlur(y0, (0, 0), 1.0)
    for sens, cote in ((-1, "pprec"), (1, "psuiv")):
        f, confiance = None, np.ones((h, w), np.float32)
        for k in range(1, _rayon_sombre(r) + 1):
            if not 0 <= i + sens * k < len(images):
                break
            o = images[i + sens * k]
            pas = getattr(images[i + sens * (k - 1)] if k > 1 else c, cote)
            f = pas if f is None else f + cv2.remap(pas, g + f, None, cv2.INTER_LINEAR,
                                                    borderMode=cv2.BORDER_REPLICATE)
            # une fois le suivi perdu, les images plus lointaines ne sont plus sûres : la confiance ne remonte pas
            utile = not grises[i + sens * k]
            _voisine_sombre(o.petit, f, doux, _noyau(1.0), confiance, us[n], vs[n], poids[n], utile)
            n += utile
    su, sv, instable = (np.empty((h, w), np.float32) for _ in range(3))
    poids = poids[:n]
    _fusion_longue(us[:n], vs[:n], poids, su, sv, instable)
    # il faut au moins quelques voisines fiables pour remplacer la couleur
    ombre *= np.clip(_boite(poids.sum(0) - 1, 2) / 3, 0, 1)
    rayon = 1 + round(2 * s)
    su, sv = _guider(su, y0, rayon, 30.0), _guider(sv, y0, rayon, 30.0)
    # atténuation : seulement si la couleur est petite devant ses propres variations
    force = _boite((su - 128) ** 2 + (sv - 128) ** 2, 1)
    remue = _boite(instable, 2)
    garde = 1 - s * ombre * (1 - force / (force + 0.8 * s * remue + 1.0))
    su, sv = 128 + (su - 128) * garde, 128 + (sv - 128) * garde
    # une couleur franche et stable est vraie : on garde sa version détaillée
    ombre *= 1 - 0.8 * np.clip((np.sqrt(force) - 8) / 10, 0, 1) * force / (force + 3 * remue + 1.0)
    H, W = u.shape
    su, sv, ombre = (cv2.resize(p, (W, H), interpolation=cv2.INTER_LINEAR) for p in (su, sv, ombre))
    ombre = ombre * min(1.0, 1.4 * s)
    return u + ombre * (su - u), v + ombre * (sv - v)


@njit(cache=True, nogil=True, fastmath=True)
def _consensus(us, vs, poids, su, sv):
    """Teinte la plus crédible en chaque point : médiane pondérée dans le temps, tirée vers le gris si rien ne concorde.

    Une vague fait varier la teinte de haut en bas plus que la scène ne le fait sur les autres images : elle compte moins.
    """
    f = np.float32
    n, h, w = us.shape
    pente, q = np.empty(n, f), np.empty(n, f)
    for i in range(h):
        a, b = max(i - 2, 0), min(i + 2, h - 1)
        for j in range(w):
            for k in range(n):
                pente[k] = abs(us[k, b, j] - us[k, a, j]) + abs(vs[k, b, j] - vs[k, a, j])
            calme = np.sort(pente)[n // 4]
            total = f(0)
            for k in range(n):
                d = max(pente[k] - calme - f(2), f(0)) / f(6)
                q[k] = poids[k, i, j] / (f(1) + d * d)
                total += q[k]
            for p, s in ((us, su), (vs, sv)):
                ordre, cumul = np.argsort(p[:, i, j]), f(0)
                for k in ordre:
                    cumul += q[k]
                    if f(2) * cumul >= total:
                        s[i, j] = p[k, i, j]
                        break
            mu, mv = su[i, j] - f(128), sv[i, j] - f(128)
            var = carres = f(0)
            for k in range(n):
                var += q[k] * ((us[k, i, j] - su[i, j]) ** 2 + (vs[k, i, j] - sv[i, j]) ** 2)
                carres += q[k] * q[k]
            doute = var / total * carres / (total * total)  # variance de la moyenne
            force = mu * mu + mv * mv
            garde = force / (force + doute + f(0.01))
            su[i, j], sv[i, j] = f(128) + garde * mu, f(128) + garde * mv


def _sans_vagues(images, i, c: Image, u, v, r: Reglages, grises):
    """Enlève les vagues arc-en-ciel : seule la teinte étalée est corrigée, les détails de couleur restent en place."""
    H, W = u.shape
    y0 = c.bas[0]
    h, w = y0.shape
    g = _grille(h, w)
    _, u0, v0 = _teinte(c.petit[0], *(cv2.resize(p, c.petit[0].shape[::-1], interpolation=cv2.INTER_AREA) for p in (u, v)))
    us, vs, poids = [u0], [v0], [np.ones((h, w), np.float32)]
    for sens, cote in ((-1, "pprec"), (1, "psuiv")):
        f = None
        for k in range(1, len(images)):
            j = i + sens * k
            if not 0 <= j < len(images):
                break
            pas = cv2.resize(getattr(images[j - sens] if k > 1 else c, cote), (w, h), interpolation=cv2.INTER_AREA) * 0.5
            f = pas if f is None else f + cv2.remap(pas, g + f, None, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
            if grises[j]:
                continue
            yo, uo, vo = (cv2.remap(x, g + f, None, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
                          for x in images[j].bas)
            us.append(uo)
            vs.append(vo)
            poids.append(np.exp(-(cv2.blur(cv2.absdiff(yo, y0), (3, 3)) / 12) ** 2))
    if len(us) < 4:
        return u, v
    poids = np.stack(poids)
    su, sv = np.empty((h, w), np.float32), np.empty((h, w), np.float32)
    _consensus(np.stack(us), np.stack(vs), poids, su, sv)
    du, dv = su - u0, sv - v0
    ecart = np.sqrt(du * du + dv * dv)
    # rien sous un petit écart, ni là où trop peu de voisines montrent la même chose
    dose = min(1.0, r.couleur / 50) * np.clip((ecart - 1.5) / 3, 0, 1) * np.clip((poids.sum(0) - 1.5) / 2, 0, 1)
    dose = cv2.blur(dose, (5, 3))
    teinte = np.sqrt((u0 - 128) ** 2 + (v0 - 128) ** 2) + 2
    du, dv, teinte = (cv2.resize(p, (W, H), interpolation=cv2.INTER_LINEAR) for p in (dose * du, dose * dv, teinte))
    # un reflet gris sur un objet coloré n'a pas la teinte à corriger : il prendrait la couleur opposée
    part = np.minimum((np.sqrt((u - 128) ** 2 + (v - 128) ** 2) + 2) / teinte, 1)
    return u + part * du, v + part * dv


def nettoyer(images: list[Image], i: int, r: Reglages):
    """Nettoie images[i] à l'aide de ses voisines. Renvoie (y, u, v) float32."""
    c = images[i]
    h, w = c.y.shape
    if c.bleue:  # rien à nettoyer, et les images voisines y feraient des traces
        return c.y.copy(), c.u.copy(), c.v.copy()
    if r.parasites and 0 < i < len(images) - 1:
        if _suspecte(c, images[i - 1], images[i + 1]):
            c = _reparer(images, i)
        c = _demoucheter(images, i, c)
    # le bleu du récepteur ne doit pas déteindre sur le vol : sa couleur est écartée comme celle des images grises
    grises = [o.bleue or _sans_couleur(images, k) for k, o in enumerate(images)]
    if grises[i] and r.couleur > 0:
        c = _recolorer(images, i, c, grises)
    voisines, flux = [], []
    g = _grille(h, w)
    for sens, cote in ((-1, "prec"), (1, "suiv")):
        # de proche en proche : flux(0->2) = flux(0->1) + flux(1->2) pris à l'arrivée
        f = None
        for k in range(1, r.rayon + 1):
            if not 0 <= i + sens * k < len(images):
                break
            pas = getattr(images[i + sens * (k - 1)] if k > 1 else c, cote)
            f = pas if f is None else f + cv2.remap(pas, g + f, None, cv2.INTER_LINEAR,
                                                    borderMode=cv2.BORDER_REPLICATE)
            voisines.append((k, images[i + sens * k], grises[i + sens * k]))
            flux.append(f)
    y, u, v = c.y, c.u, c.v
    grain = 2.0  # sans voisine pour le mesurer
    if voisines:
        n = len(voisines)
        vy, ey = (_tampon(x, (n, h, w)) for x in ("vy", "ey"))
        vu, vv, ec = (_tampon(x, (n, h // 2, w // 2)) for x in ("vu", "vv", "ec"))
        for k, ((_, o, _), f) in enumerate(zip(voisines, flux)):
            _voisine(o.y, o.doux, o.u, o.v, f, c.doux, vy[k], ey[k], vu[k], vv[k])
        clarte = cv2.GaussianBlur(c.doux, (0, 0), 3)
        proches = [k for k, (dist, *_) in enumerate(voisines) if dist == 1]
        bruit = carte_bruit(clarte, ey[proches])
        grain = carte_bruit(clarte, _boite(cv2.absdiff(vy[proches[-1]], c.y), 2)[None])
        y = _fusion_luma(y, vy, ey, bruit, 0.5 + 2.0 * r.bruit / 100 if r.bruit > 0 else 0.0, ec)
        for k in range(n):
            if voisines[k][2]:
                ec[k] = 1e3
        if r.couleur > 0:
            seuil = 3 + 3 * r.couleur / 100
            dose = min(1.0, r.couleur / 50)
            u = _fusion_chroma(u, vu, ec, seuil, dose)
            v = _fusion_chroma(v, vv, ec, seuil, dose)
    if r.lissage > 0:
        s = r.lissage / 100
        eps = (s * (1.5 + 3.0 * grain)) ** 2
        y = _lisser(y, 3, eps)
    if r.couleur > 0:
        s = r.couleur / 100
        # chaque plan se guide lui-même : les taches pâles s'effacent, les vraies
        # couleurs (visages, affiches) gardent leur intensité
        rayon, eps = 2 + round(4 * s), (1.0 + 5.0 * s) ** 2
        u = _lisser(u, rayon, eps)
        v = _lisser(v, rayon, eps)
        u, v = _resserrer(u, 1.5 * s), _resserrer(v, 1.5 * s)
    if r.sombre > 0:
        u, v = _couleur_sombre(images, i, c, u, v, r, grises)
    if r.couleur > 0:
        u, v = _sans_vagues(images, i, c, u, v, r, grises)
    if r.saturation != 100:
        k = r.saturation / 100
        u, v = 128 + (u - 128) * k, 128 + (v - 128) * k
    return y, u, v


def regler_format(infos: Infos, zone, r: Reglages) -> Reglages:
    """En Auto, remplace le format par celui de la zone, une fois l'image entière remise à ses vraies proportions."""
    if r.format != "auto":
        return r
    W, H, (_, _, w, h) = infos.largeur, infos.hauteur, zone
    pixel = infos.pixel or 1.0
    # image analogique plein cadre (720x480, 720x576…) : toujours 4:3, sauf si le fichier dit autre chose
    # ou si le récepteur a déjà ajouté des bandes noires sur les côtés
    if pixel == 1 and H <= 576 and w > 0.9 * W and all(abs(W / H / x - 1) > 0.03 for x in (4 / 3, 16 / 9)):
        pixel = 4 / 3 * H / W
    ratio = pixel * w / h
    if r.hauteur and abs(ratio * 3 / 4 - 1) < 0.025:
        ratio = 4 / 3  # un vrai 4:3 rogné de quelques lignes
    return replace(r, format=f"{ratio}:1")


def taille_sortie(w, h, r: Reglages):
    """`r` doit être passé par regler_format ; sinon les pixels sont supposés carrés."""
    H = r.hauteur or h
    a, _, b = r.format.partition(":")
    L = H * (float(a) / float(b) if b else w / h)
    return round(L / 2) * 2, round(H / 2) * 2


def _trame(h, w):
    """Tramage fixe entre 0 et 1 : évite les paliers dans les dégradés."""
    cle = ("t", h, w)
    if cle not in _grilles:
        _grilles[cle] = np.random.default_rng(1).random((h, w), np.float32)
    return _grilles[cle]


def _en_8bits(p, ajout):
    t = _tampon("8bits", p.shape)
    # astype tronque : l'ajout (0,5 ou le tramage) fait office d'arrondi
    return cv2.min(cv2.max(cv2.add(p, ajout, t), 0, t), 255, t).astype(np.uint8)


def _noyau(sigma):
    """Noyau de flou de GaussianBlur pour des nombres à virgule."""
    if ("n", sigma) not in _grilles:
        _grilles["n", sigma] = cv2.getGaussianKernel(round(sigma * 8 + 1) | 1, sigma, cv2.CV_32F)[:, 0]
    return _grilles["n", sigma]


def finaliser(yuv, r: Reglages):
    """Agrandit, accentue sans halo et repasse en 8 bits."""
    y, u, v = yuv
    h, w = y.shape
    L, H = taille_sortie(w, h, r)
    grand = np.empty((H, L), np.uint8)
    _agrandir(y, r.nettete / 100 * 1.6, _noyau(0.8 * max(1.0, H / h)), _trame(H, L), grand)
    if (L, H) != (w, h):
        u, v = (cv2.resize(p, (L // 2, H // 2), interpolation=cv2.INTER_CUBIC) for p in (u, v))
    return grand, _en_8bits(u, 0.5), _en_8bits(v, 0.5)


def ia_utile(w, h, r: Reglages):
    return r.ia and r.dose_ia > 0 and taille_sortie(w, h, r)[1] > h


def _pour_ia(y):
    return np.clip(y + 0.5, 0, 255).astype(np.uint8)


def melanger_ia(plans, grand, r: Reglages):
    """Remplace une part de la luminance classique par celle de l'IA ; la couleur ne change pas."""
    y, u, v = plans
    H, L = y.shape
    grand = cv2.resize(grand, (L, H), interpolation=cv2.INTER_AREA if grand.shape[0] > H else cv2.INTER_CUBIC)
    k = r.dose_ia / 100
    return cv2.addWeighted(y, 1 - k, grand, k, 0), u, v


def en_rvb(yuv8, pleine=False):
    """Pour l'aperçu : YUV vers RVB, en BT.709 plage TV ou BT.601 pleine plage."""
    y, u, v = (p.astype(np.float32) for p in yuv8)
    h, w = y.shape
    u, v = (cv2.resize(p, (w, h), interpolation=cv2.INTER_LINEAR) - 128 for p in (u, v))
    if pleine:
        return np.clip(np.dstack([y + 1.402 * v, y - 0.3441 * u - 0.7141 * v, y + 1.772 * u]),
                       0, 255).astype(np.uint8)
    y = 1.1644 * (y - 16)
    return np.clip(np.dstack([y + 1.7927 * v, y - 0.2132 * u - 0.5329 * v, y + 2.1124 * u]),
                   0, 255).astype(np.uint8)


# --------------------------------------------------------------------------
# Traitement
# --------------------------------------------------------------------------
_chauffe = threading.Lock()
_chaud = False


def prechauffer():
    """Compile les noyaux une fois, dans un seul thread : le faire à plusieurs peut planter."""
    global _chaud
    with _chauffe:
        if not _chaud:
            gris = np.random.default_rng(0).integers(20, 60, (120, 160), np.uint8)
            images = [Image((gris, gris[::2, ::2], gris[::2, ::2])) for _ in range(5)]
            for a, b in zip(images, images[1:]):
                lier(a, b)
            nettoyer(images, 2, Reglages(rayon=1))
            abimee = gris.copy()
            abimee[40:80:3, ::3], abimee[41:80:3, 1::3] = 255, 0
            images[2] = Image((abimee, gris[::2, ::2], gris[::2, ::2]))
            lier(images[1], images[2])
            lier(images[2], images[3])
            # avec une barre et quatre voisines, puis sans barre et deux voisines : deux compilations
            assert _barres(images, 2, images[2])
            _demoucheter(images, 2, images[2])
            images[2].remous = images[1].remous
            _demoucheter(images, 2, images[2])
            _chaud = True


def zone_de(infos: Infos, r: Reglages):
    return detecter_zone(infos) if r.recadrer else (0, 0, infos.largeur, infos.hauteur)


def apercu(infos: Infos, zone, r: Reglages, instant: float, arret=None):
    """(avant, après, avis) à la taille de sortie ; `avis` dit pourquoi l'IA n'a pas servi."""
    prechauffer()
    r = regler_format(infos, zone, r)
    marge = max(r.rayon, _rayon_sombre(r)) + 1
    debut = _arrondir_debut(instant - marge / infos.ips_num)
    nombre = round((instant - debut) * infos.ips_num) + marge + 1
    images = [Image(x) for x in lire_images(infos, zone, debut, nombre)]
    if not images:
        raise Erreur("erreur.instant")
    for a, b in zip(images, images[1:]):
        lier(a, b)
    i = min(round((instant - debut) * infos.ips_num), len(images) - 1)
    net = nettoyer(images, i, r)
    plans, avis = finaliser(net, r), ""
    if ia_utile(zone[2], zone[3], r):
        try:
            plans = melanger_ia(plans, moteur_ia.agrandir([_pour_ia(net[0])], arret)[0], r)
        except Indisponible as e:
            avis = str(e)
    apres = en_rvb(plans, infos.pleine)
    brut = tuple(p.astype(np.uint8) for p in (images[i].y, images[i].u, images[i].v))
    avant = cv2.resize(en_rvb(brut, infos.pleine), (apres.shape[1], apres.shape[0]), interpolation=cv2.INTER_LINEAR)
    return avant, apres, avis


# encodeurs matériels, du plus au moins souhaitable : NVIDIA, AMD, Intel
MATERIELS = {
    "nvenc": lambda q: ["-preset", "p5", "-rc", "vbr", "-cq", str(q), "-b:v", "0", "-spatial-aq", "1"],
    "amf": lambda q: ["-quality", "quality", "-rc", "cqp", "-qp_i", str(q), "-qp_p", str(q + 2)],
    "qsv": lambda q: ["-preset", "medium", "-global_quality", str(q)],
}
_essais: dict = {}
config: dict = {}  # choix de l'analyse du PC (materiel.py) ; vide : valeurs par défaut


def noter(message, *prives, debut=""):
    """Ajoute une ligne en anglais au journal local, sans chemin ni nom de fichier (`prives` : fichiers en cours)."""
    if isinstance(message, Traduite):
        message = " | ".join(filter(None, [message.anglais(), getattr(message, "detail", "")]))
    texte = f"{debut}: {message}" if debut else str(message)
    for f in prives:
        for morceau in (str(f), Path(f).name, Path(f).stem):
            texte = texte.replace(morceau, "<fichier>")
    texte = re.sub(r"(?:[A-Za-z]:[\\/]|\\\\)(?:[^\r\n'\"]|'(?=\w))*", "<chemin>", texte)
    texte = " | ".join(x.strip() for x in texte.splitlines() if x.strip())[:600]
    try:
        with open(JOURNAL, "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')}  {texte}\n")
    except OSError:
        pass  # dossier protégé en écriture : tant pis pour le journal


def _marche(codec, nom, qualite):
    """Essaie pour de vrai un encodeur sur quelques images (une fois par lancement)."""
    if (codec, nom) not in _essais:
        try:
            r = subprocess.run([outil("ffmpeg"), "-v", "error", "-nostdin", "-f", "lavfi",
                                "-i", "color=s=1280x720:r=30:d=0.3", "-pix_fmt", "yuv420p", "-c:v", f"{codec}_{nom}",
                                *MATERIELS[nom](qualite), "-f", "null", "-"],
                               capture_output=True, timeout=20, creationflags=SANS_FENETRE)
            _essais[codec, nom] = r.returncode == 0
            if r.returncode:
                noter(f"{codec}_{nom} unavailable: {(r.stderr.decode('utf-8', 'replace').strip().splitlines() or ['?'])[0]}")
        except (OSError, subprocess.TimeoutExpired):
            _essais[codec, nom] = False
    return _essais[codec, nom]


def choisir_encodeur(r: Reglages):
    prefere = config.get("encodeur")
    if prefere == "processeur":
        return prefere
    ordre = sorted(MATERIELS, key=lambda n: n != prefere)
    return next((n for n in ordre if _marche(r.codec, n, r.qualite)), "processeur")


def _options_encodeur(r: Reglages, nom):
    if nom in MATERIELS:
        c = ["-c:v", f"{r.codec}_{nom}", *MATERIELS[nom](r.qualite)]
    else:
        c = ["-c:v", "libx265" if r.codec == "hevc" else "libx264", "-preset", "faster", "-crf", str(r.qualite)]
    return c + (["-tag:v", "hvc1"] if r.codec == "hevc" else [])


def memoire():
    """Mémoire vive totale et disponible, en octets (8 et 4 Go si Windows ne répond pas)."""
    class Etat(ctypes.Structure):
        _fields_ = [("taille", ctypes.c_ulong), ("charge", ctypes.c_ulong)] + [
            (n, ctypes.c_ulonglong) for n in ("total", "libre", "page", "page_libre", "virt", "virt_libre", "ext")]
    e = Etat(taille=ctypes.sizeof(Etat))
    try:
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(e)):
            return e.total, e.libre
    except (AttributeError, OSError):
        pass
    return 8 << 30, 4 << 30


def _memoire_permise():
    """Part de la mémoire disponible que l'export peut prendre."""
    return memoire()[1] * config.get("memoire", 50) // 100


def coeurs():
    """Fils que Windows accorde à ce programme."""
    try:
        k, a, b = ctypes.windll.kernel32, ctypes.c_size_t(), ctypes.c_size_t()
        k.GetCurrentProcess.restype = ctypes.c_void_p
        if k.GetProcessAffinityMask(ctypes.c_void_p(k.GetCurrentProcess()), ctypes.byref(a), ctypes.byref(b)):
            return bin(a.value).count("1") or os.cpu_count() or 4
    except (AttributeError, OSError):
        pass
    return os.cpu_count() or 4


def ouvriers_defaut():
    n = coeurs()
    return max(1, n - 4 if n > 8 else n - 1)


def _nombre_ouvriers(w, h, L, H):
    """Autant de threads que le processeur et la mémoire le permettent."""
    par_ouvrier = 4 * (24 * w * h + 6 * L * H)  # tableaux de travail et images en attente
    return max(1, min(config.get("ouvriers") or ouvriers_defaut(), _memoire_permise() // par_ouvrier))


def traiter(source: str, sortie: str, r: Reglages, *args, **kw):
    """Nettoie la vidéo ; si l'encodeur de la carte lâche en route, recommence avec le processeur."""
    nom = choisir_encodeur(r)
    try:
        return _traiter(source, sortie, r, nom, *args, **kw)
    except EchecEncodeur as e:
        noter(e, source, sortie, debut=f"{r.codec} export with {nom}")
        if nom != "processeur":
            _essais[r.codec, nom] = False
            try:
                return _traiter(source, sortie, r, "processeur", *args, **kw)
            except EchecEncodeur as e2:
                noter(e2, source, sortie, debut=f"{r.codec} export with processeur")
        if not analyser(str(source)).son:
            raise
        # dernière cause possible : une piste son vide ou abîmée
        resultat = _traiter(source, sortie, r, "processeur", *args, avec_son=False, **kw)
        resultat["avis"] = " ".join(filter(None, [resultat["avis"], t("avis.sans_son")]))
        return resultat
    except RuntimeError as e:
        noter(e, source, sortie, debut="export")
        raise


def _traiter(source: str, sortie: str, r: Reglages, encodeur, progres=None, arret: threading.Event | None = None,
            debut=0.0, duree=None, avec_son=True):
    """Nettoie la vidéo entière (ou l'extrait debut/duree) et garde le son."""
    source, sortie = str(source), str(sortie)
    if os.path.abspath(source).lower() == os.path.abspath(sortie).lower():
        raise Erreur("erreur.ecraserait")
    prechauffer()
    infos = analyser(source)
    zone = zone_de(infos, r)
    r = regler_format(infos, zone, r)
    fin = infos.duree if duree is None else min(infos.duree, debut + duree)
    debut = _arrondir_debut(debut)
    entiere = debut <= 0 and fin >= infos.duree
    total = max(1, round((fin - debut) * infos.ips_num))
    _, _, w, h = zone
    L, H = taille_sortie(w, h, r)

    partiel = sortie + ".partiel" + Path(sortie).suffix
    cmd = [outil("ffmpeg"), "-v", "error", "-nostdin", "-y", "-f", "rawvideo", "-pix_fmt", "yuv420p", "-s", f"{L}x{H}",
           "-r", infos.ips, "-color_range", "tv", "-colorspace", "bt709", "-color_primaries", "bt709",
           "-color_trc", "bt709", "-i", "-"]
    if infos.son and avec_son:
        # vidéo entière : pas de limite, la durée annoncée est parfois fausse
        saut, reste = _depuis(source, debut)
        cmd += [*saut, *([] if entiere else ["-t", f"{reste + total / infos.ips_num:.4f}"]), "-i", source,
                *(["-af", f"atrim=start={reste:.4f},asetpts=PTS-STARTPTS"] if reste else []),
                "-map", "0:v", "-map", "1:a:0", "-c:a", "aac", "-b:a", "192k"]
    if infos.pleine:  # sinon noirs bouchés et blancs brûlés ; à la fin, pour ne pas décaler les seuils du moteur
        cmd += ["-vf", "scale=in_range=pc:in_color_matrix=bt601:out_range=tv:out_color_matrix=bt709"]
    cmd += _options_encodeur(r, encodeur) + ["-pix_fmt", "yuv420p", "-color_range", "tv", "-colorspace", "bt709",
                           "-color_primaries", "bt709", "-color_trc", "bt709", "-movflags", "+faststart", partiel]

    ouvriers = _nombre_ouvriers(w, h, L, H)
    marge = max(r.rayon, _rayon_sombre(r), 1)
    etat = {"code": 0}
    lecture = lire_images(infos, zone, debut, None if entiere else total, arret, etat)
    fait, reussi, avis = 0, False, ""
    avec_ia = ia_utile(w, h, r)
    if avec_ia:
        try:
            moteur_ia.preparer(arret)
        except Interrompu:
            raise Annule from None
        except Indisponible as e:
            avec_ia, avis = False, t("avis.ia_impossible", cause=e)
            noter(e, debut="AI upscale")
    if avec_ia:  # c'est la carte qui limite : lui laisser du processeur et, sur portable, des watts
        ouvriers = max(1, ouvriers * 2 // 5)
    # lots assez longs pour amortir le lancement du moteur IA, assez courts pour la mémoire
    taille_lot = max(8, min(48, int(_memoire_permise() // 4 // (3 * L * H))))

    def tache_ia(lot):
        nonlocal avec_ia, avis
        if avec_ia:
            try:
                grands = moteur_ia.agrandir([y for _, y in lot], arret)
                return [melanger_ia(p, g, r) for (p, _), g in zip(lot, grands)]
            except Interrompu:
                pass
            except Indisponible as e:
                avec_ia, avis = False, t("avis.ia_arretee", cause=e)
                noter(e, debut="AI upscale stopped")
        return [p for p, _ in lot]

    def tache(fenetre, i, liens):
        for f in liens:  # soumis avant cette tâche, donc déjà pris en charge
            f.result()
        net = nettoyer([f.result() for f in fenetre], i, r)
        return finaliser(net, r), _pour_ia(net[0]) if avec_ia else None

    try:
        journal = tempfile.TemporaryFile()
        enc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=journal, creationflags=SANS_FENETRE)
    except OSError as e:
        raise Erreur("erreur.encodage", e.strerror or str(e)) from e
    try:
        with ThreadPoolExecutor(ouvriers) as pool, ThreadPoolExecutor(1) as pool_ia:
            attente: deque = deque()
            lot, lots = [], deque()
            par_lots = avec_ia

            def sortir(plans):
                nonlocal fait
                for plan in plans:
                    enc.stdin.write(plan)
                fait += 1
                if progres:
                    progres(fait, max(total, fait))

            def vider_lots(reste):
                while len(lots) > reste and not (arret and arret.is_set()):
                    for plans in lots.popleft().result():
                        sortir(plans)

            def ecrire():
                nonlocal lot
                resultat = attente.popleft().result()
                if not par_lots:
                    sortir(resultat[0])
                    return
                lot.append(resultat)
                if len(lot) >= taille_lot:
                    lots.append(pool_ia.submit(tache_ia, lot))
                    lot = []
                    vider_lots(1)  # un lot sur la carte pendant que le suivant se prépare

            tampon: list = []  # images en préparation
            lier_prets = lambda a, b: lier(a.result(), b.result())
            liens: list = []  # liens[k] : calcul des flux entre tampon[k] et tampon[k + 1]
            prochain = 0  # indice, dans le tampon, de la prochaine image à traiter

            def lancer():
                nonlocal prochain
                a = max(0, prochain - marge)
                fenetre = tampon[a:prochain + marge + 1]
                attente.append(pool.submit(tache, fenetre, prochain - a, liens[a:prochain + marge]))
                prochain += 1
                while prochain > marge:
                    tampon.pop(0)
                    liens.pop(0)
                    prochain -= 1

            for x in lecture:
                tampon.append(pool.submit(Image, x))
                if len(tampon) > 1:
                    liens.append(pool.submit(lier_prets, *tampon[-2:]))
                if len(tampon) > prochain + marge:
                    lancer()
                while len(attente) > 2 * ouvriers:
                    ecrire()
            while prochain < len(tampon):
                lancer()
            while attente and not (arret and arret.is_set()):
                ecrire()
            if lot:
                lots.append(pool_ia.submit(tache_ia, lot))
            vider_lots(0)
            if arret and arret.is_set():
                for f in attente:
                    f.cancel()
                raise Annule
        enc.stdin.close()
        if not fait:
            raise Erreur("erreur.sans_image")
        if etat["code"] or fait < 0.9 * total:
            avis = f"{avis} {t('avis.abimee', fait=fait, total=total)}".strip()
        if enc.wait():
            raise OSError("encodage interrompu")
        os.replace(partiel, sortie)
        reussi = True
    except OSError as e:
        try:
            enc.stdin.close()
        except OSError:
            pass
        try:
            enc.wait(10)  # laisse ffmpeg écrire la raison et rendre son code
        except subprocess.TimeoutExpired:
            pass
        journal.seek(0)
        detail = "\n".join(journal.read().decode("utf-8", "replace").strip().splitlines()[-5:])
        message = detail or str(e)
        # disque plein, dossier protégé ou fichier déjà ouvert : recommencer n'y changerait rien
        disque = re.search(r"no space|permission denied|access is denied|no such file|read-only|i/o error", detail, re.I)
        if disque or not enc.poll():
            plein = re.search(r"no space", detail, re.I) or shutil.disk_usage(Path(sortie).anchor or ".").free < 1 << 26
            raise Erreur("erreur.disque_plein" if plein else "erreur.acces" if disque else "erreur.encodage", message) from e
        raise EchecEncodeur("erreur.encodage", message) from e
    finally:
        lecture.close()
        if not reussi:
            enc.kill()
            enc.wait()
            try:
                os.remove(partiel)
            except OSError:
                pass
        journal.close()
    return dict(images=fait, zone=zone, taille=(L, H), debut=debut, fin=fin, encodeur=encodeur, ia=avec_ia, avis=avis)


def peut_ecrire(dossier):
    try:
        # pas tempfile : sur un dossier protégé, Windows le fait réessayer sans fin
        essai = Path(dossier) / f".dvr_cleaner_{os.getpid()}"
        essai.touch(exist_ok=False)
        essai.unlink()
        return True
    except OSError:
        return False


def nom_sortie(source, dossier=None):
    """Nom libre du type « video_clean.mp4 », sans jamais écraser un fichier."""
    s = Path(source)
    d = Path(dossier) if dossier else s.parent
    if not peut_ecrire(d):  # carte SD verrouillée, dossier protégé
        if dossier:  # choisi par la personne : ne pas enregistrer ailleurs sans le dire
            raise Erreur("erreur.dossier", dossier=dossier)
        d = Path.home() / "Videos" / "DVRnish"
        d.mkdir(parents=True, exist_ok=True)
    n, c = 1, d / f"{s.stem}_clean.mp4"
    while c.exists():
        n += 1
        c = d / f"{s.stem}_clean_{n}.mp4"
    return str(c)
