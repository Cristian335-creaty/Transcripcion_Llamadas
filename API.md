# Cómo enviar audio a la API

Guía para integrar otra aplicación con el transcriptor.

La documentación interactiva (Swagger) está en `http://localhost:8000/docs` con
el servicio corriendo.

---

## El flujo, en resumen

```
1. POST /transcriptions          → responde de inmediato con un id
2. GET  /transcriptions/{id}     → "processing", con el progreso
3. GET  /transcriptions/{id}     → "completed", con el texto
```

El paso 1 **no espera** a que se transcriba. Devuelve el id en milisegundos y el
audio se procesa aparte. El cliente pregunta cada tanto hasta que el estado sea
`completed` o `failed`.

---

## 1. Enviar el audio

```http
POST /transcriptions
Content-Type: multipart/form-data

file: <archivo binario>
```

**Formatos:** mp3, wav, m4a, ogg, flac, webm, mp4
**Tamaño máximo:** 100 MB (configurable con `MAX_UPLOAD_MB`)

Respuesta `202 Accepted`:

```json
{
  "id": "job_a3f2c1d8e9b40567",
  "status": "processing",
  "filename": "llamada.mp3",
  "duplicate": false
}
```

### Si el audio ya se había enviado antes

Se compara el contenido del archivo (SHA-256), no el nombre. Si es el mismo
audio, devuelve el trabajo anterior con `"duplicate": true` en vez de volver a
transcribirlo.

Para tu integración esto significa que **puedes reintentar un envío tras un
error de red sin miedo a duplicar el trabajo**.

---

## 2. Consultar el estado

```http
GET /transcriptions/{id}
```

Mientras procesa:

```json
{
  "id": "job_a3f2c1d8e9b40567",
  "status": "processing",
  "text": null,
  "progress": 0.45
}
```

La respuesta trae la cabecera `Retry-After: 3`, que indica cuántos segundos
conviene esperar antes de volver a preguntar. Respetarla evita saturar el
servicio.

Cuando termina:

```json
{
  "id": "job_a3f2c1d8e9b40567",
  "status": "completed",
  "text": "Buenos días, le habla Carolina del área de servicio al cliente...",
  "progress": 1.0,
  "audio_seconds": 45.04,
  "processing_seconds": 9.43,
  "real_time_factor": 0.209,
  "segments": [
    { "start": 0.0, "end": 5.0, "timestamp": "00:00", "text": "Buenos días..." },
    { "start": 31.0, "end": 38.0, "timestamp": "00:31", "text": "voy a cancelar el servicio." }
  ],
  "insights": {
    "tono": "negativo",
    "puntaje": -0.9,
    "riesgo": "alto",
    "senales_escalamiento": ["voy a cancelar", "su supervisor"],
    "productos": ["internet", "facturacion"],
    "palabras_clave": ["internet", "servicio", "factura"],
    "resumen": "Llamada de tono negativo con 2 señales de escalamiento (riesgo alto)."
  }
}
```

Si falla:

```json
{ "id": "...", "status": "failed", "text": null, "error": "descripción del problema" }
```

Los tres estados posibles son `processing`, `completed` y `failed`.

### Aligerar la respuesta

Si solo necesitas el texto y no los fragmentos con minutos:

```http
GET /transcriptions/{id}?segmentos=false
```

O directamente en texto plano, sin JSON:

```http
GET /transcriptions/{id}/text
```

---

## 3. Buscar dentro de las llamadas

```http
GET /transcriptions/search?q=cancelar
GET /transcriptions/search?tono=negativo
GET /transcriptions/search?q=factura&tono=negativo
```

Los dos filtros son opcionales y se combinan, pero hace falta al menos uno.
`tono` acepta `positivo`, `neutro` o `negativo`. La búsqueda por texto ignora
mayúsculas y tildes.

