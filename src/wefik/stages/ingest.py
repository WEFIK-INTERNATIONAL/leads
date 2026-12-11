"""S0 import + S1 dedupe.

Import: every source record becomes a row in `candidates` (raw record kept for evidence checks).
  - closed / not operating          -> rejected (reason Closed), never becomes a lead
  - outside the 8 target categories -> counted, kept in SQLite (reason Not a target category);
    not pushed one-by-one to the Sheet (there are hundreds of thousands) but shown as a count in Daily Report.
Dedupe: union-find over strong keys, then each group is one lead.
  - same phone (last 10 digits) AND similar name AND (within 300 m, or same PIN when a location is missing)
  - same website root domain AND similar name AND within max_distance_m*2 (chains share domains and helplines,
    so a shared key alone never merges two branches)
  - very similar name AND within max_distance_m (spatial grid)
  - near-identical name AND same PIN AND not far apart
Every merged record beyond the first is logged to `rejected` as "Duplicate" with the lead it joined.
"""
from __future__ import annotations

import json
import logging
from collections import defaultdict
from typing import Any, Iterable

from rapidfuzz import fuzz

from ..db import DB, jl
from ..normalize import classify_url, haversine_m, normalize_name, normalize_phone, root_domain
from ..vocab import Reject

log = logging.getLogger(__name__)

CAND_COLS = ["cand_id", "source", "source_record_id", "source_date", "source_url", "name", "name_key", "category",
             "raw_category", "city", "state", "pin", "address", "lat", "lon", "phones", "websites", "emails",
             "socials", "closed", "src_confidence", "raw"]


def import_candidates(db: DB, cands: Iterable[dict[str, Any]], today: str) -> dict[str, int]:
    stats = defaultdict(int)
    rows, rej = [], []
    for c in cands:
        c = dict(c)
        c["name_key"] = normalize_name(c.get("name") or "")
        for k in ("phones", "websites", "emails", "socials"):
            c[k] = json.dumps(c.get(k) or [], ensure_ascii=False)
        rows.append([c.get(k) for k in CAND_COLS])
        stats["imported"] += 1
        stats[f"src:{c['source']}"] += 1
        if c.get("closed"):
            stats["closed"] += 1
            rej.append([Reject.CLOSED, "Source marks this place closed / not operating", c["cand_id"], c["name"],
                        c["city"], (jl(c["phones"]) or [""])[0], (jl(c["websites"]) or [""])[0], c["source"],
                        c["source_url"]])
        elif not c.get("category"):
            stats["not_target"] += 1
    db.many(f"INSERT OR IGNORE INTO candidates ({','.join(CAND_COLS)}) VALUES ({','.join('?' * len(CAND_COLS))})", rows)
    # Closed records: one Rejected row each (skip ones already logged on earlier runs).
    have = {r["ref"] for r in db.all("SELECT ref FROM rejected WHERE reason=?", [Reject.CLOSED])}
    db.many("INSERT INTO rejected (reason, detail, ref, name, city, phone, website, source, source_url) "
            "VALUES (?,?,?,?,?,?,?,?,?)", [r for r in rej if r[2] not in have])
    db.log_stage(today, "discovered", stats["imported"])
    db.commit()
    return dict(stats)


class UF:
    def __init__(self) -> None:
        self.p: dict[str, str] = {}

    def find(self, a: str) -> str:
        self.p.setdefault(a, a)
        while self.p[a] != a:
            self.p[a] = self.p[self.p[a]]
            a = self.p[a]
        return a

    def union(self, a: str, b: str) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            if rb < ra:
                ra, rb = rb, ra
            self.p[rb] = ra


def _dist(a: dict, b: dict) -> float:
    if None in (a["lat"], a["lon"], b["lat"], b["lon"]):
        return 1e9
    return haversine_m(a["lat"], a["lon"], b["lat"], b["lon"])


def _similar(a: dict, b: dict, threshold: int) -> bool:
    if not a["name_key"] or not b["name_key"]:
        return False
    return fuzz.token_set_ratio(a["name_key"], b["name_key"]) >= threshold


def phone_keys(c: dict) -> list[str]:
    out = []
    for p in jl(c["phones"]):
        n = normalize_phone(str(p))
        if n.valid:
            out.append(n.digits10)
    return out


def domain_keys(c: dict) -> list[str]:
    out = []
    for w in jl(c["websites"]):
        if classify_url(str(w)) == "official":
            d = root_domain(str(w))
            if d:
                out.append(d)
    return out


