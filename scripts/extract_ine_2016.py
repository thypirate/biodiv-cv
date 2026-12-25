#!/usr/bin/env python3
"""Extract the biodiversity tables of INE's Estatísticas do Ambiente 2016 into
data-src/local/ine-2016/measurements.csv.

Source: Instituto Nacional de Estatística (INE), "Estatísticas do Ambiente
2016", section 1.2 "Cobertura do solo, ecossistemas e biodiversidade".

  https://unstats.un.org/unsd/environment/Compendia/Cabo%20Verde,%20Environmental%20Statistics,%202016,%20Portuguese.pdf

Five tables are read:

  1.2-1  known terrestrial species by taxonomic group (2005, 2013, 2016)
  1.2-2  known terrestrial species by island (2016)
  1.2-3  endemic terrestrial species by taxonomic group (2005, 2016)
  1.2-4  endemic terrestrial species by island (2016)
  1.2-5  protected-area surface, terrestrial and marine, by island (2015)

Each becomes `measurements.csv` rows: aggregates from a report keep their
meaning as a measurement attached to a place, a period and a group, rather than
being forced into occurrence records.

Two notes on fidelity. The tables print group totals ("Total", "Plantas:",
"Animais:") alongside their parts, so those rows are kept but marked
`is_total=yes` with the parts named in the remarks — a consumer that sums
everything would otherwise double-count. And every total the source prints is
checked against the sum of its parts; a mismatch fails the run rather than
writing a number nobody verified.

Usage:  uv run --with pdfplumber scripts/extract_ine_2016.py [--pdf PATH]
"""

from __future__ import annotations

import argparse
import csv
import itertools
import re
import sys
import unicodedata
import urllib.request
from pathlib import Path

try:
    import pdfplumber
except ModuleNotFoundError:  # pragma: no cover - build-time script, not app code
    sys.exit("pdfplumber is required: uv run --with pdfplumber scripts/extract_ine_2016.py")

PDF_URL = (
    "https://unstats.un.org/unsd/environment/Compendia/"
    "Cabo%20Verde,%20Environmental%20Statistics,%202016,%20Portuguese.pdf"
)
DATASET_ID = "ine-2016"
OUT = Path(__file__).resolve().parent.parent / "data-src" / "local" / DATASET_ID / "measurements.csv"

# Island labels as INE prints them -> the ids in app/data/reference.py. The two
# uninhabited islets are not islands in that list, so they carry no island_id
# and keep their printed label instead.
ISLANDS = {
    "Santo Antão": "santo-antao",
    "S. Vicente": "sao-vicente",
    "Santa Luzia": "santa-luzia",
    "S. Nicolau": "sao-nicolau",
    "Sal": "sal",
    "Boavista": "boa-vista",
    "Boa Vista": "boa-vista",
    "Maio": "maio",
    "Santiago": "santiago",
    "Fogo": "fogo",
    "Brava": "brava",
    "Cabo Verde": "",
    "Ilhéu Branco": "",
    "Ilhéu Raso": "",
    "Ilhéu Branco e Raso": "",
}

# Taxonomic groups as the by-group tables print them, in order. A trailing
# colon marks a total over the rows that follow it.
GROUP_PARTS = {
    "Total": ("Fungos", "Líquenes", "Plantas:", "Animais:"),
    "Plantas:": ("Espermatófitas", "Briófitas", "Pteridófitas"),
    "Animais:": ("Artrópodes", "Cordados", "Moluscos"),
}
GROUPS = (
    "Total",
    "Fungos",
    "Líquenes",
    "Plantas:",
    "Espermatófitas",
    "Briófitas",
    "Pteridófitas",
    "Animais:",
    "Artrópodes",
    "Cordados",
    "Moluscos",
)

FIELDS = [
    "measurement_id",
    "dataset_id",
    "event_date",
    "island_id",
    "location_id",
    "location_label",
    "scientific_name",
    "measurement_type",
    "measurement_value",
    "value_min",
    "value_max",
    "value_qualifier",
    "measurement_unit",
    "taxonomic_group",
    "is_total",
    "measurement_remarks",
    "source_section",
    "license",
    "spatial_scope",
    "coverage",
    "survey_method",
    "series_id",
]
LICENSE = "attribution required (not stated)"


