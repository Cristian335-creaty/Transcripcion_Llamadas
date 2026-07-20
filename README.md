# Transcriptor de llamadas

API que recibe audios de atención al cliente, los transcribe en segundo plano y
permite buscar dentro de las transcripciones.

**Reto 2 — Spark Next Talent Lab · BRM**<br>
Cristian Fernando Gil Caro

---

## Problemática

El enunciado dice que hay miles de horas de audio y que "no podemos buscar si un
cliente se quejó de un producto específico o si el asesor fue grosero".

Esa frase tiene dos necesidades, no una. Transcribir es el medio, buscar y
detectar es el fin. Un servicio que devuelve el texto y ahí termina cambia el
problema de formato pero no lo resuelve: se pasa de mil horas que nadie puede
escuchar a mil transcripciones que nadie puede leer.

Por eso, además de transcribir, el servicio extrae de cada llamada el tono, los
productos mencionados y las frases que avisan de un escalamiento — y la búsqueda
devuelve el minuto exacto en que se dijo cada cosa.

## Ejecución

```bash
cp .env.example .env          # en Windows: Copy-Item .env.example .env
docker compose up --build
```

La primera vez tarda unos minutos porque descarga el modelo de Whisper y lo deja
dentro de la imagen. A partir de ahí arranca sin internet.

- Interfaz de prueba: http://localhost:8000
- Documentación: http://localhost:8000/docs

## Prueba

```bash
# 1. Enviar un audio: responde de inmediato con un id
curl -X POST http://localhost:8000/transcriptions -F "file=@llamada.mp3"
# {"id":"job_a3f2...","status":"processing","filename":"llamada.mp3","duplicate":false}

# 2. Consultar el estado (repetir hasta que diga completed)
curl http://localhost:8000/transcriptions/job_a3f2...
# {"status":"completed","text":"Buenos días, le habla...","real_time_factor":0.21, ...}

# 3. Buscar dentro de todas las llamadas
curl "http://localhost:8000/transcriptions/search?q=cancelar"

# 4. Filtrar por tono: qué llamadas salieron mal
curl "http://localhost:8000/transcriptions/search?tono=negativo"

# Los dos filtros se combinan: quejas sobre facturación
curl "http://localhost:8000/transcriptions/search?q=factura&tono=negativo"
```

## Ejecutar las pruebas

Usa el transcriptor simulado, así que no descarga el modelo:

```bash
docker compose run --rm api pytest -q
```

## Endpoints

| Método | Ruta | Qué hace |
|---|---|---|
| POST | `/transcriptions` | Recibe el audio, devuelve el id. (No espera) |
| GET | `/transcriptions/{id}` | Estado y, si terminó, el texto |
| GET | `/transcriptions/{id}/text` | Solo el texto plano |
| GET | `/transcriptions/search` | Busca por palabra (`?q=`), por tono (`?tono=`) o por ambos |
| GET | `/transcriptions` | Últimos trabajos |
| DELETE | `/transcriptions/{id}` | Borra el trabajo y su audio |
| GET | `/stats` | Cuántos van, tiempos promedio |
| GET | `/health` | Estado del servicio |

Los estados son `processing`, `completed` y `failed`, como pide el enunciado.

## Cómo se conecta otra aplicación

La guía completa está en [API.md](API.md), con ejemplos en Python, JavaScript y
curl. Lo esencial:

```python
import time, httpx

with httpx.Client(base_url="http://localhost:8000") as c:
    # 1. Enviar
    with open("llamada.mp3", "rb") as f:
        job = c.post("/transcriptions", files={"file": f}).json()

    # 2. Consultar hasta que termine
    while True:
        r = c.get(f"/transcriptions/{job['id']}")
        d = r.json()
        if d["status"] == "completed":
            print(d["text"])
            print(d["insights"]["resumen"])
            break
        if d["status"] == "failed":
            raise RuntimeError(d["error"])
        # El servidor sugiere cada cuánto preguntar
        time.sleep(float(r.headers.get("Retry-After", 3)))
```

