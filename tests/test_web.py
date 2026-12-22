"""The search page for people (jobradar_db/web.py)."""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone

import pytest

from factories import make_job
from jobradar_db import web
from jobradar_db.store import save_jobs

EVIL = "\"><script>alert(1)</script><img src=x onerror=alert(1)>'"


def titles(resp) -> list[str]:
    assert resp.status_code == 200, resp.text
    return re.findall(r"<h2>(.*?)</h2>", resp.text)


@pytest.fixture
def page(client, conn):
    today = datetime.now(timezone(timedelta(hours=-5))).date()
    save_jobs(conn, [
        make_job("p1", title="Enfermero asistencial", location="Junín, Peru", modality="onsite", score=60,
                 study="Título de enfermería", closes_on=today.isoformat()),
        make_job("p2", title="Especialista II", location="San Isidro, LIM, Peru", modality="hybrid", score=59,
                 study="Bachiller en Contabilidad"),
        make_job("p3", title="Obrero", location="Huancavelica, Peru", modality="onsite", score=58),
        make_job("p4", title="Contador", location="Santiago, Chile", countries=["Chile"], score=57),
        make_job("p5", title="Enfermera de ayer", closes_on=(today - timedelta(days=1)).isoformat()),
    ], passed_keys=set())
    return client


@pytest.mark.parametrize("query, expected", [
    ("puesto=Enfermera", ["Enfermero asistencial"]),             # other gender; the closed one is hidden
    ("puesto=enfermería&lugar=Junín", ["Enfermero asistencial"]),
    ("puesto=contadora", ["Especialista II"]),                    # found by the degree; the job in Chile is not shown
    ("lugar=Lima", ["Especialista II"]),                          # written "LIM" by the job board
    ("lugar=Ica", []),                                            # not Huancavelica
    ("puesto=obrero&modalidad=remote", []),
    ("puesto=obrero&modalidad=moon&lugar=Atlantis", ["Obrero"]),  # unknown choices count as "all"
])
def test_search(page, query, expected):
    assert titles(page.get(f"/?{query}")) == expected


def test_jobs_with_the_word_in_the_title_go_first(page, conn):
    save_jobs(conn, [make_job("p6", title="Contadora general", score=10)], passed_keys=set())
    assert titles(page.get("/?puesto=contador")) == ["Contadora general", "Especialista II"]


def test_a_job_is_shown_with_what_matters_to_apply(page):
    html = page.get("/?puesto=enfermera").text
    for text in ("Acme · Junín, Peru", "Cierra hoy", "Presencial", "Título de enfermería", "Ver oferta y postular",
                 'href="https://example.com/p1" target="_blank" rel="noopener noreferrer"',
                 "https://pe.computrabajo.com/trabajo-de-enfermera"):
        assert text in html
    assert 'value="enfermera"' in html  # the form keeps the search


def test_pages(client, conn):
    save_jobs(conn, [make_job(f"m{i}", title=f"Mozo {i}") for i in range(web.PAGE_SIZE + 1)], passed_keys=set())
    first, second = client.get("/?puesto=mozo"), client.get("/?puesto=mozo&pagina=2")
    assert len(titles(first)) == web.PAGE_SIZE and len(titles(second)) == 1
    assert "Siguientes" in first.text and "Anteriores" not in first.text
    assert "Anteriores" in second.text and "Siguientes" not in second.text
    assert client.get("/?pagina=0").status_code == client.get("/?pagina=101").status_code == 422


@pytest.mark.parametrize("typed, words", [
    ("", None), ("x", None), ("Enfermería", ["enfermer"]), ("médico", ["medic"]), ("ventas", ["ventas"]),
    ("abogada", ["abogad", "derecho"]), ("Ingeniera Civil", ["ingeniero civil", "ingeniera civil", "ingenieria civil",
                                                             "ing. civil"]),
    ("asistente social", ["asistente social"]), ("Técnica dental", ["tecnica dental", "tecnico dental"]),
    ("supervisora de ventas", ["supervisora de ventas", "supervisor de ventas"]),
    ("operador minero", ["operador minero", "operadora minero"]),
    ("trabajadora social", ["trabajador social", "trabajadora social", "trabajo social"]),
])
def test_search_words(typed, words):
    assert web.search_words(typed) == words


def test_links_to_other_boards():
    assert dict(web.elsewhere("Técnico en enfermería", "La Libertad")) == {
        "Computrabajo": "https://pe.computrabajo.com/trabajo-de-tecnico-en-enfermeria-en-la-libertad",
        "Bumeran": "https://www.bumeran.com.pe/en-la-libertad/empleos-busqueda-tecnico-en-enfermeria.html"}
    assert web.elsewhere("¿?", "") == []


def test_salary_and_unknown_work_mode(client, conn):
    save_jobs(conn, [make_job("s", title="Mozo", modality="unknown")], passed_keys=set())
    conn.execute("UPDATE jobs SET salary_usd_month_min = 1234.5 WHERE title = 'Mozo'")
    html = client.get("/?puesto=mozo").text
    assert '<p class="tags"><span class="tag">Aprox. US$ 1,234 al mes</span></p>' in html


def test_deadline_words():
    today = date(2026, 12, 21)
    assert "mañana" in web._deadline(date(2026, 12, 22), today)
    assert web._deadline(date(2027, 1, 5), today) == '<span class="tag">Cierra el 05/01/2027</span>'


# --- Security ---

@pytest.mark.parametrize("field", ["puesto", "lugar", "modalidad"])
def test_reflected_xss(client, field):
    html = client.get("/", params={field: EVIL}).text
    assert "<script" not in html and "<img" not in html


def test_stored_xss_from_a_job_board(client, conn):
    save_jobs(conn, [make_job("x", title=EVIL, company=EVIL, study=EVIL, location=EVIL[:50])], passed_keys=set())
    html = client.get("/?puesto=script").text
    assert "&lt;script&gt;" in html and "<script" not in html and "<img" not in html


def test_only_web_links_are_written():
    assert web._link("x", "javascript:alert(1)") == "" == web._link("x", "data:text/html,x")
    assert '"&gt;' not in web._link("x", 'https://a.example/"><script>') and "<script" not in web._link(
        "x", 'https://a.example/"><script>')


def test_the_page_forbids_scripts_and_frames(client):
    resp = client.get("/")
    csp = resp.headers["Content-Security-Policy"]
    assert csp.startswith("default-src 'none'") and "script-src" not in csp and "unsafe" not in csp
    assert "frame-ancestors 'none'" in csp and "form-action 'self'" in csp
    assert "<script" not in resp.text and "style=" not in resp.text
    assert resp.headers["X-Content-Type-Options"] == "nosniff"
    css = client.get("/web.css")
    assert css.headers["content-type"].startswith("text/css") and "url(" not in css.text


@pytest.mark.parametrize("text", [
    "\x00", "a\x00b", "\r\nSet-Cookie: x=1", "' OR 1=1 --", "%", "a" * 5000, "🙂", "\ud7ff"])
def test_odd_text_never_breaks_the_page(client, text):
    assert client.get("/", params={"puesto": text}).status_code == 200
    assert client.post("/").status_code == 405