def _slug(value: str) -> str:
    text = unicodedata.normalize("NFKD", value or "")
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    return re.sub(r"[^a-z0-9]+", "-", text.casefold()).strip("-") or "-"


def _scope(label: str) -> str:
    return "national" if label == "Cabo Verde" else "island_wide"


def _place(label: str, island_id: str) -> str:
    return island_id or _slug(label)


def _series_id(
    scope: str, place: str, measurement_type: str, group: str, unit: str = "species"
) -> str:
    return f"{scope}:{place}:{measurement_type}:{unit}:-:{_slug(group)}"


def _number(text: str) -> float:
    """Portuguese formatting: space (or thin space) groups thousands, comma is the decimal point."""
    cleaned = text.replace(" ", "").replace(" ", "").replace(" ", "").replace(",", ".")
    return float(cleaned)


def _lines(pdf, caption: str) -> list[str]:
    """The lines following a table caption, up to its source note.

    The caption also appears in the contents list. There it is followed by dot
    leaders and a page number — sometimes on the next line, because long
    captions wrap — so a block with no numeric row is treated as the contents
    entry and the search moves on to the next page.
    """
    for page in pdf.pages:
        text = page.extract_text() or ""
        if caption not in text:
            continue
        collected: list[str] = []
        started = False
        for raw in text.split("\n"):
            line = " ".join(raw.split())
            if caption in line:
                started = True
                continue
            if not started:
                continue
            if line.startswith(("Fonte", "Nota", "(*)", "Estatísticas do Ambiente")):
                break
            if line and "...." not in line:
                collected.append(line)
        if any(re.search(r"\d", line) for line in collected) and not any(
            line.startswith("Tabela") for line in collected
        ):
            return collected
    raise SystemExit(f"caption not found: {caption}")


def _numbers(text: str, expected: int, check=None) -> list[float | None] | None:
    """The numbers on a table line, as a list of `expected` values.

    Thousands are separated by a space, so "1 321,28" is one number while
    "26 158" is two, and the two cases are indistinguishable on their own:
    "Santiago 60 132 519 1 204 1915" needs 1+204 joined and 60+132 left alone.
    So every way of joining the row down to `expected` values is tried, and
    `check` — the total the source itself prints — decides which is right. A
    row with no valid reading is skipped rather than guessed at.
    """
    tokens = text.split()
    joins = len(tokens) - expected
    if joins < 0:
        return None

    positions = [
        index for index in range(len(tokens) - 1)
        if re.fullmatch(r"\d{1,3}", tokens[index])
        and re.fullmatch(r"\d{3}(?:,\d+)?", tokens[index + 1])
    ]
    for chosen in itertools.combinations(positions, joins):
        if any(b - a < 2 for a, b in itertools.pairwise(chosen)):  # overlapping joins
            continue
        merged = list(tokens)
        for index in reversed(chosen):
            merged[index : index + 2] = [merged[index] + merged[index + 1]]
        try:
            values = [None if token == "-" else _number(token) for token in merged]
        except ValueError:
            continue
        if check is None or check(values):
            return values
    return None


def _rows(lines: list[str], labels, expected: int, check=None):
    """Yield (label, numbers) per table line.

    Long row labels wrap, and the wrap can straddle the numbers: Santo Antão is
    printed as "Santo" / "26 158 617 794 1595" / "Antão". So a line of bare
    numbers takes its label from the text lines around it, trying the fragment
    before it, both joined, and the one after, keeping whichever is a label
    this table knows.
    """
    fragments = [
        index for index, line in enumerate(lines)
        if not re.search(r"\d", line) and not line.endswith(":")
    ]

    for index, line in enumerate(lines):
        if not re.search(r"\d", line):
            continue

        parsed = _row_values(line, labels, expected, check)
        if parsed:
            yield parsed
            continue

        numbers = _numbers(line, expected, check)
        if numbers is None:
            continue
        before = [lines[i] for i in fragments if i < index][-1:]
        after = [lines[i] for i in fragments if i > index][:1]
        for candidate in (" ".join(before + after), " ".join(before), " ".join(after)):
            if candidate in labels:
                yield candidate, numbers
                break


