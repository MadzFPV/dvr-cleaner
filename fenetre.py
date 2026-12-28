"""Ouvre l'écran web : dans notre fenêtre (pywebview et le WebView2 de Windows), sinon avec Chrome ou Edge.

Les deux utilisent un profil jetable : rien n'est lu ni écrit dans celui de l'utilisateur.
"""
from __future__ import annotations

import ctypes
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import winreg
from ctypes import wintypes
from pathlib import Path

import commun
import ecran
import identite
import moteur
from ia import PREFIXE
from textes import t


def navigateur():
    for exe in ("chrome.exe", "msedge.exe"):
        for racine in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
            try:
                f = winreg.QueryValue(racine, rf"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{exe}").strip('"')
            except OSError:
                continue
            if os.path.isfile(f):
                return f
    return None


def _demander(dossier):
    """Boîte « Ouvrir » de Windows, pour des vidéos ou un dossier ; tkinter n'accepte de vivre que dans le fil principal."""
    import tkinter as tk
    from tkinter import filedialog
    r = tk.Tk()
    r.withdraw()
    r.attributes("-topmost", True)
    try:
        if dossier:
            return filedialog.askdirectory(parent=r, title=t("sortie.choisir"), mustexist=True)
        return filedialog.askopenfilenames(parent=r, title=t("principal.choisir_videos"), filetypes=[
            (t("principal.videos"), " ".join("*" + x for x in commun.EXTENSIONS)), (t("principal.tous_fichiers"), "*.*")])
    finally:
        r.destroy()


def _effacer(profil):
    for _ in range(30):  # le navigateur garde ses fichiers un instant
        shutil.rmtree(profil, ignore_errors=True)
        if not os.path.exists(profil):
            break
        time.sleep(0.1)


def _garde():
    """Limite de temps à la fermeture : si elle se bloque, le journal dit où et l'outil s'arrête quand même."""
    def agir():
        noms = {f.ident: f.name for f in threading.enumerate()}
        for fil, pile in sys._current_frames().items():
            if fil != threading.get_ident():
                lieux = [f"{Path(x.filename).name}:{x.lineno}" for x in traceback.extract_stack(pile)[-4:]]
                moteur.noter(f"closing stuck, {noms.get(fil, '?').split(' ')[0]}: {' > '.join(lieux)}")
        os._exit(1)
    g = threading.Timer(20, agir)
    g.daemon = True
    return g


def _groupe(p):
    """Regroupe le navigateur et tout ce qu'il lance ; fermer ce groupe arrête ceux-là, et seulement ceux-là."""
    k, limites = ctypes.WinDLL("kernel32"), (ctypes.c_ubyte * 144)()
    limites[17] = 0x20  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    k.CreateJobObjectW.restype = ctypes.c_void_p
    groupe = ctypes.c_void_p(k.CreateJobObjectW(None, None))
    k.SetInformationJobObject(groupe, 9, limites, 144)
    k.AssignProcessToJobObject(groupe, ctypes.c_void_p(int(p._handle)))
    return lambda: k.CloseHandle(groupe)


def _teinter(pid, sombre):
    """Accorde la barre de titre au thème choisi dans l'outil."""
    for h in identite.fenetres(pid):
        for cle, x in ((20, int(sombre)), (35, 0x12060B if sombre else 0xF8F1F6)):  # mode sombre, couleur (BVR)
            ctypes.windll.dwmapi.DwmSetWindowAttribute(wintypes.HWND(h), cle, ctypes.byref(ctypes.c_int(x)), 4)


