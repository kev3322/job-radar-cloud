# Guía del proyecto

## Qué hace este proyecto
job-radar busca ofertas de empleo y genera un PDF. Este proyecto toma esas mismas ofertas y las **guarda en
una base de datos** (PostgreSQL), para responder preguntas con SQL, como "¿qué habilidad falta más seguido
en las ofertas que pasan los filtros?". Además las expone en una API REST de solo lectura.

**Para quién es:** para cualquier postulante del Perú, de cualquier carrera. Junta el Estado (CAS, 728 y 276),
prácticas, la bolsa del Ministerio de Trabajo (Empleos Perú), Indeed y trabajos remotos abiertos al Perú.
Computrabajo y Bumeran no están porque sus términos de uso prohíben leerlos con programas.

**Para buscar solo para una persona:** en `profile.yaml`, dejar solo sus puestos, idiomas y habilidades; en
`config.yaml`, vaciar `search_terms` y borrar las listas `queries` de cada fuente. El repositorio es público: no
subir datos personales.

## Buscar por carrera y ciudad
- Contabilidad en Arequipa: `http://127.0.0.1:8010/jobs?q=contador&q=contabilidad&location=arequipa`
- Enfermería cerca de Huancayo: `http://127.0.0.1:8010/jobs?q=enfermer&location=huancayo&location=junin`

Repetir `q` o `location` significa "cualquiera de estas". Conviene poner también el departamento, porque el Estado
casi nunca escribe la ciudad. `q` busca en el título y en la carrera pedida (`study`): un título como "Especialista
II" no dice nada, pero la carrera sí. Las ofertas cuya fecha de cierre (`closes_on`) ya pasó no aparecen, salvo con
`open_only=false`.

## Los archivos

| Archivo | Para qué sirve |
|---|---|
| `docker-compose.yml` | Levanta todo el sistema con un solo comando: base, Kafka, guardador y API. |
| `Dockerfile` | La "receta" para armar la imagen de la API. |
| `Dockerfile.saver` / `Dockerfile.collector` | Las recetas del guardador y del recolector. |
| `.dockerignore` | Qué archivos pueden entrar en las imágenes (todo lo demás queda fuera). |
| `requirements-api.txt` / `-saver.txt` / `-collector.txt` | Las librerías de cada servicio: cada imagen instala solo las suyas. |
| `jobradar_db/collector.py` | El recolector: busca ofertas y publica un mensaje por oferta en Kafka. |
| `jobradar_db/saver.py` | El guardador: lee los mensajes de Kafka, los revisa y los guarda en la base. |
| `jobradar_db/messages.py` | El "contrato": cómo se escribe y se lee cada mensaje. |
| `jobradar_db/search.py` | La búsqueda con job-radar (la usan `save_jobs.py` y el recolector). |
| `db/schema.sql` | Crea las 3 tablas. Se ejecuta solo la primera vez que arranca la base. |
| `db/migrations/` | Cambios para bases creadas antes de un cambio en `schema.sql`. El servicio `migrate` los aplica solo al arrancar; repetirlos no cambia nada. |
| `jobradar_db/store.py` | Guarda cada oferta y sus habilidades (`save_jobs` con objetos de job-radar, `save_rows` con datos simples). |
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

En **http://127.0.0.1:8010** está la página de búsqueda para cualquier persona: puesto, departamento y botón Buscar.
El servidor arma el HTML completo (`jobradar_db/web.py`), sin JavaScript: así abre rápido en cualquier celular y el
navegador puede prohibir todos los scripts (ver XSS en `docs/SECURITY.md`). Usa la misma consulta SQL que `/jobs`.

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

## Paso 6: la cola (Kafka) y los servicios

Antes, `save_jobs.py` hacía todo junto: buscar y guardar. Ahora hay dos programas separados que se pasan
las ofertas por una **cola**, como una cocina y unos meseros con una ventanilla de pedidos en medio:

```
recolector ──► Kafka (jobs.raw) ──► guardador ──► PostgreSQL ──► API
                    │
                    └── mensajes que no cumplen el contrato ──► jobs.dlq
```

Conceptos:
- **Kafka:** guarda mensajes, como una oficina de correos. **Topic:** una casilla con nombre (`jobs.raw`).
  **Partición:** un cajón dentro del topic, para repartir el trabajo (aquí hay 1).
- **Productor:** quien deja mensajes (el recolector). **Consumidor:** quien los lee (el guardador).
- **Grupo de consumidores:** Kafka recuerda hasta dónde leyó cada grupo, como un marcador de libro. Si el
  guardador se apaga, al volver sigue donde se quedó. **Lag** = mensajes que el grupo aún no leyó.
- **Commit:** avisarle a Kafka "ya leí hasta aquí". El guardador lo hace **después** de guardar el lote en
  la base: si se cae en medio, relee ese lote ("al menos una vez"). Guardar dos veces no duplica nada
  gracias al upsert.
