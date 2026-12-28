"""Fenêtre de DVR Cleaner : l'essentiel à l'écran, le reste dans « Réglages avancés »."""
from __future__ import annotations

import ctypes
import queue
import subprocess
import threading
import time
import tkinter as tk
import traceback
from dataclasses import asdict
from pathlib import Path
from tkinter import filedialog, messagebox

from PIL import Image, ImageDraw, ImageTk

import commun
import composants as ui
import film
import identite
import materiel
import moteur
import textes
from commun import CURSEURS, EXTENSIONS, duree_lisible, ecrire, expliquer, reste_lisible, windows_sombre
from composants import (Barre, Bouton, Cadre, Choix, Curseur, Defilant, Frise, Interrupteur, Ligne, Segments, Texte, court,
                        forme, police, px)
from ia import Indisponible, Interrompu, moteur_ia, purger
from moteur import PROFILS, Annule, Reglages
from textes import t

ETAPES = ("enc", "ia", "cartes", "fils")


def dessin_icone(n):
    """Icône maison : une image dont la moitié bruitée devient nette."""
    k = 4
    im = Image.new("RGBA", (n * k, n * k))
    d, u = ImageDraw.Draw(im), n * k / 64
    petit = n < 40  # en petit, peu de traits mais épais
    masque = Image.new("L", im.size)
    ImageDraw.Draw(masque).rounded_rectangle((2 * u, 2 * u, 62 * u, 62 * u), 15 * u, 255)
    d.rectangle((0, 0, 32 * u, 64 * u), "#7d6a96")
    d.rectangle((32 * u, 0, 64 * u, 64 * u), "#c4208f")
    for i in range(3 if petit else 7):  # traits de parasites
        y = (15 + i * 14 if petit else 9 + i * 7.5) * u
        d.rectangle(((6 + i * 5 % 9) * u, y, (24 - i * 7 % 8) * u, y + (6 if petit else 2.6) * u), "#ffffff" if petit else "#dccfe9")
    d.polygon([(32 * u, 47 * u), (44 * u, 28 * u), (56 * u, 47 * u)], "#ffffff")
    d.ellipse((47 * u, 15 * u, 55 * u, 23 * u), "#ffffff")
    d.rectangle((30.8 * u, 0, 33.2 * u, 64 * u), "#ffffff")
    im.putalpha(masque)
    return im.resize((n, n), Image.LANCZOS)


class Depot:
    """Reçoit les fichiers glissés depuis l'Explorateur."""

    def __init__(self, fenetre, recevoir):
        u, s = ctypes.windll.user32, ctypes.windll.shell32
        P, L = ctypes.c_void_p, ctypes.c_ssize_t
        Proc = ctypes.WINFUNCTYPE(L, P, ctypes.c_uint, ctypes.c_size_t, L)
        u.GetParent.restype = P
        self.h = P(u.GetParent(P(fenetre.winfo_id())))
        poser, appeler = u.SetWindowLongPtrW, u.CallWindowProcW
        poser.restype, poser.argtypes = P, [P, ctypes.c_int, P]
        appeler.restype, appeler.argtypes = L, [P, P, ctypes.c_uint, ctypes.c_size_t, L]
        s.DragQueryFileW.argtypes = [P, ctypes.c_uint, ctypes.c_wchar_p, ctypes.c_uint]

        def proc(h, message, w, l):
            if message == 0x233:  # WM_DROPFILES
                fichiers = []
                for i in range(s.DragQueryFileW(P(w), 0xFFFFFFFF, None, 0)):
                    b = ctypes.create_unicode_buffer(s.DragQueryFileW(P(w), i, None, 0) + 1)
                    s.DragQueryFileW(P(w), i, b, len(b))
                    fichiers.append(b.value)
                s.DragFinish(P(w))
                recevoir(fichiers)
                return 0
            return appeler(self.ancienne, h, message, w, l)
        self.proc, self.poser = Proc(proc), poser  # gardé en vie tant que la fenêtre existe
        self.ancienne = poser(self.h, -4, ctypes.cast(self.proc, P))
        s.DragAcceptFiles(self.h, True)

    def retirer(self):
        ctypes.windll.shell32.DragAcceptFiles(self.h, False)
        self.poser(self.h, -4, self.ancienne)


