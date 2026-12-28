"""Textes affichés, dans les fichiers « langues/<code>.json ». Un texte manquant retombe sur l'anglais.

Pluriel : « cle » devient « cle.1 » quand n vaut 1, sinon « cle.n ».
"""
from __future__ import annotations

import ctypes
import json
from pathlib import Path

DOSSIER = Path(__file__).with_name("langues")
LANGUES = {"fr": "Français", "en": "English", "es": "Español"}
_textes: dict = {}
_code = ["en"]


def _charger(code):
    if code not in _textes:
        try:
            _textes[code] = json.loads((DOSSIER / f"{code}.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            _textes[code] = {}
    return _textes[code]


def langue_windows():
    """Langue d'affichage de Windows : français ou espagnol, sinon anglais."""
    try:
        return {0x0C: "fr", 0x0A: "es"}.get(ctypes.windll.kernel32.GetUserDefaultUILanguage() & 0x3FF, "en")
    except (AttributeError, OSError):
        return "en"


def choisir(code="auto"):
    _code[0] = code if code in LANGUES else langue_windows()
    return _code[0]


def langue():
    return _code[0]


def tous():
    """Tous les textes de la langue en cours, pour l'écran web."""
    return {**_charger("en"), **_charger(_code[0])}


def t(cle, _langue=None, **v):
    for code in (_langue or _code[0], "en"):
        d = _charger(code)
        texte = d.get(cle) or (d.get(f"{cle}.{1 if v['n'] == 1 else 'n'}") if "n" in v else None)
        if texte:
            try:
                return texte.format(**{k: nombre(x, code) if isinstance(x, float) else
                                       t(x.cle, code, **x.v) if isinstance(x, Traduite) else x for k, x in v.items()})
            except (KeyError, IndexError, ValueError):
                continue
    return cle


def nombre(x, code=None):
    """Une décimale au plus, avec la virgule en français et en espagnol."""
    s = f"{x:.1f}".removesuffix(".0")
    return s if (code or _code[0]) == "en" else s.replace(".", ",")


class Traduite(Exception):
    """Erreur dont le message suit la langue choisie ; le journal, lui, reste en anglais."""

    def __init__(self, cle, **v):
        super().__init__(cle)
        self.cle, self.v = cle, v

    def __str__(self):
        return t(self.cle, **self.v)

    def anglais(self):
        return t(self.cle, "en", **self.v)


choisir()
