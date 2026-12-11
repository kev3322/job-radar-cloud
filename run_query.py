"""Runs a .sql file against the database and prints the result as a table.

    python run_query.py queries/01_top_skills.sql
"""

from __future__ import annotations

import sys
from pathlib import Path

import psycopg

from jobradar_db import database_url


def as_table(columns: list[str], rows: list[tuple]) -> str:
    cells = [columns] + [["" if v is None else str(v) for v in r] for r in rows]
    widths = [max(len(row[i]) for row in cells) for i in range(len(columns))]
    line = lambda row: " | ".join(v.ljust(w) for v, w in zip(row, widths, strict=True))  # noqa: E731
    out = [line(cells[0]), "-+-".join("-" * w for w in widths)] + [line(r) for r in cells[1:]]
    return "\n".join(out) + f"\n({len(rows)} rows)"


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 1:
        print(__doc__.strip(), file=sys.stderr)
        return 2
    sql = Path(argv[0]).read_text(encoding="utf-8")
    with psycopg.connect(database_url()) as conn, conn.cursor() as cur:
        cur.execute(sql)
        while True:  # a file can hold several statements: show each one's result
            if cur.description:
                print(as_table([c.name for c in cur.description], cur.fetchall()))
            else:
                print(f"{cur.statusmessage}")
            if not cur.nextset():
                break
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
