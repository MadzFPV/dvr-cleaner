"""Agrandissement par IA (Real-ESRGAN, moteur ncnn-vulkan : NVIDIA, AMD ou Intel).

Seule la luminance passe par l'IA : les couleurs restent celles du nettoyage.
Tout échec lève `Indisponible` ; l'appelant garde alors l'agrandissement classique.
"""
from __future__ import annotations

import ctypes
import re
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path

import cv2
import numpy as np

from textes import Traduite

MODELE, ECHELLE = "realesr-animevideov3", 2
DOSSIER = Path(__file__).parent / "upscale" / "realesrgan"
PREFIXE = "dvr_cleaner_"
SANS_FENETRE = getattr(subprocess, "CREATE_NO_WINDOW", 0)
# rendus logiciels de Vulkan : bien trop lents pour servir
LOGICIELS = re.compile(r"llvmpipe|swiftshader|basic render|lavapipe", re.I)


class Indisponible(Traduite):
    """L'IA ne peut pas servir ; le message est lisible par l'utilisateur."""


class Interrompu(Exception):
    """Arrêt demandé pendant un lot."""


def _appeler(entree, sortie, carte, tuile, arret=None, delai=600):
    exe = DOSSIER / "realesrgan-ncnn-vulkan.exe"
    cmd = [str(exe), "-i", str(entree), "-o", str(sortie), "-n", MODELE, "-s", str(ECHELLE), "-m",
           str(DOSSIER / "models"), "-f", "jpg", "-j", "2:2:4", "-t", str(tuile), "-v"]
    if carte is not None:
        cmd += ["-g", str(carte)]
    with tempfile.TemporaryFile() as journal:
        try:
            p = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=journal, creationflags=SANS_FENETRE)
        except OSError as e:
            raise Indisponible("ia.err_lancement") from e
        fin = time.time() + delai
        try:
            while p.poll() is None:
                if arret is not None and arret.is_set():
                    raise Interrompu
                if time.time() > fin:
                    raise Indisponible("ia.err_bloquee")
                time.sleep(0.02)
        finally:
            if p.poll() is None:
                p.kill()
                p.wait()
        journal.seek(0)
        return journal.read().decode("utf-8", "replace")


def _lot(plans, carte, tuile, arret=None, delai=600):
    """Agrandit une liste d'images grises (uint8) ; vérifie que toutes reviennent à la bonne taille."""
    h, w = plans[0].shape
    dossier = None
    try:
        dossier = Path(tempfile.mkdtemp(prefix=PREFIXE))
        a, b = dossier / "a", dossier / "b"
        a.mkdir()
        b.mkdir()
        for i, y in enumerate(plans):
            cv2.imencode(".png", y, [cv2.IMWRITE_PNG_COMPRESSION, 1])[1].tofile(str(a / f"{i:05d}.png"))
        texte = _appeler(a, b, carte, tuile, arret, delai)
        sortie = []
        for i in range(len(plans)):
            f = b / f"{i:05d}.jpg"
            y = cv2.imdecode(np.fromfile(str(f), np.uint8), cv2.IMREAD_GRAYSCALE) if f.exists() else None
            if y is None or y.shape != (h * ECHELLE, w * ECHELLE):
                raise Indisponible("ia.err_images")
            sortie.append(y)
        return sortie, texte
    except OSError as e:
        raise Indisponible("ia.err_disque") from e
    finally:
        if dossier:
            shutil.rmtree(dossier, ignore_errors=True)


def _classer(cartes):
    """Cartes dédiées d'abord, puces intégrées ensuite, rendus logiciels jamais."""
    def rang(c):
        nom = c[1].lower()
        if "nvidia" in nom or "geforce" in nom or " arc" in nom or re.search(r"radeon.*\b(rx|pro)\b", nom):
            return 0
        return 2 if "intel" in nom else 1
    return sorted((c for c in cartes if not LOGICIELS.search(c[1])), key=rang)


def purger():
    """Efface les images temporaires qu'un arrêt brutal aurait laissées (plus d'un jour)."""
    try:
        for d in Path(tempfile.gettempdir()).glob(PREFIXE + "*"):
            if d.is_dir() and time.time() - d.stat().st_mtime > 86400:
                shutil.rmtree(d, ignore_errors=True)
    except OSError:
        pass


