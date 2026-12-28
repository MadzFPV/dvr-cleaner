# DVRnish

[Français](README.md) · [English](README.en.md) · Español

**Gratis y de código abierto.** Limpia las grabaciones FPV analógicas (DVR): ruido, moiré, manchas de color e interferencias. Windows 10 y 11, 64 bits.

[![Vídeo de presentación](captures/video.jpg)](https://github.com/MadzFPV/dvrnish/releases/download/v1.1.0/DVRnish-presentation.mp4)

[Vídeo de presentación (1 min, en inglés, 91 MB)](https://github.com/MadzFPV/dvrnish/releases/download/v1.1.0/DVRnish-presentation.mp4). Música: «Beauty Flow», [Kevin MacLeod](https://incompetech.com), [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/), fragmento acortado.

![Pantalla principal](captures/principal_sombre.png)

- Vista previa antes/después con tu propio vídeo.
- Tres acabados: Ligero, Equilibrado, Muy liso. «Auto» elige uno según el ruido de cada vídeo. Lo demás está en «Ajustes avanzados».
- Los tramos sin señal del principio y del final se eliminan solos, y dos tiradores permiten elegir la parte que conservas.
- La primera vez, la herramienta mide tu PC y elige los ajustes más rápidos.
- El vídeo original nunca se modifica: el resultado se guarda al lado, en la carpeta que elijas, o en `Vídeos\DVRnish` si la carpeta está protegida.
- Todo se queda en tu PC: la herramienta no envía vídeos ni datos.
- Francés, inglés y español. Tema claro, oscuro o automático.

Probado en Windows 11 con una tarjeta NVIDIA y un chip gráfico Intel. Aún no se ha probado con una tarjeta AMD o Intel Arc.

## Instalar

1. Descarga `DVRnish.zip` en la página «Releases» de este repositorio.
2. Descomprime toda la carpeta (no abras nada desde el zip).
3. Haz doble clic en `DVRnish.bat`.

**Aviso de Windows.** La herramienta no está firmada, así que Windows puede mostrar «Windows protegió su PC». Si has descargado el zip de este repositorio, haz clic en «Más información» y luego en «Ejecutar de todas formas».

Desde el primer inicio aparece en la carpeta un acceso directo `DVRnish` que se abre sin ventana negra. Para desinstalar, borra la carpeta.

## Informar de un problema

Abre un ticket en la pestaña «Issues» con: qué estabas haciendo, tu versión de Windows, tu procesador y tu tarjeta gráfica, y el tipo de DVR. Adjunta `journal.txt` (en la carpeta `app` de la versión zip). La herramienta quita los nombres y rutas de archivos, pero reléelo antes de enviarlo. Cualquiera puede ver un vídeo que adjuntes.

## Ejecutar desde el código

Necesitas Python 3.12 y [FFmpeg](https://ffmpeg.org/download.html) (`ffmpeg` y `ffprobe` en el PATH).

```powershell
py -3.12 -m pip install -r requirements.txt
py -3.12 lancer.py
```

«Escalado con IA» es opcional: pon `realesrgan-ncnn-vulkan.exe`, `vcomp140.dll` y la carpeta `models` de [Real-ESRGAN](https://github.com/xinntao/Real-ESRGAN/releases) en `upscale\realesrgan`. Sin ellos, la herramienta usa la ampliación clásica.

## Licencias

Código de DVRnish: [GPL v3](LICENSE). Componentes utilizados: [LICENCES-TIERS.md](LICENCES-TIERS.md).
