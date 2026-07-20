"""Análisis de la llamada a partir del texto.

El enunciado pide poder saber "si un cliente se quejó de un producto" y "si el
asesor fue grosero". Solo con el texto plano eso sigue sin resolverse, así que
después de transcribir se extrae: tono, productos mencionados y frases que
anticipan que la llamada va a escalar.

Se hace con reglas y no con un modelo de lenguaje porque el volumen es de miles
de horas: las reglas cuestan cero por llamada, dan siempre el mismo resultado
(así se pueden probar) y no mandan las grabaciones a un tercero. Lo que no
detectan es sarcasmo.
"""

import re
import unicodedata
from collections import Counter

# Los términos se escriben sin tildes porque el texto se normaliza antes de
# compararlo. Una transcripción automática acentúa de forma inconsistente.
NEGATIVOS = {
    "pesimo": 1.0, "terrible": 1.0, "horrible": 1.0, "inaceptable": 0.9,
    "malo": 0.5, "mal": 0.4, "lento": 0.4, "demorado": 0.4,
    "molesto": 0.8, "furioso": 1.0, "indignado": 1.0, "harto": 0.9,
    "cansado": 0.6, "frustrado": 0.8, "colmo": 0.9,
    "robo": 1.0, "estafa": 1.0, "mentira": 0.8, "injusto": 0.7,
    "falla": 0.6, "error": 0.5, "problema": 0.5, "queja": 0.7, "reclamo": 0.6,
}

POSITIVOS = {
    "excelente": 1.0, "perfecto": 0.9, "buenisimo": 0.9, "bueno": 0.5, "bien": 0.4,
    "amable": 0.8, "atento": 0.7, "eficiente": 0.8, "rapido": 0.6,
    "gracias": 0.6, "agradezco": 0.7, "contento": 0.8, "satisfecho": 0.8,
    "solucionado": 0.8, "resuelto": 0.8,
    # Estos dos van en la lista de positivos a propósito: casi siempre aparecen
    # negados ("no sirve", "no funciona"), y la regla de negación se encarga de
    # volverlos negativos. Al revés, "no funciona" contaría como elogio.
    "sirve": 0.4, "funciona": 0.4,
}

NEGACIONES = {"no", "nunca", "jamas", "nada", "ni", "tampoco", "sin"}
INTENSIFICADORES = {"muy": 1.5, "demasiado": 1.6, "bastante": 1.3, "poco": 0.5}

# Frases que avisan de que el cliente se va o de que la llamada va a escalar.
# Es el bloque con más valor de negocio del archivo.
ESCALAMIENTO = {
    "quiero cancelar": 1.0, "voy a cancelar": 1.0, "cancelar el servicio": 1.0,
    "dar de baja": 1.0, "me voy a cambiar": 0.9, "otro operador": 0.8,
    "su supervisor": 0.9, "el supervisor": 0.9, "su jefe": 0.9,
    "poner una queja": 0.9, "queja formal": 1.0, "superintendencia": 1.0,
    "demanda": 1.0, "abogado": 0.9, "tutela": 1.0,
    "tercera vez": 0.8, "varias veces": 0.6, "nadie me soluciona": 0.9,
    "nadie me responde": 0.9, "siempre lo mismo": 0.8,
}

PRODUCTOS = {
    "internet": {"internet", "wifi", "fibra", "modem", "banda ancha"},
    "telefonia movil": {"celular", "movil", "minutos", "datos", "chip"},
    "television": {"television", "canales", "decodificador", "cable"},
    "facturacion": {"factura", "cobro", "recibo", "pago", "saldo"},
    "planes": {"plan", "gigas", "megas", "recarga"},
}

VACIAS = {
    "el", "la", "los", "las", "un", "una", "de", "del", "al", "en", "con", "por",
    "para", "que", "como", "si", "no", "mas", "muy", "ya", "pero", "porque",
    "yo", "tu", "usted", "me", "te", "se", "le", "su", "sus", "mi", "este",
    "esta", "eso", "es", "son", "esta", "estoy", "hay", "tengo", "tiene",
    "voy", "va", "puede", "puedo", "hacer", "ser", "buenos", "buenas", "dias",
    "tardes", "gracias", "senor", "senora", "favor", "claro", "bueno", "bien",
}

