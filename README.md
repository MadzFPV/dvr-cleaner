# DVRnish

Français · [English](README.en.md) · [Español](README.es.md)

**Gratuit et open source.** Nettoie les enregistrements FPV analogiques (DVR) : bruit, moirage, taches de couleur et parasites. Windows 10 et 11, 64 bits.

[![Vidéo de présentation](captures/video.jpg)](https://github.com/MadzFPV/dvrnish/releases/download/v1.1.0/DVRnish-presentation.mp4)

[Vidéo de présentation (1 min, en anglais, 91 Mo)](https://github.com/MadzFPV/dvrnish/releases/download/v1.1.0/DVRnish-presentation.mp4). Musique : « Beauty Flow », [Kevin MacLeod](https://incompetech.com), [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/), extrait raccourci.

![Écran principal](captures/principal_sombre.png)

- Aperçu avant/après sur ta propre vidéo.
- Trois rendus : Léger, Équilibré, Très lisse. « Auto » choisit entre les trois selon le bruit de chaque vidéo. Le reste est dans « Réglages avancés ».
- Les passages sans signal au début et à la fin sont retirés tout seuls, et deux poignées permettent de choisir la partie à garder.
- Au premier lancement, l'outil mesure ton PC et choisit les réglages les plus rapides.
- La vidéo d'origine n'est jamais modifiée : le résultat est créé à côté, dans le dossier de ton choix, ou dans `Vidéos\DVRnish` si le dossier est protégé.
- Tout se passe sur ton PC : l'outil n'envoie ni vidéo ni donnée.
- Français, anglais, espagnol. Thème clair, sombre ou automatique.

Essayé sous Windows 11 avec une carte NVIDIA et une puce Intel. Pas encore essayé avec une carte AMD ou Intel Arc.

## Installer

1. Télécharge `DVRnish.zip` dans la page « Releases » de ce dépôt.
2. Décompresse tout le dossier (ne lance rien depuis le zip).
3. Double-clique sur `DVRnish.bat`.

**Avertissement de Windows.** L'outil n'est pas signé : Windows peut afficher « Windows a protégé votre ordinateur ». Si tu as bien pris le zip dans ce dépôt, clique sur « Informations complémentaires », puis « Exécuter quand même ».

Dès le premier lancement, un raccourci `DVRnish` sans fenêtre noire apparaît dans le dossier. Pour désinstaller, supprime le dossier.

## Signaler un problème

Ouvre un ticket dans l'onglet « Issues » avec : ce que tu faisais, ta version de Windows, ton processeur et ta carte graphique, le type de DVR. Joins `journal.txt` (dans le dossier `app` de la version zip). L'outil en retire les noms et chemins de fichiers, mais relis-le avant de l'envoyer. Une vidéo jointe est visible par tout le monde.

## Lancer depuis le code

Il faut Python 3.12 et [FFmpeg](https://ffmpeg.org/download.html) (`ffmpeg` et `ffprobe` dans le PATH).

```powershell
py -3.12 -m pip install -r requirements.txt
py -3.12 lancer.py
```

« Upscale IA » est facultatif : place `realesrgan-ncnn-vulkan.exe`, `vcomp140.dll` et le dossier `models` de [Real-ESRGAN](https://github.com/xinntao/Real-ESRGAN/releases) dans `upscale\realesrgan`. Sans eux, l'agrandissement classique prend le relais.

## Licences

Code de DVRnish : [GPL v3](LICENSE). Composants utilisés : [LICENCES-TIERS.md](LICENCES-TIERS.md).
