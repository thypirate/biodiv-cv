#!/usr/bin/env python3
"""Extract the legally protected species list from Decreto-Lei nº 8/2022 into
data-src/local/decreto-lei-8-2022/taxa.csv.

Source: Boletim Oficial, I Série nº 36, 6 April 2022, "Estabelece medidas de
conservação e proteção das espécies da flora e da fauna objeto de proteção
especial". Annex I is flora (lichens, bryophytes, pteridophytes, seed plants),
Annex II is fauna.

  https://www.biosfera1.com/wp-content/uploads/2022/10/Decreto-Lei-n.o-8-2022_06-de-abril_medidas-de-conservacao-e-protecao-de-....pdf

Three things about this PDF shape the code below.

1. **Dropped ligatures.** The embedded Century Schoolbook fonts encode "fi" and
   "fl" as one glyph whose encoding carries only the second letter, so every
   extractor reads "filamentosa" as "ilamentosa" and "flora" as "lora". That
   glyph is still twice as wide as a normal "i"/"l", so `_repair_ligatures`
   restores the missing "f" by comparing each glyph with the median width for
   its own font and size. Nothing else about the text is altered.

2. **Rows come from the column rules, not from horizontal lines.** Many of the
   horizontal rules are missing, which makes pdfplumber merge neighbouring
   records. The vertical rules, though, are drawn one short segment per cell, so
   the gaps between those segments give exact row boundaries. Tables are
   therefore rebuilt from the vertical segments alone (`_tables`), which also
   separates the two or three tables that share some pages.

3. **Shifting columns.** Headers vary by table ("Espécie"/"Espécies"/"Nome",
   "Endemismo"/"Origem", sometimes "Nome comum"), and the Espermatófitas table
   puts Endemismo *before* Categoria. Columns are mapped by header text, never
   by position; a table whose header has no recognisable name column is skipped
   and reported.

Names are written verbatim. `national_status_label` and `endemism_label` keep
what the decree printed, with the normalised code beside them — the national
list uses older categories (R, I, LR) that have no modern IUCN equivalent, so
nothing is mapped onto current codes. Malformed category labels (stray
brackets, OCR digits and typos) are repaired to their clean spelling; readable
variants the source prints are kept. GBIF keys are not resolved here; that
happens in scripts/build_local_seed.py.

Usage:  uv run --with pdfplumber scripts/extract_decreto_8_2022.py [--pdf PATH]
"""

from __future__ import annotations

import argparse
import csv
import itertools
import re
import statistics
import sys
import unicodedata
import urllib.request
from pathlib import Path

try:
    import pdfplumber
except ModuleNotFoundError:  # pragma: no cover - build-time script, not app code
    sys.exit("pdfplumber is required: uv run --with pdfplumber scripts/extract_decreto_8_2022.py")

PDF_URL = (
    "https://www.biosfera1.com/wp-content/uploads/2022/10/"
    "Decreto-Lei-n.o-8-2022_06-de-abril_medidas-de-conservacao-e-protecao-de-....pdf"
)
DATASET_ID = "decreto-lei-8-2022"
OUT = Path(__file__).resolve().parent.parent / "data-src" / "local" / DATASET_ID / "taxa.csv"

# Pages holding the annex tables (0-based). From page 44 on, the same issue of
# the Boletim Oficial prints unrelated legislation.
ANNEX_I_PAGES = range(9, 18)
ANNEX_II_PAGES = range(17, 44)

# A rule segment shorter than this is page furniture (the barcode down the
# margin is drawn as hundreds of 0.5pt slivers), not a cell edge.
MIN_SEGMENT = 5.0

# Header cell text -> field, after folding to lower-case ASCII.
COLUMNS = {
    "familia": "family",
    "especie": "name",
    "especies": "name",
    "nome": "name",
    "especies de liquenes": "name",
    "especies de briofitas": "name",
    "especies de pteridofitas": "name",
    "especies de espermatofitas": "name",
    "especie de repteis terrestres": "name",
    "categoria": "status",
    "endemismo": "endemism",
    "origem": "origin",
    "nome comum": "vernacular",
}

