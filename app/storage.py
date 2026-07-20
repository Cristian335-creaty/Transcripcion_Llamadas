"""Guardado y validación del audio que llega por la API."""

import hashlib
import re
from datetime import UTC, datetime
from pathlib import Path

from fastapi import HTTPException, UploadFile

# Primeros bytes de cada formato. Validar solo por la extensión no sirve:
# renombrar un .exe a .mp3 toma un segundo. Los bytes no se pueden falsear
# tan fácil.
FIRMAS = {
    b"RIFF": "wav",       # los bytes 8-12 deben decir WAVE
    b"ID3": "mp3",
    b"fLaC": "flac",
    b"OggS": "ogg",
    b"\x1a\x45\xdf\xa3": "webm",
}

NOMBRE_SEGURO = re.compile(r"[^A-Za-z0-9._-]")


def detectar_formato(cabecera: bytes) -> str | None:
    if cabecera[:4] == b"RIFF" and cabecera[8:12] == b"WAVE":
        return "wav"
    if cabecera[4:8] == b"ftyp":          # mp4 / m4a: la firma va en el byte 4
        return "mp4"
    if cabecera[:3] == b"ID3":
        return "mp3"
    if cabecera[0:1] == b"\xff" and (cabecera[1] & 0xE0) == 0xE0:   # mp3 sin ID3
        return "mp3"
    for firma, formato in FIRMAS.items():
        if cabecera.startswith(firma):
            return formato
    return None


def limpiar_nombre(nombre: str | None) -> str:
    """Quita rutas y caracteres raros del nombre que envió el cliente."""
    if not nombre:
        return "audio"
    # Path(...).name descarta cualquier "../": es la defensa contra que alguien
    # intente escribir fuera de la carpeta de audios.
    return NOMBRE_SEGURO.sub("_", Path(nombre).name) or "audio"


def guardar_audio(upload: UploadFile, job_id: str, settings) -> tuple[Path, str, str]:
    """Guarda el audio por bloques y devuelve (ruta, hash, nombre).

    Se procesa en trozos de 64 KB en vez de leer el archivo entero: con un
    límite de 100 MB y varias subidas a la vez, cargarlo completo en memoria
    sería más de un giga de RAM.
    """
    nombre = limpiar_nombre(upload.filename)
    extension = Path(nombre).suffix.lower().lstrip(".")

    if extension not in settings.extensions:
        raise HTTPException(
            415,
            f"Formato '{extension}' no permitido. Se aceptan: "
            f"{', '.join(sorted(settings.extensions))}",
        )

    carpeta = Path(settings.storage_dir) / datetime.now(UTC).strftime("%Y-%m-%d")
    carpeta.mkdir(parents=True, exist_ok=True)
    destino = carpeta / f"{job_id}.{extension}"

    sha = hashlib.sha256()
    total = 0
    cabecera = b""

    try:
        with destino.open("wb") as f:
            while chunk := upload.file.read(64 * 1024):
                if len(cabecera) < 16:
                    cabecera += chunk[:16]
                    if len(cabecera) >= 16 and detectar_formato(cabecera) is None:
                        raise HTTPException(
                            415, f"El contenido de '{nombre}' no es un audio reconocible"
                        )

                total += len(chunk)
                if total > settings.max_upload_bytes:
                    # Se corta apenas se pasa del límite, sin llegar a guardar
                    # el archivo completo.
                    raise HTTPException(
                        413, f"El archivo supera los {settings.max_upload_mb} MB"
                    )

                f.write(chunk)
                sha.update(chunk)

        if total == 0:
            raise HTTPException(422, "El archivo está vacío")
    except Exception:
        destino.unlink(missing_ok=True)
        raise

    return destino, sha.hexdigest(), nombre
