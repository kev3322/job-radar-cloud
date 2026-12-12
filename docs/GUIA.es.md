# Guía del proyecto

## Qué hace este proyecto
job-radar busca ofertas de empleo y genera un PDF. Este proyecto toma esas mismas ofertas y las **guarda en
una base de datos** (PostgreSQL), para responder preguntas con SQL, como "¿qué habilidad falta más seguido
en las ofertas que pasan los filtros?". Además las expone en una API REST de solo lectura.

## Los archivos

| Archivo | Para qué sirve |
|---|---|
| `docker-compose.yml` | Levanta PostgreSQL (puerto 5433) y la API (puerto 8010) con un solo comando. |
| `Dockerfile` | La "receta" para armar la imagen de la API. |
| `.dockerignore` | Qué archivos pueden entrar en la imagen (todo lo demás queda fuera). |
| `requirements-api.txt` | Solo las librerías que la API necesita (las que se instalan en la imagen). |
| `db/schema.sql` | Crea las 3 tablas. Se ejecuta solo la primera vez que arranca la base. |
| `db/migrations/` | Cambios para bases creadas antes de un cambio en `schema.sql`. |
| `jobradar_db/store.py` | La función `save_jobs`: guarda cada oferta y sus habilidades. |
| `jobradar_db/api.py` | La API con FastAPI. |
| `save_jobs.py` | Busca ofertas con job-radar y las guarda con `save_jobs`. |
| `run_query.py` | Ejecuta un archivo `.sql` y muestra el resultado como tabla. |
| `queries/` | 5 consultas SQL, de la más simple a la más compleja. |
| `tests/` | Pruebas con pytest. |

## Las 3 tablas
- **jobs**: una fila por oferta. `job_key` (por ejemplo `getonbrd:123`) es único, así la misma oferta
  nunca se guarda dos veces.
- **skills**: cada habilidad una sola vez ("Python", "AWS"...).
- **job_skills**: une las dos anteriores: qué habilidades pide cada oferta y si el perfil las tiene
  (`has_it`). Es una relación "muchos a muchos": una oferta pide muchas habilidades y una habilidad aparece
  en muchas ofertas.

## La idea central: el "upsert"
En `store.py`, `INSERT ... ON CONFLICT (job_key) DO UPDATE` significa "inserta la oferta; si ya existe,
actualízala". Por eso `save_jobs.py` puede ejecutarse todos los días sin duplicar nada. Esta propiedad se
llama **idempotencia**: ejecutarlo 1 o 10 veces da el mismo resultado.

## Práctica con SQL (en este orden)
1. Ejecutar `python run_query.py queries/01_top_skills.sql` y leer el SQL de ese archivo.
   Cambiar `LIMIT 15` por `5` y volver a ejecutarlo.
2. Lo mismo con las consultas 2 a 5. Cada una indica arriba el concepto nuevo.
3. Escribir una consulta propia en `queries/06_*.sql`. Ideas: "empresas con más ofertas",
   "ofertas remotas con sueldo mayor a 1500 USD".
4. Optimización: anteponer `EXPLAIN ANALYZE` a una consulta para ver qué plan usa PostgreSQL
   (ver la sección "Green code").

## La API (FastAPI)

**Qué es una API aquí:** una dirección web que, en vez de una página, devuelve datos (JSON).

Para iniciarla (con la base de datos ya iniciada):
```
uvicorn jobradar_db.api:app --port 8010 --no-server-header --reload
```
- `uvicorn` es el servidor: el programa que recibe las peticiones y se las pasa al código.
- `--port 8010`: el 8000, el puerto habitual, suele estar ocupado por otros programas.
- `--no-server-header`: no revela qué servidor se usa (ver `docs/SECURITY.md`).
- `--reload`: si el código cambia, se reinicia solo.

En **http://127.0.0.1:8010/docs** está la documentación interactiva que FastAPI genera sola (*Swagger* /
*OpenAPI*): en cada endpoint, **Try it out** → **Execute** muestra la respuesta, como en Postman.

Ejemplos:
- `http://127.0.0.1:8010/jobs?min_score=70` → las ofertas con mejor puntaje
- `http://127.0.0.1:8010/jobs?skill=aws&country=chile` → ofertas en Chile que piden AWS
- `http://127.0.0.1:8010/skills/missing` → habilidades que faltan más seguido
- `http://127.0.0.1:8010/jobs?limit=1000` → error `422`: la API no permite pedir más de 100

**Cómo está hecha** (`jobradar_db/api.py`):
- Cada `@app.get("/...")` es un endpoint: una función de Python que responde a esa dirección.
- `Query(20, ge=1, le=100)` = valor por defecto 20, mínimo 1, máximo 100. FastAPI valida solo y responde
  `422` si no se cumple.
- `JobOut` (con `BaseModel`) describe la forma de la respuesta; de ahí sale la documentación.
- `Depends(get_conn)` entrega a cada petición una conexión del *pool* (ver "Green code"). En los tests se
  reemplaza por la base de prueba (`dependency_overrides`).