GROUP_HEADINGS = re.compile(
    r"^(MOLUSCOS|ARACN[ÍI]DOS|ARACN[ÍI]DEOS|INSECTOS|INSETOS|CORAIS"
    r"|R[ÉE]PTEIS TERRESTRES|R[ÉE]PTEIS MARINHOS|REPTEIS MARINHOS|AVES"
    r"|MAM[ÍI]FEROS MARINHOS|PEIXES|Moluscos terrestres|Moluscos marinhos"
    r"|Moluscos extramarinhos de .gua doce)$"
)
INSECT_ORDERS = re.compile(
    r"^(Ephemeroptera|Zygentoma|Orthoptera|Thysanoptera|Hemiptera"
    r"|Plannipennia / Neuroptera|Coleoptera|Strepsiptera|Trichoptera|Lepidoptera"
    r"|Diptera|Hymenoptera|Odonata|Blattodea|Blattaria|Dermaptera|Isoptera"
    r"|Mantodea|Psocoptera|Psocoptera / Psocodea|Psocodea|Siphonaptera"
    r"|Embioptera)$"
)
# Annex I names its groups in the header of the name column.
FLORA_GROUPS = {
    "especies de liquenes": ("Líquenes", "Fungi"),
    "especies de briofitas": ("Briófitas", "Plantae"),
    "especies de pteridofitas": ("Pteridófitas", "Plantae"),
    "especies de espermatofitas": ("Espermatófitas", "Plantae"),
}

# The decree's own categories. Spelling varies in the source ("Critico",
# "CritIco"), and a bracketed code always wins over the label.
STATUS_CODES = {
    "em perigo critico": "CR",
    "em perigo": "EN",
    "vulneravel": "VU",
    "raro": "R",
    "indeterminado": "I",
    "risco baixo": "LR",
    "pouco preocupante": "LC",
    "quase ameacada": "NT",
    "quase ameacado": "NT",
    "dados insuficientes": "DD",
    "nao avaliado": "NE",
    "desaparecido": "PA",
    "extinto": "EX",
    "dados deficientes": "DD",
    # English spellings appear once or twice in the source.
    "vulnerable": "VU",
    "endangered": "EN",
    "rare": "R",
}
# Typographical errors in the category column; the bracketed code is repaired
# from the parsed code, so only the words themselves need a small fix list.
STATUS_TYPOS = {
    "CritIco": "Crítico",
    "ameaçadada": "ameaçada",
    "Vulnerable": "Vulnerável",
}
ENDEMISM = {
    "endemica": "cabo_verde",
    "endemico": "cabo_verde",
    "macaronesica": "macaronesia",
    "macaronesico": "macaronesia",
}
ESTABLISHMENT = {
    "nativo": "native",
    "nativa": "native",
    "endemica": "native",
    "endemico": "native",
    "introduzido": "introduced",
    "introduzida": "introduced",
    "acidental": "vagrant",
    "ocasional": "vagrant",
}
# A doubled "ll" is sometimes drawn as one wide glyph too, and no measurement
# can tell it from an "fl" ligature — both come through as a double-width "l".
# These are the words where the repair guesses "fl" but the name is really
# "ll"; each was checked against the GBIF backbone. Keyed by the repaired form.
LIGATURE_FIXUPS = {
    "Pseudocypheflaria": "Pseudocyphellaria",
}

# Tokens that continue a scientific name instead of starting the authorship.
NAME_CONNECTORS = {"ssp.", "ssp", "subsp.", "var.", "f.", "sp.", "spp.", "x"}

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
    "establishment_means_label",
    "endemism",
    "endemism_label",
    "national_status",
    "national_status_label",
    "national_status_source",
    "legal_protection",
    "source_section",
    "source_page",
]


