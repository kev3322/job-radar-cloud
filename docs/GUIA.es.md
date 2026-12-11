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

## Si algo falla
- "PostgreSQL not available" en los tests: Docker Desktop no está abierto o falta `docker compose up -d`.
- Quieres empezar con la base vacía: `docker compose down -v` (borra los datos guardados) y luego
  `docker compose up -d`.
