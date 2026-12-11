"""S0 source: Foursquare Open Source Places (Apache-2.0; gated on Hugging Face - see SOURCES.md).

Uses DuckDB to read only the rows inside a city's bbox straight from Hugging Face parquet.
Needs HF_TOKEN in .env and that you accepted the dataset terms on huggingface.co once.
Records with date_closed set, or not refreshed within `refreshed_within_days`, are flagged closed/stale.
"""
from __future__ import annotations

import json
import logging
from typing import Any, Iterator

from ..normalize import pin_from_text
from .taxonomy import fsq_category

log = logging.getLogger(__name__)

SQL = """
SELECT fsq_place_id, name, latitude, longitude, address, locality, region, postcode, admin_region,
       tel, website, email, facebook_id, instagram, date_refreshed, date_closed, fsq_category_labels
FROM read_parquet('{path}')
WHERE country = 'IN' AND longitude BETWEEN {xmin} AND {xmax} AND latitude BETWEEN {ymin} AND {ymax}
"""


def fetch(cfg, city: str) -> list[dict]:
    import duckdb

    token = cfg.secret("HF_TOKEN")
    if not token:
        raise RuntimeError("HF_TOKEN missing: Foursquare OS Places is gated on Hugging Face")
    con = duckdb.connect()
    con.execute("INSTALL httpfs; LOAD httpfs;")
    con.execute("CREATE SECRET hf (TYPE HUGGINGFACE, TOKEN ?)", [token])
    xmin, ymin, xmax, ymax = cfg.get(f"cities.{city}.bbox")
    q = SQL.format(path=cfg.get("sources.foursquare.hf_path"), xmin=xmin, xmax=xmax, ymin=ymin, ymax=ymax)
    cur = con.execute(q)
    cols = [d[0] for d in cur.description]
    return [dict(zip(cols, row)) for row in cur.fetchall()]


def to_candidate(r: dict, city: str, state: str, max_age_days: int, today: str) -> dict[str, Any]:
    from datetime import date

    refreshed = str(r.get("date_refreshed") or "")[:10]
    stale = False
    if refreshed:
        try:
            stale = (date.fromisoformat(today) - date.fromisoformat(refreshed)).days > max_age_days
        except ValueError:
            stale = False
    socials = []
    if r.get("facebook_id"):
        socials.append(f"https://www.facebook.com/{r['facebook_id']}")
    if r.get("instagram"):
        socials.append(f"https://www.instagram.com/{r['instagram']}")
    addr = ", ".join(x for x in [r.get("address"), r.get("locality")] if x)
    return {
        "cand_id": f"fsq:{r['fsq_place_id']}", "source": "foursquare", "source_record_id": r["fsq_place_id"],
        "source_date": refreshed, "source_url": f"https://foursquare.com/v/{r['fsq_place_id']}",
        "name": r.get("name") or "", "category": fsq_category(list(r.get("fsq_category_labels") or [])),
        "raw_category": "; ".join(r.get("fsq_category_labels") or []),
        "city": city, "state": r.get("region") or state,
        "pin": r.get("postcode") or pin_from_text(addr), "address": addr,
        "lat": r.get("latitude"), "lon": r.get("longitude"),
        "phones": [r["tel"]] if r.get("tel") else [], "websites": [r["website"]] if r.get("website") else [],
        "emails": [r["email"]] if r.get("email") else [], "socials": socials,
        "closed": 1 if (r.get("date_closed") or stale) else 0, "src_confidence": None,
        "raw": json.dumps(r, ensure_ascii=False, default=str),
    }


def iter_candidates(cfg, city: str, rows: list[dict], today: str) -> Iterator[dict[str, Any]]:
    state = cfg.get(f"cities.{city}.state", "")
    age = int(cfg.get("sources.foursquare.refreshed_within_days", 730))
    for r in rows:
        if r.get("name"):
            yield to_candidate(r, city, state, age, today)
