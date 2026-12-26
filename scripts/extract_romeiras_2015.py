#!/usr/bin/env python3
"""Extract Table 1 of Romeiras et al. (2015) into data-src/local/romeiras-2015/taxa.csv.

Source: Romeiras, M.M., Catarino, S., Gomes, I., Fernandes, C., Costa, J.C.,
Caujapé-Castells, J. & Duarte, M.C. (2015), "IUCN Red List assessment of the
Cape Verde endemic flora: towards a global strategy for plant conservation in
Macaronesia", Botanical Journal of the Linnean Society 180: 413-425.

  https://api.eciencia.cv/server/api/core/bitstreams/8b124c76-ea2f-4708-985a-840b58df51bf/content

Table 1 lists all 92 endemic vascular taxa with family, islands, locations, AOO,
EOO, the 1996 national category (Leyens & Lobin) and the 2015 IUCN category and
criteria. Only the taxonomy and the two categories are taken: the quantitative
columns stay in the paper, which is copyright the Linnean Society — categories
are facts and fine to republish with a citation, the article's text is not.

Two things about the PDF:

1. **No space characters.** Its fonts emit glyphs without spaces, so every
   extractor reads "Aeoniumgorgoneum". Words are rebuilt from the horizontal
   gap between characters (`WORD_GAP`), which also restores the gaps inside
   "Brachiaria lata" where no change of case marks the boundary.

2. **Taxa wrap over two or three lines**, with the authorship continuing
   underneath. A line carrying no measurement block is treated as a
   continuation of the row above it.

The run checks itself against the totals the paper states in its own abstract
(78% threatened: 29.3% CR, 41.3% EN, 7.6% VU of 92 taxa) and fails if the
extracted categories disagree.

Usage:  uv run --with pdfplumber scripts/extract_romeiras_2015.py [--pdf PATH]
"""

from __future__ import annotations

import argparse
import csv
import re
import sys
import urllib.request
from pathlib import Path

try:
    import pdfplumber
except ModuleNotFoundError:  # pragma: no cover - build-time script, not app code
    sys.exit("pdfplumber is required: uv run --with pdfplumber scripts/extract_romeiras_2015.py")

PDF_URL = (
    "https://api.eciencia.cv/server/api/core/bitstreams/"
    "8b124c76-ea2f-4708-985a-840b58df51bf/content"
)
DATASET_ID = "romeiras-2015"
OUT = Path(__file__).resolve().parent.parent / "data-src" / "local" / DATASET_ID / "taxa.csv"

# Characters further apart than this start a new word. Intra-word gaps in this
# PDF are ~0, gaps between words ~2.5pt and between columns ~20pt.
WORD_GAP = 1.2

FAMILY = re.compile(r"^[A-Z][a-zé]+aceae$")
# A measurement cell: islands, locations, AOO or EOO. Missing values print as an
# en dash, and the islands cell is sometimes "10 (9)" — two tokens, where the
# bracketed count is the islands on which the taxon is still extant.
CELL = re.compile(r"^(?:\d+(?:\.\d+)?|\(\d+\)|[-–])$")
# Red List codes, 1996 and 2015. The 1996 national list used single letters
# (R = Raro, I = Indeterminado) that have no modern IUCN equivalent.
CODE = re.compile(r"^(?:CR|EN|VU|NT|LC|DD|NE|EX|LR|R|I)$")
CRITERIA = re.compile(r"^[ABCD]\d?[a-z()+,;iv\d\s]*$")
# The table ends at its own footnotes; after that the page returns to prose,
# which must not be swept up as a continuation of the last taxon.
TABLE_END = re.compile(r"^(?:[*†‡©]|Table\s*2|[A-Z][A-Z ]{5,}$|Figure\s*\d)")