class Vue(ui.Dessin):
    """Grand aperçu avant / après, ou invitation à déposer des vidéos."""

    def __init__(self, parent, app):
        self.app, self.paire, self.coupe, self.cache, self.message = app, None, 0.5, None, ""
        super().__init__(parent, px(400), px(120))
        self.bind("<Button-1>", self._clic)
        self.bind("<B1-Motion>", self._glisser)
        for touche, s in (("<Left>", -0.05), ("<Right>", 0.05)):
            self.bind(touche, lambda _, s=s: self._couper(self.coupe + s))
        for touche in ("<Return>", "<space>"):
            self.bind(touche, lambda _: None if self.app.videos else self.app.parcourir())

    def _clic(self, ev):
        self.prendre()
        if self.app.videos:
            self._glisser(ev)
        else:
            self.app.parcourir()

    def _glisser(self, ev):
        if self.paire:
            x, l = self.zone
            self._couper((ev.x - x) / l)

    def _couper(self, t):
        self.coupe = min(1.0, max(0.0, t))
        self.dessiner()

    def montrer(self, paire):
        self.paire, self.cache = paire, None
        self.dessiner()

    def _etat(self, x):
        self.survole = x
        if not self.paire:
            self.dessiner()

    def peindre(self, l, h):
        T = ui.T
        self.config(cursor="sb_h_double_arrow" if self.paire else "" if self.app.videos else "hand2")
        if l < 50 or h < 50:
            return
        if not self.paire:
            self.poser(0, 0, forme(l, h, px(16), T["carte"], T[self.fond], T["accent" if self.contour else "trait"],
                                   px(2 if self.contour else 1)))
            if self.app.videos:
                self.create_text(l // 2, h // 2, text=self.message or t("principal.preparation_apercu"), fill=T["doux"],
                                 font=police(15), width=l - px(60), justify="center")
                return
            y = h // 2 - px(40)
            if h > px(190):
                y += px(20)
                self.poser(l // 2, y - px(44), ImageTk.PhotoImage(dessin_icone(px(72))), "center")
            self.create_text(l // 2, y + px(24), text=t("principal.depose"), fill=T["texte"], font=police(24, True))
            self.create_text(l // 2, y + px(56), text=t("principal.ou_clique"), fill=T["doux"], font=police(15))
            return
        avant, apres = self.paire
        k = min(l / avant.width, h / avant.height)
        dim = (max(1, int(avant.width * k)), max(1, int(avant.height * k)))
        if not self.cache or self.cache[0] != (dim, T["fond"]):
            coins = Image.new("L", (dim[0] * 2, dim[1] * 2))
            ImageDraw.Draw(coins).rounded_rectangle((0, 0, dim[0] * 2 - 1, dim[1] * 2 - 1), px(14) * 2, 255)
            coins, vide = coins.resize(dim, Image.LANCZOS), Image.new("RGB", dim, T["fond"])
            self.cache = ((dim, T["fond"]), *(Image.composite(x.resize(dim, Image.BICUBIC), vide, coins) for x in self.paire))
        _, a, b = self.cache
        x0, y0, xc = (l - dim[0]) // 2, (h - dim[1]) // 2, int(dim[0] * self.coupe)
        self.zone = (x0, dim[0])
        vue = b.copy()
        if xc:
            vue.paste(a.crop((0, 0, xc, dim[1])), (0, 0))
        d = ImageDraw.Draw(vue, "RGBA")
        d.line((xc, 0, xc, dim[1]), "#ffffff", px(2))
        ps = police(12, True)
        for x, texte, cote in ((px(14), t("principal.avant"), 0), (dim[0] - px(14), t("principal.apres"), 1)):
            w = ps.measure(texte) + px(20)
            x -= cote * w
            if (xc > x + w) if not cote else (xc < x):  # l'étiquette disparaît avec sa moitié
                d.rounded_rectangle((x, px(14), x + w, px(38)), px(12), (20, 20, 22, 170))
        self.poser(x0, y0, ImageTk.PhotoImage(vue))
        for x, texte, cote in ((px(14), t("principal.avant"), 0), (dim[0] - px(14), t("principal.apres"), 1)):
            w = ps.measure(texte) + px(20)
            x -= cote * w
            if (xc > x + w) if not cote else (xc < x):
                self.create_text(x0 + x + w // 2, y0 + px(26), text=texte, fill="#ffffff", font=ps)
        r, y = px(15), y0 + dim[1] // 2
        self.create_oval(x0 + xc - r, y - r, x0 + xc + r, y + r, fill="#ffffff",
                         outline=T["accent"] if self.contour else "#c9c9cf", width=px(3 if self.contour else 1))
        for s in (-1, 1):
            c = x0 + xc + s * px(8)
            self.create_line(c - s * px(4), y - px(4), c, y, c - s * px(4), y + px(4), fill="#3a3a3f", width=px(1.8))


class Fenetre(tk.Tk):
    def __init__(self, videos=(), theme=None, echelle=None, analyse=True):
        super().__init__(className="DVR Cleaner")
        self.withdraw()
        self.title("DVR Cleaner")
        ui.ECH[0] = echelle or self.winfo_fpixels("1i") / 96
        self.sombre, self.ecran, self.etroit = None, None, None
        self.look = commun.lire_apparence()
        self.look["theme"] = theme or self.look["theme"]
        larg, haut = min(px(1120), self.winfo_screenwidth() - 40), min(px(760), self.winfo_screenheight() - 90)
        self.geometry(f"{larg}x{haut}+{(self.winfo_screenwidth() - larg) // 2}+{(self.winfo_screenheight() - haut) // 3}")
        self.minsize(min(px(760), larg), min(px(440), haut))
        self.r = commun.charger_reglages()
        self.config_pc = materiel.charger()
        self.videos: list[dict] = []
        self.courante = None
        self.demande = 0         # numéro du dernier aperçu demandé
        self.minuterie = None
        self.calcul, self.etude = threading.Lock(), threading.Lock()
        self.auto = self.r.auto
        self.messages: queue.Queue = queue.Queue()
        self.arret, self.fermeture, self.passer = threading.Event(), threading.Event(), threading.Event()
        self.fils: list[threading.Thread] = []
        self.en_cours = self.analyse = self.ouvert = False
        self.dernier = None
        self.bilan = False       # le résultat du dernier nettoyage est affiché
        self.lance = 0.0
        self.vars = {}
        self._theme()
        self._icones = [ImageTk.PhotoImage(dessin_icone(n)) for n in (64, 32, 16)]
        self.iconphoto(True, *self._icones)
        self._construire()
        self.protocol("WM_DELETE_WINDOW", self.fermer)
        self.deiconify()
        self.update_idletasks()
        self._barre_titre()
        identite.donner(ctypes.windll.user32.GetParent(self.winfo_id()))
        self.depot = Depot(self, lambda f: self.messages.put(("depot", f)))
        self.bind("<Control-o>", lambda _: self.parcourir())
        self.bind("<Delete>", lambda _: self.ecran or self._retirer())
        self.bind("<Escape>", lambda _: self.ouvert and not self.ecran and self.basculer_reglages())
        self.after(60, self._relever)
        self._suivre_theme()
        if videos:
            self.ajouter(videos)
        if analyse:
            if self.config_pc is None:
                self._analyser()
            elif self.config_pc["signature"] != materiel.signature(materiel.relever()):
                self._proposer_analyse()

    # --- thème ---
    def _theme(self):
        """Applique le thème choisi ; en Auto, suit Windows même s'il change en cours de route."""
        choix = self.look["theme"]
        sombre = windows_sombre() if choix == "auto" else choix == "sombre"
        if sombre != self.sombre:
            self.sombre = sombre
            ui.T.update(ui.SOMBRE if sombre else ui.CLAIR)
            self.config(bg=ui.T["fond"])
            ui.redessiner(self)
            self._barre_titre()

    def _suivre_theme(self):
        self._theme()
        self.after(1000, self._suivre_theme)

    def _choisir_theme(self):
        self.look["theme"] = self.themes[self.v_theme.get()]
        ecrire(commun.APPARENCE, self.look)
        self._theme()

    def _choisir_langue(self):
        """Reconstruit l'écran dans l'autre langue, sans perdre ni vidéos ni réglages."""
        self.look["langue"] = self.langues[self.v_langue.get()]
        ecrire(commun.APPARENCE, self.look)
        self.r, paire = self.reglages(), self.paire
        textes.choisir(self.look["langue"])
        self.corps.destroy()
        self.vars, self.etroit, self.ouvert, self.bilan = {}, None, False, False
        self._construire()
        self._lister()
        if paire:
            self.vue.montrer(paire)
        self._prevoir(0)

    def _barre_titre(self):
        try:
            h = ctypes.windll.user32.GetParent(self.winfo_id())
            ctypes.windll.dwmapi.DwmSetWindowAttribute(h, 20, ctypes.byref(ctypes.c_int(self.sombre)), 4)
        except (AttributeError, OSError):
            pass

    # --- écran principal ---
    def _construire(self):
        self.corps = Cadre(self)
        self.corps.pack(fill="both", expand=True)
        # bas de fenêtre d'abord, pour qu'il reste visible sur un petit écran
        self.bas = bas = Cadre(self.corps)
        bas.pack(side="bottom", fill="x")
        self.zone = Cadre(self.corps)
        self.zone.pack(fill="both", expand=True)
        self.page = page = Cadre(self.zone)
        page.pack(side="left", fill="both", expand=True)
        self.panneau = Cadre(self.zone, "carte", width=px(340))
        self.panneau.pack_propagate(False)

        haut = Cadre(page)
        haut.pack(fill="x")
        self.b_reglages = Bouton(haut, t("reglages.titre"), self.basculer_reglages)
        self.b_reglages.pack(side="right", padx=(px(8), 0))
        self.b_ajouter = Bouton(haut, t("principal.ajouter"), self.parcourir)
        self.b_ajouter.pack(side="right")
        self.b_retirer = Bouton(haut, t("principal.retirer"), self._retirer)
        self.titre = Ligne(haut, "DVR Cleaner", 22, True)
        self.titre.pack(fill="x")
        self.sous_titre = Ligne(haut, t("app.accroche"), 13, couleur="doux")
        self.sous_titre.pack(fill="x")

        self.b_go = Bouton(bas, t("action.nettoyer"), self._go, "principal", largeur=150, hauteur=44)
        self.b_go.pack(side="right")
        self.profil = tk.StringVar()
        self.profils = {t(f"rendu.{n}"): n for n in ("auto", *PROFILS)}
        self.segments = Segments(bas, self.profil, list(self.profils), self._appliquer_profil, largeur=400)
        self.segments.pack(side="left")
        self.milieu = Cadre(bas)
        self.etat = Ligne(self.milieu, "", 13, True)
        self.etat.pack(fill="x")
        self.detail = Ligne(self.milieu, "", 12, couleur="doux")
        self.detail.pack(fill="x")
        self.barre = Barre(bas)

        self.temps = tk.DoubleVar(value=0)
        self.ligne_temps = Cadre(page)
        self.instant = Texte(self.ligne_temps, "0:00", 12, couleur="doux", width=13, anchor="e")
        self.instant.pack(side="right")
        self.lecture = Frise(self.ligne_temps, self.temps, self._prevoir, self._couper)
        self.lecture.pack(side="left", fill="x", expand=True)
        self.ligne_coupe = Cadre(page)
        self.b_tout = Bouton(self.ligne_coupe, t("coupe.tout"), self._tout_garder, hauteur=28)
        self.b_tout.pack(side="right")
        self.note = Ligne(self.ligne_coupe, "", 12, couleur="doux")
        self.note.pack(fill="x")
        self.ligne_sortie = Cadre(page)
        self.b_origine = Bouton(self.ligne_sortie, t("sortie.origine"), lambda: self._noter_sortie(""), hauteur=28)
        self.b_sortie = Bouton(self.ligne_sortie, t("sortie.changer"), self._choisir_sortie, hauteur=28)
        self.b_sortie.pack(side="right")
        self.l_sortie = Ligne(self.ligne_sortie, "", 12, couleur="doux")
        self.l_sortie.pack(fill="x")
        self.bandeau = Cadre(page)
        self.vue = Vue(page, self)
        self.vue.pack(fill="both", expand=True)
        self._construire_reglages()
        self._adapter()
        self.zone.bind("<Configure>", self._adapter)
        page.bind("<Configure>", lambda _: self._pastilles())
        self._nommer_profil()
        self._montrer_etat()

    def _adapter(self, _=None):
        """Resserre la page quand la fenêtre est petite : rien ne doit être coupé."""
        l = self.zone.winfo_width()
        etroit = l < px(800) if l > 1 else False
        if etroit == self.etroit:
            return
        self.etroit = etroit
        m, v = (px(14), px(10)) if etroit else (px(28), px(20))
        self.page.config(padx=m, pady=0)
        self.bas.config(padx=m, pady=v)
        self.titre.master.pack_configure(pady=(v, 0))
        self.vue.pack_configure(pady=(v // 2 if etroit else px(16), 0))
        if etroit:  # l'état passe au-dessus des boutons, sur une ligne
            self.milieu.pack(side="top", fill="x", expand=False, padx=0, pady=(0, px(6)), before=self.b_go)
            self.etat.pack(side="left", fill="none")
            self.detail.pack(side="left", fill="x", expand=True, padx=(px(8), 0))
        else:
            self.milieu.pack(side="left", fill="x", expand=True, padx=px(20), pady=0, after=self.segments)
            self.etat.pack(side="top", fill="x")
            self.detail.pack(side="top", fill="x", expand=False, padx=0)
        self.etat.libre = etroit
        self.etat.ecrire(self.etat.plein)
        self.b_reglages.ecrire(self._nom_reglages())
        if self.ouvert:
            self._poser_panneau()

    def _nom_reglages(self):
        return t("reglages.court" if self.etroit else "reglages.masquer" if self.ouvert else "reglages.titre")

    # --- réglages avancés ---
    def _construire_reglages(self):
        tete = Cadre(self.panneau, "carte")
        tete.pack(fill="x", padx=px(22), pady=(px(20), px(6)))
        Bouton(tete, t("action.fermer"), self.basculer_reglages, fond="carte", hauteur=30).pack(side="right")
        Texte(tete, t("reglages.titre"), 17, True, fond="carte").pack(side="left")
        self.defile = Defilant(self.panneau)
        self.defile.pack(fill="both", expand=True)
        p = self.defile.dedans

        self._section(p, t("reglages.apparence"))
        self.themes = {t(f"theme.{n}"): n for n in commun.THEMES}
        self.v_theme = tk.StringVar(value=t(f"theme.{self.look['theme']}"))
        Segments(p, self.v_theme, list(self.themes), self._choisir_theme, "carte", 296).pack(anchor="w", padx=px(22))
        self.langues = {t("reglages.langue_auto", nom=textes.LANGUES[textes.langue_windows()]): "auto",
                        **{n: k for k, n in textes.LANGUES.items()}}
        self.v_langue = tk.StringVar(value=next(n for n, k in self.langues.items() if k == self.look["langue"]))
        self._ligne(p, t("reglages.langue"), lambda q: Choix(q, self.v_langue, self.langues, self._choisir_langue))
        self._section(p, t("reglages.image"))
        for cle in ("bruit", "couleur", "sombre", "lissage", "nettete", "saturation", "rayon"):
            self._curseur(p, cle)
        self._section(p, t("reglages.cadrage"))
        self._interrupteur(p, "parasites", t("reglages.parasites"))
        self._interrupteur(p, "recadrer", t("reglages.recadrer"))
        self._section(p, t("reglages.sortie"))
        self.listes = commun.listes()
        for cle, (nom, options) in self.listes.items():
            v = tk.StringVar(value=next((k for k, x in options.items() if x == getattr(self.r, cle)), next(iter(options))))
            self.vars[cle] = v
            self._ligne(p, nom, lambda q, v=v, o=options: Choix(q, v, o, self._change))
        self._section(p, t("ia.titre"))
        self._interrupteur(p, "ia", t("ia.agrandir"), self._basculer_ia)
        self._curseur(p, "dose_ia")
        self.info_ia = Texte(p, "", 12, couleur="doux", fond="carte", wraplength=px(290))
        self.info_ia.pack(anchor="w", padx=px(22), pady=(px(4), 0))
        self._section(p, t("pc.titre"))
        self.info_pc = Texte(p, "", 12, couleur="doux", fond="carte", wraplength=px(290))
        self.info_pc.pack(anchor="w", padx=px(22), pady=(0, px(6)))
        self.choix_pc = Cadre(p, "carte")
        self.choix_pc.pack(fill="x")
        self.b_analyse = Bouton(p, t("pc.refaire"), self._analyser, fond="carte", hauteur=32)
        self.b_analyse.pack(anchor="w", padx=px(22), pady=(px(10), px(26)))
        self._remplir_pc()
        self._basculer_ia(False)

    def _section(self, p, nom):
        Texte(p, nom, 14, True, fond="carte").pack(anchor="w", padx=px(22), pady=(px(20), px(6)))

    def _ligne(self, p, nom, fabrique):
        q = Cadre(p, "carte")
        q.pack(fill="x", padx=px(22), pady=px(4))
        fabrique(q).pack(side="right")
        Texte(q, nom, 13, fond="carte").pack(side="left")

    def _interrupteur(self, p, cle, nom, action=None):
        v = self.vars[cle] = tk.BooleanVar(value=getattr(self.r, cle))
        self._ligne(p, nom, lambda q: Interrupteur(q, v, action or self._change))

    def _curseur(self, p, cle):
        nom, (mini, maxi) = commun.nom_curseur(cle), CURSEURS[cle]
        v = self.vars[cle] = tk.DoubleVar(value=getattr(self.r, cle))
        q = Cadre(p, "carte")
        q.pack(fill="x", padx=px(22), pady=(px(4), 0))
        Texte(q, nom, 13, fond="carte").pack(side="left")
        valeur = Texte(q, str(round(v.get())), 12, couleur="doux", fond="carte")
        valeur.pack(side="right")
        v.trace_add("write", lambda *_: valeur.config(text=str(round(v.get()))))
        Curseur(p, v, mini, maxi, self._change, pas=1 if maxi < 10 else 5).pack(fill="x", padx=px(14))

    def basculer_reglages(self):
        """Fait glisser le panneau depuis le bord droit."""
        self.ouvert = not self.ouvert
        self.b_reglages.ecrire(self._nom_reglages())
        l = px(340)
        self.panneau.pack_forget()
        self.panneau.place(relx=1, x=0 if self.ouvert else -l, y=0, width=l, relheight=1)
        self.panneau.lift()
        depart, ouvre = time.perf_counter(), self.ouvert

        def pas():
            part = min(1.0, (time.perf_counter() - depart) / 0.18)
            glisse = 1 - (1 - part) ** 3
            if ouvre != self.ouvert:
                return
            self.panneau.place(x=-round(l * (glisse if ouvre else 1 - glisse)))
            if part < 1:
                self.after(12, pas)
            else:
                self._poser_panneau()
        pas()

    def _poser_panneau(self):
        """À côté de la page, ou par-dessus si la fenêtre est étroite."""
        self.panneau.pack_forget()
        self.panneau.place_forget()
        if self.ouvert and self.etroit:
            self.panneau.place(relx=1, x=-px(340), y=0, width=px(340), relheight=1)
        elif self.ouvert:
            self.panneau.pack(side="right", fill="y", before=self.page)

    def reglages(self) -> Reglages:
        r = Reglages(qualite=self.r.qualite, auto=self.auto)
        for cle, v in self.vars.items():
            x = v.get()
            setattr(r, cle, self.listes[cle][1][x] if cle in self.listes else round(x) if cle in CURSEURS else x)
        return r

    def _nommer_profil(self):
        r = self.reglages()
        self.profil.set(t("rendu.auto") if self.auto else next((nom for nom, n in self.profils.items()
                              if n in PROFILS and all(getattr(r, k) == x for k, x in PROFILS[n].items())), ""))
        self._montrer_etat()

    def _appliquer_profil(self, _=None):
        n = self.profils[self.profil.get()]
        self.auto = n == "auto"
        self._montrer_rendu(n)
        self._change()

    def _montrer_rendu(self, n="auto"):
        """Met les curseurs sur le rendu choisi ; en Auto, celui de la vidéo affichée."""
        if n == "auto":
            n = self.courante and self.courante["rendu"] or "equilibre"
        for cle, x in PROFILS[n].items():
            self.vars[cle].set(x)

    def _change(self):
        self.bilan = False
        r = self.reglages()
        if self.auto and self.courante and film.reglages(self.courante, r) != r:  # un curseur du rendu a été touché
            self.auto = False
        self._nommer_profil()
        self._prevoir()

    # --- upscale IA ---
    def _basculer_ia(self, recalculer=True):
        if self.vars["ia"].get():
            self.info_ia.config(text=t("ia.essai"))

            def essai():
                try:
                    moteur_ia.preparer(self.fermeture)
                    self.messages.put(("ia", ""))
                except Indisponible as err:
                    self.messages.put(("ia", err))
                except Interrompu:
                    pass
            self._lancer(essai)
        else:
            self._estimer_ia()
        if recalculer:
            self._change()

    def _vitesse(self):
        """Images par seconde attendues, avec ou sans IA ; 0 si on n'en sait rien."""
        c = self.config_pc["choix"] if self.config_pc else {}
        if not self.vars["ia"].get():
            return c.get("vitesse", 0)
        return materiel.vitesse_avec_ia(moteur_ia.vitesse or c.get("vitesse_ia", 0), c.get("vitesse", 0))

    def _estimer_ia(self, avis=""):
        if avis:
            texte = t("ia.impossible", cause=avis)
        elif not self.vars["ia"].get():
            texte = t("ia.explication")
            if self.config_pc:
                texte += f" {materiel.avis_ia(self.config_pc)}"
        elif not moteur_ia.pret:
            return
        else:
            texte = t("ia.avec", carte=moteur_ia.nom)
        self.info_ia.config(text=texte)
        self._montrer_etat()

    # --- matériel ---
    def _remplir_pc(self):
        for w in self.choix_pc.winfo_children():
            w.destroy()
        c = self.config_pc
        self.b_analyse.ecrire(t("pc.refaire" if c else "pc.analyser"))
        if not c:
            self.info_pc.config(text=t("pc.invitation"))
            return
        self.info_pc.config(text="\n".join(materiel.resume(c)))
        auto, main, mesures = c["choix"], c["manuel"], c["mesures"]
        nom = materiel.nom_encodeur
        cartes = {n: x for n, x in mesures.get("cartes") or [] if mesures.get(f"ia:{n}:0")}
        tuiles = {"400": 400, "200": 200, "128": 128, "64": 64}
        for cle, texte, defaut, options in (
                ("encodeur", t("pc.encodeur"), nom(auto["encodeur"]),
                 {nom(n): n for n in materiel.ENCODEURS if n == "processeur" or mesures.get(f"enc:{n}")}),
                ("ouvriers", t("pc.ouvriers"), auto["ouvriers"],
                 {str(n): n for n in dict.fromkeys((1, 2, 4, 6, 8, 12, 16, 24, 32, c["materiel"]["fils"]))
                  if n <= c["materiel"]["fils"]}),
                ("memoire", t("pc.part_memoire"), f"{auto['memoire']} %", {f"{n} %": n for n in (25, 50, 75)}),
                ("carte", t("pc.carte"), cartes.get(auto["carte"], t("pc.aucune"))[:14], {x: n for n, x in cartes.items()}),
                ("tuile", t("pc.tuile"), auto["tuile"], tuiles)):
            options = {t("pc.auto", valeur=defaut) if defaut else t("theme.auto"): None, **options}
            v = tk.StringVar(value=next((k for k, x in options.items() if x is not None and x == main.get(cle)),
                                        next(iter(options))))

            def change(cle=cle, v=v, o=options):
                x = o[v.get()]
                if x is None:
                    main.pop(cle, None)
                else:
                    main[cle] = x
                materiel.appliquer(c)
                materiel.enregistrer(c)
                if self.vars["ia"].get():
                    self._basculer_ia()
            self._ligne(self.choix_pc, texte, lambda q, v=v, o=options, f=change: Choix(q, v, o, f))

    def _accueil(self, titre, phrase):
        """Écran calme à la place de la fenêtre ; rend la zone où poser la suite."""
        self._fermer_accueil()
        self.corps.pack_forget()  # hors d'atteinte du clavier
        self.ecran = Cadre(self)
        self.ecran.place(relwidth=1, relheight=1)
        c = Cadre(self.ecran)
        c.place(relx=0.5, rely=0.46, anchor="center")
        if self.winfo_height() > px(420):
            self.image_accueil = ImageTk.PhotoImage(dessin_icone(px(84)))
            logo = tk.Label(c, image=self.image_accueil, bd=0, bg=ui.T["fond"])
            logo.dessiner = lambda: logo.config(bg=ui.T["fond"])
            logo.pack(pady=(0, px(22)))
        Texte(c, titre, 28, True).pack()
        Texte(c, phrase, 15, couleur="doux", justify="center",
              wraplength=min(px(520), self.winfo_width() - px(40))).pack(pady=(px(8), px(28)))
        return c

    def _fermer_accueil(self):
        if self.ecran:
            self.ecran.destroy()
            self.ecran = None
            self.corps.pack(fill="both", expand=True)
            self.vue.prendre()

    def _analyser(self):
        if self.analyse or self.en_cours:
            return
        self.analyse = True
        self.demande += 1  # l'aperçu en attente repartira après l'analyse
        self.passer.clear()
        c = self._accueil(t("accueil.bienvenue" if self.config_pc is None else "accueil.analyse"), t("accueil.phrase"))
        self.barre_analyse = Barre(c, largeur=360)
        self.barre_analyse.pack()
        self.etape = Texte(c, t("etat.preparation"), 13, couleur="doux")
        self.etape.pack(pady=(px(12), px(24)))
        b = Bouton(c, t("accueil.passer"), lambda: (self.passer.set(), b.activer(False)), hauteur=36, largeur=110)
        b.pack()

        def travail():
            with self.etude, self.calcul:  # laisse finir l'aperçu et l'étude en cours : ils fausseraient les mesures
                r = materiel.analyser(lambda e, p: self.messages.put(("etape", e, p)), self.passer)
            self.messages.put(("analyse", r))
        self._lancer(travail)

    def _proposer_analyse(self):
        c = self._accueil(t("accueil.change"), t("accueil.change_phrase"))

        def plus_tard():
            self.config_pc["signature"] = materiel.signature(materiel.relever())
            materiel.enregistrer(self.config_pc)
            self._fermer_accueil()
        q = Cadre(c)
        q.pack()
        Bouton(q, t("pc.refaire"), self._analyser, "principal", hauteur=42).pack(side="left", padx=px(6))
        Bouton(q, t("accueil.plus_tard"), plus_tard, hauteur=42).pack(side="left", padx=px(6))

    def _fin_analyse(self, r):
        self.analyse = False
        if self.fermeture.is_set():
            return
        rate = r["etat"] in ("passee", "echec")
        if self.config_pc and rate:  # garde l'analyse précédente, sans la redemander à chaque ouverture
            r = {**self.config_pc, "signature": r["signature"]}
        elif self.config_pc and self.config_pc["signature"] == r["signature"]:
            r["manuel"] = self.config_pc["manuel"]
        self.config_pc = r
        materiel.appliquer(r)
        materiel.enregistrer(r)
        self._remplir_pc()
        self._estimer_ia()
        self._prevoir(0)
        self._etudier()
        if rate:
            self._fermer_accueil()
            return
        c = self._accueil(t("accueil.pret"), f"{materiel.phrase(r)}\n{t('accueil.pret_aide')}")
        b = Bouton(c, t("accueil.commencer"), self._fermer_accueil, "principal", largeur=160, hauteur=44)
        b.pack()
        b.focus_set()

    # --- vidéos ---
    def parcourir(self):
        if not self.en_cours and not self.analyse:
            f = filedialog.askopenfilenames(title=t("principal.choisir_videos"), filetypes=[
                (t("principal.videos"), " ".join("*" + x for x in EXTENSIONS)), (t("principal.tous_fichiers"), "*.*")])
            if f:
                self.ajouter(f)

    def _choisir_sortie(self):
        d = filedialog.askdirectory(title=t("sortie.choisir"), initialdir=self.look["sortie"] or None, mustexist=True)
        if d:
            self._noter_sortie(str(Path(d)))

    def _noter_sortie(self, dossier):
        self.look["sortie"], self.bilan = dossier, False
        ecrire(commun.APPARENCE, self.look)
        self._montrer_sortie()
        self._montrer_etat()

    def _montrer_sortie(self):
        self.l_sortie.ecrire(f"{t('sortie.vers')} {self.look['sortie'] or t('sortie.a_cote')}")
        if self.look["sortie"]:
            self.b_origine.pack(side="right", padx=(px(6), 0), before=self.b_sortie)
        else:
            self.b_origine.pack_forget()

    def ajouter(self, chemins):
        erreurs, premier = [], len(self.videos)
        for c in chemins:
            try:
                self.videos.append(film.nouveau(c))
            except Exception as err:  # une vidéo abîmée ne doit pas bloquer les autres
                erreurs.append(expliquer(err))
        if self.ecran and len(self.videos) > premier:
            self._fermer_accueil()
        if len(self.videos) > premier:
            self._montrer(premier)
            self._etudier()
        if erreurs:
            messagebox.showerror("DVR Cleaner", "\n\n".join(erreurs))

    def _etudier(self):
        """Étudie les nouvelles vidéos l'une après l'autre, sans gêner un nettoyage ni l'analyse du PC."""
        def travail():
            with self.etude:
                for v in list(self.videos):
                    if self.en_cours or self.analyse:
                        return
                    if not v["vu"]:
                        try:
                            film.etudier(v, self.fermeture)
                        except Annule:
                            return
                        self.messages.put(("etudiee", v))
        self._lancer(travail)

    # --- partie gardée ---
    def _friser(self):
        v = self.courante
        self.lecture.debut, self.lecture.fin, self.lecture.maxi = v["debut"], v["fin"], v["infos"].duree
        self.temps.set(film.dedans(v, self.temps.get()))
        self.note.ecrire(film.note(v))
        if film.entiere(v):
            self.ligne_coupe.pack_forget()
        else:
            self.ligne_coupe.pack(side="bottom", fill="x", before=self.ligne_temps)
        self._montrer_etat()

    def _couper(self, bord, s):
        if self.courante and not self.en_cours:
            film.couper(self.courante, bord, s)
            self.bilan = False
            self.temps.set(self.courante[bord])
            self._friser()
            self._prevoir()

    def _tout_garder(self):
        if self.courante and not self.en_cours:
            film.tout_garder(self.courante)
            self.bilan = False
            self._friser()

    def _lister(self):
        if self.courante:
            i = self.courante["infos"]
            self.titre.ecrire(Path(i.chemin).stem)
            n = t("principal.rang", i=self.videos.index(self.courante) + 1, n=len(self.videos)) + " · " if len(self.videos) > 1 else ""
            self.sous_titre.ecrire(f"{n}{duree_lisible(i.duree)} · {i.largeur} × {i.hauteur}")
            self.ligne_sortie.pack(side="bottom", fill="x", pady=(px(4), 0), before=self.vue)
            self._montrer_sortie()
            self.ligne_temps.pack(side="bottom", fill="x", pady=(px(6), 0), before=self.vue)
            self.b_retirer.pack(side="right", padx=(0, px(8)), after=self.b_ajouter)
            self.b_retirer.activer(not self.en_cours)
        else:
            self.titre.ecrire("DVR Cleaner")
            self.sous_titre.ecrire(t("app.accroche"))
            self.ligne_temps.pack_forget()
            self.ligne_coupe.pack_forget()
            self.ligne_sortie.pack_forget()
            self.b_retirer.pack_forget()
        self._pastilles(True)
        self._montrer_etat()

    def _pastilles(self, refaire=False):
        """Une pastille par vidéo, seulement s'il y en a plusieurs ; des flèches quand tout ne tient pas."""
        l, n = self.page.winfo_width(), len(self.videos)
        if n < 2:
            self.bandeau.pack_forget()
            return
        place = max(1, (l - px(140)) // px(156)) if n * px(156) > l - px(50) else n
        if not refaire and place == self.nb_pastilles:
            return
        self.nb_pastilles, i = place, self.videos.index(self.courante)
        clavier = str(self.focus_get()).startswith(f"{self.bandeau}.")
        for w in self.bandeau.winfo_children():
            w.destroy()
        a = max(0, min(i - place // 2, n - place))
        boutons = [(ui.court(v["etat"] + Path(v["infos"].chemin).stem, police(13), px(118)), k)
                   for k, v in enumerate(self.videos)][a:a + place]
        if place < n:
            boutons = [("‹", max(0, i - 1)), *boutons, ("›", min(n - 1, i + 1))]
        for texte, k in boutons:
            actuel = k == i and texte not in "‹›"
            p = Bouton(self.bandeau, texte, lambda k=k: self._montrer(k), "principal" if actuel else "normal", hauteur=30)
            p.police = police(13)
            p.config(width=p._largeur())
            p.pack(side="left", padx=(0, px(6)))
            p.activer(texte not in "‹›" or k != i)
            if actuel and clavier:
                p.focus_set()
        self.bandeau.pack(fill="x", pady=(px(8), 0), before=self.vue)

    def _montrer(self, i):
        self.courante = self.videos[i]
        v = self.courante
        self.lecture.pas = max(0.5, v["infos"].duree / 60)
        self.temps.set(v["debut"] + (v["fin"] - v["debut"]) * 0.25)
        if self.auto:
            self._montrer_rendu()
        self.bilan = False
        self.vue.message = t("principal.apercu_apres") if self.en_cours else ""
        self.vue.montrer(None)
        self._lister()
        self._friser()
        self._prevoir(0)

    def _retirer(self):
        if self.courante and not self.en_cours:
            i = self.videos.index(self.courante)
            self.videos.pop(i)
            self.courante, self.bilan = None, False
            self.vue.montrer(None)
            if self.videos:
                self._montrer(min(i, len(self.videos) - 1))
            else:
                self._lister()

    # --- état, en deux lignes ---
    def _montrer_etat(self, titre=None, detail=""):
        if titre is None and (self.en_cours or self.bilan):
            return
        if titre is None:
            self.b_go.ecrire(t("action.nettoyer"))
            if not self.videos:
                titre, detail = "", ""
            else:
                n, v = len(self.videos), self._vitesse()
                titre = t("etat.prete", n=n)
                images = sum(film.charge(x) for x in self.videos)
                detail = commun.environ(images / v if v else 0)
                rendu = "" if self.profil.get() else t("etat.personnalise")
                if self.auto and self.courante:
                    v = self.courante
                    rendu = t("rendu.auto_choisi", nom=t(f"rendu.{v['rendu']}")) if v["vu"] else t("rendu.auto_mesure")
                detail = " · ".join(filter(None, [rendu, detail]))
        self.etat.ecrire(titre)
        self.detail.ecrire(detail)
        self.b_go.activer(bool(self.videos))

    # --- aperçu ---
    @property
    def paire(self):
        return self.vue.paire

    def _prevoir(self, delai=180):
        if self.courante:
            self.instant.config(text=f"{duree_lisible(self.temps.get())} / {duree_lisible(self.courante['infos'].duree)}")
        if self.minuterie:
            self.after_cancel(self.minuterie)
        self.minuterie = self.after(delai, self._calculer)

    def _calculer(self):
        self.minuterie = None
        if not self.courante or self.en_cours or self.analyse or self.fermeture.is_set():
            return
        self.demande += 1
        num, video, r, ou = self.demande, self.courante, film.reglages(self.courante, self.reglages()), self.temps.get()

        def travail():
            with self.calcul:
                if num != self.demande:
                    return  # une demande plus récente attend déjà
                try:
                    infos = video["infos"]
                    if r.recadrer and video["zone"] is None:
                        video["zone"] = moteur.detecter_zone(infos)
                    zone = video["zone"] if r.recadrer else (0, 0, infos.largeur, infos.hauteur)
                    a, b, avis = moteur.apercu(infos, zone, r, ou, self.fermeture)
                    self.messages.put(("apercu", num, (Image.fromarray(a), Image.fromarray(b)), avis))
                except Exception as err:
                    self.messages.put(("erreur_apercu", num, expliquer(err)))
        self._lancer(travail)

    def _lancer(self, tache, *args):
        self.fils = [f for f in self.fils if f.is_alive()]
        self.fils.append(threading.Thread(target=tache, args=args, daemon=True))
        self.fils[-1].start()

    # --- nettoyage ---
    def _go(self):
        if self.en_cours:
            if time.time() - self.lance < 0.7:  # double-clic sur « Nettoyer »
                return
            self.arret.set()
            self.b_go.ecrire(t("etat.arret"))
            self.b_go.activer(False)
            return
        if self.dernier and self.bilan and self.reussi:
            subprocess.Popen(["explorer", "/select,", self.dernier])
            return
        if self.look["sortie"] and not moteur.peut_ecrire(self.look["sortie"]):
            messagebox.showerror("DVR Cleaner", t("erreur.dossier", dossier=self.look["sortie"]))
            return
        self.r, self.lance, self.bilan = self.reglages(), time.time(), False
        self._memoriser()
        self._occuper(True)
        self.demande += 1  # annule l'aperçu en attente
        self.arret.clear()
        for v in self.videos:
            v["etat"] = ""
        self._lister()
        self._montrer_etat(t("etat.nettoyage", p=0), t("etat.preparation"))
        self._lancer(self._travailler, list(self.videos), self.r)

    def _occuper(self, oui):
        self.en_cours = oui
        for b in (self.b_ajouter, self.segments, self.b_analyse, self.b_tout, self.b_sortie, self.b_origine, self.lecture, *(q.winfo_children()[0] for q in self.choix_pc.winfo_children())):
            b.activer(not oui)
        self.b_go.ecrire(t("action.arreter" if oui else "action.nettoyer"))
        self.b_go.genre = "normal" if oui else "principal"
        self.b_go.activer(True)
        self.barre.regler(0)
        if oui:
            self.barre.pack(side="top", fill="x", pady=(0, px(10)), before=self.bas.pack_slaves()[0])
        else:
            self.barre.pack_forget()

    def _travailler(self, lot, r):
        sorties, erreurs, avis, annule = [], [], "", False
        images = sum(film.charge(v) for v in lot)
        avant, depart = 0, time.time()
        for i, v in enumerate(lot):
            src = v["infos"].chemin
            rang, vu = t("etat.video_sur", i=i + 1, n=len(lot)) if len(lot) > 1 else "", [0.0, None]

            def progres(n, total):
                h = time.time()
                vu[1] = vu[1] or (h, n)
                if h - vu[0] > 0.2 or n == total:
                    vu[0] = h
                    fait = avant + film.charge(v) * n / total
                    vitesse = film.charge(v) / total * (n - vu[1][1]) / max(0.01, h - vu[1][0])
                    reste = reste_lisible((images - fait) / vitesse) if vitesse > 0 and h - vu[1][0] > 2 else ""
                    self.messages.put(("progres", fait / max(1, images), " · ".join(filter(None, [rang, reste]))))
            try:
                film.etudier(v, self.arret)
                dest = moteur.nom_sortie(src, self.look["sortie"])
                avis = film.nettoyer(v, dest, r, progres, self.arret)["avis"] or avis
                v["etat"] = "✓ "
                sorties.append(dest)
                if self.arret.is_set():  # demandé pendant la toute fin : le fichier est complet
                    break
            except Annule:
                annule = True
                break
            except Exception as err:
                traceback.print_exc()
                v["etat"] = "✗ "
                x = expliquer(err)
                erreurs.append(x if Path(src).name in x else f"{Path(src).name}\n{x}")
            avant += film.charge(v)
        self.messages.put(("fini", sorties, erreurs, avis, annule, time.time() - depart))

    def _fini(self, sorties, erreurs, avis, annule, duree):
        self._occuper(False)
        self._lister()
        if annule:
            self._montrer_etat(t("etat.arrete"), t("etat.arrete_detail"))
        elif sorties:
            self.dernier = sorties[-1]
            self._montrer_etat(t("etat.termine", n=len(sorties)),
                               avis or t("etat.termine_detail", nom=Path(self.dernier).name, temps=duree_lisible(duree)))
            self.b_go.ecrire(t("action.voir"))
        elif erreurs:
            self._montrer_etat(t("etat.impossible"), "")
        self.bilan, self.reussi = True, bool(sorties) and not annule
        self.vue.message = ""
        self._prevoir(0)  # la vidéo, l'instant ou un réglage a pu changer entre-temps
        self._etudier()
        if erreurs:
            messagebox.showerror("DVR Cleaner", "\n\n".join(erreurs))

    # --- messages des autres fils ---
    def _relever(self):
        try:
            while True:
                genre, *m = self.messages.get_nowait()
                if genre == "apercu" and m[0] == self.demande:
                    self.vue.montrer(m[1])
                    if self.vars["ia"].get():
                        self._estimer_ia(m[2])
                elif genre == "etudiee" and m[0] is self.courante and not self.en_cours:
                    if self.auto:
                        self._montrer_rendu()
                    self._friser()
                    self._prevoir(0)
                elif genre == "erreur_apercu" and m[0] == self.demande:
                    self.vue.message = m[1]
                    self.vue.montrer(None)
                elif genre == "progres" and self.en_cours:
                    self.barre.regler(m[0])
                    if not self.arret.is_set():
                        self._montrer_etat(t("etat.nettoyage", p=round(100 * m[0])), m[1])
                elif genre == "ia":
                    self._estimer_ia(m[0])
                elif genre == "fini":
                    self._fini(*m)
                elif genre == "etape" and self.analyse:
                    self.barre_analyse.regler(m[1])
                    self.etape.config(text=t(f"accueil.etape_{e}" if (e := m[0].split(":")[0]) in ETAPES else "etat.preparation"))
                elif genre == "analyse":
                    self._fin_analyse(m[0])
                elif genre == "depot" and not self.en_cours and not self.analyse:
                    self.ajouter(m[0])
        except queue.Empty:
            pass
        finally:
            self.after(60, self._relever)

    # --- fermeture ---
    def _memoriser(self):
        ecrire(commun.MEMOIRE, asdict(self.reglages()))

    def fermer(self):
        if self.en_cours:
            if messagebox.askyesno("DVR Cleaner", t("etat.quitter")):
                self.arret.set()
                self.after(100, self._attendre_fin)
            return
        self._memoriser()
        self.fermeture.set()
        self.passer.set()
        self.withdraw()
        self._quitter(time.time() + 5)

    def _quitter(self, limite):
        """Laisse aux calculs le temps d'arrêter la carte et d'effacer leurs images temporaires."""
        if any(f.is_alive() for f in self.fils) and time.time() < limite:
            self.after(50, self._quitter, limite)
        else:
            self.depot.retirer()
            self.destroy()

    def _attendre_fin(self):
        if self.en_cours:
            self.after(100, self._attendre_fin)
        else:
            self.fermer()


def lancer_fenetre(videos):
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except (AttributeError, OSError):
        pass
    purger()
    Fenetre(videos).mainloop()