def _row_values(line: str, labels, expected: int, check=None) -> tuple[str, list] | None:
    """Split a table line into its label and its numbers."""
    for label in sorted(labels, key=len, reverse=True):
        if line.startswith(label):
            rest = line[len(label):].strip()
            if not rest:
                return None
            numbers = _numbers(rest, expected, check)
            return (label, numbers) if numbers else None
    return None


def _check_totals(values: dict[str, float], table: str, column: str) -> None:
    for total, parts in GROUP_PARTS.items():
        if total in values and all(part in values for part in parts):
            expected = sum(values[part] for part in parts)
            if abs(values[total] - expected) > 0.01:
                raise SystemExit(
                    f"{table} ({column}): printed {total} is {values[total]:g} but its parts"
                    f" sum to {expected:g} — parsing is wrong, not writing the file"
                )


def _by_group(pdf, caption: str, years: list[str], measurement_type: str, table: str) -> list[dict]:
    lines = _lines(pdf, caption)
    columns: dict[str, dict[str, float]] = {year: {} for year in years}
    for label, numbers in _rows(lines, GROUPS, len(years)):
        for year, value in zip(years, numbers):
            columns[year][label] = value

    rows = []
    for year in years:
        _check_totals(columns[year], table, year)
        for label in GROUPS:
            if label not in columns[year]:
                continue
            group = label.rstrip(":")
            parts = GROUP_PARTS.get(label)
            rows.append(
                {
                    "event_date": year,
                    "island_id": "",
                    "location_label": "Cabo Verde",
                    "spatial_scope": "national",
                    "coverage": "Cabo Verde",
                    "survey_method": "",
                    "series_id": _series_id("national", "cabo-verde", measurement_type, group),
                    "measurement_type": measurement_type,
                    "measurement_value": f"{columns[year][label]:g}",
                    "measurement_unit": "species",
                    "taxonomic_group": group,
                    "is_total": "yes" if parts else "no",
                    "measurement_remarks": (
                        f"group: {group}; total of {', '.join(p.rstrip(':') for p in parts)}"
                        if parts else f"group: {group}"
                    ),
                    "source_section": f"{table} ({caption})",
                }
            )
    return rows


def _by_island(pdf, caption: str, year: str, measurement_type: str, table: str) -> list[dict]:
    lines = _lines(pdf, caption)
    group_columns = ("Fungos", "Líquenes", "Plantas", "Animais", "Total")
    rows = []
    def totals_agree(values) -> bool:
        return None not in values and abs(values[-1] - sum(values[:-1])) < 0.01

    for label, numbers in _rows(lines, ISLANDS, len(group_columns), totals_agree):
        for group, value in zip(group_columns, numbers):
            island_id = ISLANDS[label]
            scope = _scope(label)
            place = _place(label, island_id)
            rows.append(
                {
                    "event_date": year,
                    "island_id": island_id,
                    "location_label": label,
                    "spatial_scope": scope,
                    "coverage": label,
                    "survey_method": "",
                    "series_id": _series_id(scope, place, measurement_type, group),
                    "measurement_type": measurement_type,
                    "measurement_value": f"{value:g}",
                    "measurement_unit": "species",
                    "taxonomic_group": group,
                    "is_total": "yes" if group == "Total" else "no",
                    "measurement_remarks": (
                        "group: Total; total of Fungos, Líquenes, Plantas, Animais"
                        if group == "Total" else f"group: {group}"
                    ),
                    "source_section": f"{table} ({caption})",
                }
            )
    return rows