Errores que puede devolver: `415` formato no aceptado, `413` archivo muy grande,
`404` id inexistente, `409` pedir el texto antes de tiempo.

## Cómo funciona

```
POST /transcriptions
   │
   ├─ valida (extensión + primeros bytes + tamaño)
   ├─ guarda el archivo y calcula su SHA-256
   ├─ crea el trabajo en la base de datos
   ├─ lo manda al pool de hilos  ──────────►  worker: transcribe + analiza
   │                                                    │
   └─ responde 202 con el id                            └─ guarda el resultado
      (en milisegundos)
```

| Archivo | Qué tiene |
|---|---|
| `main.py` | Los endpoints |
| `storage.py` | Guardar y validar el audio |
| `worker.py` | El pool de hilos que transcribe |
| `transcriber.py` | Whisper real + el simulado |
| `analyzer.py` | Tono, productos, señales de escalamiento |
| `models.py` / `schemas.py` | Tabla de la base de datos y respuestas de la API |

## Decisiones técnicas

**¿Por qué faster-whisper?** Whisper es un modelo, no un programa, OpenAI publicó
los pesos y una implementación de referencia. faster-whisper corre los mismos
pesos sobre C++ y es varias veces más rápido en CPU. Además no necesita tener
`ffmpeg` instalado en el sistema (decodifica por su cuenta), y devuelve los
fragmentos poco a poco, lo que permite mostrar el progreso real.

**¿Por qué un pool de hilos y no Celery?** Celery es la respuesta correcta a
escala, pero para este volumen añade dos servicios más (Redis y un worker
aparte) y el worker cargaría el modelo otra vez en memoria. El pool de hilos da
lo que hace falta ahora, la API responde de inmediato y hay un límite de
transcripciones simultáneas, que es lo que evita que cincuenta subidas a la vez
tumben el proceso. Si el volumen creciera —más de un contenedor, o no poder
perder trabajos pendientes— habría que migrar a Celery.

**¿Por qué los endpoints no son `async`?** Son funciones normales, así que FastAPI
las ejecuta en un pool de hilos. Eso permite usar SQLAlchemy síncrono sin
bloquear nada y evita toda la complejidad del acceso asíncrono a la base de
datos. La transcripción, que es lo pesado, corre en su propio hilo.

**¿Por qué reglas y no un modelo de lenguaje para el análisis?** Sobre miles de
horas, un LLM cuesta dinero por llamada, añade latencia y manda las grabaciones a
un tercero. Las reglas son gratis, dan siempre el mismo resultado (así se pueden
probar con asserts) y se pueden auditar. Lo que no detectan es sarcasmo: "excelente
servicio, llevo tres días sin internet" lo cuentan como positivo.

## Velocidad medida

Sobre 45 segundos de audio en español, en un Intel i5-12450H, solo CPU:

| Modelo | Tiempo | RTF | |
|---|---|---|---|
| tiny | 6,0 s | 0,134 | 7,5× más rápido que el audio |
| **base** | **9,4 s** | **0,209** | 4,8× — el que quedó por defecto |
| small | 26,3 s | 0,584 | 1,7× |

RTF = segundos de cómputo por segundo de audio. Debajo de 1.0 el servicio va más
rápido de lo que dura la llamada, así que puede seguir el ritmo de las que
entran. Elegí `base` porque `small` casi triplica el tiempo sin ganar
prácticamente nada en este audio, y `tiny` empieza a equivocarse en nombres y
cifras. Es una variable de entorno, así que se cambia sin tocar código.

## Lo que falta

- **Autenticación:** la API está abierta. Antes de producción haría falta JWT con
  roles.
- **Búsqueda a escala:** con miles de llamadas va bien; con millones habría
  que usar un índice de texto completo.
