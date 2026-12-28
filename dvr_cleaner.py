"""DVR Cleaner : nettoie les enregistrements FPV analogiques.

Fenêtre :          py dvr_cleaner.py [vidéos...]
Ligne de commande : py dvr_cleaner.py --cli [--profil lisse] vidéos...
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

import commun
import film
import materiel
import moteur
from ia import purger
from moteur import PROFILS, Reglages
from textes import t


def lancer_fenetre(videos):
    purger()
    import fenetre
    import identite
    try:
        identite.raccourci()
    except OSError:
        pass
    if not fenetre.lancer(videos):  # ni Chrome ni Edge : fenêtre simple, sans fond animé
        import interface
        interface.lancer_fenetre(videos)


# --------------------------------------------------------------------------
def lancer_cli(a):
    commun.lire_apparence()
    materiel.charger()
    r = Reglages(**PROFILS.get(a.profil, {}), auto=a.profil == "auto", hauteur=a.hauteur, codec=a.codec,
                 ia=a.ia, dose_ia=a.dose_ia)
    echec = False
    for v in a.videos:
        t0 = time.time()

        def progres(n, total):
            if n % 30 == 0 or n == total:
                print(f"\r{Path(v).name} : {100 * n // total:3d} %  {n / (time.time() - t0):.0f} images/s   ",
                      end="", flush=True)
        try:
            dest = moteur.nom_sortie(v, a.sortie)
            x = film.nouveau(v)
            x["debut"], x["fin"] = max(0.0, a.debut), min(x["fin"], a.debut + (a.duree or x["fin"]))
            if r.auto or a.decoupe_auto:
                x["coupe"] = "" if a.decoupe_auto and film.entiere(x) else "main"
                film.etudier(x)
                print("  ".join(filter(None, [t("rendu.auto_choisi", nom=t(f"rendu.{x['rendu']}")) if r.auto else "", film.note(x)])))
            infos = film.nettoyer(x, dest, r, progres)
            print(f"\n  -> {dest}")
            if infos["avis"]:
                print(f"  {infos['avis']}")
        except RuntimeError as err:
            echec = True
            print(f"\nErreur : {err}", file=sys.stderr)
    return 1 if echec else 0


def main():
    p = argparse.ArgumentParser(description="Nettoie les enregistrements FPV analogiques.")
    p.add_argument("videos", nargs="*")
    p.add_argument("--cli", action="store_true", help="sans fenêtre")
    p.add_argument("--profil", choices=["auto", *PROFILS], default="equilibre")
    p.add_argument("--hauteur", type=int, default=1080, help="0 = taille d'origine")
    p.add_argument("--codec", choices=["h264", "hevc"], default="h264")
    p.add_argument("--ia", action="store_true", help="agrandissement par IA")
    p.add_argument("--dose-ia", type=float, default=60, help="0 à 100")
    p.add_argument("--decoupe-auto", action="store_true", help="retire les passages sans signal au début et à la fin")
    p.add_argument("--sortie", help="dossier de sortie (par défaut : à côté de la vidéo)")
    p.add_argument("--debut", type=float, default=0.0, help="en secondes")
    p.add_argument("--duree", type=float, help="en secondes")
    a = p.parse_args()
    if a.cli:
        if not a.videos:
            p.error("indique au moins une vidéo")
        return lancer_cli(a)
    lancer_fenetre(a.videos)
    return 0


if __name__ == "__main__":
    sys.exit(main())
