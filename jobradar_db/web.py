"""The search page at "/": job title + department -> a list of jobs, for people who do not read JSON.

The server writes the finished HTML. There is no JavaScript at all, so the Content-Security-Policy can forbid
every script, and the page is light on old phones. Whatever comes from outside (the search and the jobs, which
other websites wrote) goes through `e()` before it reaches the HTML.
"""

from __future__ import annotations

import re
import unicodedata
from datetime import date
from html import escape
from pathlib import Path
from urllib.parse import urlencode, urlsplit

CSS = Path(__file__).with_name("web.css").read_text(encoding="utf-8")
CSP = "default-src 'none'; style-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'"
PAGE_SIZE = 20
MAX_PAGES = 100
MAX_TEXT = 80

# Department -> the short code some job boards write instead ("San Isidro, LIM, Peru")
DEPARTMENTS = {
    "Amazonas": "ama", "Áncash": "anc", "Apurímac": "apu", "Arequipa": "are", "Ayacucho": "aya",
    "Cajamarca": "caj", "Callao": "cal", "Cusco": "cus", "Huancavelica": "huv", "Huánuco": "huc", "Ica": "ica",
    "Junín": "jun", "La Libertad": "lal", "Lambayeque": "lam", "Lima": "lim", "Loreto": "lor",
    "Madre de Dios": "mdd", "Moquegua": "moq", "Pasco": "pas", "Piura": "piu", "Puno": "pun",
    "San Martín": "sam", "Tacna": "tac", "Tumbes": "tum", "Ucayali": "uca",
}
MODALITIES = {"onsite": "Presencial", "hybrid": "Híbrido", "remote": "Remoto"}
# Same work, different words. Each search accepts at most 5 (api.MAX_WORDS)
SYNONYMS = [
    ("contador", "contabilidad", "contable"),
    ("abogad", "derecho"),
    ("profesor", "docente"),
    ("chofer", "conductor"),
    ("programador", "desarrollador", "developer"),
    ("trabajador social", "trabajadora social", "trabajo social"),
]


def e(value: object) -> str:
    return escape(str(value), quote=True)


def plain(text: str) -> str:
    """"Enfermería" -> "enfermeria"."""
    return "".join(c for c in unicodedata.normalize("NFD", text.lower()) if not unicodedata.combining(c))


def clean(text: str) -> str:
    """What a person typed, without control characters or extra spaces, and never too long."""
    return " ".join("".join(c if c.isprintable() else " " for c in text).split())[:MAX_TEXT].strip()


def search_words(job: str) -> list[str] | None:
    """The words to look for: "enfermera" also finds "enfermero" and "enfermería"."""
    text = plain(job)
    if len(text) < 2:
        return None
    engineer = re.match(r"ingenier(?:o|a|ia)( .+)", text)
    if engineer:
        return [f"{w}{engineer[1]}" for w in ("ingeniero", "ingeniera", "ingenieria", "ing.")]
    first, _, rest = text.partition(" ")
    root = re.sub(r"(?:ia|o|a)s?$", "", first)
    if rest or len(root) < 5:
        root = text
    group = next((list(group) for group in SYNONYMS if any(root.startswith(w) for w in group)), None)
    if group or not rest:
        return group or [root]
    other = re.sub(r"ora$", "or", first) if first.endswith("ora") else (
        first + "a" if first.endswith("or") else first[:-1] + {"o": "a", "a": "o"}.get(first[-1], first[-1]))
    return list(dict.fromkeys([text, f"{other} {rest}"]))  # "tecnica dental" also finds "tecnico dental"


def place_words(department: str) -> list[str] | None:
    """The API's `location` words for a department of the list; None for the whole country."""
    code = DEPARTMENTS.get(department)
    return [plain(department), f"{code},"] if code else None


def elsewhere(job: str, department: str) -> list[tuple[str, str]]:
    """The same search on two boards that forbid programs: only a link, opened by the person."""
    def slug(text: str) -> str:
        return re.sub(r"[^a-z0-9]+", "-", plain(text)).strip("-")

    what, where = slug(job), slug(department)
    if not what:
        return []
    return [
        ("Computrabajo", f"https://pe.computrabajo.com/trabajo-de-{what}" + (f"-en-{where}" if where else "")),
        ("Bumeran", "https://www.bumeran.com.pe/" + (f"en-{where}/" if where else "")
         + f"empleos-busqueda-{what}.html"),
    ]