def _notre_fenetre(app, serveur, profil, port, pret, garde):
    """Fenêtre pywebview. Faux si WebView2 ou .NET manque, ou si rien ne s'est affiché."""
    if str(commun.ICI / "modules") not in sys.path:
        sys.path.insert(0, str(commun.ICI / "modules"))
    import webview
    from webview.dom import DOMEventHandler
    from webview.platforms import winforms
    if not winforms.is_chromium:  # sans WebView2, pywebview se rabattrait sur Internet Explorer
        return False
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(identite.NOM)
    webview.settings["REMOTE_DEBUGGING_PORT"] = port
    webview.settings["OPEN_EXTERNAL_LINKS_IN_BROWSER"] = False
    theme = app.look["theme"]
    sombre = [commun.windows_sombre() if theme == "auto" else theme == "sombre"]
    winforms.BrowserView.BrowserForm.is_dark_theme = lambda _: sombre[0]  # le thème de l'outil, pas celui de Windows
    f = webview.create_window("DVR Cleaner", serveur.adresse, width=1280, height=860, min_size=(640, 480),
                              background_color="#0b0612" if sombre[0] else "#f6f1f8")

    def montree():
        identite.donner(f.native.Handle.ToInt32())
        _teinter(os.getpid(), sombre[0])

    def teinter(x):
        sombre[0] = x
        _teinter(os.getpid(), x)

    def choisir():
        return f.create_file_dialog(webview.FileDialog.OPEN, allow_multiple=True, file_types=(
            f"{t('principal.videos')} ({';'.join('*' + x for x in commun.EXTENSIONS)})", f"{t('principal.tous_fichiers')} (*.*)")) or ()

    def dossier():
        return "".join((f.create_file_dialog(webview.FileDialog.FOLDER, directory=app.look["sortie"]) or ())[:1])

    def deposer(e):
        app.ajouter([x["pywebviewFullPath"] for x in e["dataTransfer"]["files"] if x.get("pywebviewFullPath")])
        app._dire()

    def chargee():
        f.dom.document.events.drop += DOMEventHandler(deposer, prevent_default=True)

    def fermeture():
        if app.travail and ctypes.windll.user32.MessageBoxW(wintypes.HWND(f.native.Handle.ToInt32()), t("etat.quitter"),
                                                            "DVR Cleaner", 0x34) != 6:
            return False
    f.events.shown += montree
    f.events.loaded += chargee
    f.events.closing += fermeture
    f.events.closed += lambda: garde.start()
    app.quand_theme, app.choisir_fichiers, app.choisir_dossier, app.depot = teinter, choisir, dossier, True

    def surveiller():
        for _ in range(200):
            time.sleep(0.1)
            if serveur.vu:
                return
        f.destroy()  # rien affiché en 20 s : au suivant
    threading.Thread(target=surveiller, daemon=True).start()
    pret(app, profil)
    webview.start(gui="edgechromium", private_mode=True, storage_path=profil, icon=str(identite.ICONE))
    return serveur.vu


def lancer(videos=(), options=(), pret=lambda app, profil: None, port=None, notre=True):
    """Affiche l'outil jusqu'à la fermeture de la fenêtre. Faux si rien ici ne peut l'afficher."""
    exe = navigateur()
    app = ecran.App(videos)
    serveur = ecran.Serveur(app)
    if notre:
        profil, garde = tempfile.mkdtemp(prefix=PREFIXE + "ecran_"), _garde()
        try:
            vu = _notre_fenetre(app, serveur, profil, port, pret, garde)
        except Exception as e:  # .NET absent, fichier bloqué par Windows… : Chrome ou Edge prend le relais
            moteur.noter(f"{type(e).__name__}: {e}", debut="own window")
            vu = serveur.vu
        finally:
            _effacer(profil)
        if vu:
            app.fermer()
            serveur.shutdown()
            return True
        garde.cancel()
    if not exe:
        app.fermer()
        serveur.shutdown()
        return False
    demandes, reponses = queue.Queue(), queue.Queue()

    def demander(dossier):
        demandes.put(dossier)
        return reponses.get()
    app.choisir_fichiers, app.choisir_dossier, app.depot = lambda: demander(False), lambda: demander(True), False
    profil = tempfile.mkdtemp(prefix=PREFIXE + "ecran_")
    debut, arreter, sans, garde, vu = time.time(), lambda: None, 0, _garde(), False
    try:
        p = subprocess.Popen([exe, f"--app={serveur.adresse}", f"--user-data-dir={profil}", "--window-size=1280,860",
                              "--no-first-run", "--no-default-browser-check", "--disable-extensions", "--disable-sync",
                              "--disable-background-networking", "--disable-component-update", "--disable-default-apps",
                              *options])
        arreter = _groupe(p)
        app.quand_theme = lambda sombre: _teinter(p.pid, sombre)
        pret(app, profil)
        connues = {}  # fenêtre -> nombre de fois où l'icône reste à poser : le navigateur remet la sienne en chargeant la page
        while p.poll() is None:
            ouvertes = identite.fenetres(p.pid)
            sans = 0 if ouvertes or not connues else sans or time.time()
            if sans and time.time() - sans > 5:
                moteur.noter("browser still running 5 s after its window closed, stopped")
                break
            for h in ouvertes:
                if h not in connues:
                    identite.donner(h)
                    connues[h] = 25
                elif connues[h]:
                    identite.poser_icone(h)
                    connues[h] -= 1
            try:
                d = demandes.get(timeout=0.2 if connues else 0.02)
            except queue.Empty:
                continue
            try:
                reponses.put(_demander(d))
            except Exception:
                reponses.put(())
        vu = serveur.vu or time.time() - debut > 20  # fermé sans avoir rien affiché : fenêtre de secours
    except OSError:
        pass
    finally:
        garde.start()
        arreter()
        app.fermer()
        serveur.shutdown()
        _effacer(profil)
    if not vu:
        garde.cancel()
    return vu