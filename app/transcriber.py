"""Transcripción de audio.

Hay dos implementaciones con los mismos métodos: la real (faster-whisper) y una
simulada. Se elige con la variable ENGINE. La simulada existe para que los tests
corran en segundos sin descargar el modelo, y sirve de plan B si la máquina
donde se hace la demo va lenta.
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class Result:
    text: str
    segments: list[dict] = field(default_factory=list)
    language: str | None = None
    duration: float | None = None


class WhisperTranscriber:
    """Usa faster-whisper, que corre los mismos pesos de Whisper sobre C++."""

    name = "faster_whisper"

    def __init__(self, model: str, language: str, model_dir: str, workers: int):
        self.model_name = model
        self.language = language or None
        self.model_dir = model_dir
        self.workers = workers
        self.model = None

    def load(self) -> None:
        """Carga el modelo. Se llama UNA vez al arrancar, no por petición."""
        from faster_whisper import WhisperModel

        self.model = WhisperModel(
            self.model_name,
            device="cpu",
            compute_type="int8",
            download_root=self.model_dir,
            # Debe coincidir con el número de hilos que transcriben a la vez.
            # Si se deja en 1, CTranslate2 serializa las llamadas por dentro y
            # la concurrencia no sirve de nada.
            num_workers=self.workers,
        )

    def transcribe(self, path: Path, on_progress: Callable[[float], None] | None = None) -> Result:
        if self.model is None:
            raise RuntimeError("El modelo no está cargado")

        # transcribe() devuelve un GENERADOR: aquí todavía no se transcribió
        # nada. El trabajo ocurre al iterar, y por eso podemos ir informando
        # el avance.
        segments, info = self.model.transcribe(
            str(path),
            language=self.language,
            beam_size=5,
            # Descarta los silencios. Además de ser más rápido, evita que
            # Whisper invente texto sobre los tramos sin voz.
            vad_filter=True,
        )

        total = info.duration or 0
        out, parts = [], []

        for seg in segments:
            texto = seg.text.strip()
            out.append({"start": round(seg.start, 2), "end": round(seg.end, 2), "text": texto})
            parts.append(texto)
            if on_progress and total:
                on_progress(min(seg.end / total, 0.99))

        if on_progress:
            on_progress(1.0)

        return Result(
            text=" ".join(parts).strip(),
            segments=out,
            language=info.language,
            duration=round(total, 2) if total else None,
        )


# Tres llamadas de ejemplo: un reclamo, una satisfactoria y una consulta.
# Están escritas así para que el analizador tenga algo real que analizar.
EJEMPLOS = [
    [
        (0.0, 5.0, "Buenos días, le habla Carolina de servicio al cliente."),
        (5.0, 11.5, "Llevo tres días sin internet y esto ya es el colmo."),
        (11.5, 17.0, "Entiendo su molestia señor, permítame verificar su línea."),
        (17.0, 24.0, "Es la tercera vez que llamo y nadie me soluciona nada, es pésimo."),
        (24.0, 31.0, "No quiero más promesas, quiero hablar con su supervisor."),
        (31.0, 38.0, "Si esto sigue así voy a cancelar el servicio."),
    ],
    [
        (0.0, 4.5, "Buenas tardes, ¿en qué le puedo colaborar?"),
        (4.5, 10.0, "Tenía una duda con un cobro de la factura de este mes."),
        (10.0, 16.0, "Claro que sí, con gusto le reviso. Corresponde al cambio de plan."),
        (16.0, 22.0, "Ah, ya recuerdo, disculpe. Muchas gracias por la aclaración."),
        (22.0, 27.0, "Con mucho gusto, que tenga un excelente día."),
    ],
    [
        (0.0, 4.0, "Buenos días, quería consultar los planes de datos."),
        (4.0, 11.0, "Manejamos tres: básico de cinco gigas, medio de quince e ilimitado."),
        (11.0, 16.0, "¿Cuánto vale el de quince gigas al mes?"),
        (16.0, 22.0, "Cuarenta y nueve mil novecientos pesos, con minutos ilimitados."),
        (22.0, 27.0, "Perfecto, lo pienso y les confirmo. Gracias."),
    ],
]


class MockTranscriber:
    """Devuelve llamadas de ejemplo sin cargar ningún modelo."""

    name = "mock"

    def __init__(self, language: str = "es"):
        self.model_name = "mock"
        self.language = language
        self.model = None
        self._n = 0

    def load(self) -> None:
        self.model = "listo"
        self._n = 0

    def transcribe(self, path: Path, on_progress: Callable[[float], None] | None = None) -> Result:
        # Se van rotando los ejemplos por turno. No se elige según el nombre del
        # archivo porque para cuando llega aquí ya se renombró al id del
        # trabajo, que es aleatorio: los tests saldrían distintos cada vez.
        segs = EJEMPLOS[self._n % len(EJEMPLOS)]
        self._n += 1

        out = []
        for i, (start, end, texto) in enumerate(segs, 1):
            out.append({"start": start, "end": end, "text": texto})
            if on_progress:
                on_progress(i / len(segs))

        return Result(
            text=" ".join(s["text"] for s in out),
            segments=out,
            language=self.language,
            duration=out[-1]["end"],
        )


def build_transcriber(settings):
    if settings.engine == "mock":
        return MockTranscriber(settings.whisper_language)
    return WhisperTranscriber(
        settings.whisper_model,
        settings.whisper_language,
        settings.model_dir,
        settings.max_workers,
    )