def dedupe(db: DB, cfg, city: str, categories: list[str], today: str) -> dict[str, int]:
    thr = int(cfg.get("dedupe.name_similarity", 88))
    maxd = float(cfg.get("dedupe.max_distance_m", 100))
    q = ",".join("?" * len(categories))
    cands = db.all(f"SELECT cand_id, source, source_url, name, name_key, category, city, state, pin, address, lat, lon, "
                   f"phones, websites, emails, socials, src_confidence, lead_key FROM candidates "
                   f"WHERE city=? AND closed=0 AND category IN ({q})", [city, *categories])
    by_id = {c["cand_id"]: c for c in cands}
    uf = UF()
    for c in cands:
        uf.find(c["cand_id"])
    # Keep existing groupings stable across runs.
    by_lead: dict[str, list[str]] = defaultdict(list)
    for c in cands:
        if c["lead_key"]:
            by_lead[c["lead_key"]].append(c["cand_id"])
    for ids in by_lead.values():
        for i in ids[1:]:
            uf.union(ids[0], i)
    # Strong keys
    # Chains share phones (helplines) and domains across branches, so a shared key alone never merges:
    # the two records must also be close (or share a PIN when a location is missing) AND be similarly named.
    for keyfn, limit, sim in ((phone_keys, 300.0, 60), (domain_keys, maxd * 2, 70)):
        buckets: dict[str, list[dict]] = defaultdict(list)
        for c in cands:
            for k in set(keyfn(c)):
                buckets[k].append(c)
        for group in buckets.values():
            if len(group) > 25:      # a shared helpline / platform domain: too generic to merge on
                continue
            for i, a in enumerate(group):
                for b in group[i + 1:]:
                    d = _dist(a, b)
                    near = d <= limit or (d >= 1e9 and a["pin"] and a["pin"] == b["pin"])
                    if near and _similar(a, b, sim):
                        uf.union(a["cand_id"], b["cand_id"])
    # Spatial fuzzy name: grid cells of ~110 m, compare with neighbours.
    grid: dict[tuple[int, int], list[dict]] = defaultdict(list)
    for c in cands:
        if c["lat"] is not None and c["lon"] is not None:
            grid[(int(c["lat"] * 1000), int(c["lon"] * 1000))].append(c)
    for (gy, gx), cell in grid.items():
        neigh = [o for dy in (-1, 0, 1) for dx in (-1, 0, 1) for o in grid.get((gy + dy, gx + dx), [])]
        for a in cell:
            for b in neigh:
                if a["cand_id"] < b["cand_id"] and _dist(a, b) <= maxd and _similar(a, b, thr):
                    uf.union(a["cand_id"], b["cand_id"])
    by_pin: dict[str, list[dict]] = defaultdict(list)
    for c in cands:
        if c["pin"]:
            by_pin[c["pin"]].append(c)
    for group in by_pin.values():
        if len(group) > 3000:
            continue
        idx: dict[str, list[dict]] = defaultdict(list)
        for c in group:
            idx[c["name_key"][:4]].append(c)
        for sub in idx.values():
            for i, a in enumerate(sub):
                for b in sub[i + 1:]:
                    if _similar(a, b, max(thr, 94)) and (_dist(a, b) <= maxd * 3 or _dist(a, b) >= 1e9):
                        uf.union(a["cand_id"], b["cand_id"])
    groups: dict[str, list[dict]] = defaultdict(list)
    for c in cands:
        groups[uf.find(c["cand_id"])].append(c)
    stats = {"groups": 0, "new_leads": 0, "merged": 0}
    existing = {r["lead_key"] for r in db.all("SELECT lead_key FROM leads WHERE city=?", [city])}
    already_dup = {r["ref"] for r in db.all("SELECT ref FROM rejected WHERE reason=?", [Reject.DUPLICATE])}
    for root, members in groups.items():
        stats["groups"] += 1
        # Lead key: an existing key if the group already has one, else the smallest candidate id.
        keys = sorted({m["lead_key"] for m in members if m["lead_key"]} & existing) or [min(m["cand_id"] for m in members)]
        lead_key = keys[0]
        best = max(members, key=lambda m: ((m["src_confidence"] or 0.5), len(m["name"] or "")))
        sources = sorted({m["source"] for m in members})
        src_urls = sorted({m["source_url"] for m in members if m["source_url"]})
        if lead_key not in existing:
            db.x("INSERT INTO leads (lead_key, name, category, city, state, pin, address, lat, lon, sources, "
                 "source_count, date_found, stage) VALUES (?,?,?,?,?,?,?,?,?,?,?,?, 'NEW')",
                 [lead_key, best["name"], best["category"], city, best["state"], best["pin"]
                  or next((m["pin"] for m in members if m["pin"]), ""),
                  best["address"] or next((m["address"] for m in members if m["address"]), ""),
                  best["lat"], best["lon"], json.dumps(src_urls), len(sources), today])
            existing.add(lead_key)
            stats["new_leads"] += 1
        else:
            db.update_lead(lead_key, sources=src_urls, source_count=len(sources))
        for m in members:
            if m["lead_key"] != lead_key:
                db.x("UPDATE candidates SET lead_key=? WHERE cand_id=?", [lead_key, m["cand_id"]])
            if m["cand_id"] != lead_key and m["cand_id"] not in already_dup:
                stats["merged"] += 1
                db.x("INSERT INTO rejected (reason, detail, ref, existing_lead_id, name, city, phone, website, source, "
                     "source_url) VALUES (?,?,?,?,?,?,?,?,?,?)",
                     [Reject.DUPLICATE, "Same business as an existing lead (phone, website or name + location)",
                      m["cand_id"], lead_key, m["name"], city,
                      (jl(m["phones"]) or [""])[0], (jl(m["websites"]) or [""])[0], m["source"], m["source_url"]])
    db.log_stage(today, "merged", stats["merged"], city=city)
    db.commit()
    log.info("dedupe %s: %s", city, stats)
    return stats


def lead_candidates(db: DB, lead_key: str) -> list[dict]:
    return db.all("SELECT * FROM candidates WHERE lead_key=?", [lead_key])