def fold(text: str) -> str:
    """Lower-case, accent-stripped, whitespace-collapsed — for dictionary lookups."""
    ascii_text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return " ".join(ascii_text.lower().split())


def _repair_ligatures(pages) -> int:
    """Restore the "f" that this PDF's fi/fl ligature glyphs drop. Mutates chars.

    The yardstick is the median width-per-point of each glyph across the whole
    document, not per font and size: some font-and-size combinations appear
    *only* as ligatures (every 9pt italic "l" in this PDF is one), so their own
    median would be the ligature width and they would never be repaired. Normal
    glyphs outnumber ligatures by an order of magnitude, so the document-wide
    median is the normal width, and a narrow font's glyph only ever falls below
    the threshold — never above it.
    """
    ratios: dict[str, list[float]] = {}
    for page in pages:
        for char in page.chars:
            if char["text"] in ("i", "l", "f") and char["size"]:
                ratios.setdefault(char["text"], []).append(char["width"] / char["size"])
    medians = {glyph: statistics.median(values) for glyph, values in ratios.items()}

    repaired = 0
    for page in pages:
        for char in page.chars:
            glyph = char["text"]
            if glyph in ("i", "l", "f") and char["size"]:
                normal = medians.get(glyph)
                if normal and char["width"] / char["size"] > normal * 1.45:
                    char["text"] = "f" + glyph
                    repaired += 1
    return repaired


def _segments(page) -> list[tuple[float, float, float]]:
    """Cell-height vertical rule segments as (x, top, bottom)."""
    out = []
    for edge in page.vertical_edges:
        height = edge["bottom"] - edge["top"]
        if height >= MIN_SEGMENT and 20 < edge["x0"] < page.width - 20:
            out.append((round(edge["x0"], 1), round(edge["top"], 1), round(edge["bottom"], 1)))
    return sorted(set(out))


def _tables(page) -> list[tuple[list[float], list[tuple[float, float]]]]:
    """Rebuild each table on the page as (column bounds, row bands).

    Grouped by vertical extent: rules belonging to one table span the same band
    of the page, so a page carrying two or three tables yields one entry each.
    """
    bands: list[dict] = []
    for x, top, bottom in _segments(page):
        for band in bands:
            if top < band["bottom"] + 2 and bottom > band["top"] - 2:
                band["top"] = min(band["top"], top)
                band["bottom"] = max(band["bottom"], bottom)
                band["segments"].append((x, top, bottom))
                break
        else:
            bands.append({"top": top, "bottom": bottom, "segments": [(x, top, bottom)]})

    tables = []
    for band in bands:
        columns = sorted({x for x, _, _ in band["segments"]})
        if len(columns) < 3:
            continue
        # Row boundaries: every segment edge, deduplicated to ~1pt.
        edges: list[float] = []
        for _x, top, bottom in band["segments"]:
            edges.extend((top, bottom))
        ordered: list[float] = []
        for value in sorted(edges):
            if not ordered or value - ordered[-1] > 2:
                ordered.append(value)
        rows = [
            (top, bottom)
            for top, bottom in itertools.pairwise(ordered)
            if bottom - top >= MIN_SEGMENT
        ]
        if rows:
            tables.append((columns, rows))
    return tables


def _cell(page, x0: float, x1: float, top: float, bottom: float) -> str:
    """Text of one cell, lines joined, with the chars taken in reading order."""
    inside = [
        char for char in page.chars
        if x0 - 1 <= (char["x0"] + char["x1"]) / 2 <= x1 + 1
        and top - 1 <= (char["top"] + char["bottom"]) / 2 <= bottom + 1
    ]
    lines: dict[int, list] = {}
    for char in inside:
        lines.setdefault(round(char["top"] / 3), []).append(char)
    parts = [
        "".join(char["text"] for char in sorted(group, key=lambda c: c["x0"]))
        for _, group in sorted(lines.items())
    ]
    text = " ".join(" ".join(parts).split())
    for repaired, correct in LIGATURE_FIXUPS.items():
        text = text.replace(repaired, correct)
    return text


