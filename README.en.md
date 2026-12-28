# DVR Cleaner

[Français](README.md) · English · [Español](README.es.md)

**Free and open source.** Cleans up analog FPV recordings (DVR): noise, moiré, colour blotches and glitches. Windows 10 and 11, 64-bit.

![Main screen](captures/principal_sombre.png)

- Before/after preview on your own video.
- Three looks: Light, Balanced, Extra smooth. "Auto" picks one from the noise in each video. Everything else is under "Advanced settings".
- Parts with no signal at the start and end are removed for you, and two handles let you choose what to keep.
- On first launch, the tool measures your PC and picks the fastest settings.
- Your original video is never changed: the result is saved next to it, in the folder you choose, or in `Videos\DVR Cleaner` if the folder is protected.
- Everything stays on your PC: the tool sends no video and no data.
- French, English, Spanish. Light, dark or automatic theme.

Tried on Windows 11 with an NVIDIA card and an Intel integrated GPU. Not yet tried with an AMD or Intel Arc card.

## Install

1. Download `DVR-Cleaner.zip` from this repository's "Releases" page.
2. Extract the whole folder (don't run anything from inside the zip).
3. Double-click `DVR Cleaner.bat`.

**Windows warning.** The tool isn't signed, so Windows may show "Windows protected your PC". If you got the zip from this repository, click "More info", then "Run anyway".

From the first launch, a `DVR Cleaner` shortcut that opens without a black window appears in the folder. To uninstall, delete the folder.

## Report a problem

Open a ticket in the "Issues" tab with: what you were doing, your Windows version, your processor and graphics card, and the type of DVR. Attach `journal.txt` (in the `app` folder of the zip version). The tool strips file names and paths from it, but read it through before sending. Anyone can see a video you attach.

## Run from source

You need Python 3.12 and [FFmpeg](https://ffmpeg.org/download.html) (`ffmpeg` and `ffprobe` in the PATH).

```powershell
py -3.12 -m pip install -r requirements.txt
py -3.12 lancer.py
```

"AI upscale" is optional: put `realesrgan-ncnn-vulkan.exe`, `vcomp140.dll` and the `models` folder from [Real-ESRGAN](https://github.com/xinntao/Real-ESRGAN/releases) in `upscale\realesrgan`. Without them, the tool uses standard upscaling.

## Licences

DVR Cleaner code: [GPL v3](LICENSE). Components used: [LICENCES-TIERS.md](LICENCES-TIERS.md).