def _parse_row(line: str) -> dict | None:
    """Split a table line into family, taxon, the two categories and criteria.

    Read left to right: the family, then the taxon up to the first measurement
    cell, then the cells, then the 1996 and 2015 categories and whatever
    criteria follow. Done by tokens rather than one regex because the number of
    cells varies — an Extinct taxon carries only dashes.
    """
    tokens = line.split()
    if len(tokens) < 4 or not FAMILY.match(tokens[0]):
        return None

    index = 1
    taxon: list[str] = []
    while index < len(tokens) and not CELL.match(tokens[index]):
        taxon.append(tokens[index])
        index += 1
    if not taxon:
        return None

    while index < len(tokens) and CELL.match(tokens[index]):
        index += 1

    if index + 1 >= len(tokens) or not CODE.match(tokens[index]) or not CODE.match(tokens[index + 1]):
        return None

    return {
        "family": tokens[0],
        "taxon": " ".join(taxon),
        "previous": tokens[index],
        "current": tokens[index + 1],
        "criteria": " ".join(tokens[index + 2 :]),
    }

FIELDS = [
    "dataset_id",
    "verbatim_name",
    "scientific_name",
    "authorship",
    "rank",
    "kingdom",
    "family",
    "vernacular_pt",
    "vernacular_kea",
    "islands",
    "establishment_means",
    "endemism",
    "national_status",
    "national_status_label",
    "national_status_source",
    "status_criteria",
    "previous_status",
    "legal_protection",
    "source_section",
    "source_page",
]
# The table holds 92 assessed taxa plus two already extinct. The abstract's
# shares are of the 92, which is what the check below compares against.
EXPECTED_SHARE = {"CR": 0.293, "EN": 0.413, "VU": 0.076}
EXPECTED_ASSESSED = 92
EXPECTED_EXTINCT = 2

RANK_MARKERS = (" subsp. ", " var. ", " ssp. ")


def _lines(page) -> list[str]:
    """Page text with word spacing rebuilt from character gaps."""
    rows: dict[int, list] = {}
    for char in page.chars:
        rows.setdefault(round(char["top"] / 2), []).append(char)

    out = []
    for _key, chars in sorted(rows.items()):
        chars.sort(key=lambda c: c["x0"])
        text = ""
        for index, char in enumerate(chars):
            if index and char["x0"] - chars[index - 1]["x1"] > WORD_GAP:
                text += " "
            text += char["text"]
        text = " ".join(text.split())
        text = text.replace("ﬂ", "fl").replace("ﬁ", "fi")
        if text:
            out.append(text)
    return out


def _split_name(taxon: str) -> tuple[str, str]:
    """Separate the scientific name from its authorship.

    The table prints "Asteriscus daltonii (Webb) Walp. subsp. vogelii (Webb)
    Greuter": the species author sits *between* the epithet and the rank
    marker. So the name is the genus, the epithet and, wherever it appears, the
    rank marker with the epithet after it; everything else is authorship.
    Dropping the infraspecific epithet would collapse distinct subspecies onto
    one name and lose their separate assessments.
    """
    tokens = taxon.split()
    if len(tokens) < 2:
        return taxon, ""

    name = tokens[:2]
    rest = tokens[2:]
    for index, token in enumerate(rest):
        if token.lower().rstrip(".") in ("subsp", "ssp", "var", "f") and index + 1 < len(rest):
            name.extend(rest[index : index + 2])
            rest = rest[:index] + rest[index + 2 :]
            break
    return " ".join(name), " ".join(rest)


def extract(pdf_path: Path) -> tuple[list[dict], list[str]]:
    rows: list[dict] = []
    warnings: list[str] = []

    with pdfplumber.open(pdf_path) as pdf:
        in_table = False
        for page_no, page in enumerate(pdf.pages):
            lines = _lines(page)
            if not any(line.startswith("Family Taxon") for line in lines) and not rows:
                continue

            for line in lines:
                if line.startswith("Family Taxon"):
                    in_table = True
                    continue
                if TABLE_END.match(line):
                    in_table = False
                    continue
                if not in_table:
                    continue

                match = _parse_row(line)
                if match:
                    taxon = match["taxon"]
                    scientific, authorship = _split_name(taxon)
                    rank = "subspecies" if any(m in f" {taxon} " for m in RANK_MARKERS) else "species"
                    rows.append(
                        {
                            "dataset_id": DATASET_ID,
                            "verbatim_name": taxon,
                            "scientific_name": scientific,
                            "authorship": authorship,
                            "rank": rank,
                            "kingdom": "Plantae",
                            "family": match["family"],
                            "vernacular_pt": "",
                            "vernacular_kea": "",
                            "islands": "",
                            "establishment_means": "native",
                            "endemism": "cabo_verde",
                            "national_status": match["current"],
                            "national_status_label": match["current"],
                            "national_status_source": DATASET_ID,
                            "status_criteria": match["criteria"],
                            "previous_status": match["previous"],
                            "legal_protection": "",
                            "source_section": "Table 1",
                            "source_page": page_no + 1,
                        }
                    )
                    continue

                # Continuation of the row above: either the rest of the name or
                # the rest of the criteria.
                if rows and line and not line[0].isdigit() and "Family Taxon" not in line:
                    if CRITERIA.match(line) and rows[-1]["status_criteria"]:
                        rows[-1]["status_criteria"] += line
                    elif re.match(r"^[A-Za-zÀ-ÿ(&.]", line) and len(line) < 60:
                        rows[-1]["verbatim_name"] += " " + line
                        scientific, authorship = _split_name(rows[-1]["verbatim_name"])
                        rows[-1]["scientific_name"] = scientific
                        rows[-1]["authorship"] = authorship

    return rows, warnings


