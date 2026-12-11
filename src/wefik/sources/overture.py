"""S0 source: Overture Maps places (CDLA-Permissive-2.0; see SOURCES.md).

Reads the public GeoParquet release anonymously from S3 with bbox push-down, so only the
row groups for one city are downloaded. A per-city parquet cache is kept in data/ so re-runs
do not re-download.
"""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Any, Iterator

from ..normalize import pin_from_text
from .taxonomy import overture_category

log = logging.getLogger(__name__)

COLUMNS = ["id", "names", "categories", "basic_category", "taxonomy", "confidence", "websites", "socials",
           "emails", "phones", "addresses", "sources", "operating_status", "bbox"]


def _dataset(release: str, bucket: str):
    import pyarrow.dataset as ds
    import pyarrow.fs as pafs

    kw: dict[str, Any] = {"anonymous": True, "region": "us-west-2"}
    proxy = os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy")
    if proxy:
        kw["proxy_options"] = proxy
    s3 = pafs.S3FileSystem(**kw)
    path = f"{bucket}/release/{release}/theme=places/type=place/"
    return ds.dataset(path, filesystem=s3, format="parquet")


def download_city(cfg, city: str, cache_dir: Path) -> Path:
    """Download one city's places to cache_dir/overture_<city>.parquet (skips if present)."""
    import pyarrow.dataset as ds
    import pyarrow.parquet as pq

    out = cache_dir / f"overture_{city.lower()}_{cfg.get('sources.overture.release')}.parquet"
    if out.exists():
        return out
    xmin, ymin, xmax, ymax = cfg.get(f"cities.{city}.bbox")
    d = _dataset(cfg.get("sources.overture.release"), cfg.get("sources.overture.bucket", "overturemaps-us-west-2"))
    f = ((ds.field("bbox", "xmin") >= xmin) & (ds.field("bbox", "xmax") <= xmax)
         & (ds.field("bbox", "ymin") >= ymin) & (ds.field("bbox", "ymax") <= ymax))
    cols = [c for c in COLUMNS if c in d.schema.names]
    table = d.to_table(columns=cols, filter=f)
    cache_dir.mkdir(parents=True, exist_ok=True)
    pq.write_table(table, out)
    log.info("overture %s: %d places cached", city, table.num_rows)
    return out


def _first(xs):
    return xs[0] if xs else None


def to_candidate(r: dict, city: str, state: str, release: str) -> dict[str, Any]:
    names = r.get("names") or {}
    addr = _first(r.get("addresses") or []) or {}
    srcs = r.get("sources") or []
    datasets = sorted({s.get("dataset") for s in srcs if s.get("dataset")})
    bbox = r.get("bbox") or {}
    lon = (bbox.get("xmin", 0) + bbox.get("xmax", 0)) / 2 if bbox else None
    lat = (bbox.get("ymin", 0) + bbox.get("ymax", 0)) / 2 if bbox else None
    freeform = addr.get("freeform") or ""
    raw = {k: r.get(k) for k in ("id", "names", "phones", "websites", "emails", "socials", "addresses",
                                 "basic_category", "operating_status", "confidence")}
    raw["sources"] = [{"dataset": s.get("dataset"), "record_id": s.get("record_id"),
                       "update_time": s.get("update_time"), "license": s.get("license")} for s in srcs]
    upd = max((s.get("update_time") or "" for s in srcs), default="")
    return {
        "cand_id": f"overture:{r['id']}",
        "source": "overture",
        "source_record_id": r["id"],
        "source_date": str(upd)[:10],
        "source_url": f"https://explore.overturemaps.org/?mode=explore&feature=places.place.{r['id']}",
        "name": names.get("primary") or "",
        "category": overture_category(r.get("basic_category"), r.get("taxonomy")),
        "raw_category": r.get("basic_category") or "",
        "city": city, "state": addr.get("region") or state,
        "pin": addr.get("postcode") or pin_from_text(freeform),
        "address": ", ".join(x for x in [freeform, addr.get("locality")] if x),
        "lat": lat, "lon": lon,
        "phones": list(r.get("phones") or []),
        "websites": list(r.get("websites") or []),
        "emails": list(r.get("emails") or []),
        "socials": list(r.get("socials") or []),
        "closed": 1 if (r.get("operating_status") or "open") not in ("open", None) else 0,
        "src_confidence": r.get("confidence"),
        "raw": json.dumps({"release": release, "datasets": datasets, **raw}, ensure_ascii=False, default=str),
    }


def iter_candidates(cfg, city: str, parquet: Path) -> Iterator[dict[str, Any]]:
    import pyarrow.parquet as pq

    release = cfg.get("sources.overture.release")
    state = cfg.get(f"cities.{city}.state", "")
    min_conf = float(cfg.get("sources.overture.min_confidence", 0.5))
    xmin, ymin, xmax, ymax = cfg.get(f"cities.{city}.bbox")
    pf = pq.ParquetFile(parquet)
    for batch in pf.iter_batches(batch_size=20000):
        for r in batch.to_pylist():
            b = r.get("bbox") or {}
            if b and not (xmin <= b.get("xmin", 999) and b.get("xmax", -999) <= xmax
                          and ymin <= b.get("ymin", 999) and b.get("ymax", -999) <= ymax):
                continue
            if (r.get("confidence") or 0) < min_conf:
                continue
            if not (r.get("names") or {}).get("primary"):
                continue
            yield to_candidate(r, city, state, release)
