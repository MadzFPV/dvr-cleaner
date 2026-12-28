"""Analyse du PC : relève le matériel, l'essaie pour de vrai et choisit la config la plus rapide.

Les essais tournent dans un processus à part, étape par étape : un pilote qui se bloque ou plante
fait perdre une étape, jamais l'outil. Seule la performance change ; les réglages d'image restent
les mêmes partout. Rien ne quitte le PC, et ni nom de machine, ni utilisateur, ni numéro de série
n'est relevé.
"""
from __future__ import annotations

import ctypes
import json
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import cv2
import numpy as np

import ia
import moteur
from ia import Indisponible, moteur_ia
from textes import t

FICHIER = Path(__file__).with_name("materiel.json")
SECOURS = Path(os.environ.get("LOCALAPPDATA", tempfile.gettempdir())) / "DVR Cleaner" / "materiel.json"
COMMANDE = [sys.executable, str(Path(__file__))]
VERSION = 2
BUDGET = 50       # secondes d'essais, hors préparation
BLOCAGE = 25      # une étape plus longue est abandonnée
PREPARATION = 150  # la toute première fois, le moteur se compile
# un choix ne remplace celui par défaut que s'il est nettement plus rapide : d'un essai court à l'autre,
# la même config varie de 15 %, et un écart de 20 % entre encodeurs disparaît sur un export long
MARGE = 1.25
OCCUPE = 0.25     # processeur pris par d'autres programmes : au-delà, les temps mesurés sont trop longs
SOUTENU = 0.75     # un export long va un peu moins vite que l'essai : le PC chauffe et ralentit
IMAGES_5MIN = 9000
ENCODEURS = {"nvenc": "NVIDIA", "amf": "AMD", "qsv": "Intel", "processeur": ""}


# --- relevé du matériel ---------------------------------------------------
def _coeurs_physiques():
    k, n = ctypes.windll.kernel32, ctypes.c_ulong(0)
    k.GetLogicalProcessorInformation(None, ctypes.byref(n))
    b = (ctypes.c_ubyte * n.value)()
    if not k.GetLogicalProcessorInformation(b, ctypes.byref(n)):
        return 0
    b = bytes(b)
    return sum(int.from_bytes(b[i + 8:i + 12], "little") == 0 for i in range(0, n.value, 32))


def _cartes():
    """Cartes présentes (Windows garde aussi la trace des anciennes), avec mémoire et pilote."""
    import winreg

    class Ecran(ctypes.Structure):
        _fields_ = [("cb", ctypes.c_ulong), ("nom", ctypes.c_wchar * 32), ("texte", ctypes.c_wchar * 128),
                    ("etat", ctypes.c_ulong), ("id", ctypes.c_wchar * 128), ("cle", ctypes.c_wchar * 128)]
    presentes, i, e = set(), 0, Ecran(cb=ctypes.sizeof(Ecran))
    while ctypes.windll.user32.EnumDisplayDevicesW(None, i, ctypes.byref(e), 0):
        presentes.add(e.texte)
        i += 1
    base = r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"
    cartes = {}
    for i in range(32):
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, rf"{base}\{i:04d}") as c:
                nom = winreg.QueryValueEx(c, "DriverDesc")[0]
                if nom not in presentes:
                    continue
                try:
                    memoire = int(winreg.QueryValueEx(c, "HardwareInformation.qwMemorySize")[0])
                except (OSError, TypeError, ValueError):
                    memoire = 0
                cartes[nom] = dict(nom=nom, memoire_go=round(memoire / 2**30, 1),
                                   pilote=str(winreg.QueryValueEx(c, "DriverVersion")[0]))
        except OSError:
            continue
    return list(cartes.values())


def _charge(secondes=1.0):
    """Part du processeur déjà prise par les autres programmes, de 0 à 1."""
    def lire():
        x = (ctypes.c_uint64 * 3)()  # repos, noyau (repos compris), programmes
        if not ctypes.windll.kernel32.GetSystemTimes(*(ctypes.byref(x, 8 * i) for i in range(3))):
            raise OSError
        return x[0], x[1] + x[2]
    a = lire()
    time.sleep(secondes)
    b = lire()
    return 1 - (b[0] - a[0]) / max(1, b[1] - a[1])