def _split_name(text: str) -> tuple[str, str]:
    """Separate the scientific name from the authorship printed with it.

    The name runs until a token that looks like an author: an opening bracket,
    or a capitalised word that is not a rank connector ("ssp.", "var.", …).
    """
    tokens = text.split()
    if not tokens:
        return "", ""
    name = [tokens[0]]
    index = 1
    # A parenthesised subgenus belongs to the name: "Bulinus (Pyrgophysa) forskalii".
    if len(tokens) > 2 and re.fullmatch(r"\([A-Z][a-zé]+\)", tokens[1]):
        name.append(tokens[1])
        index = 2
    while index < len(tokens):
        token = tokens[index]
        if token.startswith("("):
            break
        if token.lower() in NAME_CONNECTORS:
            name.append(token)
            index += 1
            # The decree sometimes capitalises the epithet after a rank marker
            # ("ssp. Braithwaitii"); it belongs to the name, not the authorship.
            if index < len(tokens) and not tokens[index].startswith("("):
                name.append(tokens[index])
                index += 1
            continue
        if token[0].isupper() or token in ("&", "/", "ex"):
            break
        name.append(token)
        index += 1
    return " ".join(name), " ".join(tokens[index:])


def _rank(name: str) -> str:
    lowered = f" {name.lower()} "
    if " spp. " in lowered or " spp " in lowered or " sp. " in lowered or " sp " in lowered:
        return "genus"
    if any(marker in lowered for marker in (" ssp. ", " ssp ", " subsp. ", " var. ", " f. ")):
        return "subspecies"
    return "species" if len(name.split()) >= 2 else "genus"


def _clean_status_label(label: str, code: str) -> str:
    """Repair malformed brackets and typo words, keeping readable source variants."""
    if "(" in label:
        label = f"{label.split('(', 1)[0].strip()} ({code})"
    for typo, fixed in STATUS_TYPOS.items():
        label = label.replace(typo, fixed)
    return label


def _status(text: str) -> tuple[str, str]:
    """(code, label) for a category cell, or ("", "") if it is not one.

    A bracketed code in the source wins, then the Portuguese label, then a bare
    code printed on its own ("DD"). Anything else is *not* stored: on a handful
    of rows the name column overflows into this one, and serving "ticus
    (Giordani" as a threat category would be worse than serving nothing. The
    caller reports those rows instead. The label keeps readable source
    spellings, but its bracketed code and spacing are rebuilt from the code.
    """
    label = " ".join(text.split())
    if not label:
        return "", ""

    bracketed = re.search(r"\(([A-Za-z]{1,2})\)", label)
    if bracketed:
        code = bracketed.group(1).upper()
    else:
        folded = fold(re.sub(r"\(.*?\)", "", label))
        code = next((value for phrase, value in STATUS_CODES.items() if folded.startswith(phrase)), "")
        if not code and re.fullmatch(r"[A-Z]{1,2}", label):
            code = label

    if not code:
        return "", ""
    return code, _clean_status_label(label, code)


def _assign_headings(tables, headings) -> dict[int, str]:
    """Match each group heading on a page to the table it labels.

    A heading normally titles the table printed below it. The marine-reptile
    section is the exception: its heading sits *under* its table, and the table
    below that one already carries a nearer title of its own. So a heading whose
    table-below is better explained by a closer heading labels the table above
    it instead.
    """
    tops = [rows[0][0] for _columns, rows in tables]
    bottoms = [rows[-1][1] for _columns, rows in tables]
    titles: dict[int, str] = {}

    for position, (heading_top, text) in enumerate(headings):
        below = [i for i, top in enumerate(tops) if 0 < top - heading_top <= 60]
        if below:
            index = below[0]
            closer = [
                other_top for other_position, (other_top, _other) in enumerate(headings)
                if other_position != position
                and 0 < tops[index] - other_top < tops[index] - heading_top
            ]
            if not closer:
                titles[index] = text
                continue
        above = [i for i, bottom in enumerate(bottoms) if 0 < heading_top - bottom <= 45]
        if above:
            titles[above[-1]] = text

    return titles


