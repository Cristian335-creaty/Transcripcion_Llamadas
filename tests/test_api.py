from tests.conftest import esperar, subir, wav


def test_flujo_completo(client):
    """Lo que pide el enunciado: subir, consultar, recibir el texto."""
    r = subir(client)
    assert r.status_code == 202

    creado = r.json()
    assert creado["status"] == "processing"
    assert creado["id"].startswith("job_")

    final = esperar(client, creado["id"])
    assert final["status"] == "completed"
    assert len(final["text"]) > 0
    assert final["progress"] == 1.0


def test_la_api_no_espera_a_la_transcripcion(client):
    """El POST responde antes de que el trabajo esté listo."""
    r = subir(client)
    assert r.json()["status"] == "processing"


def test_devuelve_segmentos_con_minuto(client):
    job = subir(client).json()["id"]
    final = esperar(client, job)

    assert final["segments"]
    assert final["segments"][0]["timestamp"] == "00:00"


def test_devuelve_analisis(client):
    job = subir(client).json()["id"]
    final = esperar(client, job)

    ins = final["insights"]
    assert ins["tono"] in ("positivo", "neutro", "negativo")
    assert ins["riesgo"] in ("bajo", "medio", "alto")
    assert isinstance(ins["resumen"], str)


def test_mismo_audio_no_se_procesa_dos_veces(client):
    """Idempotencia: se compara el contenido, no el nombre."""
    contenido = wav(1.5)

    primera = client.post("/transcriptions", files={"file": ("a.wav", contenido, "audio/wav")})
    segunda = client.post("/transcriptions", files={"file": ("b.wav", contenido, "audio/wav")})

    assert segunda.json()["id"] == primera.json()["id"]
    assert segunda.json()["duplicate"] is True


def test_rechaza_extension_no_permitida(client):
    r = client.post("/transcriptions", files={"file": ("notas.txt", b"hola", "text/plain")})
    assert r.status_code == 415


def test_rechaza_archivo_que_no_es_audio(client):
    """Un ejecutable renombrado a .mp3 no pasa: se revisan los primeros bytes."""
    falso = b"MZ\x90\x00\x03" + b"\xff" * 2000
    r = client.post("/transcriptions", files={"file": ("virus.mp3", falso, "audio/mpeg")})

    assert r.status_code == 415


def test_trabajo_inexistente(client):
    assert client.get("/transcriptions/job_noexiste").status_code == 404


def test_texto_plano(client):
    job = subir(client).json()["id"]
    esperar(client, job)

    r = client.get(f"/transcriptions/{job}/text")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/plain")
    assert len(r.text) > 0


def test_eliminar(client):
    job = subir(client).json()["id"]
    esperar(client, job)

    assert client.delete(f"/transcriptions/{job}").status_code == 204
    assert client.get(f"/transcriptions/{job}").status_code == 404


def test_listado(client):
    for i in range(3):
        subir(client, f"llamada_{i}.wav", segundos=1.0 + i * 0.5)

    assert len(client.get("/transcriptions").json()) == 3


def test_health(client):
    datos = client.get("/health").json()
    assert datos["status"] == "ok"
    assert datos["model_loaded"] is True


def test_stats(client):
    job = subir(client).json()["id"]
    esperar(client, job)

    datos = client.get("/stats").json()
    assert datos["completadas"] == 1
    assert datos["rtf_promedio"] is not None


class TestBuscar:
    def _tres_llamadas(self, client):
        # El transcriptor simulado rota entre tres ejemplos, así que con tres
        # subidas aparecen los tres (incluido el que dice "cancelar").
        for i in range(3):
            job = subir(client, f"llamada_{i}.wav", segundos=1.0 + i * 0.5).json()["id"]
            esperar(client, job)

    def test_encuentra_y_dice_el_minuto(self, client):
        """Es lo que pide el enunciado: buscar dentro de las llamadas."""
        self._tres_llamadas(client)

        datos = client.get("/transcriptions/search", params={"q": "cancelar"}).json()

        assert datos["llamadas"] >= 1
        momento = datos["resultados"][0]["momentos"][0]
        assert ":" in momento["timestamp"]
        assert "cancelar" in momento["fragmento"].lower()

    def test_ignora_tildes_y_mayusculas(self, client):
        self._tres_llamadas(client)

        con = client.get("/transcriptions/search", params={"q": "días"}).json()
        sin = client.get("/transcriptions/search", params={"q": "DIAS"}).json()

        assert con["llamadas"] == sin["llamadas"]

    def test_sin_coincidencias(self, client):
        self._tres_llamadas(client)

        datos = client.get("/transcriptions/search", params={"q": "zzzznoexiste"}).json()
        assert datos["resultados"] == []

    def test_search_no_se_confunde_con_un_id(self, client):
        """Si /{job_id} se declarara primero, "search" se tomaría como un id."""
        r = client.get("/transcriptions/search", params={"q": "hola"})
        assert r.status_code == 200


class TestFiltroPorTono:
    def _tres_llamadas(self, client):
        for i in range(3):
            job = subir(client, f"llamada_{i}.wav", segundos=1.0 + i * 0.5).json()["id"]
            esperar(client, job)

    def test_filtra_solo_las_negativas(self, client):
        self._tres_llamadas(client)

        datos = client.get("/transcriptions/search", params={"tono": "negativo"}).json()

        assert datos["llamadas"] >= 1
        assert all(r["tono"] == "negativo" for r in datos["resultados"])

    def test_filtra_solo_las_positivas(self, client):
        self._tres_llamadas(client)

        datos = client.get("/transcriptions/search", params={"tono": "positivo"}).json()

        assert all(r["tono"] == "positivo" for r in datos["resultados"])

    def test_sin_termino_devuelve_el_resumen(self, client):
        """Filtrar solo por tono sirve para "¿qué llamadas salieron mal?"."""
        self._tres_llamadas(client)

        datos = client.get("/transcriptions/search", params={"tono": "negativo"}).json()
        primera = datos["resultados"][0]

        # Sin palabra buscada no hay minutos que señalar, pero sí un resumen.
        assert primera["momentos"] == []
        assert primera["resumen"]
        assert primera["riesgo"] in ("bajo", "medio", "alto")

    def test_combina_termino_y_tono(self, client):
        self._tres_llamadas(client)

        coincide = client.get(
            "/transcriptions/search", params={"q": "cancelar", "tono": "negativo"}
        ).json()
        descarta = client.get(
            "/transcriptions/search", params={"q": "cancelar", "tono": "positivo"}
        ).json()

        assert coincide["llamadas"] >= 1
        assert coincide["resultados"][0]["momentos"]      # aquí sí hay minutos
        assert descarta["llamadas"] == 0

    def test_tono_invalido(self, client):
        r = client.get("/transcriptions/search", params={"tono": "enojado"})
        assert r.status_code == 422

    def test_hace_falta_al_menos_un_filtro(self, client):
        r = client.get("/transcriptions/search")
        assert r.status_code == 422
