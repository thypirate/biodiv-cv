#!/usr/bin/env python3
"""Regenerate app/data/beaches.json and app/data/beach_sources.json from the
compiled beach inventory in data-src/beaches/beaches.json.

  uv run scripts/refresh_beaches.py
  uv run scripts/refresh_beaches.py --check        # report, write nothing

The compiled file is the source of truth and the one to edit: an
island-by-island inventory where every beach cites the sources that name it,
with a `coord_precision` saying whether its coordinates are the beach itself or
only the nearest settlement. The served file is a projection of it — the subset
`/v1/beaches` returns — and is overwritten on every run, so edits made there are
lost.

Generating it rather than hand-editing fixes a class of bug the hand-maintained
file had collected: two different beaches (Praia do Francês on Santo Antão and
on São Nicolau) sharing one id, which broke the SQLite build's primary key;
eleven island links missing their leading slash; and three spellings of the
Tarrafal ids.

**Ids are pinned in the source, not derived here.** An id is a public link, so
it has to survive a rename, a respelling and a rebuild from scratch. Deriving
it from the name could not promise that — two beaches share the name Praia do
Francês, and whichever was seen first took the unsuffixed id — and reading the
previous output to keep ids stable would make the generator depend on its own
output, so a hand edit to it would silently become permanent. Instead every
beach carries its `id` in the compiled file, copied through unchanged.
`--assign-ids` mints ids for beaches added without one (suffixing the island
when the name is not unique) and writes them back into the source.

**Nothing is dropped silently.** A beach in the served file that the compiled
file no longer names is reported and the run fails, because that is either a
beach to add to the source or a rename to check — not something to discover
later from a missing row. `--allow-drop` says you have checked.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.data.reference import ISLANDS  # noqa: E402

SOURCE = ROOT / "data-src" / "beaches" / "beaches.json"
BEACHES_OUT = ROOT / "app" / "data" / "beaches.json"
SOURCES_OUT = ROOT / "app" / "data" / "beach_sources.json"

ISLAND_ID = {island.name: island.id for island in ISLANDS}
# Words that carry no distinguishing weight when matching a beach to the one
# already served: "Praia da Bahia" and "Bahia Beach (Praia da Bahia)" are one
# beach written two ways.
NOISE = {"praia", "beach", "de", "da", "do", "das", "dos", "a", "o", "the"}

# Published ids whose beach the source spells differently. Matching on words
# cannot bridge these — "Estoril"/"Estorial" and "Prainha"/"Praianha" differ by
# a letter — and the ids are already public, so they are pinned by hand rather
# than left to a similarity threshold that might merge two real beaches.
ID_ALIASES = {
    ("Boa Vista", "Praia de Estoril"): "beach-praia-de-estorial",
    ("Santiago", "Prainha"): "beach-praianha",
}


def fold(text: str) -> str:
    ascii_text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return ascii_text.lower()


def slug(text: str) -> str:
    cleaned = re.sub(r"\(.*?\)", " ", fold(text))
    return re.sub(r"-+", "-", re.sub(r"[^a-z0-9]+", "-", cleaned)).strip("-")


def key(name: str, island: str) -> tuple[str, frozenset]:
    """A name reduced to the words that actually identify the beach."""
    words = {word for word in re.split(r"[^a-z0-9]+", slug(name)) if word and word not in NOISE}
    return fold(island), frozenset(words)


def _existing() -> dict[str, str]:
    """Ids in the file being replaced, so a beach cannot vanish unnoticed."""
    if not BEACHES_OUT.exists():
        return {}
    return {row["id"]: row["name"] for row in json.loads(BEACHES_OUT.read_text(encoding="utf-8"))}


def assign_ids() -> int:
    """Mint ids for beaches added to the source without one, and save them."""
    compiled = json.loads(SOURCE.read_text(encoding="utf-8"))
    repeated = {
        beach["name"]
        for beach in compiled["beaches"]
        if sum(1 for other in compiled["beaches"] if other["name"] == beach["name"]) > 1
    }
    taken = {beach["id"] for beach in compiled["beaches"] if beach.get("id")}

    minted = 0
    for beach in compiled["beaches"]:
        if beach.get("id"):
            continue
        base = f"beach-{slug(beach['name'])}"
        if beach["name"] in repeated or base in taken:
            base = f"{base}-{ISLAND_ID.get(beach['island'], slug(beach['island']))}"
        beach["id"] = base
        taken.add(base)
        minted += 1

    if minted:
        compiled["beaches"] = [
            {**{"id": beach.pop("id")}, **beach} for beach in compiled["beaches"]
        ]
        SOURCE.write_text(
            json.dumps(compiled, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    return minted


def build() -> tuple[list[dict], dict, list[str]]:
    compiled = json.loads(SOURCE.read_text(encoding="utf-8"))
    beaches = compiled["beaches"]

    problems: list[str] = []
    rows: list[dict] = []
    taken: dict[str, str] = {}

    for beach in beaches:
        island = beach["island"]
        island_id = ISLAND_ID.get(island)
        if not island_id:
            problems.append(f"{beach['name']}: island {island!r} is not in reference.py")
            continue

        beach_id = beach.get("id")
        if not beach_id:
            problems.append(
                f"{beach['name']} ({island}) has no id in the source — "
                f"run with --assign-ids to mint one"
            )
            continue
        if beach_id in taken:
            problems.append(
                f"id {beach_id} is used by two beaches ({taken[beach_id]} and {island})"
            )
        taken[beach_id] = island

        latitude, longitude = beach.get("latitude"), beach.get("longitude")
        rows.append(
            {
                "id": beach_id,
                "name": beach["name"],
                "island": {"name": island, "href": f"/v1/islands/{island_id}"},
                "coordinates": (
                    {"latitude": latitude, "longitude": longitude}
                    if latitude is not None and longitude is not None
                    else None
                ),
                "sand": (beach.get("sand") or "").strip() or None,
            }
        )

    rows.sort(key=lambda row: (row["island"]["name"], row["name"]))

    served_ids = {row["id"] for row in rows}
    dropped = sorted(set(_existing()) - served_ids)
    if dropped:
        problems.append(
            f"{len(dropped)} beaches are served today but not in the compiled source: "
            + ", ".join(dropped)
        )

    # The source records a beach whose coordinates nobody has published as
    # coord_precision "null"; Beach.coordinates is optional for exactly that,
    # so the beach is still served, without a position it cannot vouch for.
    unplaced = [row["id"] for row in rows if row["coordinates"] is None]
    if unplaced:
        problems.append(
            f"note: {len(unplaced)} beaches have no published coordinates and are served "
            f"without them: {', '.join(unplaced)}"
        )
    sources = {code.lower(): value for code, value in compiled["sources"].items()}

    return rows, sources, problems


def verify(rows: list[dict], sources: dict) -> list[str]:
    problems = []
    ids = [row["id"] for row in rows]
    duplicates = {beach_id for beach_id in ids if ids.count(beach_id) > 1}
    if duplicates:
        problems.append(f"duplicate ids: {sorted(duplicates)}")

    for row in rows:
        if not row["island"]["href"].startswith("/v1/islands/"):
            problems.append(f"{row['id']}: island href is not absolute")
    if not sources:
        problems.append("no sources — /v1/beaches would claim the data has no provenance")
    return problems


def main() -> None:
    parser = argparse.ArgumentParser(description="Regenerate the served beach seed")
    parser.add_argument("--check", action="store_true", help="report, write nothing")
    parser.add_argument(
        "--assign-ids",
        action="store_true",
        help="mint ids for beaches added to the source without one, then continue",
    )
    parser.add_argument(
        "--allow-drop",
        action="store_true",
        help="proceed even though the source no longer names a beach that is served today",
    )
    args = parser.parse_args()

    if args.assign_ids:
        minted = assign_ids()
        print(f"  minted {minted} new ids into the source" if minted else "  no ids to mint")

    rows, sources, problems = build()
    fatal = [p for p in problems if not p.startswith("note:")]
    for note in (p for p in problems if p.startswith("note:")):
        print(f"  {note}")

    if fatal and not (args.allow_drop and all("not in the compiled source" in p for p in fatal)):
        for problem in fatal:
            print(f"  ! {problem}", file=sys.stderr)
        sys.exit("refusing to write — fix the source, or pass --allow-drop if this is intended")

    fatal = verify(rows, sources)
    if fatal:
        for problem in fatal:
            print(f"  ! {problem}", file=sys.stderr)
        sys.exit(f"{len(fatal)} problems — nothing written")

    before = (
        {row["id"] for row in json.loads(BEACHES_OUT.read_text(encoding="utf-8"))}
        if BEACHES_OUT.exists() else set()
    )
    added = sorted({row["id"] for row in rows} - before)

    if args.check:
        print(f"ok — would write {len(rows)} beaches and {len(sources)} sources")
        if added:
            print(f"  {len(added)} new: {', '.join(added)}")
        return

    BEACHES_OUT.write_text(
        json.dumps(rows, ensure_ascii=False, indent=1) + "\n", encoding="utf-8"
    )
    SOURCES_OUT.write_text(
        json.dumps(sources, ensure_ascii=False, indent=1) + "\n", encoding="utf-8"
    )
    print(f"wrote {len(rows)} beaches to {BEACHES_OUT.relative_to(ROOT)}")
    print(f"wrote {len(sources)} sources to {SOURCES_OUT.relative_to(ROOT)}")
    if added:
        print(f"  {len(added)} new: {', '.join(added)}")


if __name__ == "__main__":
    main()