- **Contrato del mensaje:** el formato que el recolector y el guardador acordaron (`messages.py`). Clave =
  `job_key`; valor = JSON con versión (`"v": 1`). El guardador no necesita job-radar.
- **Mensaje venenoso y cola de rechazados (`jobs.dlq`):** un mensaje que no cumple el contrato se copia a
  `jobs.dlq` con el motivo (cabecera `error`) y no detiene a los demás.
- **Un mensaje es entrada no confiable:** el guardador revisa cada campo antes de guardarlo (tipos, puntaje
  de 0 a 100, sin bytes NUL, enlaces seguros), igual que la API revisa cada petición.
- **Latido (heartbeat):** el guardador no tiene página web; en cada vuelta escribe la hora en
  `/tmp/heartbeat`, y el healthcheck de Docker revisa que sea reciente. Solo la escribe si Kafka responde
  (lo pregunta cada 20 s): con Kafka apagado, el contenedor pasa a `unhealthy` en unos 100 s.
- **Reinicio automático (`restart: unless-stopped`):** si un servicio se cae o se reinicia la PC, Docker lo
  vuelve a encender. Solo queda apagado si se detuvo a mano (`docker compose stop`).

Uso diario:
```
docker compose up -d --build --wait     # base, Kafka (+ crea los topics), guardador y API
docker compose run --rm collector       # buscar ofertas: el guardador las guarda solo
docker compose --profile tools up -d    # página de Kafka en http://127.0.0.1:8080
docker compose logs -f saver            # ver los lotes que guarda el guardador (Ctrl+C para salir)
```

Por qué cada servicio va así:
- **`kafka-init`** crea `jobs.raw` y `jobs.dlq` y termina. La creación automática de topics está apagada:
  un error de tipeo no crea un topic nuevo por accidente, y una PC nueva o el CI tienen exactamente los
  mismos topics.
- **El recolector** está en el perfil `collect`: `docker compose up` no lo arranca, así levantar el sistema
  nunca consulta las bolsas de empleo sin querer. En la nube, un programador de tareas lo correrá cada
  cierto tiempo.
- **La página de Kafka** está en el perfil `tools`: es solo para mirar, no tiene login y nunca se publica.

Sin Docker (para desarrollar), con Kafka en `127.0.0.1:9094`:
```
python -m jobradar_db.collector -v
python -m jobradar_db.saver --once -v      # --once: termina cuando no hay mensajes nuevos
```

Revisar un grupo y su lag por CLI:
```
docker compose exec kafka /opt/kafka/bin/kafka-consumer-groups.sh --bootstrap-server kafka:9092 --describe --group jobradar-saver
```

## Paso 5: la nube (AWS)

La API y su base de datos también corren en una computadora alquilada en AWS. Todo está escrito como código:
`infra/aws` (Terraform) y `deploy/aws` (los scripts que corren dentro de la máquina).

### Las piezas, con una analogía

| Pieza | Qué es | Analogía |
|---|---|---|
| **EC2** `t4g.micro` | Una computadora de AWS (2 vCPU Arm, 1 GB de RAM) con Amazon Linux 2023 | Un cuarto alquilado por horas |
| **Security group** | El firewall: solo el puerto 8010 y solo desde una IP (`/32`) | El portero con una lista de un solo nombre |
| **IAM** (roles) | Quién puede hacer qué. La máquina solo puede hablar con Session Manager | Una credencial que abre una sola puerta |
| **Session Manager** | Entrar a la terminal de la máquina sin SSH ni llaves, autenticado por AWS | Un intercomunicador en lugar de copiar la llave |
| **IMDSv2, 1 salto** | El "servicio de metadatos" da los permisos de la máquina; con token y 1 salto, un contenedor no puede pedirlos | Una caja fuerte que solo abre el dueño, no sus invitados |
| **Terraform** | Archivos que describen qué debe existir en la nube; `apply` lo crea, `destroy` lo borra todo | El plano de la casa |
| **OIDC** (GitHub → AWS) | GitHub demuestra que el workflow es de este repo y de `main`; AWS le da permisos por un rato | Una pulsera de evento en lugar de una llave de la casa |
| **AWS Budgets** | Alerta por correo si el gasto del mes pasa de USD 15 | La alarma del auto |

### Comandos

```bash
aws login                                      # sesión temporal (12 h), sin claves guardadas
cd infra/aws
terraform init                                 # descarga el "traductor" de AWS (provider)
terraform plan  -var 'allowed_cidr=IP/32'      # ensayo: muestra qué cambiaría, no toca nada
terraform apply -var 'allowed_cidr=IP/32'      # lo hace (pide confirmación)
terraform output api_url                       # la dirección de /docs
terraform destroy -var 'allowed_cidr=IP/32'    # borra todo lo que Terraform creó
```

