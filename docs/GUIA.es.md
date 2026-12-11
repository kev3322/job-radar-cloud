# Guía del paso 1 (en simple)

## Qué hace este proyecto
job-radar busca ofertas y te arma un PDF. Este proyecto toma esas mismas ofertas y las **guarda en una
base de datos** (PostgreSQL), para que puedas hacerle preguntas con SQL, como "¿qué habilidad me falta
más seguido?".

## Los archivos, uno por uno

| Archivo | Para qué sirve |
|---|---|
| `docker-compose.yml` | Le dice a Docker que levante un PostgreSQL en tu PC (puerto 5433). |
| `db/schema.sql` | Crea las 3 tablas. Se ejecuta solo la primera vez que arranca la base. |
| `jobradar_db/store.py` | La función `save_jobs`: guarda cada oferta y sus habilidades. |
| `save_jobs.py` | El programa que corres: busca con job-radar y llama a `save_jobs`. |
| `run_query.py` | Ejecuta un archivo `.sql` y te muestra el resultado como tabla. |
| `jobradar_db/api.py` | La API con FastAPI (paso 2). |
| `queries/` | 5 preguntas en SQL, de la más fácil a la más difícil. |
| `tests/` | Pruebas con pytest. |

## Las 3 tablas
- **jobs**: una fila por oferta. `job_key` (por ejemplo `getonbrd:123`) es único, así la misma oferta
  nunca se guarda dos veces.
- **skills**: cada habilidad una sola vez ("Python", "AWS"...).
- **job_skills**: une las dos anteriores: qué habilidades pide cada oferta y si tú la tienes (`has_it`).
  Esto se llama relación "muchos a muchos": una oferta pide muchas habilidades y una habilidad está en
  muchas ofertas.

## La idea más importante: el "upsert"
En `store.py`, `INSERT ... ON CONFLICT (job_key) DO UPDATE` significa:
"inserta la oferta; si ya existe, actualízala". Por eso puedes correr `save_jobs.py` todos los días sin
duplicar nada. Esto en el trabajo se llama **idempotencia** (correrlo 1 o 10 veces da lo mismo), y es una
palabra que vale la pena saber explicar en una entrevista.

## Cómo practicar (en este orden)
1. Corre `python run_query.py queries/01_top_skills.sql` y lee el SQL de ese archivo.
   Cambia el `LIMIT 15` por `5` y vuelve a correrlo.
2. Haz lo mismo con las consultas 2 a 5. Cada una tiene arriba un comentario con el concepto nuevo.
3. Escribe tu propia consulta en `queries/06_mia.sql`. Ideas: "empresas con más ofertas",
   "ofertas remotas con sueldo mayor a 1500 USD".
4. Para la parte de optimización: pon `EXPLAIN ANALYZE` delante de la consulta 1 y mira si usa el
   índice `job_skills_skill_idx` (con pocos datos, PostgreSQL a veces prefiere no usarlo, y eso es normal).

## Paso 2: la API (FastAPI)

**Qué es una API aquí:** una dirección web que, en vez de una página bonita, te devuelve datos (JSON).
Es lo mismo que probabas con Postman en Aped Group, pero ahora la API es **tuya**.

Para prenderla (con la base de datos ya prendida):
```
uvicorn jobradar_db.api:app --port 8010 --no-server-header --reload
```
- `uvicorn` es el "servidor": el programa que escucha las peticiones y se las pasa a tu código.
- `--port 8010`: en tu PC el 8000 ya lo usan otros programas.
- `--reload`: si cambias el código, se reinicia solo.

Luego abre **http://127.0.0.1:8010/docs**. Esa página la arma FastAPI sola (se llama *Swagger* /
*OpenAPI*). Haz clic en un endpoint → **Try it out** → **Execute**, y ves la respuesta. Es como Postman,
pero dentro de tu API.

Prueba estas en el navegador:
- `http://127.0.0.1:8010/jobs?min_score=70` → tus mejores ofertas
- `http://127.0.0.1:8010/jobs?skill=aws&country=chile` → ofertas en Chile que piden AWS
- `http://127.0.0.1:8010/skills/missing` → qué te conviene aprender
- `http://127.0.0.1:8010/jobs?limit=1000` → error `422`: la API no deja pedir más de 100

**Cómo está hecho** (`jobradar_db/api.py`):
- Cada `@app.get("/...")` es un endpoint: una función de Python que responde a esa dirección.
- `Query(20, ge=1, le=100)` = valor por defecto 20, mínimo 1, máximo 100. FastAPI valida solo y responde
  `422` si no cumple.
- `JobOut` (con `BaseModel`) describe la forma de la respuesta; de ahí sale la documentación.
- `Depends(get_conn)` le da a cada petición su conexión a la base. En los tests se cambia por la base de
  prueba (`dependency_overrides`).
- Seguridad (tu fuerte): los valores del usuario van como `%(parámetro)s`, nunca pegados al SQL, así que una
  inyección SQL se trata como texto. Hay un test que lo intenta (`test_sql_injection_is_treated_as_text`).

## Seguridad: OWASP API Top 10

El reporte completo (en inglés, para tu portafolio) está en `docs/SECURITY.md`. En simple:

- **Qué se hizo:** atacar tu propia API como lo haría un pentester. A mano con `curl`, con un *fuzzer*
  (Schemathesis: lee tu `/openapi.json` y genera solo cientos de peticiones raras) y revisando el código.
- **Qué se encontró y arregló:**
  1. `offset` gigante → la API se caía (500). Ahora responde 422.
  2. Byte nulo (`%00`) en `country` o `skill` → 500. Ahora responde 422.
  3. Faltaban cabeceras de seguridad (`nosniff`, `no-store`, CSP). Ahora van en cada respuesta.
  4. Los links vienen de bolsas de empleo (terceros): uno con `javascript:` sería un XSS guardado.
     Ahora solo se aceptan `http(s)`, en el código **y** en la base de datos (`CHECK`). A esto se le llama
     "defensa en profundidad": dos capas, por si una falla.
  5. Cada conexión a la base tardaba ~2 s en Windows (`localhost` probaba IPv6 primero). Con varias
     peticiones a la vez, la API se trababa. Ahora usa `127.0.0.1`: de 2 s a 0,02 s.
- **¿Y BOLA / IDOR?** BOLA es "el usuario A ve o cambia algo del usuario B cambiando un id". Tu API todavía
  no tiene usuarios ni datos privados: todas las ofertas son visibles para todos, así que cambiar
  `/jobs/1` por `/jobs/2` no es una falla. Es honesto decirlo así en una entrevista. Se vuelve real cuando
  agreguemos datos tuyos (por ejemplo, "a cuáles postulé"), con login y tests de BOLA.
- **Cada hallazgo tiene su test** en `tests/test_security.py`, así que si alguien lo vuelve a romper, el
  robot de CI lo atrapa.

Para repetir el fuzzing (con la API prendida):
```
pip install schemathesis
schemathesis run http://127.0.0.1:8010/openapi.json --max-examples 100 --checks all
```

## Si algo falla
- "PostgreSQL not available" en los tests: Docker Desktop no está abierto o falta `docker compose up -d`.
- Quieres empezar con la base vacía: `docker compose down -v` (borra los datos guardados) y luego
  `docker compose up -d`.
