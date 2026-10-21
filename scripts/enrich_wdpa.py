#!/usr/bin/env python3
"""Build a crosswalk that enriches the INGT protected areas with WDPA fields.

INGT (app/data/protected_areas.json) stays the source of truth. This script
matches each INGT area to its Protected Planet / WDPA record and records only
the fields INGT lacks — `wdpa_id`, `iucn_category`, `marine` — into
app/data/wdpa_crosswalk.json, keyed by the INGT id. The seed
(db/example_seed.py) reads that crosswalk to populate the matching `sites`
columns; INGT names, areas and decrees are never overwritten.

Matching is transparent, not blind: INGT and WDPA areas are paired greedily by
centroid distance (haversine), with a name-similarity score alongside. Pairs
that are far apart or poorly named are flagged `needs_review: true` so you can
prune them by hand before trusting the crosswalk.

Requires a free Protected Planet token (CVBIO_PROTECTED_PLANET_TOKEN in .env).
Without one the script explains how to get it and exits cleanly — the pipeline
is ready, it just has nothing to fetch yet.

Usage:
    uv run scripts/enrich_wdpa.py            # fetch, match, write the crosswalk
    uv run scripts/enrich_wdpa.py --dry-run  # print matches, write nothing
"""

from __future__ import annotations

import argparse
import difflib
import json
import math
import sys
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

# Allow `uv run scripts/enrich_wdpa.py` (run as a file) to import the app package.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import settings  # noqa: E402  (after sys.path shim)

PP_BASE = settings.protected_planet_base          # https://api.protectedplanet.net/v3
INGT_PATH = Path(__file__).resolve().parent.parent / "app" / "data" / "protected_areas.json"
OUT_PATH = Path(__file__).resolve().parent.parent / "app" / "data" / "wdpa_crosswalk.json"

# A match beyond this centroid distance, or below this name score, is kept but
# flagged for manual review rather than trusted silently.
CONFIDENT_DISTANCE_KM = 5.0
CONFIDENT_NAME_SCORE = 0.5


def _norm(name: str) -> str:
    ascii_ = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    return " ".join(ascii_.lower().split())


def _name_score(a: str, b: str) -> float:
    return round(difflib.SequenceMatcher(None, _norm(a), _norm(b)).ratio(), 3)


def _haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return round(2 * r * math.asin(math.sqrt(h)), 2)


def fetch_wdpa(token: str, per_page: int = 50) -> list[dict]:
    """All Cape Verde (CPV) protected areas from Protected Planet, paginated."""
    areas: list[dict] = []
    page = 1
    while True:
        query = urllib.parse.urlencode(
            {"token": token, "country": "CPV", "per_page": per_page, "page": page}
        )
        url = f"{PP_BASE}/protected_areas?{query}"
        with urllib.request.urlopen(url, timeout=60) as response:
            payload = json.load(response)
        batch = payload.get("protected_areas", [])
        areas.extend(batch)
        print(f"  page {page}: {len(batch)} areas")
        if len(batch) < per_page:
            break
        page += 1
    return areas


def _wdpa_fields(raw: dict) -> dict:
    iucn = raw.get("iucn_category") or {}
    marine = raw.get("marine")
    return {
        "wdpa_id": raw.get("wdpa_id") or raw.get("id"),
        "iucn_category": iucn.get("name") if isinstance(iucn, dict) else None,
        "marine": None if marine is None else bool(marine),
    }