`IP` es la dirección pública de la conexión que va a usar la API (por ejemplo, la que muestra
`curl https://checkip.amazonaws.com`). Si esa IP cambia, la API "deja de responder": se arregla con otro
`terraform apply` con la IP nueva. Terraform no acepta `0.0.0.0/0` (todo internet).

### Despliegue automático (CD)

Cada `git push` a `main` corre los tests, los contenedores y las revisiones de infraestructura. Si todo pasa,
el job `deploy`:

1. Pide a GitHub un token OIDC y lo cambia en AWS por permisos del rol `jobradar-github-deploy`.
2. Busca la máquina por su etiqueta `Name=job-radar-cloud`. Si está apagada, no hace nada.
3. Por Session Manager le ordena: traer ese commit (`git fetch` + `reset`) y correr `deploy/aws/deploy-api.sh`.
4. El script construye la imagen nueva **antes** de tocar la API (si la construcción falla, la API vieja
   sigue), reinicia solo el contenedor `api`, espera a `/health` y borra capas viejas de imágenes.

Para activarlo: guardar `terraform output deploy_role_arn` en GitHub como variable del repositorio
`AWS_DEPLOY_ROLE_ARN` (Settings > Secrets and variables > Actions > Variables). Sin esa variable, el job se salta.

### Cuidar los créditos

- Prendida: ~USD 0,014 por hora (~USD 10 al mes). Apagada (*Detener instancia*): ~USD 0,02 al día, solo el disco.
  Al prenderla otra vez, la IP pública cambia (`terraform apply` la muestra).
- El presupuesto `job-radar-cloud-mensual` está fuera de Terraform a propósito: sigue vigilando después de
  un `destroy`.
- Al terminar: `terraform destroy` y borrar la variable `AWS_DEPLOY_ROLE_ARN` en GitHub.

### Cargar datos en la base de la nube

La base empieza vacía. Para copiar las ofertas locales: `pg_dump --data-only` de `jobs`, `skills` y
`job_skills` → subir el archivo a un bucket **privado** de S3 → `aws s3 presign` (un enlace que vence en
15 minutos) → en la máquina, por Session Manager: `curl` del enlace y `psql` dentro del contenedor `db` →
borrar el bucket. La máquina no necesita permisos de S3: el enlace temporal es la única "llave".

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
| Contenedores | `tests/test_container.py` + Trivy en el CI | Que no se pierda la configuración segura y que ninguna imagen tenga CVE con parche |

Las herramientas se instalan con `pip install -r requirements-dev.txt`. `requirements.txt` junta lo
necesario para ejecutar todo fuera de Docker; cada `requirements-*.txt` es solo lo de un servicio.

El CI tiene dos trabajos que corren en paralelo:
- `test`: ruff, tests (con PostgreSQL y Kafka de verdad), cobertura y pip-audit. `REQUIRE_DB` y
  `REQUIRE_KAFKA` hacen que, si falta uno de los dos, el CI falle en vez de saltarse tests (nada de falsos
  verdes).
- `container`: construye las 3 imágenes, levanta el sistema con `docker compose up --wait`, mete un mensaje
  en Kafka y espera verlo en la API (prueba de punta a punta), y escanea cada imagen con Trivy.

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
6. **Guardar en lotes de 500:** con 1.424 ofertas reales, guardar oferta por oferta (una transacción cada
   una) tardó **8,49 s**; en lotes de 500, **3,87 s** (2,2 veces más rápido, mediana de 3 mediciones).
7. **Compresión zstd en Kafka:** los 2.849 mensajes (~1,7 MB de JSON) ocupan **247 KB** en disco, unas 7
   veces menos.
8. **Cada imagen con solo lo suyo:** guardador **258 MB** (sin job-radar), API 284 MB. El recolector pesa
   610 MB porque job-radar necesita pandas, numpy y librerías de PDF, pero solo corre ~40 s por búsqueda y
   se apaga. El guardador, siempre encendido, espera con ~27 MiB de memoria y ~0,1 % de CPU.
9. **Analizar cada oferta 22 veces más rápido:** con 14 carreras, cada oferta se compara con cientos de palabras, y
   cada búsqueda se preparaba de nuevo. Ahora se reutilizan: de **130 ms a 6 ms** por oferta, con el mismo puntaje.
   La búsqueda de todo el Perú (2.386 ofertas) antes no terminaba en 115 s; ahora tarda **58 s**.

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
- El guardador no guarda: `docker compose logs saver`. Si dice que un mensaje fue "rejected", está en
  `jobs.dlq` con el motivo en la cabecera `error` (verlo en http://127.0.0.1:8080).
- El recolector dice "Topic 'jobs.raw' not found": Kafka está apagado o faltó `kafka-init`
  (`docker compose up -d --wait` lo corre).
- Las líneas `[error][cds]` en los logs de Kafka son avisos de Java, no errores de Kafka.
- Para empezar con la base vacía: `docker compose down -v` (borra los datos guardados) y luego
  `docker compose up -d`.
