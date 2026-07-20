FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1
WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# El modelo se descarga al CONSTRUIR la imagen, no al arrancar. Así el
# contenedor funciona sin internet y la primera petición no tarda minutos.
ARG WHISPER_MODEL=base
RUN python -c "from faster_whisper import WhisperModel; \
    WhisperModel('${WHISPER_MODEL}', device='cpu', compute_type='int8', download_root='/models')"

COPY app/ ./app/
COPY tests/ ./tests/

# Usuario sin privilegios: si alguien se escapa del contenedor, no sale como root.
RUN useradd -m app && mkdir -p /app/data && chown -R app /app /models
USER app

ENV MODEL_DIR=/models
EXPOSE 8000

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