def check(rows: list[dict]) -> None:
    """Hold the extraction against the totals the paper states about itself."""
    assessed = [row for row in rows if row["national_status"] != "EX"]
    extinct = len(rows) - len(assessed)
    if len(assessed) != EXPECTED_ASSESSED or extinct != EXPECTED_EXTINCT:
        sys.exit(
            f"expected {EXPECTED_ASSESSED} assessed taxa and {EXPECTED_EXTINCT} extinct,"
            f" extracted {len(assessed)} and {extinct} — not writing the file"
        )

    counts: dict[str, int] = {}
    for row in assessed:
        counts[row["national_status"]] = counts.get(row["national_status"], 0) + 1
    for code, share in EXPECTED_SHARE.items():
        expected = round(share * EXPECTED_ASSESSED)
        if abs(counts.get(code, 0) - expected) > 1:
            sys.exit(
                f"the paper reports {share:.1%} {code} ({expected} taxa) but"
                f" {counts.get(code, 0)} were extracted — not writing the file"
            )


def apply_corrections(rows: list[dict]) -> list[str]:
    """Apply hand corrections from corrections.csv, keyed by page and extracted name."""
    path = OUT.parent / "corrections.csv"
    if not path.exists():
        return []
    with path.open(encoding="utf-8") as handle:
        corrections = [row for row in csv.DictReader(handle) if not row["source_page"].startswith("#")]

    index: dict[tuple[str, str], list[dict]] = {}
    for row in rows:
        index.setdefault((str(row["source_page"]), row["scientific_name"]), []).append(row)

    notes: list[str] = []
    applied = 0
    for correction in corrections:
        targets = index.get((correction["source_page"], correction["scientific_name"]), [])
        if not targets:
            notes.append(
                f"stale correction: no row on page {correction['source_page']} reads"
                f" {correction['scientific_name']!r} any more"
            )
            continue
        for row in targets:
            row[correction["field"]] = correction["value"]
            applied += 1
    if applied:
        print(f"applied {applied} hand corrections from {path.name}")
    return notes


def main() -> None:
    parser = argparse.ArgumentParser(description="Extract Romeiras et al. 2015 Table 1")
    parser.add_argument("--pdf", type=Path, help="local copy of the PDF (downloaded if omitted)")
    args = parser.parse_args()

    pdf_path = args.pdf
    if pdf_path is None:
        pdf_path = Path("romeiras-2015.pdf")
        if not pdf_path.exists():
            print(f"downloading {PDF_URL}")
            urllib.request.urlretrieve(PDF_URL, pdf_path)

    rows, warnings = extract(pdf_path)
    warnings = apply_corrections(rows) + warnings
    check(rows)

    OUT.parent.mkdir(parents=True, exist_ok=True)
    with OUT.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)

    counts: dict[str, int] = {}
    for row in rows:
        counts[row["national_status"]] = counts.get(row["national_status"], 0) + 1
    print(f"wrote {len(rows)} taxa to {OUT}")
    for code, count in sorted(counts.items(), key=lambda item: -item[1]):
        print(f"  {count:3d}  {code}")
    for warning in warnings:
        print(f"  ! {warning}")


if __name__ == "__main__":
    main()