class Agrandisseur:
    """Choisit une carte qui marche vraiment et retient sa vitesse."""

    def __init__(self):
        self.verrou = threading.Lock()
        self.pret = None       # None : pas encore essayé ; False : inutilisable
        self.motif = ""
        self.carte, self.nom, self.tuile, self.vitesse = None, "", 0, 0.0
        self.preference = (None, 0)

    def preferer(self, carte, tuile):
        """Carte et tuiles à essayer d'abord (analyse du PC ou choix à la main)."""
        with self.verrou:
            if self.preference != (carte, tuile):
                self.preference, self.pret = (carte, tuile), None

    def preparer(self, arret=None):
        """Essaie les cartes une à une. Lève `Indisponible` si aucune ne convient."""
        with self.verrou:
            if self.pret is None:
                try:
                    self._chercher(arret)
                    self.pret = True
                except Indisponible as e:
                    self.pret, self.motif = False, e.cle
                except (OSError, cv2.error):
                    self.pret, self.motif = False, "ia.err_disque"
            if not self.pret:
                raise Indisponible(self.motif)

    def lister(self, arret=None):
        """Cartes utilisables, [(numéro, nom)], les meilleures a priori d'abord."""
        if not (DOSSIER / "realesrgan-ncnn-vulkan.exe").exists() or not (
                DOSSIER / "models" / f"{MODELE}-x{ECHELLE}.bin").exists():
            raise Indisponible("ia.err_absent")
        try:
            ctypes.WinDLL("vulkan-1.dll")  # sans elle, Windows bloquerait sur une boîte d'erreur
        except (OSError, AttributeError):
            raise Indisponible("ia.err_vulkan") from None
        mire = np.random.default_rng(0).integers(0, 255, (64, 64), np.uint8)
        with tempfile.TemporaryDirectory(prefix=PREFIXE, ignore_cleanup_errors=True) as d:
            f = Path(d) / "a.png"
            cv2.imencode(".png", mire)[1].tofile(str(f))
            texte = _appeler(f, Path(d) / "b.jpg", None, 0, arret, 60)
        cartes = _classer(sorted(set(re.findall(r"^\[(\d+) (.+?)\]", texte, re.M))))
        if not cartes:
            raise Indisponible("ia.err_vulkan")
        return cartes

    def _chercher(self, arret):
        voulue, voulues = self.preference
        cartes = sorted(self.lister(arret), key=lambda c: int(c[0]) != voulue)
        mire = np.random.default_rng(0).integers(0, 255, (64, 64), np.uint8)
        essai = [cv2.resize(mire, (720, 480), interpolation=cv2.INTER_CUBIC)] * 12
        for numero, nom in cartes:
            # 0 : le moteur s'adapte à la mémoire vidéo
            for tuile in dict.fromkeys((voulues if int(numero) == voulue else 0, 0, 128, 64)):
                try:
                    _lot(essai[:1], int(numero), tuile, arret, 60)
                    t = time.time()
                    _lot(essai, int(numero), tuile, arret, 120)
                except Indisponible as e:
                    if e.cle == "ia.err_bloquee":
                        break  # carte bloquée : inutile d'insister avec elle
                    continue
                # le lancement compte pour un douzième de lot ici, bien moins ensuite
                self.vitesse = len(essai) / max(0.1, time.time() - t)
                self.carte, self.nom, self.tuile = int(numero), nom, tuile
                return
        raise Indisponible("ia.err_essai")

    def agrandir(self, plans, arret=None):
        """Agrandit un lot ; réduit les tuiles si la mémoire vidéo manque."""
        self.preparer(arret)
        erreur = Indisponible("ia.err_essai")
        for tuile in dict.fromkeys((self.tuile, 128, 64)):
            try:
                t = time.time()
                sortie, _ = _lot(plans, self.carte, tuile, arret)
                self.tuile = tuile
                if len(plans) >= 12:
                    self.vitesse = len(plans) / max(0.1, time.time() - t)
                return sortie
            except Indisponible as e:
                erreur = e
            except (OSError, cv2.error):
                erreur = Indisponible("ia.err_disque")
        raise erreur


moteur_ia = Agrandisseur()
