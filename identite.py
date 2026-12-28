"""Identité de DVR Cleaner dans Windows : son icône et son propre groupe dans la barre des tâches.

La fenêtre appartient au navigateur ; sans cela, Windows la rangerait avec lui. Si elle est épinglée,
c'est bien DVR Cleaner qui se relance.
"""
from __future__ import annotations

import ctypes
import subprocess
import sys
import uuid
from ctypes import wintypes
from pathlib import Path

ICONE = Path(__file__).with_name("icone.ico")
NOM = "DVRCleaner.App"
_u = ctypes.WinDLL("user32")
_u.LoadImageW.restype = wintypes.HANDLE
_u.LoadImageW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT, ctypes.c_int, ctypes.c_int, wintypes.UINT]
_u.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
_images: dict = {}  # gardées en vie : Windows les efface avec le processus qui les a chargées


class _Cle(ctypes.Structure):
    _fields_ = [("groupe", ctypes.c_byte * 16), ("numero", wintypes.DWORD)]


class _Valeur(ctypes.Structure):
    _fields_ = [("genre", wintypes.USHORT), ("vide", wintypes.USHORT * 3), ("texte", ctypes.c_wchar_p), ("fin", ctypes.c_void_p)]


def _guid(x):
    return (ctypes.c_byte * 16).from_buffer_copy(uuid.UUID(x).bytes_le)


def commande():
    exe = Path(sys.executable)
    sans_console = exe.with_name("pythonw.exe")
    return subprocess.list2cmdline([str(sans_console if sans_console.exists() else exe), str(Path(sys.argv[0]).resolve())])


def poser_icone(h):
    dpi = _u.GetDpiForWindow(wintypes.HWND(h)) or 96
    for genre, base in ((0, 16), (1, 32)):  # barre de titre, puis barre des tâches et Alt+Tab
        n = base * dpi // 96
        if n not in _images:
            _images[n] = _u.LoadImageW(None, str(ICONE), 1, n, n, 0x10)
        if _images[n]:
            _u.SendMessageW(h, 0x80, genre, _images[n])


def donner(h):
    """Pose l'icône et l'identité sur la fenêtre. Un échec ne gêne que l'apparence."""
    poser_icone(h)
    magasin = ctypes.c_void_p()
    ctypes.windll.ole32.CoInitialize(None)
    if ctypes.windll.shell32.SHGetPropertyStoreForWindow(wintypes.HWND(h), _guid("886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99"),
                                                         ctypes.byref(magasin)) or not magasin:
        return False
    table = ctypes.cast(ctypes.cast(magasin, ctypes.POINTER(ctypes.c_void_p))[0], ctypes.POINTER(ctypes.c_void_p))
    methode = lambda i, *a: ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, *a)(table[i])
    ecrire = methode(6, ctypes.POINTER(_Cle), ctypes.POINTER(_Valeur))
    echec = 0
    # l'identité en dernier : Windows lit les autres à ce moment-là
    for numero, texte in ((2, commande()), (3, f"{ICONE},0"), (4, "DVR Cleaner"), (5, NOM)):
        cle = _Cle(_guid("9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3"), numero)
        echec |= ecrire(magasin, ctypes.byref(cle), ctypes.byref(_Valeur(31, texte=texte)))
    methode(7)(magasin)
    methode(2)(magasin)
    return not echec


def _methode(objet, i, *genres):
    table = ctypes.cast(ctypes.cast(objet, ctypes.POINTER(ctypes.c_void_p))[0], ctypes.POINTER(ctypes.c_void_p))
    return lambda *a: ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, *genres)(table[i])(objet, *a)


def raccourci():
    """Crée « DVR Cleaner.lnk » à côté du .bat : même lancement, sans console noire. Refait si le dossier a bougé."""
    ici, lanceur = ICONE.parent, ICONE.with_name("lancer.py")
    dossier = ici.parent if (ici.parent / "DVR Cleaner.bat").exists() else ici  # version portable : le .bat est au-dessus
    lien, exe = dossier / "DVR Cleaner.lnk", Path(sys.executable).with_name("pythonw.exe")
    deja = lien.read_bytes() if lien.exists() else b""
    if not exe.exists() or all(any(str(x).encode(c, "replace") in deja for c in ("mbcs", "utf-16le")) for x in (exe, lanceur)):
        return
    ctypes.windll.ole32.CoInitialize(None)
    objet, fichier = ctypes.c_void_p(), ctypes.c_void_p()
    if ctypes.windll.ole32.CoCreateInstance(_guid("00021401-0000-0000-C000-000000000046"), None, 1,
                                            _guid("000214F9-0000-0000-C000-000000000046"), ctypes.byref(objet)):
        return
    texte = ctypes.c_wchar_p
    for i, x in ((20, str(exe)), (11, f'"{lanceur}"'), (9, str(ici))):  # programme, arguments, dossier
        _methode(objet, i, texte)(x)
    _methode(objet, 17, texte, ctypes.c_int)(str(ICONE), 0)
    if not _methode(objet, 0, ctypes.c_void_p, ctypes.c_void_p)(_guid("0000010B-0000-0000-C000-000000000046"), ctypes.byref(fichier)):
        _methode(fichier, 6, texte, wintypes.BOOL)(str(lien), True)  # échoue sans bruit dans un dossier protégé
        _methode(fichier, 2)()
    _methode(objet, 2)()


def fenetres(pid):
    trouvees = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def une(h, _):
        p = wintypes.DWORD()
        _u.GetWindowThreadProcessId(wintypes.HWND(h), ctypes.byref(p))
        if p.value == pid and _u.IsWindowVisible(wintypes.HWND(h)):
            trouvees.append(h)
        return True
    _u.EnumWindows(une, 0)
    return trouvees