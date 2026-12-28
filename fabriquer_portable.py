"""Fabrique le dossier portable « DVR Cleaner » et son zip (Windows 10/11 64 bits).

    py -3 fabriquer_portable.py                    dossier et zip dans portable\\
    py -3 fabriquer_portable.py "<dossier neuf>"   dossier seul, sans zip

Embarque le Python, les bibliothèques et le ffmpeg de ce PC : rien n'est téléchargé
ni installé. Aucune vidéo, aucun réglage et aucun journal n'est copié.
"""
import compileall
import os
import py_compile
import shutil
import sys
import zipfile
from pathlib import Path

ICI = Path(__file__).parent
SORTIE = ICI / "portable"
RACINE = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else SORTIE / "DVR Cleaner"
CODE = ("lancer.py", "dvr_cleaner.py", "moteur.py", "ia.py", "materiel.py", "commun.py", "textes.py", "ecran.py",
        "fenetre.py", "identite.py", "interface.py", "composants.py", "film.py", "plage.py", "auto.py", "icone.ico")
PAQUETS = ("numpy", "numpy.libs", "cv2", "numba", "llvmlite", "llvmlite.libs", "PIL")
FICHES = ("numpy-", "opencv_python-", "numba-", "llvmlite-", "pillow-")
SANS = shutil.ignore_patterns("__pycache__", "*.pyc", "*.pdb", "tests", "test", "idlelib", "ensurepip", "turtledemo",
                              "lib2to3", "site-packages", "haarcascade*.xml", "direct_url.json", "RECORD", "INSTALLER", "*.data", "*.jar", "licences")

LANCEUR = """@echo off
rem Double-clic pour ouvrir, ou depose des videos sur ce fichier.
start "" "%~dp0python\\pythonw.exe" "%~dp0app\\lancer.py" %*
"""

LISEZMOI = """DVR Cleaner (Windows 10/11, 64 bits)
====================================

Nettoie les enregistrements FPV analogiques : bruit, taches de couleur, parasites.

1. Décompresse tout le dossier, par exemple sur le Bureau (ne lance rien depuis le zip).
2. Double-clique sur « DVR Cleaner.bat ».
3. Ajoute tes vidéos, compare avant/après, puis clique sur « Nettoyer ».
   Le résultat est créé à côté de la vidéo d'origine, qui n'est jamais modifiée.
   Si ce dossier est protégé (carte SD verrouillée), il va dans Vidéos\\DVR Cleaner.

Au premier lancement, compte jusqu'à une minute avant le premier aperçu.
Windows peut afficher un avertissement, car l'outil n'est pas signé.

Upscale IA : option facultative et lente. Elle demande une carte graphique compatible
Vulkan. Sans carte adaptée, l'outil garde l'agrandissement classique.

En cas de souci, regarde app\\journal.txt : il ne contient ni nom ni chemin de fichier.
Pour désinstaller, supprime le dossier.

Éditions « N » de Windows : installe d'abord le « Media Feature Pack » de Microsoft
(Paramètres, Fonctionnalités facultatives).

Licences des composants embarqués : dossier « licences ».
"""

NOTICE = """Composants embarqués dans DVR Cleaner
=====================================

Python : licence PSF (python.txt)
FFmpeg 9.1, version « full » de gyan.dev : GPL v3 (ffmpeg.txt)
    Code source : https://github.com/FFmpeg/FFmpeg/commit/74e4393595
    Compilation : https://www.gyan.dev/ffmpeg/builds/
    ffmpeg.exe et ffprobe.exe sont lancés comme programmes séparés et ne sont pas modifiés.
Real-ESRGAN, modèle realesr-animevideov3 : BSD 3 clauses (real-esrgan.txt)
Real-ESRGAN-ncnn-vulkan et realsr-ncnn-vulkan : MIT (real-esrgan-ncnn-vulkan.txt)
ncnn (Tencent) : BSD 3 clauses et composants tiers, https://github.com/Tencent/ncnn
pywebview, pythonnet et leurs modules, WebView2 de Microsoft : dossier « fenetre »
NumPy, OpenCV, Numba, llvmlite, Pillow : voir les dossiers du même nom
vcomp140.dll, msvcp140.dll, vcruntime140*.dll : composants redistribuables de Microsoft Visual C++
"""


