"""Ce que partagent l'écran web et la fenêtre de secours : réglages proposés, fichiers, formats."""
from __future__ import annotations

import json
from dataclasses import fields
from pathlib import Path

import textes
from moteur import Reglages, noter
from textes import Traduite, t

ICI = Path(__file__).parent
MEMOIRE = ICI / "reglages.json"
APPARENCE = ICI / "apparence.json"
EXTENSIONS = (".mov", ".mp4", ".avi", ".mkv", ".ts", ".m4v", ".mpg", ".mjpeg")
CURSEURS = {"bruit": (0, 100), "couleur": (0, 100), "sombre": (0, 100), "lissage": (0, 100), "nettete": (0, 100),
            "saturation": (50, 160), "rayon": (0, 4), "dose_ia": (0, 100)}
THEMES = ("auto", "clair", "sombre")


def nom_curseur(cle):
    return t("ia.dosage" if cle == "dose_ia" else f"reglages.{cle}")


def listes():
    """Menus de la vidéo créée : clé -> (nom, {texte: valeur}), dans la langue en cours."""
    return {"hauteur": (t("reglages.hauteur"), {"1080p": 1080, "1440p": 1440, "2160p": 2160, "720p": 720,
                                                t("reglages.origine"): 0}),
            "format": (t("reglages.format"), {t("rendu.auto"): "auto", "4:3": "4:3", "16:9": "16:9"}),
            "codec": (t("reglages.codec"), {t("reglages.h264"): "h264", t("reglages.h265"): "hevc"})}


def duree_lisible(s):
    s = max(0, int(s))
    return f"{s // 60}:{s % 60:02d}"


def reste_lisible(s):
    if s < 60:
        return t("etat.reste_peu")
    return t("etat.reste_min", n=round(s / 60)) if s < 5400 else t("etat.reste_h", h=s / 3600)


def environ(s):
    """Durée arrondie d'un nettoyage à venir ; vide si on n'en sait rien."""
    if not s:
        return ""
    return t("etat.environ_min", n=max(1, round(s / 60))) if s < 5400 else t("etat.environ_h", n=s / 3600)


def expliquer(err):
    """Message à montrer ; une erreur imprévue va dans le journal, pas à l'écran."""
    if isinstance(err, Traduite):
        return str(err)
    noter(f"unexpected {type(err).__name__}: {err}")
    return t("erreur.inconnue")


def _lire(f):
    try:
        d = json.loads(f.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def ecrire(f, d):
    try:
        f.write_text(json.dumps(d, indent=2, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass  # outil dans un dossier protégé : les choix valent pour cette fois


def charger_reglages() -> Reglages:
    """Réglages enregistrés ; toute valeur absente ou absurde reprend sa valeur par défaut."""
    r, d = Reglages(), _lire(MEMOIRE)
    for f in fields(Reglages):
        x, defaut = d.get(f.name), getattr(r, f.name)
        if isinstance(x, (int, float)) and isinstance(defaut, (int, float)) and isinstance(x, bool) == isinstance(defaut, bool):
            mini, maxi = CURSEURS.get(f.name, (0, 4320))
            setattr(r, f.name, x if isinstance(x, bool) else min(maxi, max(mini, x)))
        elif isinstance(x, str) and x in {"format": ("auto", "4:3", "16:9"), "codec": ("h264", "hevc")}.get(f.name, ()):
            setattr(r, f.name, x)
    return r


def lire_apparence():
    """Thème, fond animé et langue ; les clés inconnues sont gardées."""
    d = _lire(APPARENCE)
    d["theme"] = d["theme"] if d.get("theme") in THEMES else "auto"
    d["fond"] = d.get("fond") is not False
    d["sortie"] = d["sortie"] if isinstance(d.get("sortie"), str) else ""  # vide : à côté de chaque vidéo
    d["langue"] = d["langue"] if d.get("langue") in textes.LANGUES else "auto"
    textes.choisir(d["langue"])
    return d


def windows_sombre():
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as c:
            return winreg.QueryValueEx(c, "AppsUseLightTheme")[0] == 0
    except OSError:
        return False