def _options(choices: dict[str, str], chosen: str, everything: str) -> str:
    return "".join(f'<option value="{e(value)}"{" selected" if value == chosen else ""}>{e(label)}</option>'
                   for value, label in {"": everything, **choices}.items())


def _link(text: str, url: str, css: str = "") -> str:
    """A link to another website; only http(s) ones are ever written."""
    if urlsplit(url).scheme not in ("http", "https"):
        return ""
    return f'<a class="{css}" href="{e(url)}" target="_blank" rel="noopener noreferrer">{e(text)}</a>'


def _deadline(closes_on: date, today: date) -> str:
    days = (closes_on - today).days
    when = {0: "hoy", 1: "mañana"}.get(days, f"el {closes_on:%d/%m/%Y}")
    return f'<span class="{"tag soon" if days <= 2 else "tag"}">Cierra {when}</span>'


def _job(job: dict, today: date) -> str:
    tags = []
    if job["closes_on"]:
        tags.append(_deadline(job["closes_on"], today))
    if job["modality"] in MODALITIES:
        tags.append(f'<span class="tag">{MODALITIES[job["modality"]]}</span>')
    if job["salary_usd_month_min"]:
        tags.append(f'<span class="tag">Aprox. US$ {job["salary_usd_month_min"]:,.0f} al mes</span>')
    place = job["location"] if len(job["location"]) <= 60 else "Varios países"
    study = f'<p class="study"><b>Piden:</b> {e(job["study"][:240])}</p>' if job["study"] else ""
    return f"""<li class="job">
<h2>{e(job["title"])}</h2>
<p class="who">{" · ".join(e(x) for x in (job["company"], place) if x)}</p>
<p class="tags">{"".join(tags)}</p>
{study}
<p class="foot">{_link("Ver oferta y postular", job["url"], "button")}
<span>Encontrada el {job["first_seen_at"]:%d/%m/%Y}</span></p>
</li>"""


def render(jobs: list[dict], job: str, department: str, modality: str, page: int, today: date) -> str:
    """The whole page. `jobs` may bring one more than PAGE_SIZE: that means there is a next page."""
    def page_link(number: int, text: str) -> str:
        query = {"puesto": job, "lugar": department, "modalidad": modality, "pagina": number}
        return f'<a href="/?{e(urlencode(query))}">{text}</a>'

    shown = jobs[:PAGE_SIZE]
    if shown:
        results = '<ul class="jobs">' + "\n".join(_job(j, today) for j in shown) + "</ul>"
    else:
        results = ('<p class="empty">No hay ofertas guardadas con esa búsqueda. Conviene probar con una palabra más '
                   "corta o con todo el Perú.</p>")
    pages = [page_link(page - 1, "← Anteriores")] if page > 1 else []
    if len(jobs) > PAGE_SIZE and page < MAX_PAGES:
        pages.append(page_link(page + 1, "Siguientes →"))
    links = "".join(_link(board, url) for board, url in elsewhere(job, department))
    more = f'<p class="more">La misma búsqueda en otros portales: {links}</p>' if links else ""
    return f"""<!doctype html>
<html lang="es">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{e(job + " · " if job else "")}Ofertas de trabajo en Perú</title>
<link rel="stylesheet" href="/web.css">
</head>
<body>
<header>
<h1>Ofertas de trabajo en Perú</h1>
<p>Estado, prácticas y empresas en un solo lugar.</p>
<form method="get" action="/" role="search">
<label class="wide">Puesto o carrera
<input type="search" name="puesto" value="{e(job)}" maxlength="{MAX_TEXT}" placeholder="Ejemplo: enfermera"></label>
<label>Departamento
<select name="lugar">{_options({d: d for d in DEPARTMENTS}, department, "Todo el Perú")}</select></label>
<label>Modalidad
<select name="modalidad">{_options(MODALITIES, modality, "Todas")}</select></label>
<button type="submit">Buscar</button>
</form>
</header>
<main>
{results}
<nav aria-label="Páginas">{"".join(pages)}</nav>
{more}
</main>
</body>
</html>"""