- Los valores del usuario van como `%(parámetro)s`, nunca pegados al SQL, así que una inyección SQL se
  trata como texto.

## Docker: todo con un comando

```
docker compose up -d --build --wait
```
Levanta la base de datos y la API, y espera hasta que las dos estén sanas. Luego se abre
http://127.0.0.1:8010/docs. Para detener todo: `docker compose down`.

Conceptos:
- **Imagen:** una "caja" con todo lo que la API necesita (Python, librerías y código). Se arma una vez y
  funciona igual en cualquier máquina con Docker, sin instalar Python ni crear un venv.
- **Contenedor:** una imagen en marcha. Es como la diferencia entre una receta impresa y el plato servido.
- **`Dockerfile`:** la receta de la imagen, paso a paso. Cada paso es una **capa**. Docker guarda las capas
  y solo rehace las que cambiaron: por eso `requirements-api.txt` se copia antes que el código, y cambiar
  el código no reinstala las librerías.
- **`.dockerignore`:** la lista de lo que puede entrar en la imagen. Aquí funciona al revés que un
  `.gitignore`: primero se excluye todo (`*`) y después se permiten solo 3 archivos. Así nunca entran por
  accidente `.env`, `.git`, `.venv` ni los datos.
- **Healthcheck:** una pregunta que Docker hace cada 10 s ("¿sigues bien?"). La API responde en `/health`,
  y esa respuesta solo es "ok" si también llega a la base de datos.
- **`depends_on` + `service_healthy`:** la API arranca recién cuando PostgreSQL acepta conexiones.

Un detalle importante: **dentro de Docker, la API encuentra la base por el nombre del servicio, `db`**, y
en su puerto interno 5432 (`postgresql://...@db:5432/jobradar`). `127.0.0.1` dentro del contenedor sería
el propio contenedor, no la PC. Desde Windows se sigue usando `127.0.0.1:5433` y `127.0.0.1:8010`.

Para editar la API con recarga automática, se detiene el contenedor (`docker compose stop api`) y se usa
`uvicorn ... --reload` como antes.

### Seguridad del contenedor
- **Usuario sin privilegios** (uid 10001), no root: si alguien tomara control de la API, no podría
  administrar el contenedor.
- **Sistema de archivos de solo lectura**, **sin capacidades de Linux** (`cap_drop: ALL`) y
  **`no-new-privileges`**: el contenedor no puede escribir archivos ni pedir más permisos.
- **Puertos solo en `127.0.0.1`**: otras máquinas de la red no llegan a la API ni a la base.
- **Trivy** escanea la imagen en busca de vulnerabilidades conocidas (CVE) y secretos. El primer escaneo
  encontró 5 vulnerabilidades altas en copias de librerías que trae `pip` y 9 paquetes de Debian con
  parche disponible. Se arregló quitando `pip` de la imagen final (la API no instala nada mientras corre)
  y aplicando las actualizaciones de seguridad de Debian. Quedan 47 altas **sin parche publicado** por
  Debian: no hay nada que instalar todavía. El CI falla en cuanto exista un parche y la imagen no lo tenga.

```
docker run --rm -v /var/run/docker.sock:/var/run/docker.sock aquasec/trivy:0.77.0 image --severity HIGH,CRITICAL job-radar-cloud-api
```

## Seguridad: OWASP API Top 10

El reporte completo está en `docs/SECURITY.md`. En resumen:

- **Método:** ataque a la API como en un pentest: a mano con `curl`, con un *fuzzer* (Schemathesis: lee
  `/openapi.json` y genera cientos de peticiones inusuales) y con revisión del código.
- **Hallazgos corregidos:**
  1. `offset` gigante → la API fallaba (500). Ahora responde 422.
  2. Byte nulo (`%00`) en `country` o `skill` → 500. Ahora responde 422.
  3. Faltaban cabeceras de seguridad (`nosniff`, `no-store`, CSP). Ahora van en cada respuesta.
  4. Los links vienen de bolsas de empleo (terceros): uno con `javascript:` sería un XSS almacenado.
     Ahora solo se aceptan `http(s)`, en el código **y** en la base de datos (`CHECK`): "defensa en
     profundidad", dos capas por si una falla.
  5. Cada conexión a la base tardaba ~2 s en Windows (`localhost` probaba IPv6 primero), lo que trababa la
     API con pocas peticiones simultáneas. Ahora usa `127.0.0.1`: de 2 s a 0,02 s.
- **BOLA / IDOR:** BOLA es "el usuario A ve o cambia un objeto del usuario B cambiando un id". La API aún
  no tiene usuarios ni datos privados: todas las ofertas son públicas para quien accede a la API, así que
  cambiar `/jobs/1` por `/jobs/2` no es una falla. Aplicará cuando la API guarde datos por usuario (por
  ejemplo, postulaciones), con autenticación y tests de BOLA.
