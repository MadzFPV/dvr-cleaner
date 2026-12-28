"""Choix automatique du profil de nettoyage, d'après quelques passages très courts."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

import cv2
import numpy as np

import moteur

PASSAGES = 12


def _trois_images(infos, zone, instant, arret):
    """Trois images qui se suivent, sans les répétitions (après un saut, un .TS redonne d'abord la même)."""
    images = []
    with closing(moteur.lire_images(infos, zone, instant, 60, arret)) as lecture:
        for yuv in lecture:
            if not images or cv2.absdiff(yuv[0], images[-1][0]).mean() > 0.3:
                images.append(yuv)
                if len(images) == 3:
                    break
    return images


def _sans_signal(c: moteur.Image, avant: moteur.Image):
    """Écran uni, ou neige : des points partout et rien de commun avec l'image d'avant."""
    p, q = (cv2.blur(x.petit[0], (5, 5)) for x in (c, avant))
    if np.subtract(*np.percentile(p, (95, 5))) < 12:
        return True
    return c.abime > 0.3 and np.corrcoef(p.ravel(), q.ravel())[0, 1] < 0.5


def _mesurer(infos, zone, instant, arret):
    """(bruit, couleur, détail, mouvement) d'un passage, ou None s'il ne montre rien d'utile."""
    images = _trois_images(infos, zone, instant, arret)
    if len(images) < 3:
        return None
    avant, c, apres = map(moteur.Image, images)
    if _sans_signal(c, avant):
        return None
    h, w = c.y.shape
    g, gc = moteur._grille(h, w), moteur._grille(h // 2, w // 2)
    pentes = cv2.magnitude(cv2.Sobel(c.doux, cv2.CV_32F, 1, 0), cv2.Sobel(c.doux, cv2.CV_32F, 0, 1))
    plat = pentes <= np.percentile(pentes, 40)  # le bruit se lit sur les surfaces, pas sur les contours
    fin = lambda p: p - cv2.GaussianBlur(p, (0, 0), 2)
    bruits, couleurs, commun = [], [], 0
    for o in (avant, apres):
        f = moteur._flux(c, o)
        fc = cv2.resize(f, (w // 2, h // 2), interpolation=cv2.INTER_AREA) * 0.5
        y = cv2.remap(o.y, g + f, None, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
        u, v = (cv2.remap(p, gc + fc, None, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE) for p in (o.u, o.v))
        bruits.append(np.median(moteur._boite(cv2.absdiff(y, c.y), 2)[plat]))
        couleurs.append(np.median(moteur._boite(cv2.absdiff(u, c.u) + cv2.absdiff(v, c.v), 2)))
        commun = commun + fin(y) * fin(c.y) / 2
    # le bruit change d'une image à l'autre, pas les vrais détails : seuls eux restent dans ce produit
    detail = np.median(np.sqrt(np.maximum(moteur._boite(commun, 3), 0)))
    return min(bruits), min(couleurs), detail, np.percentile(np.abs(f[::8, ::8]), 90)


def mesurer(infos, zone, debut, fin, arret=None):
    """Médianes des passages lisibles, ou None."""
    instants = [moteur._arrondir_debut(debut + (fin - debut) * (i + 0.5) / PASSAGES) for i in range(PASSAGES)]
    with ThreadPoolExecutor(4) as pool:
        vus = list(pool.map(lambda t: _mesurer(infos, zone, t, arret), instants))
    if arret and arret.is_set():
        raise moteur.Annule
    vus = [v for v in vus if v]
    return np.median(vus, 0) if vus else None


def choisir(infos, zone, debut, fin, arret=None):
    """« leger », « equilibre » ou « lisse » ; « equilibre » dans le doute."""
    try:
        mesures = mesurer(infos, zone, debut, fin, arret)
    except (moteur.Erreur, OSError, ValueError, cv2.error):
        return "equilibre"
    if mesures is None:
        return "equilibre"
    # seuils réglés à l'œil sur neuf vidéos (EV800DM, DJI, boîtier 60 i/s)
    bruit, couleur, detail, mouvement = mesures
    if bruit < 1.3 and couleur < 2.2:
        return "leger"
    if bruit > 1.5 and couleur > 3.5 and detail < 1.3 and mouvement < 15:
        return "lisse"  # bruité, sans feuillage ni gravier à gommer
    return "equilibre"
