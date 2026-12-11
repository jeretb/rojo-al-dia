# Rojo al Día

Noticiero vertical de Independiente con Python, Edge TTS y FFmpeg.

GitHub Actions ejecuta el bot diariamente a las 10:00 de Argentina (13:00 UTC).
Se pueden descargar el MP4, las noticias, el guion y SQLite desde Artifacts en cada ejecución.
La ejecución manual está disponible en Actions > Rojo al Día > Run workflow.

## Local
Instalar FFmpeg y Python 3.12. Desde la raíz:
```sh
python -m pip install -r python/requirements.txt
python python/script_generador.py --actualizar
```
Sin argumentos se usa la edición incluida. Con --actualizar se consultan las noticias de la web oficial.