- **Cada hallazgo tiene un test** en `tests/test_security.py`; si alguien lo vuelve a romper, el CI lo
  detecta.
- **Otras clases de ataque:** `docs/SECURITY.md` tiene una tabla con cada una (SQLi, NoSQLi, XSS, CSRF,
  SSRF, file upload, path traversal, command injection...): si se probó, cómo y con qué resultado; si no
  aplica, por qué (por ejemplo, no hay subida de archivos, ni cookies, ni base NoSQL). La inyección SQL se
  probó además con **sqlmap** al nivel más agresivo:
  ```
  pip install sqlmap
  sqlmap -u "http://127.0.0.1:8010/jobs?country=Peru&skill=Python&min_score=0" --batch --level=5 --risk=3
  ```

Para repetir el fuzzing (con la API iniciada):
```
pip install schemathesis
schemathesis run http://127.0.0.1:8010/openapi.json --max-examples 100 --checks all
```

## Calidad (QA)

Al cerrar cada paso se ejecutan estas revisiones. El CI las repite en cada `git push`:

| Revisión | Comando | Qué mira |
|---|---|---|
| Linter | `ruff check .` | Errores probables, imports, estilo y reglas de seguridad (bandit) |
| Cobertura | `pytest --cov` | Qué porcentaje del código ejecutan los tests. Hoy: 100 %. Si baja de 95 %, el CI falla |
| Librerías | `pip-audit` | Si alguna dependencia tiene vulnerabilidades conocidas (CVE) |
| Contenedor | `tests/test_container.py` + Trivy en el CI | Que no se pierda la configuración segura y que la imagen no tenga CVE con parche |

Las herramientas se instalan con `pip install -r requirements-dev.txt`. `requirements.txt` solo tiene lo
necesario para ejecutar la aplicación, y `requirements-api.txt` solo lo que necesita la API.

El CI tiene dos trabajos que corren en paralelo: `test` (ruff, tests, cobertura, pip-audit) y `container`
(construye la imagen, levanta todo con `docker compose up --wait`, llama a la API y escanea con Trivy).

## Green code

Green code = que el programa no gaste de más (CPU, memoria, red, tiempo de CI). Sin mediciones es solo
una opinión, por eso cada cambio se midió antes y después:

1. **`127.0.0.1` en vez de `localhost`:** en Windows, `localhost` probaba IPv6 primero y cada conexión
   esperaba ~2 s. Los tests bajaron de 126 s a 2 s, y cada `git push` gasta mucho menos tiempo de CI.
2. **Pool de conexiones** (`psycopg_pool`): antes cada petición abría y cerraba una conexión a la base;
   ahora se reutilizan conexiones ya abiertas. De ~393 a ~750 peticiones por segundo.
3. **`/jobs` elige primero la página:** antes se juntaban las habilidades de **todas** las ofertas y recién
   después se tomaban 20. Ahora se eligen las 20 y se buscan solo sus habilidades. `EXPLAIN ANALYZE`:
   de 6,0 ms a 0,84 ms, y la diferencia crece con la cantidad de ofertas.
4. **CI:** caché de pip, una ejecución nueva cancela la anterior de la misma rama, y límite de 10 minutos.
5. **Imagen de la API más chica:** la primera versión instalaba todo `requirements.txt`, incluido
   job-radar con pandas, numpy y librerías de PDF, que la API no usa: **620 MB** (143 MB comprimida).
   Con solo las librerías de la API, sin `pip` y sin los extras de uvicorn para desarrollo: **284 MB**
   (69,5 MB comprimida). Las actualizaciones de seguridad de Debian suman ~40 MB; se dejan a propósito.
   La API en el contenedor rinde lo mismo que fuera de Docker (las dos ~500 peticiones por segundo,
   medidas una tras otra) y usa ~48 MiB de memoria. Para ver el tamaño: `docker image ls job-radar-cloud-api`.

Para medir:
```
python scripts/load_test.py http://127.0.0.1:8010 --requests 400 --workers 10
```
Y para ver el plan de una consulta en PostgreSQL: anteponer `EXPLAIN ANALYZE` (por ejemplo, en
`queries/01_top_skills.sql`) y ejecutarla con `run_query.py`. "Seq Scan" = recorre toda la tabla;
"Index Scan" = usa un índice. Con pocas filas, PostgreSQL a veces prefiere el Seq Scan, y es correcto.

## Si algo falla
- "PostgreSQL not available" en los tests: Docker Desktop no está abierto o falta `docker compose up -d`.
- "port is already allocated" en el 8010: la API está corriendo también con `uvicorn` fuera de Docker.
  Detener uno de los dos (`docker compose stop api` o cerrar el `uvicorn`).
- La API no arranca en Docker: `docker compose logs api`.
- Para empezar con la base vacía: `docker compose down -v` (borra los datos guardados) y luego
  `docker compose up -d`.