def match(
    ingt: list[dict], wdpa: list[dict], max_distance_km: float
) -> tuple[list[dict], set[str], set[int]]:
    """Greedy 1:1 pairing by centroid distance; closest valid pair wins first."""
    candidates = []
    for ia in ingt:
        ic = ia.get("coordinates") or {}
        if ic.get("latitude") is None:
            continue
        for wa in wdpa:
            if wa.get("latitude") is None or wa.get("longitude") is None:
                continue
            dist = _haversine_km(
                ic["latitude"], ic["longitude"], wa["latitude"], wa["longitude"]
            )
            if dist > max_distance_km:
                continue
            score = _name_score(ia["name"], wa.get("name") or wa.get("original_name") or "")
            candidates.append((dist, -score, ia, wa))

    candidates.sort(key=lambda c: (c[0], c[1]))
    used_ingt: set[str] = set()
    used_wdpa: set[int] = set()
    rows: list[dict] = []
    for dist, neg_score, ia, wa in candidates:
        wid = wa.get("wdpa_id") or wa.get("id")
        if ia["id"] in used_ingt or wid in used_wdpa:
            continue
        used_ingt.add(ia["id"])
        used_wdpa.add(wid)
        score = -neg_score
        fields = _wdpa_fields(wa)
        rows.append(
            {
                "ingt_id": ia["id"],
                "ingt_name": ia["name"],
                "wdpa_name": wa.get("name"),
                "distance_km": dist,
                "name_score": score,
                "needs_review": dist > CONFIDENT_DISTANCE_KM or score < CONFIDENT_NAME_SCORE,
                **fields,
            }
        )
    rows.sort(key=lambda r: r["ingt_id"])
    return rows, used_ingt, used_wdpa


def main() -> None:
    parser = argparse.ArgumentParser(description="Enrich INGT areas with WDPA fields.")
    parser.add_argument("--max-distance-km", type=float, default=20.0,
                        help="Reject pairs whose centroids are farther apart (default: 20).")
    parser.add_argument("--dry-run", action="store_true", help="Print matches, write nothing.")
    args = parser.parse_args()

    token = settings.protected_planet_token
    if not token:
        print(
            "No Protected Planet token configured.\n"
            "  1. Get a free key at https://www.protectedplanet.net (API).\n"
            "  2. Add to .env:  CVBIO_PROTECTED_PLANET_TOKEN=your-key\n"
            "  3. Re-run:       uv run scripts/enrich_wdpa.py\n"
            "Pipeline is ready; nothing to fetch yet."
        )
        return

    ingt = json.loads(INGT_PATH.read_text(encoding="utf-8"))
    print(f"INGT areas: {len(ingt)}")
    print("fetching Protected Planet (country=CPV) …")
    try:
        wdpa = fetch_wdpa(token)
    except urllib.error.HTTPError as exc:
        raise SystemExit(f"Protected Planet HTTP {exc.code} — check the token/quota.") from exc
    print(f"WDPA areas: {len(wdpa)}")

    rows, used_ingt, used_wdpa = match(ingt, wdpa, args.max_distance_km)

    # Review table.
    print(f"\nmatched {len(rows)} pairs:")
    for r in rows:
        flag = "  REVIEW" if r["needs_review"] else ""
        iucn = r["iucn_category"] or "-"
        print(f"  {r['ingt_id']:<48} ~ {r['wdpa_name'] or '?':<34} "
              f"{r['distance_km']:>6}km  name={r['name_score']:.2f}  iucn={iucn}{flag}")

    unmatched_ingt = [a["id"] for a in ingt if a["id"] not in used_ingt]
    extra_wdpa = [w.get("wdpa_id") or w.get("id") for w in wdpa
                  if (w.get("wdpa_id") or w.get("id")) not in used_wdpa]
    if unmatched_ingt:
        print(f"\nINGT with no WDPA match ({len(unmatched_ingt)}): {', '.join(unmatched_ingt)}")
    if extra_wdpa:
        print(f"WDPA with no INGT match ({len(extra_wdpa)}): {extra_wdpa}")
    review = sum(r["needs_review"] for r in rows)
    if review:
        print(f"\n{review} pair(s) flagged needs_review — eyeball these before trusting them.")

    if args.dry_run:
        print("\n--dry-run: nothing written.")
        return

    OUT_PATH.write_text(
        json.dumps({r["ingt_id"]: r for r in rows}, ensure_ascii=False, indent=1) + "\n",
        encoding="utf-8",
    )
    print(f"\nwrote {OUT_PATH.relative_to(OUT_PATH.parent.parent.parent)} "
          f"({len(rows)} entries; {review} need review)")


if __name__ == "__main__":
    main()
