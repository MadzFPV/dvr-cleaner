"""Une vidéo de la file : la partie à garder et le rendu choisi pour elle. Commun aux deux fenêtres et à la ligne de commande."""
from __future__ import annotations

import threading
from dataclasses import replace

import auto
import moteur
import plage
from commun import duree_lisible
from moteur import PROFILS, Annule, Reglages
from textes import t

MINI = 1.0  # secondes gardées au moins


def nouveau(chemin):
    infos = moteur.analyser(str(chemin))
    # coupe : "" pas encore décidée, "auto" passages sans signal retirés, "main" choix de la personne
    return dict(infos=infos, zone=None, etat="", debut=0.0, fin=infos.duree, coupe="", rendu="", vu=False, verrou=threading.Lock())


def etudier(v, arret=None):
    """Repère les passages sans signal et choisit le rendu, une seule fois. Un échec laisse la vidéo entière, en Équilibré."""
    with v["verrou"]:
        if v["vu"]:
            return
        infos = v["infos"]
        try:
            v["zone"] = v["zone"] or moteur.detecter_zone(infos)
            a, b = plage.chercher_vol(infos, v["zone"], arret)
            if not v["coupe"] and (a > 0 or b < infos.duree) and b - a >= MINI:
                v["debut"], v["fin"], v["coupe"] = a, b, "auto"
            # shortcut: le rendu n'est pas remesuré si la partie gardée change ensuite, à revoir s'il se trompe souvent
            v["rendu"] = auto.choisir(infos, v["zone"], v["debut"], v["fin"], arret)
        except Annule:
            raise
        except Exception as e:
            moteur.noter(f"{type(e).__name__}: {e}", infos.chemin, debut="video check")
        v["rendu"] = v["rendu"] or "equilibre"
        v["vu"] = True


def couper(v, bord, s):
    """Déplace le début ou la fin, sans jamais les croiser."""
    d = v["infos"].duree
    mini = min(MINI, d)
    if bord == "debut":
        v["debut"] = min(max(0.0, float(s)), v["fin"] - mini)
    else:
        v["fin"] = max(min(d, float(s)), v["debut"] + mini)
    v["coupe"] = "main"


def tout_garder(v):
    v["debut"], v["fin"], v["coupe"] = 0.0, v["infos"].duree, "main"


def entiere(v):
    return v["debut"] <= 0 and v["fin"] >= v["infos"].duree


def images(v):
    return v["infos"].images if entiere(v) else max(1, round((v["fin"] - v["debut"]) * v["infos"].ips_num))


def charge(v):
    """Travail à faire, en images de 720x480 : la taille de la vitesse mesurée par l'analyse du PC."""
    _, _, l, h = v["zone"] or (0, 0, v["infos"].largeur, v["infos"].hauteur)
    return images(v) * l * h / (720 * 480)


def dedans(v, s):
    """Instant le plus proche dont on peut montrer l'image, dans la partie gardée."""
    return max(v["debut"], min(float(s), v["fin"], max(0.0, v["infos"].duree - 0.3)))


def reglages(v, r: Reglages) -> Reglages:
    """Réglages à appliquer à cette vidéo : en Auto, ceux du rendu choisi pour elle."""
    return replace(r, **PROFILS[v["rendu"] or "equilibre"]) if r.auto else r


def nettoyer(v, sortie, r, progres=None, arret=None):
    partie = {} if entiere(v) else dict(debut=v["debut"], duree=v["fin"] - v["debut"])
    return moteur.traiter(v["infos"].chemin, sortie, reglages(v, r), progres, arret, **partie)


def _secondes(s):
    return f"{round(s)} s" if s < 59.5 else duree_lisible(round(s))


def note(v):
    """Une phrase sur ce qui est retiré ; vide quand tout est gardé."""
    if entiere(v):
        return ""
    a, b, gardee = v["debut"], v["infos"].duree - v["fin"], _secondes(v["fin"] - v["debut"])
    if v["coupe"] != "auto":
        return t("coupe.gardee", temps=gardee)
    if a > 0 and b > 0:
        return t("coupe.deux", debut=_secondes(a), fin=_secondes(b))
    return t("coupe.debut", temps=_secondes(a)) if a > 0 else t("coupe.fin", temps=_secondes(b))