def _header(page, columns, row) -> dict[str, tuple[float, float]]:
    top, bottom = row
    spans: dict[str, tuple[float, float]] = {}
    for x0, x1 in itertools.pairwise(columns):
        field = COLUMNS.get(fold(_cell(page, x0, x1, top, bottom)))
        if field and field not in spans:
            spans[field] = (x0, x1)
    return spans


def extract(pdf_path: Path) -> tuple[list[dict], list[str]]:
    rows: list[dict] = []
    warnings: list[str] = []

    with pdfplumber.open(pdf_path) as pdf:
        pages = pdf.pages
        repaired = _repair_ligatures(pages)
        print(f"repaired {repaired} ligature glyphs")

        group = ""
        subgroup = ""
        for page_no, page in enumerate(pages):
            in_annex_i = page_no in ANNEX_I_PAGES
            in_annex_ii = page_no in ANNEX_II_PAGES
            if not (in_annex_i or in_annex_ii):
                continue

            tables = sorted(_tables(page), key=lambda table: table[1][0][0])
            headings = sorted(
                (line["top"], " ".join(line["text"].split()))
                for line in page.extract_text_lines() or []
                if GROUP_HEADINGS.match(" ".join(line["text"].split()))
            )
            titles = _assign_headings(tables, headings)

            for index, (columns, table_rows) in enumerate(tables):
                header_row, *data_rows = table_rows
                spans = _header(page, columns, header_row)
                if "name" not in spans:
                    # Either a continuation of the previous page's table or a
                    # layout this script does not know; both need a human.
                    warnings.append(
                        f"page {page_no + 1}: table at y={header_row[0]:.0f} has no name column"
                        f" (header: {[_cell(page, a, b, *header_row) for a, b in itertools.pairwise(columns)]})"
                    )
                    continue

                if index in titles:
                    group, subgroup = titles[index], ""

                flora_group = ""
                kingdom = "Animalia"
                name_header = fold(_cell(page, *spans["name"], *header_row))
                if name_header in FLORA_GROUPS:
                    flora_group, kingdom = FLORA_GROUPS[name_header]
                    annex = "Anexo I"
                elif in_annex_i and not in_annex_ii:
                    annex = "Anexo I"
                else:
                    annex = "Anexo II"

                section = ", ".join(
                    part for part in (annex, flora_group or group, subgroup) if part
                )

                for top, bottom in data_rows:
                    # Insect orders are printed as a row spanning the whole
                    # table, not as a heading above it, and the text can land in
                    # any column — so match the row, not one cell.
                    row_text = _cell(page, columns[0], columns[-1], top, bottom)
                    if INSECT_ORDERS.match(row_text):
                        subgroup = row_text
                        section = ", ".join(
                            part for part in (annex, flora_group or group, subgroup) if part
                        )
                        continue

                    verbatim = _cell(page, *spans["name"], top, bottom)
                    if not verbatim or fold(verbatim).startswith(("tabela", "familia")):
                        continue
                    scientific, authorship = _split_name(verbatim)
                    if not re.match(r"^[A-ZÁÉÍÓÚÂÊÔÃÕÇ][a-zá-ÿ-]+$", scientific.split(" ")[0]):
                        warnings.append(f"page {page_no + 1}: unparsed name {verbatim!r}")
                        continue

                    status_cell = (
                        _cell(page, *spans["status"], top, bottom) if "status" in spans else ""
                    )
                    status_code, status_label = _status(status_cell)
                    if status_cell and not status_label:
                        warnings.append(
                            f"page {page_no + 1}: {scientific!r} has {status_cell!r} in the"
                            f" category column, which is not a category — left empty"
                        )
                    endemism_label = (
                        _cell(page, *spans["endemism"], top, bottom) if "endemism" in spans else ""
                    )
                    origin_label = (
                        _cell(page, *spans["origin"], top, bottom) if "origin" in spans else ""
                    )
                    vernacular = (
                        _cell(page, *spans["vernacular"], top, bottom)
                        if "vernacular" in spans else ""
                    )
                    family = _cell(page, *spans["family"], top, bottom) if "family" in spans else ""

                    rows.append(
                        {
                            "dataset_id": DATASET_ID,
                            "verbatim_name": verbatim,
                            "scientific_name": scientific,
                            "authorship": authorship,
                            "rank": _rank(scientific),
                            "kingdom": kingdom,
                            "family": family,
                            "vernacular_pt": vernacular,
                            "vernacular_kea": "",
                            "islands": "",
                            "establishment_means": ESTABLISHMENT.get(fold(origin_label), ""),
                            "establishment_means_label": origin_label,
                            "endemism": ENDEMISM.get(fold(endemism_label))
                            or ENDEMISM.get(fold(origin_label), ""),
                            "endemism_label": endemism_label,
                            "national_status": status_code,
                            "national_status_label": status_label,
                            "national_status_source": DATASET_ID,
                            "legal_protection": f"Decreto-Lei 8/2022, {annex}",
                            "source_section": section,
                            "source_page": page_no + 1,
                        }
                    )

    return rows, warnings


