"""Relie le moteur à l'écran web (dossier « web ») par un petit serveur local.

Le serveur n'écoute que sur ce PC (127.0.0.1) et n'accepte que les pages qui connaissent la clé
tirée au lancement. L'écran reçoit l'état complet à chaque changement et renvoie des appels simples.
"""
from __future__ import annotations

import io
import json
import mimetypes
import queue
import secrets
import subprocess
import threading
import time
import traceback
from dataclasses import asdict, replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from PIL import Image

import commun
import film
import materiel
import moteur
import textes
from ia import Indisponible, Interrompu, moteur_ia
from commun import CURSEURS, duree_lisible, ecrire, expliquer, listes, reste_lisible
from moteur import PROFILS, Annule, Reglages
from textes import Traduite, t

WEB = Path(__file__).with_name("web")
TYPES = {".js": "text/javascript", ".css": "text/css", ".html": "text/html", ".svg": "image/svg+xml"}


class App:
    """Tout ce que fait l'outil, sans rien savoir de l'affichage."""

    PERMIS = ("etat", "parcourir", "ajouter", "retirer", "choisir", "profil", "regler", "instant", "nettoyer", "arreter",
              "voir", "analyser", "passer", "plus_tard", "commencer", "manuel", "apparence", "theme_affiche",
              "couper", "tout_garder", "sortie", "sortie_origine")

    def __init__(self, videos=(), analyse=True):
        self.look = commun.lire_apparence()
        self.r = commun.charger_reglages()
        self.pc = materiel.charger()
        self.videos, self.courante = [], -1
        self.t = 0.0
        self.ecran, self.etape = "principal", ("etat.preparation", 0.0)
        self.travail, self.fin, self.dernier, self.erreurs = None, None, None, []
        self.apercu, self.message, self.demande, self.images = 0, "", 0, {}
        self.info_ia, self.occupe = "", False
        self.arret, self.fermeture, self.stop_analyse = threading.Event(), threading.Event(), threading.Event()
        self.verrou, self.calcul, self.etude, self.minuterie = threading.RLock(), threading.Lock(), threading.Lock(), None
        self.abonnes: list[queue.Queue] = []
        self.fils: list[threading.Thread] = []
        # remplacés par la vraie fenêtre quand il y en a une
        self.choisir_fichiers, self.choisir_dossier = lambda: [], lambda: ""
        self.depot = True  # faux quand la fenêtre ne donne pas le chemin des fichiers glissés
        self.quand_theme = lambda sombre: None
        self.ajouter(videos)
        if self.r.ia:
            self._essayer_ia()
        if analyse:
            if self.pc is None:
                self.analyser()
            elif self.pc["signature"] != materiel.signature(materiel.relever()):
                self.ecran = "change"

    # --- état envoyé à l'écran ---
    def _vitesse(self):
        c = self.pc["choix"] if self.pc else {}
        if not self.r.ia:
            return c.get("vitesse", 0)
        return materiel.vitesse_avec_ia(moteur_ia.vitesse or c.get("vitesse_ia", 0), c.get("vitesse", 0))

    def etat(self):
        with self.verrou:
            v = self._vitesse()
            images = sum(film.charge(x) for x in self.videos)
            r = self._reglages()
            return dict(
                ecran=self.ecran, etape=dict(texte=t(self.etape[0]), part=self.etape[1]),
                videos=[dict(nom=Path(x["infos"].chemin).stem, duree=x["infos"].duree, temps=duree_lisible(x["infos"].duree),
                             taille=f"{x['infos'].largeur} × {x['infos'].hauteur}", etat=x["etat"],
                             debut=x["debut"], fin=x["fin"], entiere=film.entiere(x), note=film.note(x)) for x in self.videos],
                courante=self.courante, instant=self.t, reglages=asdict(r), profils=[[n, t(f"rendu.{n}")] for n in ("auto", *PROFILS)],
                profil="auto" if self.r.auto else next((n for n, p in PROFILS.items() if all(getattr(r, k) == y for k, y in p.items())), ""),
                choisi=self._choisi(),
                environ=commun.environ(images / v if v else 0),
                curseurs={k: dict(nom=commun.nom_curseur(k), mini=a, maxi=b) for k, (a, b) in CURSEURS.items()},
                listes={k: dict(nom=n, options=[[x, y] for x, y in o.items()]) for k, (n, o) in listes().items()},
                travail=self.travail,
                fin=self.fin and {k: str(x) if isinstance(x, Traduite) else x for k, x in self.fin.items()}, erreurs=self.erreurs, apercu=self.apercu, message=self.message,
                info_ia=self._texte_ia(), pc=self._texte_pc(), apparence=self.look, premiere=self.pc is None, depot=self.depot,
                langue=textes.langue(), langues=[["auto", t("reglages.langue_auto", nom=textes.LANGUES[textes.langue_windows()])],
                                                 *([k, n] for k, n in textes.LANGUES.items())])

    def _reglages(self):
        """Réglages de la vidéo affichée."""
        return film.reglages(self.videos[self.courante], self.r) if self.courante >= 0 else self.r

    def _choisi(self):
        if not self.r.auto or self.courante < 0:
            return ""
        v = self.videos[self.courante]
        return t("rendu.auto_choisi", nom=t(f"rendu.{v['rendu']}")) if v["vu"] else t("rendu.auto_mesure")

    def _texte_ia(self):
        if self.info_ia:
            return t("ia.impossible", cause=self.info_ia)
        if self.r.ia:
            return t("ia.avec", carte=moteur_ia.nom) if moteur_ia.pret else t("ia.essai")
        return t("ia.explication") + (f" {materiel.avis_ia(self.pc)}" if self.pc else "")

    def _texte_pc(self):
        c = self.pc
        if not c:
            return dict(lignes=[t("pc.invitation")], choix=[], phrase="")
        a, mesures, fils = c["choix"], c["mesures"], c["materiel"]["fils"]
        cartes = {x: n for n, x in mesures.get("cartes") or [] if mesures.get(f"ia:{n}:0") is not None}
        nom_carte = next((x for x, n in cartes.items() if n == a["carte"]), t("pc.aucune"))
        choix = [
            ("encodeur", t("pc.encodeur"), materiel.nom_encodeur(a["encodeur"]),
             {materiel.nom_encodeur(n): n for n in materiel.ENCODEURS if n == "processeur" or mesures.get(f"enc:{n}")}),
            ("ouvriers", t("pc.ouvriers"), a["ouvriers"],
             {str(n): n for n in sorted({1, 2, 4, 6, 8, 12, 16, 24, 32, fils}) if n <= fils}),
            ("memoire", t("pc.part_memoire"), f"{a['memoire']} %", {f"{n} %": n for n in (25, 50, 75)}),
            ("carte", t("pc.carte"), nom_carte, cartes),
            ("tuile", t("pc.tuile"), a["tuile"] or t("pc.selon_carte"), {str(n): n for n in (400, 200, 128, 64)})]
        return dict(lignes=materiel.resume(c), phrase=materiel.phrase(c), choix=[
            dict(cle=k, nom=n, valeur=c["manuel"].get(k),
                 options=[[t("pc.auto", valeur=d), None], *([x, y] for x, y in o.items())]) for k, n, d, o in choix])

    def _dire(self):
        x = json.dumps(self.etat(), ensure_ascii=False)
        for q in list(self.abonnes):
            q.put(x)

    def _lancer(self, tache, *args):
        self.fils = [f for f in self.fils if f.is_alive()]
        self.fils.append(threading.Thread(target=tache, args=args, daemon=True))
        self.fils[-1].start()

    # --- vidéos ---
    def parcourir(self):
        if not self.occupe:
            self.ajouter(self.choisir_fichiers() or [])

    def sortie(self):
        d = "" if self.occupe else self.choisir_dossier()
        if d:
            self._noter_sortie(str(Path(d)))

    def sortie_origine(self):
        if not self.occupe:
            self._noter_sortie("")

    def _noter_sortie(self, dossier):
        self.look["sortie"], self.erreurs, self.fin = dossier, [], None
        ecrire(commun.APPARENCE, self.look)
        self._dire()

    def ajouter(self, chemins):
        if self.occupe:
            return
        self.erreurs, premier = [], len(self.videos)
        for c in chemins:
            try:
                self.videos.append(film.nouveau(c))
            except RuntimeError as err:
                self.erreurs.append(expliquer(err))
        if len(self.videos) > premier:
            self.choisir(premier)
            self._etudier()

    def _etudier(self):
        """Étudie les nouvelles vidéos l'une après l'autre, sans gêner un nettoyage ni l'analyse du PC."""
        def travail():
            with self.etude:
                for v in list(self.videos):
                    if v["vu"]:
                        continue
                    if self.occupe:
                        return
                    try:
                        film.etudier(v, self.fermeture)
                    except Annule:
                        return
                    if 0 <= self.courante < len(self.videos) and v is self.videos[self.courante] and not self.occupe:
                        self.t = film.dedans(v, self.t)
                        self._prevoir(0)
                    self._dire()
        self._lancer(travail)

    def choisir(self, i):
        if 0 <= i < len(self.videos):
            self.courante, self.message, self.apercu = i, "", 0
            v = self.videos[i]
            self.t = v["debut"] + (v["fin"] - v["debut"]) * 0.25
            if not self.occupe:
                self.fin = None
            self._prevoir(0)

    def retirer(self, i):
        if not self.occupe and 0 <= i < len(self.videos):
            self.videos.pop(i)
            self.courante, self.apercu, self.fin = -1, 0, None
            self.demande += 1
            if self.videos:
                self.choisir(min(i, len(self.videos) - 1))

    # --- réglages ---
    def profil(self, nom):
        self.regler({"auto": True} if nom == "auto" else {**PROFILS[nom], "auto": False})

    def regler(self, valeurs):
        if self.occupe:
            return
        defaut = Reglages()
        if self.r.auto and "auto" not in valeurs and valeurs.keys() & PROFILS["leger"].keys():
            self.r = replace(self._reglages(), auto=False)  # un curseur touché : on part du rendu affiché
        for k, x in valeurs.items():
            if k in ("hauteur", "format", "codec"):
                permis = listes()[k][1].values()
                x = x if x in permis else getattr(defaut, k)
            elif k in CURSEURS:
                x = round(min(CURSEURS[k][1], max(CURSEURS[k][0], float(x))))
            elif isinstance(getattr(defaut, k, None), bool):
                x = bool(x)
            else:
                continue
            setattr(self.r, k, x)
        self.fin = None
        if valeurs.get("ia"):
            self._essayer_ia()
        self._prevoir()

    def instant(self, secondes):
        if self.courante >= 0:
            self.t = film.dedans(self.videos[self.courante], secondes)
            self._prevoir()

    # --- partie gardée ---
    def couper(self, bord, secondes):
        if self.courante >= 0 and not self.occupe and bord in ("debut", "fin"):
            v = self.videos[self.courante]
            film.couper(v, bord, secondes)
            self.t, self.fin = film.dedans(v, v[bord]), None  # l'image suit la poignée
            self._prevoir()

    def tout_garder(self):
        if self.courante >= 0 and not self.occupe:
            film.tout_garder(self.videos[self.courante])
            self.fin = None

    def apparence(self, valeurs):
        permis = {"theme": commun.THEMES, "fond": (True, False), "langue": ("auto", *textes.LANGUES)}
        self.look.update({k: x for k, x in valeurs.items() if x in permis.get(k, ())})
        textes.choisir(self.look["langue"])
        ecrire(commun.APPARENCE, self.look)

    def theme_affiche(self, sombre):
        self.quand_theme(bool(sombre))

    # --- upscale IA ---
    def _essayer_ia(self):
        self.info_ia = ""

        def essai():
            try:
                moteur_ia.preparer(self.fermeture)
                self.info_ia = ""
            except Indisponible as err:
                self.info_ia = err
            except Interrompu:
                return
            self._dire()
        self._lancer(essai)

    # --- matériel ---
    def analyser(self):
        if self.occupe:
            return
        self.occupe, self.ecran, self.etape = True, "analyse", ("etat.preparation", 0.0)
        self.stop_analyse.clear()

        def dire(e, part):
            self.etape = ("etat.preparation" if e == "preparation" else f"accueil.etape_{e.split(':')[0]}", part)
            self._dire()

        def travail():
            with self.etude, self.calcul:  # laisse finir l'aperçu et l'étude en cours : ils fausseraient les mesures
                c = materiel.analyser(dire, self.stop_analyse)
            self.occupe = False
            if self.fermeture.is_set():
                return
            rien = c["etat"] in ("passee", "echec")
            if self.pc and self.pc["signature"] == c["signature"]:
                c["manuel"] = self.pc["manuel"]  # les choix faits à la main survivent à une nouvelle analyse
            if self.pc is None or not rien:  # sinon garde l'analyse précédente
                self.pc = c
                materiel.appliquer(c)
                materiel.enregistrer(c)
            else:  # sans redemander à chaque ouverture
                self.pc["signature"] = c["signature"]
                materiel.enregistrer(self.pc)
            self.ecran = "principal" if rien else "pret"
            self._prevoir(0)
            self._etudier()
            self._dire()
        self._lancer(travail)

    def passer(self):
        self.stop_analyse.set()

    def commencer(self):
        self.ecran = "principal"

    def plus_tard(self):
        self.pc["signature"] = materiel.signature(materiel.relever())
        materiel.enregistrer(self.pc)
        self.ecran = "principal"

    def manuel(self, cle, valeur):
        if self.pc and not self.occupe and cle in ("encodeur", "ouvriers", "memoire", "carte", "tuile"):
            if valeur is None:
                self.pc["manuel"].pop(cle, None)
            else:
                self.pc["manuel"][cle] = valeur
            materiel.appliquer(self.pc)
            materiel.enregistrer(self.pc)
            if self.r.ia:
                self._essayer_ia()

    # --- aperçu ---
    def _prevoir(self, delai=0.18):
        with self.verrou:
            if self.minuterie:
                self.minuterie.cancel()
            self.minuterie = threading.Timer(delai, self._calculer)
            self.minuterie.daemon = True
            self.minuterie.start()

    def _calculer(self):
        with self.verrou:
            if self.courante < 0 or self.occupe:
                return
            self.demande += 1
            num, video, r, ou = self.demande, self.videos[self.courante], self._reglages(), self.t

        def travail():
            with self.calcul:
                if num != self.demande or self.occupe:
                    return  # une demande plus récente attend déjà
                try:
                    infos = video["infos"]
                    if r.recadrer and video["zone"] is None:
                        video["zone"] = moteur.detecter_zone(infos)
                    zone = video["zone"] if r.recadrer else (0, 0, infos.largeur, infos.hauteur)
                    avant, apres, avis = moteur.apercu(infos, zone, r, ou, self.fermeture)
                    images = {}
                    for nom, x in (("avant", avant), ("apres", apres)):
                        b = io.BytesIO()
                        Image.fromarray(x).save(b, "JPEG", quality=95, subsampling=0)
                        images[nom] = b.getvalue()
                    if num == self.demande:
                        self.images, self.apercu, self.message = images, num, ""
                        if avis:
                            self.info_ia = avis
                except Interrompu:
                    return
                except Exception as err:
                    if num == self.demande:
                        self.apercu, self.message = 0, expliquer(err)
            self._dire()
        self._lancer(travail)

    # --- nettoyage ---
    def nettoyer(self):
        with self.verrou:
            if self.occupe or not self.videos:
                return
            if self.look["sortie"] and not moteur.peut_ecrire(self.look["sortie"]):
                self.erreurs = [t("erreur.dossier", dossier=self.look["sortie"])]
                return
            self.occupe, self.fin, self.erreurs = True, None, []
            self.demande += 1  # annule l'aperçu en attente
            self.arret.clear()
            ecrire(commun.MEMOIRE, asdict(self.r))
            for v in self.videos:
                v["etat"] = ""
            self.travail = dict(part=0.0, detail=t("etat.preparation"), arret=False)
            self._lancer(self._travailler, list(self.videos), Reglages(**asdict(self.r)))

    def arreter(self):
        if self.travail:
            self.arret.set()
            self.travail["arret"] = True

    def _travailler(self, lot, r):
        sorties, avis, annule = [], "", False
        images, avant, depart = sum(film.charge(v) for v in lot), 0, time.time()
        for i, v in enumerate(lot):
            src, vu = v["infos"].chemin, [0.0, None]
            rang = t("etat.video_sur", i=i + 1, n=len(lot)) if len(lot) > 1 else ""

            def progres(n, total):
                h = time.time()
                vu[1] = vu[1] or (h, n)
                if h - vu[0] > 0.25 or n == total:
                    vu[0] = h
                    fait = avant + film.charge(v) * n / total
                    vitesse = film.charge(v) / total * (n - vu[1][1]) / max(0.01, h - vu[1][0])
                    reste = reste_lisible((images - fait) / vitesse) if vitesse > 0 and h - vu[1][0] > 2 else ""
                    self.travail.update(part=fait / max(1, images), detail=" · ".join(filter(None, [rang, reste])))
                    self._dire()
            try:
                film.etudier(v, self.arret)
                dest = moteur.nom_sortie(src, self.look["sortie"])
                avis = film.nettoyer(v, dest, r, progres, self.arret)["avis"] or avis
                v["etat"] = "fait"
                sorties.append(dest)
                if self.arret.is_set():  # demandé pendant la toute fin : le fichier est complet
                    break
            except Annule:
                annule = True
                break
            except Exception as err:
                traceback.print_exc()
                v["etat"] = "erreur"
                x = expliquer(err)
                self.erreurs.append(x if Path(src).name in x else f"{Path(src).name}\n{x}")
            avant += film.charge(v)
        with self.verrou:
            self.occupe, self.travail = False, None
            if annule:
                self.fin = dict(titre=Traduite("etat.arrete"), detail=Traduite("etat.arrete_detail"), voir=False)
            elif sorties:
                self.dernier = sorties[-1]
                self.fin = dict(titre=Traduite("etat.termine", n=len(sorties)), voir=True,
                                detail=avis or Traduite("etat.termine_detail", nom=Path(self.dernier).name,
                                                        temps=duree_lisible(time.time() - depart)))
        if not self.apercu:
            self._prevoir(0)
        self._etudier()
        self._dire()

    def voir(self):
        if self.dernier:
            subprocess.Popen(["explorer", "/select,", self.dernier])

    def fermer(self, delai=5):
        """Arrête tout ce qui tourne ; rend la main quand il ne reste ni calcul ni fichier temporaire."""
        ecrire(commun.MEMOIRE, asdict(self.r))
        for e in (self.arret, self.fermeture, self.stop_analyse):
            e.set()
        limite = time.time() + delai
        for f in self.fils:
            f.join(max(0, limite - time.time()))