def _sur_batterie():
    b = (ctypes.c_ubyte * 12)()
    return bool(ctypes.windll.kernel32.GetSystemPowerStatus(b)) and b[0] == 0


def _essayer(f, defaut):
    try:
        return f()
    except Exception:
        return defaut


def _nom_processeur():
    import winreg
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as c:
        return " ".join(winreg.QueryValueEx(c, "ProcessorNameString")[0].split())


def relever():
    total, libre = moteur.memoire()
    fils = moteur.coeurs()
    return dict(processeur=_essayer(_nom_processeur, "?"), fils=fils,
                coeurs=min(_essayer(_coeurs_physiques, 0) or fils, fils),
                memoire_go=round(total / 2**30, 1), libre_go=round(libre / 2**30, 1), cartes=_essayer(_cartes, []),
                disque_go=_essayer(lambda: round(shutil.disk_usage(tempfile.gettempdir()).free / 2**30), 0),
                batterie=_essayer(_sur_batterie, False))


def signature(m):
    """Ce qui, en changeant, rend l'analyse périmée."""
    return [m["processeur"], m["fils"], round(m["memoire_go"]), sorted([c["nom"], c["pilote"]] for c in m["cartes"])]


# --- essais (dans le processus à part) ------------------------------------
def _export(clip, encodeur, ouvriers, secondes=2.5, limite=9):
    """Images par seconde d'un vrai export, une fois lancé."""
    moteur.config["ouvriers"] = ouvriers
    t, arret, depart = [], threading.Event(), time.perf_counter()

    def progres(*_):
        x = time.perf_counter()
        t.append(x)
        # les premières images sortent en rafale : elles ne comptent pas
        if (len(t) > ouvriers + 2 and x - t[ouvriers] > secondes) or x - depart > limite:
            arret.set()
    try:
        moteur._traiter(clip, clip + ".mp4", moteur.Reglages(recadrer=False), encodeur, progres, arret)
    except moteur.Annule:
        pass
    a = min(ouvriers, len(t) // 2)
    return round((len(t) - 1 - a) / max(1e-3, t[-1] - t[a]), 2) if len(t) > 2 else 0


def _vitesse_ia(carte, tuile, repere=0, connue=False):
    """Images par seconde de l'IA ; court dès que la carte se révèle bien plus lente que `repere`.

    `connue` : carte déjà mesurée rapide, le lot intermédiaire ne servirait à rien.
    """
    mire = np.random.default_rng(0).integers(0, 255, (60, 90), np.uint8)
    image = cv2.resize(mire, (720, 480), interpolation=cv2.INTER_CUBIC)

    def lot(n, delai):
        d = time.perf_counter()
        for y in ia._lot([image] * n, carte, tuile, None, delai)[0]:
            if cv2.absdiff(cv2.resize(y, (720, 480), interpolation=cv2.INTER_AREA), image).mean() > 20:
                raise Indisponible("ia.err_fausses")
        return time.perf_counter() - d
    seule = lot(1, 8 if repere else 12)
    try:
        vitesse = repere if connue else 3 / max(1e-3, lot(4, 5 if repere else 8) - seule)
        if vitesse > max(3, repere / 2):
            d = lot(16, 15)
            vitesse = min(15 / max(1e-3, d - seule), 32 / d)  # un premier lancement lent fausserait la différence
    except Indisponible as e:
        if e.cle != "ia.err_bloquee":
            raise
        vitesse = 1 / seule  # juste mais lente : reste utilisable à la main
    return max(0.01, round(vitesse, 2))


def _etapes(m, faits):
    """Étape suivante, d'après ce qui est déjà mesuré ; None quand tout est fait."""
    defaut = moteur.ouvriers_defaut()
    liste = [f"enc:{n}" for n in ENCODEURS]
    fini = lambda: all(e in faits for e in liste)
    if fini():
        premier = next((n for n in ENCODEURS if faits[f"enc:{n}"]), None)
        if choisir(m, faits)["encodeur"] != premier:
            liste.append(f"enc:{premier}:2")  # le PC était peut-être occupé pendant son essai
    # avant l'IA, plus longue à mesurer : le temps est compté
    if fini():
        # trop proche du défaut, un nombre de fils ne change rien de net
        essais = dict.fromkeys((m["coeurs"], m["fils"] if m["fils"] <= 8 else 0, m["fils"] // 2, m["fils"] // 4))
        liste += [f"fils:{n}" for n in essais if n and abs(n - defaut) > defaut / 5]
        choix = choisir(m, faits)
        if fini() and choix["ouvriers"] != defaut:
            liste.append(f"enc:{choix['encodeur']}:2")
    liste.append("cartes")
    meilleure = 0
    for n, _ in (faits.get("cartes") or [])[:3]:
        liste.append(f"ia:{n}:0")
        v = faits.get(liste[-1]) or 0
        if v > meilleure:
            meilleure = v
            if v > 3:  # trop lente, l'essai des tuiles prendrait trop de temps
                liste += [f"ia:{n}:{t}" for t in (400, 128)]
    return next((e for e in liste if e not in faits), None), liste


def _faire(etape, clip, m, faits):
    genre, *x = etape.split(":")
    if genre == "enc":
        if x[0] != "processeur" and not moteur._marche("h264", x[0], 18):
            return 0
        return _export(clip, x[0], moteur.ouvriers_defaut())
    if genre == "cartes":
        return [[int(n), nom] for n, nom in moteur_ia.lister()]
    if genre == "ia":
        carte, tuile = map(int, x)
        repere = max((v or 0 for e, v in faits.items() if e.startswith("ia:")), default=0)
        for t in (0, 128, 64) if tuile == 0 else (tuile,):  # comme le moteur quand la mémoire vidéo manque
            try:
                return _vitesse_ia(carte, t, repere, tuile > 0)
            except Indisponible as err:
                erreur = err
                if err.cle == "ia.err_bloquee":
                    break
        raise erreur
    return _export(clip, choisir(m, faits)["encodeur"], int(x[0]))


def _se_lier():
    """Si ce processus meurt, même brutalement, Windows ferme aussi les programmes qu'il a lancés."""
    k, limites = ctypes.WinDLL("kernel32"), (ctypes.c_ubyte * 144)()
    limites[17] = 0x20  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    k.CreateJobObjectW.restype = ctypes.c_void_p
    groupe = ctypes.c_void_p(k.CreateJobObjectW(None, None))  # jamais refermé : c'est la fin du processus qui le fait
    k.SetInformationJobObject(groupe, 9, limites, 144)
    k.AssignProcessToJobObject(groupe, ctypes.c_void_p(-1))


def _enfant():
    """Lit l'état sur l'entrée, écrit une ligne JSON par étape commencée puis finie."""
    _se_lier()
    dire = lambda **k: print(json.dumps(k), flush=True)
    etat = json.loads(sys.stdin.readline())
    m, faits = etat["materiel"], etat["faits"]
    dire(debut="preparation")
    moteur.prechauffer()
    clip = str(Path(tempfile.gettempdir()) / "essai.avi")
    subprocess.run([moteur.outil("ffmpeg"), "-v", "error", "-nostdin", "-y", "-f", "lavfi", "-i",
                    "testsrc2=s=720x480:r=30:d=14,noise=alls=25:allf=t,format=yuvj422p", "-c:v", "mjpeg", "-q:v", "4",
                    clip], check=True, timeout=60, creationflags=moteur.SANS_FENETRE)
    dire(fini="preparation")
    while (e := _etapes(m, faits)[0]):
        dire(debut=e)
        try:
            faits[e] = _faire(e, clip, m, faits)
        except (Indisponible, RuntimeError, OSError) as err:
            moteur.noter(err, debut=f"hardware check, {e}")
            faits[e] = None
        dire(fini=e, valeur=faits[e])
    dire(complet=True)


# --- choix ----------------------------------------------------------------
def choisir(m, faits):
    """Config la plus rapide d'après les mesures ; sans mesure, les valeurs par défaut."""
    enc = {n: max(faits.get(f"enc:{n}") or 0, faits.get(f"enc:{n}:2") or 0) for n in ENCODEURS}
    encodeur = next((n for n in ENCODEURS if enc[n]), None)  # du plus au moins souhaitable
    if encodeur:
        meilleur = max(enc, key=enc.get)
        if enc[meilleur] > MARGE * enc[encodeur]:
            encodeur = meilleur
    fils = {moteur.ouvriers_defaut(): enc.get(encodeur, 0)}
    fils.update((int(cle[5:]), v) for cle, v in faits.items() if cle.startswith("fils:") and v)
    # à vitesse égale, moins de fils : autant de mémoire et de chaleur en moins
    ouvriers = min(n for n, v in fils.items() if v >= 0.97 * max(fils.values()))
    vitesse = fils[ouvriers]
    carte, tuile, vitesse_ia = None, 0, 0
    for cle, v in sorted(faits.items(), key=lambda x: not x[0].endswith(":0")):  # taille automatique d'abord
        if cle.startswith("ia:") and v and v > MARGE * vitesse_ia:
            carte, tuile, vitesse_ia = int(cle.split(":")[1]), int(cle.split(":")[2]), v
    return dict(encodeur=encodeur, ouvriers=ouvriers, memoire=50, carte=carte, tuile=tuile,
                vitesse=round(SOUTENU * vitesse, 2), vitesse_ia=vitesse_ia)


def vitesse_avec_ia(vitesse_ia, vitesse):
    """Le nettoyage et l'IA se partagent le PC : vitesse prudente de l'ensemble."""
    return 1 / (1 / vitesse_ia + 1 / vitesse) if vitesse_ia and vitesse else min(vitesse_ia, 12)


def nom_encodeur(n):
    return ENCODEURS.get(n) or t("pc.enc_processeur" if n else "pc.au_mieux")


def avis_ia(c):
    """L'IA vaut-elle le coup sur ce PC, avec le temps pour 5 minutes de DVR."""
    faits = c["mesures"]
    if "cartes" not in faits or faits["cartes"] and not any(e.startswith("ia:") for e in faits):
        return t("ia.pas_essayee")
    v = vitesse_avec_ia(c["choix"]["vitesse_ia"], c["choix"]["vitesse"])
    if not v:
        return t("ia.indisponible")
    return t("ia.adaptee" if IMAGES_5MIN / v <= 2400 else "ia.lente", temps=_temps(v))


def _temps(vitesse):
    minutes = max(1, IMAGES_5MIN / vitesse / 60)
    return t("pc.min", n=round(minutes)) if minutes < 90 else t("pc.h", n=round(minutes / 60))


def phrase(c):
    """La config en une phrase, pour l'écran de fin."""
    x = {**c["choix"], **c["manuel"]}
    if c["etat"] in ("passee", "echec") or not x["encodeur"]:
        return t("pc.phrase_defaut")
    texte = (t("pc.phrase_processeur") if x["encodeur"] == "processeur"
             else t("pc.phrase_carte", marque=ENCODEURS[x["encodeur"]]))
    if x["vitesse"] and not {"encodeur", "ouvriers", "memoire"} & set(c["manuel"]):  # sinon la mesure ne vaut plus
        texte += " " + t("pc.phrase_temps", temps=_temps(x["vitesse"]))
    if c.get("occupe"):
        texte += " " + t("pc.occupe")
    return texte


# --- pilotage -------------------------------------------------------------
def _tuer(p):
    """Arrête l'essai ; les programmes qu'il a lancés suivent (_se_lier)."""
    p.kill()
    p.wait()


def _lancer(m, faits, dire, arret, dossier, fin):
    """Un passage du processus d'essai. Rend « complet », « passee », « temps » ou l'étape fautive."""
    p = subprocess.Popen(COMMANDE, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                         env={**os.environ, "TMP": dossier, "TEMP": dossier}, creationflags=moteur.SANS_FENETRE)
    lignes: queue.Queue = queue.Queue()

    def lire():
        for x in p.stdout:
            lignes.put(x)
        lignes.put(None)
    threading.Thread(target=lire, daemon=True).start()
    etape, limite = "preparation", time.time() + PREPARATION
    try:
        p.stdin.write((json.dumps(dict(materiel=m, faits=faits)) + "\n").encode())
        p.stdin.close()
        while True:
            if arret is not None and arret.is_set():
                return "passee"
            if fin[0] and time.time() > fin[0]:
                return "temps"
            if time.time() > limite:
                return etape
            try:
                x = lignes.get(timeout=0.1)
            except queue.Empty:
                continue
            if x is None:
                return etape
            x = json.loads(x)
            if "complet" in x:
                return "complet"
            if "debut" in x:
                etape = x["debut"]
                if etape != "preparation":
                    limite = time.time() + BLOCAGE
                liste = _etapes(m, faits)[1]
                dire(etape, len(faits) / max(len(liste), 11))
            elif x["fini"] == "preparation":
                fin[0] = fin[0] or time.time() + BUDGET
            else:
                faits[x["fini"]] = x["valeur"]
    except (OSError, ValueError):
        return etape
    finally:
        _tuer(p)


def analyser(dire=lambda etape, part: None, arret=None):
    """Analyse complète. N'échoue jamais : au pire, la config par défaut."""
    debut, m, faits, etat = time.time(), relever(), {}, "echec"
    # shortcut: regarde le processeur avant et après, pas la carte graphique ; à étendre si l'IA est mal jugée
    charge = _essayer(_charge, 0)
    dossier = None
    try:
        dossier, fin = tempfile.mkdtemp(prefix=ia.PREFIXE), [0]
        for _ in range(5):
            etat = _lancer(m, faits, dire, arret, dossier, fin)
            if etat in ("complet", "passee", "temps"):
                break
            moteur.noter(f"hardware check: {etat} hangs or crashes, step skipped")
            if etat == "preparation":
                etat = "echec"
                break
            faits[etat] = None
            etat = "temps"
    except OSError as e:
        moteur.noter(f"hardware check failed: {e}")
    finally:
        if dossier:
            for _ in range(30):  # un programme qui s'arrête garde ses fichiers un instant
                shutil.rmtree(dossier, ignore_errors=True)
                if not os.path.exists(dossier):
                    break
                time.sleep(0.1)
    if etat != "passee":
        charge = max(charge, _essayer(_charge, 0))  # un autre travail a pu commencer entre-temps
    return dict(version=VERSION, occupe=charge > OCCUPE, date=time.strftime("%Y-%m-%d %H:%M"), etat=etat, duree=round(time.time() - debut),
                signature=signature(m), materiel=m, mesures=faits, choix=choisir(m, faits), manuel={})


def _verifier(c):
    """Lève une erreur s'il manque quelque chose à la config ou si une valeur ne peut pas servir."""
    x = {**c["choix"], **c["manuel"]}
    if (c["version"] != VERSION or x["encodeur"] not in (None, *ENCODEURS)
            or not all(type(x[k]) is int for k in ("ouvriers", "memoire", "tuile"))
            or type(x["carte"]) not in (int, type(None))):
        raise ValueError
    c["signature"], c["mesures"].items(), resume(c), phrase(c)


def charger():
    """Config enregistrée la plus récente, ou None si elle manque ou est abîmée."""
    for f in sorted((FICHIER, SECOURS), key=lambda f: -f.stat().st_mtime if f.exists() else 0):
        try:
            c = json.loads(f.read_text(encoding="utf-8"))
            _verifier(c)
            appliquer(c)
            return c
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            continue
    return None


def enregistrer(c):
    for f in (FICHIER, SECOURS):  # secours : outil dans un dossier protégé
        try:
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(json.dumps(c, indent=1, ensure_ascii=False), encoding="utf-8")
            return
        except OSError:
            continue


def appliquer(c):
    """Transmet la config au moteur ; les choix faits à la main passent devant."""
    x = {**c["choix"], **c["manuel"]}
    moteur.config.update(encodeur=x["encodeur"], ouvriers=x["ouvriers"], memoire=x["memoire"])
    moteur_ia.preferer(x["carte"], x["tuile"])


def resume(c):
    """Matériel en quelques lignes."""
    m = c["materiel"]
    cartes = ", ".join(t("pc.carte_memoire", nom=x["nom"], n=round(x["memoire_go"])) if x["memoire_go"] >= 1 else x["nom"]
                       for x in m["cartes"]) or t("pc.aucune")
    lignes = [t("pc.processeur", nom=m["processeur"], coeurs=m["coeurs"], fils=m["fils"]),
              t("pc.memoire", total=round(m["memoire_go"]), libre=round(m["libre_go"])),
              t("pc.cartes", noms=cartes), t("pc.disque", n=m["disque_go"])]
    if m["batterie"]:
        lignes.append(t("pc.batterie"))
    if c.get("occupe"):
        lignes.append("⚠ " + t("pc.occupe"))
    return lignes


if __name__ == "__main__":
    _enfant()
