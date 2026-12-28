"""Démarre DVR Cleaner et affiche une vraie erreur si quelque chose manque."""
import sys
import traceback
from pathlib import Path


def erreur(e):
    try:
        with open(Path(__file__).with_name("journal.txt"), "a", encoding="utf-8") as f:
            # type et lignes de code seulement : le message peut citer un fichier de l'utilisateur
            f.write(f"startup: {type(e).__name__} "
                    + " < ".join(f"{Path(t.filename).name}:{t.lineno}" for t in traceback.extract_tb(e.__traceback__))
                    + "\n")
    except OSError:
        pass
    detail = f"{type(e).__name__}: {e}"
    if isinstance(e, ModuleNotFoundError) and e.name in ("cv2", "numba", "numpy", "PIL"):
        detail = f"py -3 -m pip install opencv-python numba pillow  ({e.name})"
    try:
        from textes import t
        texte = t("lanceur.echec", detail=detail)
    except Exception:  # dossier incomplet
        texte = f"DVR Cleaner could not start.\n\nExtract the whole folder again, then retry.\n\n{detail}"
    import ctypes
    ctypes.windll.user32.MessageBoxW(None, texte, "DVR Cleaner", 0x10)

if __name__ == "__main__":
    try:
        import dvr_cleaner
        code = dvr_cleaner.main()
    except Exception as e:
        erreur(e)
        code = 1
    sys.exit(code)