def apply_corrections(rows: list[dict]) -> list[str]:
    """Apply the hand corrections in corrections.csv, in place.

    This script rewrites taxa.csv on every run, so a fix typed into that file
    would be lost. Corrections live in their own file instead, keyed by the page
    and the name *as extracted*, which is stable because extraction is
    deterministic. Each one carries a note saying why.

    Columns: source_page, scientific_name, field, value, note. The name is the
    key because it is shorter and steadier than the verbatim cell, which also
    carries the authorship.

    A correction whose key no longer matches is reported rather than ignored:
    it usually means the extractor improved and the correction is now stale.
    """
    path = OUT.parent / "corrections.csv"
    if not path.exists():
        return []

    with path.open(encoding="utf-8") as handle:
        corrections = [row for row in csv.DictReader(handle) if not row["source_page"].startswith("#")]

    # Resolve every key against the untouched extraction first: correcting a
    # row's verbatim_name would otherwise stop the next correction for that
    # same row from matching it.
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
    parser = argparse.ArgumentParser(description="Extract Decreto-Lei 8/2022 into taxa.csv")
    parser.add_argument("--pdf", type=Path, help="local copy of the PDF (downloaded if omitted)")
    args = parser.parse_args()

    pdf_path = args.pdf
    if pdf_path is None:
        pdf_path = Path("decreto-lei-8-2022.pdf")
        if not pdf_path.exists():
            print(f"downloading {PDF_URL}")
            urllib.request.urlretrieve(PDF_URL, pdf_path)

    rows, warnings = extract(pdf_path)
    if not rows:
        sys.exit("no rows extracted")
    warnings = apply_corrections(rows) + warnings

    OUT.parent.mkdir(parents=True, exist_ok=True)
    with OUT.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)

    print(f"wrote {len(rows)} taxa to {OUT}")
    counts: dict[str, int] = {}
    for row in rows:
        counts[row["source_section"]] = counts.get(row["source_section"], 0) + 1
    for section, count in sorted(counts.items()):
        print(f"  {count:4d}  {section}")
    if warnings:
        print(f"\n{len(warnings)} things to check by hand:")
        for warning in warnings:
            print(f"  ! {warning}")


if __name__ == "__main__":
    main()