```json
{
  "termino": "cancelar",
  "tono": null,
  "llamadas": 1,
  "resultados": [
    {
      "id": "job_a3f2c1d8e9b40567",
      "filename": "llamada.mp3",
      "coincidencias": 2,
      "tono": "negativo",
      "riesgo": "alto",
      "resumen": "Llamada de tono negativo con 2 señales...",
      "momentos": [
        {
          "timestamp": "00:31",
          "start": 31.0,
          "fragmento": "quiero hablar con su supervisor porque voy a cancelar el servicio."
        }
      ]
    }
  ]
}
```

El campo `start` da el segundo exacto, así que un reproductor puede saltar
directamente a ese punto del audio.

---

## Errores

| Código | Significado | Qué hacer |
|---|---|---|
| `413` | El archivo supera el tamaño máximo | Comprimir o dividir el audio |
| `415` | Formato no aceptado, o el archivo no es audio | Convertirlo |
| `422` | Falta un dato o es inválido | Revisar los parámetros |
| `404` | No existe ese id | Verificar el id |
| `409` | Pediste el texto antes de que terminara | Consultar el estado primero |

Los errores llegan como `{"detail": "explicación"}`.

Los `4xx` no conviene reintentarlos: el problema está en la petición y volver a
enviarla dará el mismo resultado.

---

## Ejemplo completo en Python

```python
import time
import httpx

BASE = "http://localhost:8000"


def transcribir(ruta_audio: str, timeout: float = 600) -> dict:
    """Envía un audio y espera a que termine. Devuelve el trabajo completo."""
    with httpx.Client(base_url=BASE, timeout=60) as cliente:

        # 1. Enviar. Retorna enseguida.
        with open(ruta_audio, "rb") as f:
            r = cliente.post("/transcriptions", files={"file": f})

        if r.status_code not in (200, 202):
            raise RuntimeError(r.json().get("detail", "Error al enviar"))

        job = r.json()

        # 2. Preguntar hasta que termine.
        limite = time.monotonic() + timeout
        while time.monotonic() < limite:
            r = cliente.get(f"/transcriptions/{job['id']}")
            datos = r.json()

            if datos["status"] == "completed":
                return datos
            if datos["status"] == "failed":
                raise RuntimeError(datos["error"])

            # El servidor sugiere cuánto esperar.
            time.sleep(float(r.headers.get("Retry-After", 3)))

        raise TimeoutError(f"No terminó en {timeout} segundos")


if __name__ == "__main__":
    resultado = transcribir("llamada.mp3")

    print(resultado["text"])
    print()
    print(resultado["insights"]["resumen"])

    if resultado["insights"]["riesgo"] == "alto":
        print("⚠ Esta llamada necesita revisión")
```

## Ejemplo en JavaScript

```javascript
async function transcribir(archivo) {
  const datos = new FormData();
  datos.append("file", archivo);

  const r = await fetch("http://localhost:8000/transcriptions", {
    method: "POST",
    body: datos,
  });
  const job = await r.json();
  if (!r.ok) throw new Error(job.detail);

  // Preguntar hasta que termine
  while (true) {
    const res = await fetch(`http://localhost:8000/transcriptions/${job.id}`);
    const d = await res.json();

    if (d.status === "completed") return d;
    if (d.status === "failed") throw new Error(d.error);

    const espera = Number(res.headers.get("Retry-After") || 3);
    await new Promise(r => setTimeout(r, espera * 1000));
  }
}
```

## Con curl

```bash
# Enviar
curl -X POST http://localhost:8000/transcriptions -F "file=@llamada.mp3"

# Consultar
curl http://localhost:8000/transcriptions/job_a3f2c1d8e9b40567

# Guardar solo el texto en un archivo
curl http://localhost:8000/transcriptions/job_a3f2c1d8e9b40567/text > llamada.txt

# Buscar
curl "http://localhost:8000/transcriptions/search?q=cancelar"
```

---

## Recomendaciones

- **Respeta `Retry-After`** en vez de preguntar cada 100 ms.
- **Deja de preguntar** cuando el estado sea `completed` o `failed`: ya no va a
  cambiar.
- **Guarda el id** apenas lo recibas. Si tu proceso se cae, con el id puedes
  recuperar el resultado después.
- **No reintentes los errores 4xx.**