def copier_ffmpeg():
    exe = Path(shutil.which("ffmpeg")).resolve()
    cible = RACINE / "app" / "ffmpeg"
    cible.mkdir(parents=True)
    for nom in ("ffmpeg.exe", "ffprobe.exe"):
        shutil.copy2(exe.with_name(nom), cible / nom)
    base = exe.parent.parent
    (RACINE / "licences" / "ffmpeg.txt").write_bytes(
        (base / "README.txt").read_bytes() + b"\r\n\r\n" + (base / "LICENSE").read_bytes())


def main():
    if len(sys.argv) > 1 and RACINE.exists():
        sys.exit(f"{RACINE} existe déjà : choisis un autre nom.")
    if RACINE.exists():
        shutil.rmtree(RACINE)
    base, py = Path(sys.base_prefix), RACINE / "python"
    py.mkdir(parents=True)
    (RACINE / "licences").mkdir()
    for f in ("python.exe", "pythonw.exe", "python3.dll", "python312.dll", "vcruntime140.dll", "vcruntime140_1.dll"):
        shutil.copy2(base / f, py / f)
    # demandée par numba ; absente des Windows sans « Visual C++ Redistributable »
    shutil.copy2(Path(os.environ["SystemRoot"]) / "System32" / "msvcp140.dll", py / "msvcp140.dll")
    shutil.copy2(base / "LICENSE.txt", RACINE / "licences" / "python.txt")
    for d in ("DLLs", "Lib", "tcl"):
        shutil.copytree(base / d, py / d, ignore=SANS)
    # ce fichier isole Python : ni registre, ni PYTHONPATH, ni modules de l'utilisateur
    (py / "python312._pth").write_text("Lib\nDLLs\nLib\\site-packages\n..\\app\n", encoding="ascii")
    site = base / "Lib" / "site-packages"
    for n in PAQUETS:
        if (site / n).exists():
            shutil.copytree(site / n, py / "Lib" / "site-packages" / n, ignore=SANS)
    for f in site.glob("*.dist-info"):
        if f.name.startswith(FICHES):
            shutil.copytree(f, RACINE / "licences" / f.name.split("-")[0], ignore=SANS)
            shutil.copytree(f, py / "Lib" / "site-packages" / f.name, ignore=SANS)

    app = RACINE / "app"
    app.mkdir()
    for f in CODE:
        shutil.copy2(ICI / f, app / f)
    for d in ("web", "langues", "modules"):
        shutil.copytree(ICI / d, app / d, ignore=SANS)
    shutil.copytree(ICI / "modules" / "licences", RACINE / "licences" / "fenetre")
    ia, cible = ICI / "upscale" / "realesrgan", app / "upscale" / "realesrgan"
    (cible / "models").mkdir(parents=True)
    for f in ("realesrgan-ncnn-vulkan.exe", "vcomp140.dll", "models/realesr-animevideov3-x2.bin",
              "models/realesr-animevideov3-x2.param"):
        shutil.copy2(ia / f, cible / f)
    for f in (ICI / "upscale" / "licences").glob("*.txt"):
        shutil.copy2(f, RACINE / "licences" / f.name)
    copier_ffmpeg()
    (RACINE / "licences" / "LISEZMOI.txt").write_text(NOTICE, encoding="utf-8-sig")
    (RACINE / "LISEZMOI.txt").write_text(LISEZMOI, encoding="utf-8-sig")
    shutil.copy2(ICI / "LICENSE", RACINE / "LICENSE.txt")
    (RACINE / "DVR Cleaner.bat").write_text(LANCEUR, encoding="ascii")

    # démarrage plus rapide ; stripdir retire de ces fichiers le chemin de ce PC
    compileall.compile_dir(py / "Lib", quiet=2, workers=0, stripdir=str(RACINE),
                           invalidation_mode=py_compile.PycInvalidationMode.UNCHECKED_HASH)

    fichiers = [f for f in RACINE.rglob("*") if f.is_file()]
    if len(sys.argv) > 1:
        return print(f"{len(fichiers)} fichiers, {sum(f.stat().st_size for f in fichiers) / 1e6:.0f} Mo : {RACINE}")
    archive = SORTIE / "DVR Cleaner.zip"
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for f in fichiers:
            z.write(f, f.relative_to(SORTIE))
    print(f"{len(fichiers)} fichiers, {sum(f.stat().st_size for f in fichiers) / 1e6:.0f} Mo, "
          f"zip {archive.stat().st_size / 1e6:.0f} Mo")


if __name__ == "__main__":
    main()
