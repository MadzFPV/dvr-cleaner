"""Boutons, interrupteurs, curseurs… dessinés avec Pillow : coins arrondis, thèmes clair et sombre, clavier."""
from __future__ import annotations

import tkinter as tk
import weakref
from tkinter import font as tkfont

from PIL import Image, ImageDraw, ImageTk

CLAIR = dict(fond="#f5f5f7", carte="#ffffff", creux="#e6e6eb", trait="#d5d5db", texte="#1d1d1f", doux="#63636a",
             accent="#0a64d8", survol="#0857be", sur_accent="#ffffff", bouton="#e6e6eb", bouton_survol="#dadae0",
             pouce="#ffffff", choisi="#ffffff", eteint="#8a8a92")
SOMBRE = dict(fond="#1a1a1c", carte="#262629", creux="#38383c", trait="#46464b", texte="#f5f5f7", doux="#a9a9b0",
              accent="#1f6fe5", survol="#3a82ee", sur_accent="#ffffff", bouton="#38383c", bouton_survol="#46464b",
              pouce="#ffffff", choisi="#636369", eteint="#7d7d85")
T = dict(CLAIR)     # couleurs en cours
ECH = [1.0]         # échelle de l'écran : 1 = 100 %
_images = weakref.WeakValueDictionary()  # partagées tant qu'un élément les affiche
_polices: dict = {}


def px(n):
    return max(1, round(n * ECH[0])) if n else 0


def police(taille=14, gras=False):
    """Police de Windows, en pixels pour suivre exactement l'échelle."""
    cle = (taille, gras, ECH[0])
    if cle not in _polices:
        noms = tkfont.families()
        choix = ("Segoe UI Variable Display Semib", "Segoe UI Semibold") if gras else ("Segoe UI Variable Text", "Segoe UI")
        _polices[cle] = tkfont.Font(family=next((n for n in choix if n in noms), "Segoe UI"), size=-px(taille))
    return _polices[cle]


