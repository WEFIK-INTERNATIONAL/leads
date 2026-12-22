# TEST-REPORT.md

Date: 2026-12-22 · `pytest -q`: **57 passed, 0 failed** (offline: HTTP is mocked with
`httpx.MockTransport`, DNS is monkeypatched, the Sheet is an in-memory fake).

## Automated tests (tests/)
| Area | Test | What it proves |
|---|---|---|
| Phones / emails | `test_normalize.py` (5) | Indian mobile/landline detection. Invalid numbers are rejected, never "fixed". Snippets are kept exactly. Junk and image emails are filtered. Role vs personal is detected. `+91…` is written as text, not a formula. |
| Dedupe | `test_ingest.py` (5) | The same business from 2 sources merges, and the duplicate goes to Rejected with the existing lead. **Chain branches that share a website and helpline stay separate.** Closed → Rejected. Re-import is idempotent. Non-target places are counted. |
| Evidence-or-reject | `test_evidence.py` (4) | The snippet must exist in the source and the value must be inside the snippet. Failed evidence is logged and never used. **AI-invented phone/email is discarded** while the real one passes. |
| Crawling | `test_crawl.py` (3) | Google Maps / Facebook / Instagram are never requested. robots.txt `Disallow` is respected. The User-Agent carries the contact URL. Page cache works. |
| Budgets | `test_budget.py` (3) | Daily call cap pauses the API. The monthly USD cap holds. **Dry-run never makes a paid call** and reports what it would have called. |
| End to end S2–S8 | `test_pipeline.py` (5) | Official site → verified mobile + role email with snippets, Facebook link from the site, measured issues (WordPress 5.8.2, © 2019, missing meta description, broken link), High confidence → Auto-Verified, score note, and a draft built only from verified facts. Dataset-only lead → "Found, unconfirmed", email stays empty, Low → Needs review. No contact → Rejected. DNC → Rejected. |
| Sheet push | `test_pipeline.py` | **Only machine columns are written.** A team-edited draft subject is not overwritten, and an empty draft body is filled. Notes and status are read back. Sample rows are removed. Rejected rows get the resolved `WL-` id. Dry-run writes nothing. The DNC list is permanent: deleting a row in the Sheet does not remove it. Stale leads are re-queued, except Won/Lost/DNC. |
| AI router | `test_router.py` (9) | **429 → cooldown + failover** to another provider. 5xx twice → gives up after one retry (needs human). Invalid JSON or schema → counted as a failure. Cache hit → no call. **The daily limit is per provider, not per key.** Claude is off by default and needs both switches. Dry-run makes no calls. Batching. Schema validator. |
| Sheet layout | `test_sheet_layout.py` (5) | All 23 tabs. Field masks are expanded. No merge straddles the frozen columns (this was a real bug found live). Machine blocks match column ownership. `sheet init` goes through the API. Daily Report row. |
| Claims stay true | `test_accuracy.py` (16) | A site that refuses bots (robots.txt, 403, 429) is "Not checked", never "Site not working". One bad load is checked again, and failures are cached for a day, not a month. A redirect to Facebook is not followed. A meta description that exists is found whatever the quoting. A DNS timeout does not make an email invalid. Leads that keep failing go to the back of the queue. |
| Sending (Apps Script) | `test_apps_script.py` (7 checks, needs Node) | One email per lead, even when labelling or Gmail fails half-way. A draft already sent by hand is not sent again. "Unsubscribe" counts from any address in the thread, and both addresses go to DNC. |
| CLI | `test_cli.py` (1) | `status`, a dry-run stage, an unknown stage → exit 2, and console output of 4 lines or fewer. |

## Live checks done in this build
| Check | Result |
|---|---|
| Google Sheet built through the Sheets API | 23 tabs, named ranges, validations, protections, chips, sample rows. Formulas verified by reading back (score bar, Stale, Attempts, Ready To Call logic, Needs Review / Verified Prospects / City Explorer / Follow-ups views). |
| Overture Places release 2026-11-18.0, S0 import for 3 pilot cities | Pune 79,151 · Bengaluru 128,499 · Hyderabad 91,767 = **299,417 places**. 142,332 outside target categories (counted). **20 closed → Rejected.** |
| S1 dedupe, pilot categories (Salons & Beauty, Healthcare, Education) | 64,501 candidates → **61,916 leads**, 2,585 merged as duplicates (each logged in Rejected). Largest group: 60 (a hospital and its listed doctors at one address). |
| Pilot leads by city × category | Bengaluru: Education 13,927 · Healthcare 8,363 · Salons 2,690. Hyderabad: 9,964 · 8,245 · 1,761. Pune: 8,047 · 7,007 · 1,912. |
| Dataset contact coverage (before website checks) | 55,125 leads have a dataset phone, 38,101 a dataset website, 29,109 a dataset email. All of these are "Found, unconfirmed" until confirmed on the business's own site. |
| Dedupe fix after the first live run | The first run merged chain branches across PINs (e.g. one diagnostics chain across two PIN codes). Rules were tightened: a shared phone or domain now also needs a similar name and proximity. A bug was also fixed where domain keys never matched. |

## Not run here, and why
| Item | Why | How to run it |
|---|---|---|
| S2–S5 on real business websites | This build container's network blocks arbitrary websites. Results would show every site as "not working", which would be false | `wefik run --limit 50` on your machine |
| Brave search, Places check, Groq/Gemini/OpenRouter/Claude live calls | No keys were given (keys never go in chat). The Brave host is also blocked here | Add the keys to `.env`. The tests above cover the code paths with mocks |
| Foursquare OS Places | Needs `HF_TOKEN` and accepting the gated dataset terms. Hugging Face is blocked here | Set `HF_TOKEN`, then run `wefik stage import` |
| OSM Overpass live import | Code and query builder are done. Not run, to respect Overpass fair use during development | `wefik stage import` runs it, with queries spaced 30 s apart |
| Lighthouse | Needs Node + Chrome on the worker machine | `npm i -g lighthouse` |
| Apps Script | It runs inside Google, so it was syntax-checked here | Paste it as in SETUP.md §5 and use the WEFIK menu |

## Accuracy target for the pilot
Before expanding: spot-check 100 Auto-Verified leads by hand. The target is at least 95% correct (business exists, phone/email belongs
to it, website status right). Record the result here.