class Serveur(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, app, port=0):
        self.app, self.cle, self.vu = app, secrets.token_urlsafe(18), False
        super().__init__(("127.0.0.1", port), Page)
        self.adresse = f"http://127.0.0.1:{self.server_port}/{self.cle}/"
        threading.Thread(target=self.serve_forever, daemon=True).start()


class Page(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *_):
        pass

    def _chemin(self):
        """Chemin demandé après la clé, ou None si la demande ne vient pas de notre page."""
        bon_hote = self.headers.get("Host") == f"127.0.0.1:{self.server.server_port}"
        _, cle, reste = (self.path.split("?")[0].split("/", 2) + ["", ""])[:3]
        return reste if bon_hote and secrets.compare_digest(cle.encode(), self.server.cle.encode()) else None

    def _rendre(self, code, corps=b"", genre="application/json", garder=False):
        self.send_response(code)
        self.send_header("Content-Type", genre)
        self.send_header("Content-Length", str(len(corps)))
        self.send_header("Cache-Control", "max-age=600" if garder else "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'self'; img-src 'self' data: blob:; "
                                                    "style-src 'self' 'unsafe-inline'; frame-ancestors 'none'")
        self.end_headers()
        self.wfile.write(corps)

    def do_GET(self):
        c, app = self._chemin(), self.server.app
        if c is None:
            return self._rendre(404)
        if c == "evenements":
            return self._evenements()
        if c == "textes":
            return self._rendre(200, json.dumps(textes.tous(), ensure_ascii=False).encode())
        if c.startswith("image/"):
            x = app.images.get(c.split("/")[1])
            return self._rendre(200, x, "image/jpeg", True) if x else self._rendre(404)
        f = commun.ICI / c if c == "icone.ico" else (WEB / (c or "index.html")).resolve()
        if c != "icone.ico" and WEB.resolve() not in f.parents or not f.is_file():
            return self._rendre(404)
        genre = TYPES.get(f.suffix) or mimetypes.guess_type(f.name)[0] or "application/octet-stream"
        self._rendre(200, f.read_bytes(), genre + ("; charset=utf-8" if f.suffix in TYPES else ""))

    def _evenements(self):
        q: queue.Queue = queue.Queue()
        self.server.app.abonnes.append(q)
        self.server.vu = True
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True
        try:
            x = json.dumps(self.server.app.etat(), ensure_ascii=False)
            while True:
                self.wfile.write(f"data: {x}\n\n".encode())
                self.wfile.flush()
                x = q.get()
                while not q.empty():  # seul le dernier état compte
                    x = q.get()
        except OSError:
            pass
        finally:
            self.server.app.abonnes.remove(q)

    def do_POST(self):
        if self._chemin() != "appel":
            return self._rendre(404)
        try:
            d = json.loads(self.rfile.read(min(int(self.headers.get("Content-Length", 0)), 1 << 20)))
            if d["nom"] not in App.PERMIS:
                return self._rendre(400)
            getattr(self.server.app, d["nom"])(*d.get("args", []))
            self.server.app._dire()
            self._rendre(200, b"{}")
        except (KeyError, TypeError, ValueError) as e:
            moteur.noter(f"screen call: {type(e).__name__}")
            self._rendre(400)
