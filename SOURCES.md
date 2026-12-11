# SOURCES.md — data sources, licences and storage decisions

Rule: before any field from a third-party source is stored, its current terms were read and the decision is recorded
here. Terms were read on **2026-12-11**. Re-check them every 6 months; the date of the last check goes in the table.

| Source | Used for | Licence / terms | What we store | Decision |
|---|---|---|---|---|
| **Overture Maps — Places** (release `2026-11-18.0`, read from the public S3 bucket) | S0 discovery: name, category, address, lat/lon, phones, websites, emails, socials | **CDLA-Permissive-2.0** for most places data; each record carries its own `sources[].license`, which we keep in `candidates.raw` | The full raw record (needed for evidence checks), normalised fields | Allowed. Attribution: "Contains data from Overture Maps Foundation". Per-record licence is kept so non-CDLA rows can be filtered if a licence changes. |
| **Foursquare OS Places** (Hugging Face `foursquare/fsq-os-places`, gated) | S0 discovery | **Apache 2.0**; access needs a Hugging Face account and accepting the dataset terms | Raw record, normalised fields | Allowed with the NOTICE/attribution: "Foursquare Open Source Places, Apache 2.0". Records with `date_closed`, or not refreshed in `refreshed_within_days`, are rejected as Closed / stale. |
| **OpenStreetMap** via Overpass API (`overpass-api.de`) | S0 discovery (shops, clinics, schools, salons…) | **ODbL 1.0**. Attribution "© OpenStreetMap contributors"; share-alike applies to a *public* derivative database. Overpass fair use: few heavy queries, at least 30 s apart | Raw element tags, normalised fields | Allowed for internal use with attribution (in the Sheet's Start Here tab and this file). The SQLite store is **not published**. If it ever is, the OSM-derived part must be released under ODbL. Queries are spaced by `min_seconds_between_queries`. |
| **Business's own website** | S2/S3/S4: official site check, contacts, audit | Public pages. We follow robots.txt, send a clear User-Agent with a contact URL, rate-limit per host, and use no logins, captchas, paywalls or forms | Page HTML in a local cache (30 days), plus snippets as evidence | Allowed. Personal emails found on a business's own contact page are stored only as that business's contact. They are never sent to AI providers. |
| **Social links** (Facebook, Instagram…) | Website Status = "Directory or social only"; links in the Sheet | — | The link only | A link is used only when it appears on the business's own site or in an open dataset. **Facebook / Instagram / Google Maps pages are never fetched or scraped** (enforced in `crawl.is_blocked`). |
| **Brave Search API** | S2: is there an official website? | Search API Terms of Use (updated 11 Feb 2026): results may not be stored, cached or turned into a database beyond transient use, and may not be used to train AI | Nothing from the result list | Results are used **transiently**: a result URL counts only after we fetch that page and confirm the business name plus phone or city **on the business's own page**. We store that confirmed site URL with a snippet from the business's own page, never Brave titles, snippets or rankings. Budget-capped (`budgets.brave_search`). |
| **Google Places API (New)** | S5: optional live check for the top-scored candidates (operational? same phone?) | Google Maps Platform Terms and Service Specific Terms. place_id may be kept (Places API Policies). Other Places content may not be stored, except lat/lng cached for at most 30 days | **Only** `place_id` and the check results: operational yes/no, phone matched yes/no, date | Storage of Google content is not clearly allowed, so none is stored. Discovery never uses Places (Text Search is called with field mask `places.id` only, the IDs-only SKU). The Details response is read in memory, compared, and discarded. The Sheet's "Google Maps Link" is built from place_id. Ratings and review counts are left empty. Budget-capped (`budgets.google_places`). |
| **DNS (MX lookup)** | S5: does the email domain accept mail? | Public DNS | Yes/no per domain (in memory) | Allowed. |
| **Groq / Gemini / OpenRouter free tiers, Ollama** | AI fallback for extraction (rare) | Free tiers may use inputs for training | Ledger rows (tokens, ok/fail), cached JSON answers | **Only public business data** is sent (text of a public business web page). Never client data, never personal data, never the team's notes. |
| **Claude (Anthropic API)** | Tier 3: optional polish of email drafts for top leads | Commercial API terms | Ledger rows, cached answers | OFF by default. It needs `ai.claude_enabled: true` in config.yaml **and** `CLAUDE_ENABLED = TRUE` on the Config tab, and it is capped by `budgets.claude.daily_tokens`. Only verified public facts about the business are sent. |

## Not used, on purpose
- Google Maps / Google Search scraping: against the terms and the project rules.
- Facebook / Instagram scraping: against the terms and the project rules.
- JustDial, IndiaMART, Sulekha and other directories: their terms forbid scraping. Their URLs are only *classified* ("Directory or social only") when they appear in an open dataset.
- Guessed or pattern-built emails (`info@domain`), owner names from anywhere other than the team: never generated.

## Records that are not targets
Places outside the 8 target categories (banks, worship places, government offices, ATMs…) stay in SQLite with the
reason "Not a target category". They are shown as a **count** in the Daily Report rather than pushed one by one,
because each run sees hundreds of thousands of them. Closed and duplicate records are pushed to the Rejected tab
with their reason.