def forme(l, h, r, couleur, fond, bord=None, epais=1):
    """Rectangle arrondi lissé."""
    cle = (l, h, r, couleur, fond, bord, epais)
    image = _images.get(cle)
    if image is None:
        k = 4 if l * h < 200_000 else 2
        im = Image.new("RGB", (l * k, h * k), fond)
        ImageDraw.Draw(im).rounded_rectangle((0, 0, l * k - 1, h * k - 1), min(r, h // 2, l // 2) * k, couleur, bord,
                                             epais * k if bord else 0)
        image = _images[cle] = ImageTk.PhotoImage(im.reduce(k))
    return image


def court(texte, police, largeur):
    """Raccourcit un texte trop large, avec « … »."""
    if police.measure(texte) <= largeur:
        return texte
    while texte and police.measure(texte + "…") > largeur:
        texte = texte[:-1]
    return texte.rstrip() + "…"


def melange(a, b, t):
    """Couleur entre a et b."""
    x, y = ([int(c[i:i + 2], 16) for i in (1, 3, 5)] for c in (a, b))
    return "#" + "".join(f"{round(p + (q - p) * t):02x}" for p, q in zip(x, y))


def redessiner(w):
    """Applique le thème à un élément et à tout ce qu'il contient."""
    if hasattr(w, "dessiner"):
        w.dessiner()
    for e in w.winfo_children():
        redessiner(e)


class Cadre(tk.Frame):
    def __init__(self, parent, fond="fond", **k):
        super().__init__(parent, **k)
        self.fond = fond
        self.dessiner()

    def dessiner(self):
        self.config(bg=T[self.fond])


class Texte(tk.Label):
    def __init__(self, parent, texte="", taille=14, gras=False, couleur="texte", fond="fond", **k):
        super().__init__(parent, text=texte, font=police(taille, gras), justify=k.pop("justify", "left"), bd=0, **k)
        self.fond, self.couleur = fond, couleur
        self.dessiner()

    def dessiner(self):
        self.config(bg=T[self.fond], fg=T[self.couleur])


class Ligne(Texte):
    """Texte sur une ligne, raccourci si la place manque. À placer avec fill="x", sinon mettre `libre`."""
    libre = False  # sa largeur dépend du texte : le raccourcir d'après elle tournerait en rond

    def __init__(self, parent, texte="", taille=14, gras=False, couleur="texte", fond="fond", **k):
        self.plein, self.police = texte, police(taille, gras)
        super().__init__(parent, texte, taille, gras, couleur, fond, anchor="w", **k)
        self.bind("<Configure>", lambda _: self.ecrire(self.plein))

    def ecrire(self, texte):
        self.plein, l = texte, self.winfo_width()
        self.config(text=court(texte, self.police, l - 2) if l > 1 and not self.libre else texte)


class Toile(tk.Canvas):
    """Garde ses images en vie tant qu'elles sont affichées."""
    images = ()

    def vider(self):
        self.anciennes, self.images = self.images, []  # les anciennes resservent souvent au dessin suivant
        self.delete("all")

    def poser(self, x, y, image, anchor="nw"):
        self.images.append(image)
        self.create_image(x, y, image=image, anchor=anchor)


class Dessin(Toile):
    """Base des éléments cliquables : survol, clavier et contour quand on y arrive avec Tab."""

    def __init__(self, parent, l, h, fond="fond"):
        super().__init__(parent, width=l, height=h, highlightthickness=0, bd=0, takefocus=1)
        self.fond, self.survole, self.contour, self._souris, self.actif = fond, False, False, False, True
        self.bind("<Enter>", lambda _: self._etat(True))
        self.bind("<Leave>", lambda _: self._etat(False))
        self.bind("<FocusIn>", self._entre)
        self.bind("<FocusOut>", self._sort)
        self.bind("<Configure>", lambda _: self.dessiner())

    def _etat(self, x):
        self.survole = x
        self.dessiner()

    def _entre(self, _):
        self.contour, self._souris = not self._souris, False
        self.dessiner()

    def _sort(self, _):
        self.contour = False
        self.dessiner()

    def prendre(self):
        """Focus venu de la souris : pas de contour."""
        if self.focus_get() is not self:
            self._souris = True
            self.focus_set()

    def activer(self, oui):
        self.actif = oui
        self.config(takefocus=int(oui))
        self.dessiner()

    def taille(self):
        l, h = self.winfo_width(), self.winfo_height()
        return (l, h) if l > 1 else (self.winfo_reqwidth(), self.winfo_reqheight())

    def dessiner(self):
        self.config(bg=T[self.fond])
        self.vider()
        self.peindre(*self.taille())


class Bouton(Dessin):
    """genre : « principal », « normal » ou « choix » (avec une flèche)."""

    def __init__(self, parent, texte, action, genre="normal", fond="fond", largeur=0, hauteur=34):
        self.texte, self.action, self.genre, self.mini = texte, action, genre, largeur
        self.police = police(15 if genre == "principal" else 13, genre == "principal")
        super().__init__(parent, self._largeur(), px(hauteur), fond)
        self.bind("<Button-1>", lambda _: self.prendre())
        self.bind("<ButtonRelease-1>", self._relache)
        for t in ("<Return>", "<space>"):
            self.bind(t, lambda _: self._agir())

    def _largeur(self):
        return max(px(self.mini), self.police.measure(self.texte) + px(48 if self.genre == "choix" else 32))

    def ecrire(self, texte):
        if texte != self.texte:
            self.texte = texte
            self.config(width=self._largeur())
            self.dessiner()

    def _relache(self, ev):
        if 0 <= ev.x <= self.winfo_width() and 0 <= ev.y <= self.winfo_height():
            self._agir()

    def _agir(self):
        if self.actif:
            self.action()

    def peindre(self, l, h):
        principal = self.genre == "principal"
        c = T["survol" if self.survole else "accent"] if principal else T["bouton_survol" if self.survole else "bouton"]
        encre = T["sur_accent" if principal else "texte"]
        if not self.actif:
            c, encre = T["creux"], T["eteint"]
        self.poser(0, 0, forme(l, h, px(10), c, T[self.fond], T["texte"] if self.contour else None, px(2)))
        if self.genre == "choix":
            self.create_text(px(12), h // 2, text=self.texte, anchor="w", font=self.police, fill=encre)
            x, y, d = l - px(17), h // 2, px(4)
            self.create_line(x - d, y - d // 2, x, y + d // 2, x + d, y - d // 2, fill=T["doux"], width=px(1.6))
        else:
            self.create_text(l // 2, h // 2, text=self.texte, font=self.police, fill=encre)


class Choix(Bouton):
    """Menu déroulant : options = {texte: valeur}, var contient le texte."""

    def __init__(self, parent, var, options, action, fond="carte", largeur=150):
        self.var, self.options, self.suite = var, options, action
        super().__init__(parent, var.get(), self.ouvrir, "choix", fond, largeur, 30)
        var.trace_add("write", lambda *_: self.ecrire(var.get()))
        self.bind("<Down>", lambda _: self.ouvrir())

    def ouvrir(self):
        m = tk.Menu(self, tearoff=0, font=police(13), bg=T["carte"], fg=T["texte"], activebackground=T["accent"],
                    activeforeground=T["sur_accent"], bd=0)
        for x in self.options:
            m.add_command(label=("✓  " if x == self.var.get() else "     ") + x, command=lambda x=x: self._prendre(x))
        m.tk_popup(self.winfo_rootx(), self.winfo_rooty() + self.winfo_height())
        m.grab_release()

    def _prendre(self, x):
        self.var.set(x)
        self.suite()


class Interrupteur(Dessin):
    def __init__(self, parent, var, action, fond="carte"):
        self.var, self.action, self.pos = var, action, float(var.get())
        super().__init__(parent, px(42), px(26), fond)
        var.trace_add("write", lambda *_: self._glisser())
        self.bind("<Button-1>", lambda _: (self.prendre(), self._basculer()))
        for t in ("<Return>", "<space>"):
            self.bind(t, lambda _: self._basculer())

    def _basculer(self):
        if self.actif:
            self.var.set(not self.var.get())
            self.action()

    def _glisser(self):
        but = float(self.var.get())
        if abs(self.pos - but) < 0.05:
            self.pos = but
        else:
            self.pos += 0.34 if but > self.pos else -0.34
            self.pos = min(1.0, max(0.0, self.pos))
            self.after(16, self._glisser)
        self.dessiner()

    def peindre(self, l, h):
        c = melange(T["eteint"], T["accent"], self.pos)
        self.poser(0, 0, forme(l, h, h // 2, c, T[self.fond], T["texte"] if self.contour else None, px(2)))
        m, d = px(3), h - 2 * px(3)
        self.poser(m + round((l - 2 * m - d) * self.pos), m, forme(d, d, d // 2, T["pouce"], c))


class Curseur(Dessin):
    def __init__(self, parent, var, mini, maxi, action, fond="carte", largeur=200, pas=0):
        self.var, self.mini, self.maxi, self.action, self.pas = var, mini, maxi, action, pas or (maxi - mini) / 20
        super().__init__(parent, px(largeur), px(24), fond)
        var.trace_add("write", lambda *_: self.dessiner())
        self.bind("<Button-1>", lambda ev: (self.prendre(), self._aller(ev.x)))
        self.bind("<B1-Motion>", lambda ev: self._aller(ev.x))
        for t, s in (("<Left>", -1), ("<Down>", -1), ("<Right>", 1), ("<Up>", 1)):
            self.bind(t, lambda _, s=s: self._poser(self.var.get() + s * self.pas))

    def _aller(self, x):
        b = px(11)
        self._poser(self.mini + (self.maxi - self.mini) * (x - b) / max(1, self.winfo_width() - 2 * b))

    def _poser(self, v):
        if self.actif:
            self.var.set(min(self.maxi, max(self.mini, v)))
            self.action()

    def peindre(self, l, h):
        t = min(1.0, max(0.0, (self.var.get() - self.mini) / max(1e-6, self.maxi - self.mini)))
        b, e, d = px(11), px(4), px(18)
        x = b + round((l - 2 * b) * t)
        self.poser(b, h // 2, forme(max(2, l - 2 * b), e, e, T["trait"], T[self.fond]), "w")
        if x - b > 2:
            self.poser(b, h // 2, forme(x - b, e, e, T["accent"], T[self.fond]), "w")
        self.poser(x, h // 2, forme(d, d, d // 2, T["pouce"], T[self.fond],
                                    T["accent" if self.contour or self.survole else "eteint"],
                                    px(3 if self.contour else 1)), "center")


class Frise(Curseur):
    """Curseur de temps entre deux poignées : la partie gardée. `couper(bord, secondes)` reçoit leurs déplacements."""

    def __init__(self, parent, var, action, couper, fond="fond"):
        self.debut, self.fin, self.couper, self.prise = 0.0, 1.0, couper, ""
        super().__init__(parent, var, 0, 1, action, fond)
        self.bind("<Button-1>", lambda ev: (self.prendre(), self._saisir(ev.x)))
        self.bind("<B1-Motion>", lambda ev: self._tirer(ev.x))
        for touche, bord, s in (("<Shift-Left>", "debut", -1), ("<Shift-Right>", "debut", 1),
                                ("<Control-Left>", "fin", -1), ("<Control-Right>", "fin", 1)):
            self.bind(touche, lambda _, b=bord, s=s: self._couper(b, getattr(self, b) + s * 0.5) or "break")

    def _x(self, s):
        m = px(24)
        return m + (self.taille()[0] - 2 * m) * s / max(1e-6, self.maxi)

    def _s(self, x):
        m = px(24)
        return self.maxi * (x - m) / max(1, self.taille()[0] - 2 * m)

    def _couper(self, bord, s):
        if self.actif:
            self.couper(bord, s)

    def _saisir(self, x):
        self.prise = "debut" if x < self._x(self.debut) - px(8) else "fin" if x > self._x(self.fin) + px(8) else ""
        if self.prise and abs(x - self._x(getattr(self, self.prise)) - (-px(15) if self.prise == "debut" else px(15))) > px(12):
            self.prise = "rien"  # clic loin d'une poignée, hors de la partie gardée
        self._tirer(x)

    def _tirer(self, x):
        if self.prise in ("debut", "fin"):
            self._couper(self.prise, self._s(x + (px(15) if self.prise == "debut" else -px(15))))
        elif not self.prise:
            self._poser(min(self.fin, max(self.debut, self._s(x))))

    def _poser(self, v):
        super()._poser(min(self.fin, max(self.debut, v)))

    def peindre(self, l, h):
        e, d, a, b, x = px(4), px(18), self._x(self.debut), self._x(self.fin), self._x(self.var.get())
        self.poser(px(14), h // 2, forme(max(2, l - px(28)), e, e, T["trait"], T[self.fond]), "w")
        self.poser(round(a), h // 2, forme(max(2, round(b - a)), e, e, T["accent"], T[self.fond]), "w")
        for m, cote in ((a - px(10), "e"), (b + px(10), "w")):
            self.poser(round(m), h // 2, forme(px(10), px(22), px(4), T["accent"], T[self.fond]), cote)
        self.poser(round(x), h // 2, forme(d, d, d // 2, T["pouce"], T[self.fond],
                                           T["accent" if self.contour or self.survole else "eteint"],
                                           px(3 if self.contour else 1)), "center")


class Segments(Dessin):
    """Choix en une ligne ; aucun segment n'est allumé si la valeur est ailleurs (réglages à la main)."""

    def __init__(self, parent, var, options, action, fond="fond", largeur=330):
        self.var, self.options, self.action = var, options, action
        super().__init__(parent, px(largeur), px(38), fond)
        var.trace_add("write", lambda *_: self.dessiner())
        self.bind("<Button-1>", lambda ev: (self.prendre(), self._prendre(ev.x * len(options) // self.winfo_width())))
        self.bind("<Left>", lambda _: self._decaler(-1))
        self.bind("<Right>", lambda _: self._decaler(1))

    def _decaler(self, s):
        x = self.var.get()
        self._prendre(self.options.index(x) + s if x in self.options else 1)

    def _prendre(self, i):
        if self.actif and 0 <= i < len(self.options):
            self.var.set(self.options[i])
            self.action()

    def peindre(self, l, h):
        n, m = len(self.options), px(3)
        self.poser(0, 0, forme(l, h, px(11), T["creux"], T[self.fond], T["accent"] if self.contour else None, px(2)))
        for i, x in enumerate(self.options):
            a, b = l * i // n, l * (i + 1) // n
            choisi = x == self.var.get()
            if choisi:
                self.poser(a + m, m, forme(b - a - 2 * m, h - 2 * m, px(9), T["choisi"], T["creux"]))
            self.create_text((a + b) // 2, h // 2, text=x, font=police(13, choisi), fill=T["texte"])


class Barre(Toile):
    """Progression de 0 à 1."""

    def __init__(self, parent, fond="fond", largeur=200):
        super().__init__(parent, width=px(largeur), height=px(6), highlightthickness=0, bd=0)
        self.fond, self.part = fond, 0.0
        self.bind("<Configure>", lambda _: self.dessiner())

    def regler(self, part):
        self.part = min(1.0, max(0.0, part))
        self.dessiner()

    def dessiner(self):
        l, h = max(self.winfo_width(), 8), px(6)
        self.config(bg=T[self.fond])
        self.vider()
        self.poser(0, 0, forme(l, h, h, T["trait"], T[self.fond]))
        if self.part * l > 3:
            self.poser(0, 0, forme(round(self.part * l), h, h, T["accent"], T["trait"]))


class Defilant(Cadre):
    """Colonne qui défile à la molette, et suit le clavier."""

    def __init__(self, parent, fond="carte"):
        super().__init__(parent, fond)
        self.toile = tk.Canvas(self, highlightthickness=0, bd=0, takefocus=0, yscrollincrement=1)
        self.toile.pack(side="left", fill="both", expand=True)
        self.pouce = Toile(self, width=px(6), highlightthickness=0, bd=0)
        self.pouce.place(relx=1, x=-px(8), y=0, relheight=1)
        for t in ("<Button-1>", "<B1-Motion>"):
            self.pouce.bind(t, self._tirer)
        self.dedans = Cadre(self.toile, fond)
        self.fen = self.toile.create_window(0, 0, window=self.dedans, anchor="nw")
        self.toile.config(yscrollcommand=lambda a, b: self._pouce(float(a), float(b)))
        for w in (self.toile, self.dedans):
            w.bind("<Configure>", self._ajuster)
        self.toile.bind("<Map>", lambda _: self.winfo_toplevel().bind("<MouseWheel>", self._molette))
        self.dedans.bind_all("<FocusIn>", self._montrer, add="+")
        self.dessiner()

    def dessiner(self):
        super().dessiner()
        if hasattr(self, "toile"):
            self.toile.config(bg=T[self.fond])
            self.pouce.config(bg=T[self.fond])
            self._pouce(*self.toile.yview())

    def _ajuster(self, _=None):
        self.toile.itemconfig(self.fen, width=self.toile.winfo_width())
        self.toile.config(scrollregion=(0, 0, 1, max(self.dedans.winfo_reqheight(), self.toile.winfo_height())))

    def _pouce(self, a, b):
        self.pouce.vider()
        h = self.toile.winfo_height()
        if b - a < 0.999 and h > 10:
            self.pouce.poser(0, round(a * h), forme(px(6), max(px(24), round((b - a) * h)), px(3), T["eteint"],
                                                    T[self.fond]))

    def _tirer(self, ev):
        a, b = self.toile.yview()
        self.toile.yview_moveto(ev.y / max(1, self.pouce.winfo_height()) - (b - a) / 2)

    def _molette(self, ev):
        if self.toile.winfo_ismapped():
            self.toile.yview_scroll(round(-ev.delta / 120 * px(60)), "units")

    def _montrer(self, ev):
        """Garde visible l'élément atteint avec Tab."""
        w = ev.widget
        if not isinstance(w, tk.Misc) or not str(w).startswith(str(self.dedans) + "."):
            return
        y, h = w.winfo_rooty() - self.dedans.winfo_rooty(), self.dedans.winfo_height()
        a, b = (f * h for f in self.toile.yview())
        if y < a or y + w.winfo_height() > b:
            self.toile.yview_moveto(max(0, y - px(60)) / max(1, h))
