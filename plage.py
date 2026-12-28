"""Passages sans signal au début et à la fin d'un DVR : neige, écran uni du récepteur, menus du casque.

Dans le doute une image compte comme du vol : mieux vaut garder de la neige que couper une scène.
"""
from __future__ import annotations

import subprocess

import numpy as np

import moteur

L, H, IPS = 160, 120, 10   # taille et cadence de lecture
MARGE = 1.0                # secondes gardées avant et après le vol
COUPE_MINI = 0.5           # en dessous, couper ne sert à rien


def _ressemblance(r, k):
    """Corrélation entre lignes distantes de `k` : presque nulle dans la neige, forte dans une scène."""
    a, b = r[:-k], r[k:]
    return float((a * b).sum() / (np.sqrt((a * a).sum() * (b * b).sum()) + 1e-6))


def _sans_signal(y, u, v):
    plat = np.ones(y.shape, bool)
    for p in (y, u, v):
        plat &= abs(p - np.median(p)) < 8
    if plat.mean() > 0.9 and max(abs(np.median(u) - 128), abs(np.median(v) - 128)) > 30:
        return True  # fond de couleur du récepteur, avec ou sans « no signal »
    r = y - y.mean(1, keepdims=True)  # sans les bandes horizontales de la neige
    return r.std() < 1 or (_ressemblance(r, 2) < 0.25 and _ressemblance(r, 4) < 0.10)


def _images(infos, zone, debut, duree, arret):
    """(instant, y, u, v, image entière en gris), en petit."""
    x, y, w, h = zone
    mx, my = round(w * 0.04), round(h * 0.04)  # les bords gardent des parasites même sur l'écran bleu
    filtre = (f"fps={IPS},split[a][b];[a]crop={w - 2 * mx}:{h - 2 * my}:{x + mx}:{y + my},"
              f"scale={L}:{H}:flags=area,format=yuv444p[c];[b]scale={L}:{H}:flags=area,format=yuv444p[d];[c][d]vstack")
    saut, reste = moteur._depuis(infos.chemin, debut)
    p = subprocess.Popen(
        [moteur.outil("ffmpeg"), "-v", "error", "-nostdin", *saut, "-i", infos.chemin, "-map", "0:v:0",
         *(["-ss", f"{reste:.4f}"] if reste else []), "-t", f"{duree:.3f}", "-vf", filtre, "-f", "rawvideo", "-"],
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, creationflags=moteur.SANS_FENETRE)
    n = 0
    try:
        while True:
            if arret and arret.is_set():
                raise moteur.Annule
            b = p.stdout.read(6 * L * H)
            if len(b) < 6 * L * H:
                return
            a = np.frombuffer(b, np.uint8).reshape(3, 2 * H, L).astype(np.float32)
            yield debut + n / IPS, a[0, :H], a[1, :H], a[2, :H], a[0, H:]
            n += 1
    finally:
        p.kill()
        p.stdout.close()
        p.wait()


def _dehors(infos, zone):
    """Masque des bandes noires autour de l'image ; None s'il n'y en a pas."""
    x, y, w, h = zone
    if w * h > 0.92 * infos.largeur * infos.hauteur:
        return None
    ex, ey = L / infos.largeur, H / infos.hauteur
    m = np.ones((H, L), bool)
    m[int(max(0, y - 6) * ey):int(np.ceil((y + h + 6) * ey)), int(max(0, x - 6) * ex):int(np.ceil((x + w + 6) * ex))] = False
    return m if m.any() else None


def chercher_vol(infos, zone, arret=None):
    """(début, fin) du vol en secondes ; (0, durée) quand il n'y a rien à couper."""
    tout = (0.0, infos.duree)
    dehors = _dehors(infos, zone)

    def part(gris):
        return float((gris[dehors] > 40).mean())

    if dehors is not None:
        # un menu ne se reconnaît que si les bandes sont noires pendant le vol (pas dans un montage)
        vues = [part(g) for k in (0.3, 0.4, 0.5, 0.6, 0.7)
                for *_, g in _images(infos, zone, infos.duree * k, 1 / IPS, arret)]
        if not vues or np.median(vues) > 0.05:
            dehors = None

    def vol(image):
        _, y, u, v, gris = image
        # 0,10 : laisse passer la barre d'état affichée au-dessus d'une image bien visible
        return not (dehors is not None and part(gris) > 0.10) and not _sans_signal(y, u, v)

    premier = next((i[0] for i in _images(infos, zone, 0.0, infos.duree + 1, arret) if vol(i)), None)
    if premier is None:
        return tout
    # la fin se lit à reculons, par morceaux de plus en plus longs
    dernier, borne, pas = None, infos.duree, 4.0
    while dernier is None and borne > premier:
        a = moteur._arrondir_debut(max(premier, borne - pas))
        for i in _images(infos, zone, a, borne - a + 0.2, arret):
            if vol(i):
                dernier = i[0]
        borne, pas = a, pas * 2
        if a <= 0:
            break
    if dernier is None or dernier - premier < max(2.0, 0.05 * infos.duree):
        return tout  # presque tout partirait : on ne touche à rien
    debut, fin = premier - MARGE, dernier + MARGE
    return (debut if debut >= COUPE_MINI else 0.0, fin if infos.duree - fin >= COUPE_MINI else infos.duree)