def _protected_areas(pdf, caption: str, table: str) -> list[dict]:
    """Table 1.2-5: terrestrial and marine surface per island, in km²."""
    lines = _lines(pdf, caption)
    rows = []
    # Printed as: terrestrial km², terrestrial %, marine km², marine %. Only the
    # national row states a marine share; an island prints "-", or leaves the
    # cell out altogether when it has no marine protected area — so a row
    # carries four values or three.
    readings = {label: numbers for label, numbers in _rows(lines, ISLANDS, 3)}
    readings.update({label: numbers for label, numbers in _rows(lines, ISLANDS, 4)})

    for label, numbers in readings.items():
        numbers = [*numbers, None] if len(numbers) == 3 else numbers
        for realm, value, share in (
            ("terrestrial", numbers[0], numbers[1]),
            ("marine", numbers[2], numbers[3]),
        ):
            island_id = ISLANDS[label]
            scope = _scope(label)
            place = _place(label, island_id)
            rows.append(
                {
                    "event_date": "2015",
                    "island_id": island_id,
                    "location_label": label,
                    "spatial_scope": scope,
                    "coverage": label,
                    "survey_method": "",
                    "series_id": _series_id(
                        scope, place, "protected_area_extent", realm, unit="km2"
                    ),
                    "measurement_type": "protected_area_extent",
                    "measurement_value": f"{value:g}",
                    "measurement_unit": "km2",
                    "taxonomic_group": "",
                    "is_total": "no",
                    "measurement_remarks": (
                        f"{realm} protected areas"
                        + (f"; {share:g}% of the {realm} surface" if share is not None else "")
                    ),
                    "source_section": f"{table} ({caption})",
                }
            )
    return rows


def extract(pdf_path: Path) -> list[dict]:
    with pdfplumber.open(pdf_path) as pdf:
        rows = [
            *_by_group(
                pdf,
                "Tabela 1.2-1",
                ["2005", "2013", "2016"],
                "species_count",
                "Tabela 1.2-1 – Espécies terrestres conhecidas em Cabo Verde",
            ),
            *_by_island(
                pdf,
                "Tabela 1.2-2",
                "2016",
                "species_count",
                "Tabela 1.2-2 – Espécies terrestres conhecidas, por ilha",
            ),
            *_by_group(
                pdf,
                "Tabela 1.2-3",
                ["2005", "2016"],
                "endemic_species_count",
                "Tabela 1.2-3 – Espécies terrestres endémicas de Cabo Verde",
            ),
            *_by_island(
                pdf,
                "Tabela 1.2-4",
                "2016",
                "endemic_species_count",
                "Tabela 1.2-4 – Espécies terrestres endémicas, por ilha",
            ),
            *_protected_areas(
                pdf,
                "Tabela 1.2-5",
                "Tabela 1.2-5 – Superfície e proporção das áreas protegidas, por ilha",
            ),
        ]

    for index, row in enumerate(rows, start=1):
        row.update(
            {
                "measurement_id": f"{DATASET_ID}-{index:03d}",
                "dataset_id": DATASET_ID,
                "location_id": "",
                "scientific_name": "",
                "value_min": "",
                "value_max": "",
                "value_qualifier": "exact",
                "license": LICENSE,
            }
        )
    return rows


def main() -> None:
    parser = argparse.ArgumentParser(description="Extract INE 2016 biodiversity tables")
    parser.add_argument("--pdf", type=Path, help="local copy of the PDF (downloaded if omitted)")
    args = parser.parse_args()

    pdf_path = args.pdf
    if pdf_path is None:
        pdf_path = Path("ine-2016.pdf")
        if not pdf_path.exists():
            print(f"downloading {PDF_URL}")
            urllib.request.urlretrieve(PDF_URL, pdf_path)

    rows = extract(pdf_path)

    OUT.parent.mkdir(parents=True, exist_ok=True)
    with OUT.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows({field: row[field] for field in FIELDS} for row in rows)

    print(f"wrote {len(rows)} measurements to {OUT}")
    counts: dict[str, int] = {}
    for row in rows:
        counts[row["source_section"]] = counts.get(row["source_section"], 0) + 1
    for section, count in sorted(counts.items()):
        print(f"  {count:4d}  {section}")


if __name__ == "__main__":
    main()
