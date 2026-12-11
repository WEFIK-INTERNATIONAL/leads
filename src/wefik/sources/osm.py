"""S0 source: OpenStreetMap via the Overpass API (ODbL; see SOURCES.md for attribution / share-alike).

One query per city covering the tag groups we target. Overpass fair use is respected:
at most one query every `min_seconds_between_queries`, clear User-Agent, long timeout.
"""
from __future__ import annotations

import json
import logging
import time
from typing import Any, Iterator

import httpx

from ..normalize import pin_from_text
from .taxonomy import osm_category

log = logging.getLogger(__name__)

TAG_FILTERS = [
    'nwr["shop"]', 'nwr["amenity"~"^(restaurant|cafe|fast_food|ice_cream|clinic|doctors|dentist|hospital|pharmacy|'
    'school|college|kindergarten|driving_school|language_school|music_school|veterinary|gym|spa)$"]',
    'nwr["healthcare"]', 'nwr["leisure"~"^(fitness_centre|sports_centre)$"]', 'nwr["beauty"]',
    'nwr["office"="educational_institution"]',
]


def build_query(bbox: list[float], timeout: int = 180) -> str:
    xmin, ymin, xmax, ymax = bbox
    b = f"({ymin},{xmin},{ymax},{xmax})"
    parts = "\n".join(f"  {t}[\"name\"]{b};" for t in TAG_FILTERS)
    return f"[out:json][timeout:{timeout}];\n(\n{parts}\n);\nout center tags;"


def fetch(cfg, city: str, client: httpx.Client | None = None) -> list[dict]:
    url = cfg.get("sources.osm.overpass_url", "https://overpass-api.de/api/interpreter")
    q = build_query(cfg.get(f"cities.{city}.bbox"), int(cfg.get("sources.osm.timeout_seconds", 180)))
    own = client is None
    client = client or httpx.Client(timeout=int(cfg.get("sources.osm.timeout_seconds", 180)) + 30,
                                    headers={"User-Agent": cfg.user_agent})
    try:
        for attempt in range(3):
            r = client.post(url, data={"data": q})
            if r.status_code in (429, 504):
                time.sleep(60 * (attempt + 1))
                continue
            r.raise_for_status()
            return r.json().get("elements", [])
        raise RuntimeError(f"Overpass busy for {city}")
    finally:
        if own:
            client.close()


def to_candidate(el: dict, city: str, state: str) -> dict[str, Any] | None:
    tags = el.get("tags") or {}
    name = tags.get("name") or tags.get("name:en")
    if not name:
        return None
    lat = el.get("lat") or (el.get("center") or {}).get("lat")
    lon = el.get("lon") or (el.get("center") or {}).get("lon")
    phones = [p.strip() for k in ("phone", "contact:phone", "mobile", "contact:mobile")
              for p in str(tags.get(k, "")).split(";") if p.strip()]
    websites = [tags[k] for k in ("website", "contact:website", "url") if tags.get(k)]
    emails = [tags[k] for k in ("email", "contact:email") if tags.get(k)]
    socials = [tags[k] for k in ("contact:facebook", "facebook", "contact:instagram", "instagram") if tags.get(k)]
    addr = ", ".join(x for x in [tags.get("addr:housenumber"), tags.get("addr:street"), tags.get("addr:suburb"),
                                 tags.get("addr:city")] if x)
    closed = 1 if any(k.startswith(("disused:", "abandoned:")) for k in tags) or tags.get("opening_hours") == "closed" else 0
    oid = f"{el['type']}/{el['id']}"
    return {
        "cand_id": f"osm:{oid}", "source": "osm", "source_record_id": oid,
        "source_date": "", "source_url": f"https://www.openstreetmap.org/{oid}",
        "name": name, "category": osm_category(tags),
        "raw_category": ";".join(f"{k}={tags[k]}" for k in ("amenity", "shop", "healthcare", "leisure") if k in tags),
        "city": city, "state": tags.get("addr:state") or state,
        "pin": tags.get("addr:postcode") or pin_from_text(addr), "address": addr, "lat": lat, "lon": lon,
        "phones": phones, "websites": websites, "emails": emails, "socials": socials,
        "closed": closed, "src_confidence": None,
        "raw": json.dumps({"osm": oid, "tags": tags}, ensure_ascii=False),
    }


def iter_candidates(cfg, city: str, elements: list[dict]) -> Iterator[dict[str, Any]]:
    state = cfg.get(f"cities.{city}.state", "")
    for el in elements:
        c = to_candidate(el, city, state)
        if c:
            yield c
