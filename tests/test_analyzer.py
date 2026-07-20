import pytest

from app.analyzer import analizar, normalizar


@pytest.mark.parametrize(
    ("entrada", "esperado"),
    [("ESTÁ", "esta"), ("Pésimo", "pesimo"), ("señor", "senor")],
)
def test_normalizar_quita_tildes(entrada, esperado):
    assert normalizar(entrada) == esperado


def test_detecta_tono_negativo():
    r = analizar("El servicio es pésimo, estoy muy molesto, esto es un robo.")
    assert r["tono"] == "negativo"
    assert r["puntaje"] < 0


def test_detecta_tono_positivo():
    r = analizar("Muchas gracias, excelente atención, quedé muy satisfecho.")
    assert r["tono"] == "positivo"


def test_texto_sin_carga_es_neutro():
    r = analizar("El plan de quince gigas cuesta cuarenta y nueve mil pesos.")
    assert r["tono"] == "neutro"


def test_la_negacion_invierte_el_sentido():
    """Sin esta regla, "no fue amable" contaría como elogio."""
    positivo = analizar("La asesora fue amable y el trato fue bueno.")
    negado = analizar("La asesora no fue amable y el trato no fue bueno.")

    assert positivo["puntaje"] > 0
    assert negado["puntaje"] < 0


def test_no_funciona_es_negativo():
    """Caso muy común en soporte. "funciona" está en la lista de positivos
    justamente para que la negación lo vuelva negativo."""
    assert analizar("El internet no funciona y el equipo no sirve.")["puntaje"] < 0


def test_la_negacion_no_cruza_la_coma():
    """Una negación de otra frase no debe invertir la palabra siguiente.

    En "nadie me soluciona nada, es pésimo" la palabra "nada" queda a tres
    posiciones de "pésimo". Sin cortar por la coma, le invertiría el signo y la
    queja se leería como un elogio.
    """
    r = analizar("Es la tercera vez que llamo y nadie me soluciona nada, es pésimo.")
    assert r["tono"] == "negativo"


def test_muy_intensifica():
    normal = analizar("Estoy molesto con el servicio.")
    intenso = analizar("Estoy muy molesto con el servicio.")

    assert intenso["puntaje"] < normal["puntaje"]


def test_detecta_intencion_de_cancelar():
    r = analizar("Si no se soluciona hoy voy a cancelar el servicio.")

    assert "voy a cancelar" in r["senales_escalamiento"]
    assert r["riesgo"] in ("medio", "alto")


def test_riesgo_alto_con_varias_senales():
    r = analizar(
        "Es la tercera vez que llamo, nadie me soluciona nada, "
        "quiero cancelar y hablar con su supervisor."
    )
    assert len(r["senales_escalamiento"]) >= 3
    assert r["riesgo"] == "alto"


def test_llamada_normal_sin_senales():
    r = analizar("Buenos días, quería consultar el valor del plan, muchas gracias.")

    assert r["senales_escalamiento"] == []
    assert r["riesgo"] == "bajo"


def test_identifica_productos():
    r = analizar("Tengo problemas con el internet y con la factura del mes.")

    assert "internet" in r["productos"]
    assert "facturacion" in r["productos"]


def test_agrupa_sinonimos():
    """wifi, fibra y modem son todos "internet"."""
    assert analizar("El wifi del modem de fibra no conecta.")["productos"] == ["internet"]


def test_palabras_clave_sin_palabras_vacias():
    r = analizar(
        "El internet de la casa no funciona y el internet del celular tampoco, "
        "revisen el internet urgente."
    )
    assert "internet" in r["palabras_clave"]
    assert "de" not in r["palabras_clave"]


def test_ritmo_de_habla():
    r = analizar(" ".join(["palabra"] * 150), duracion=60.0)
    assert r["ritmo_por_minuto"] == pytest.approx(150, abs=1)


def test_texto_vacio_no_falla():
    assert analizar("")["tono"] == "neutro"
