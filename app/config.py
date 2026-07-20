from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "sqlite:///./data/jobs.db"
    storage_dir: str = "./data/audio"

    max_upload_mb: int = 100
    allowed_extensions: str = "mp3,wav,m4a,ogg,flac,webm,mp4"

    # "faster_whisper" o "mock". El mock devuelve llamadas de ejemplo y se usa
    # en los tests para no cargar el modelo real.
    engine: str = "faster_whisper"
    whisper_model: str = "base"
    whisper_language: str = "es"
    model_dir: str = "./data/models"

    # Transcripciones simultáneas. Whisper consume mucha CPU y RAM, así que
    # conviene limitarlas: sin tope, 50 subidas a la vez tumban el proceso.
    max_workers: int = 2

    @property
    def extensions(self) -> set[str]:
        return {e.strip().lower() for e in self.allowed_extensions.split(",")}

    @property
    def max_upload_bytes(self) -> int:
        return self.max_upload_mb * 1024 * 1024


@lru_cache
def get_settings() -> Settings:
    return Settings()