PALABRA = re.compile(r"[a-z0-9]+")
# Comas, puntos y signos: marcan dónde termina una idea y empieza otra.
CLAUSULA = re.compile(r"[.,;:!?]+")


def normalizar(texto: str) -> str:
    """Pasa a minúsculas y quita las tildes."""
    descompuesto = unicodedata.normalize("NFD", texto.lower())
    return "".join(c for c in descompuesto if unicodedata.category(c) != "Mn")


def _sentimiento(texto: str) -> float:
    total, encontrados = 0.0, 0

    # Se analiza cláusula por cláusula, cortando en cada coma o punto. La
    # negación no puede cruzar esa frontera: en "nadie me soluciona nada, es
    # pésimo" la palabra "nada" quedaría a tres posiciones de "pésimo" y le
    # invertiría el signo, con lo que la queja se leería como un elogio.
    for clausula in CLAUSULA.split(texto):
        palabras = PALABRA.findall(clausula)

        for i, palabra in enumerate(palabras):
            if palabra in NEGATIVOS:
                peso, signo = NEGATIVOS[palabra], -1.0
            elif palabra in POSITIVOS:
                peso, signo = POSITIVOS[palabra], 1.0
            else:
                continue

            if i > 0 and palabras[i - 1] in INTENSIFICADORES:
                peso *= INTENSIFICADORES[palabras[i - 1]]

            # Si hay una negación en las tres palabras anteriores, se invierte.
            # Sin esta regla "no fue amable" contaría como elogio, que es el
            # error clásico de este tipo de análisis.
            if any(p in NEGACIONES for p in palabras[max(0, i - 3):i]):
                signo *= -1
                peso *= 0.8

            total += signo * peso
            encontrados += 1

    if not encontrados:
        return 0.0
    # Se promedia entre las palabras con carga emocional, no entre todas: si no,
    # una llamada larga y muy negativa se diluye hasta parecer neutra.
    return max(-1.0, min(1.0, round(total / encontrados, 2)))


def _riesgo(senales: list[str], tono: float) -> str:
    if not senales:
        return "medio" if tono <= -0.5 else "bajo"

    peor = max(ESCALAMIENTO[s] for s in senales)
    cantidad = min(len(senales) / 4, 1.0)
    puntaje = peor * 0.7 + cantidad * 0.3
    if tono <= -0.15:
        puntaje += 0.1

    if puntaje >= 0.7:
        return "alto"
    return "medio" if puntaje >= 0.35 else "bajo"


def analizar(texto: str, duracion: float | None = None) -> dict:
    if not texto.strip():
        return {"tono": "neutro", "puntaje": 0.0, "riesgo": "bajo", "resumen": "Sin contenido."}

    limpio = normalizar(texto)
    palabras = PALABRA.findall(limpio)

    puntaje = _sentimiento(limpio)
    tono = "negativo" if puntaje <= -0.15 else "positivo" if puntaje >= 0.15 else "neutro"

    senales = sorted(
        (f for f in ESCALAMIENTO if f in limpio),
        key=lambda f: ESCALAMIENTO[f],
        reverse=True,
    )
    riesgo = _riesgo(senales, puntaje)

    productos = [
        cat for cat, terminos in PRODUCTOS.items() if any(t in limpio for t in terminos)
    ]

    claves = [
        p for p in palabras if len(p) >= 4 and p not in VACIAS and not p.isdigit()
    ]
    claves = [p for p, _ in Counter(claves).most_common(8)]

    resumen = f"Llamada de tono {tono}"
    if senales:
        plural = "es" if len(senales) > 1 else ""
        resumen += f" con {len(senales)} señal{plural} de escalamiento (riesgo {riesgo})"
    if productos:
        resumen += f". Menciona: {', '.join(productos[:3])}"

    return {
        "tono": tono,
        "puntaje": puntaje,
        "riesgo": riesgo,
        "senales_escalamiento": senales,
        "productos": productos,
        "palabras_clave": claves,
        "palabras": len(palabras),
        "ritmo_por_minuto": round(len(palabras) / (duracion / 60), 1) if duracion else None,
        "resumen": resumen + ".",
    }
