# Proposal — an "actively advertising" signal

Status: **proposal, not accepted.** Written for review against this project's own rules.
Nothing has been implemented.

## The idea

A business that is currently paying for ads is a materially better lead than one that is not.
It has a marketing budget, it has already decided that acquiring customers is worth money,
and it is spending that money now. If the landing page it sends that paid traffic to is poor,
the pitch writes itself: you are paying for clicks and losing them on arrival.

As a scoring signal this fits the engine well. It would sit alongside the existing
`no_website_confirmed` and `per_audit_issue` weights in `scoring_weights`, and it pairs
naturally with the S4 audit — paid traffic plus a bad landing page is the strongest
combination of need and ability to pay that this engine could detect.

## Why it is a proposal and not a pull request

**The obvious way to get this data conflicts with the rules this project already set.**

The source suggestion is to read Google's Ads Transparency Center for a category and city and
take the advertisers from it. Google's Ads Transparency Center is a Google property with no
public API. Collecting from it means scraping it.

`SOURCES.md` already rules that out, explicitly, under "Not used, on purpose":

> Google Maps / Google Search scraping: against the terms and the project rules.

Adding an Ads Transparency scraper would contradict that line while leaving it in the file.
Either the rule holds and this source is rejected, or the rule changes deliberately and
visibly — it should not be quietly undercut by a new adapter in `src/wefik/sources/`.

The recommendation here is that **the rule holds**, for the same reasons it was written:
`README.md` puts accuracy and authenticity above lead volume, and a client-facing engine
built partly on terms-violating collection is a liability that outlives any lead it produces.

## Options that do not break the rule

### Option A — Meta Ad Library API (recommended for investigation)
Meta publishes an official, documented Ad Library API. Access requires identity verification,
and for some ad categories, access is restricted. Coverage is Facebook and Instagram only.

- **Fits the rules:** yes. An official API with published terms, read as intended.
- **Needs:** a `SOURCES.md` row with the terms read and dated, per this project's standing
  rule, before any field is stored.
- **Limitation:** many Indian small businesses advertise on Google and not Meta, so coverage
  will be partial. Partial is still a signal.

### Option B — evidence from the business's own site
The engine already fetches the business's own pages politely, with robots.txt respected. Ad
and analytics tags present on those pages are reasonable evidence that a business is running
paid acquisition, and they come from a source this project is already allowed to read.

- **Fits the rules:** yes, entirely within existing crawl behaviour and the existing evidence
  model — the snippet is the tag in the fetched page.
- **Limitation:** a tag shows intent and setup, not current spend. It is a weaker signal than
  an ad library listing, and it must be scored as weaker, not dressed up as equivalent.
- **Cost:** near zero. Nothing new is fetched; it is an extra check on pages already crawled.

### Option C — a dedicated paid data provider
Several vendors license advertising-intelligence data. Properly licensed, this is clean.

- **Fits the rules:** yes, subject to the vendor's terms and a `SOURCES.md` row.
- **Limitation:** cost, which runs against the stated priority of minimum API spend.

## Recommendation

1. **Reject** the Ads Transparency Center scraping route. Leave `SOURCES.md` as it stands.
2. **Start with Option B.** It is cheap, it reuses pages the engine already fetches, it
   produces real evidence under the existing gate, and it needs no new terms review beyond
   confirming the existing website row covers it.
3. **Investigate Option A** in parallel: read the Ad Library terms, record them in
   `SOURCES.md` with the date, and establish whether verification is obtainable for WEFIK.
4. Score the signal **below** the confirmed-no-website and audit-issue weights. Advertising is
   evidence of budget, not evidence of need, and the engine's value is that it finds need.

## If this is accepted

- New `SOURCES.md` row, terms read and dated, before a single field is stored.
- Evidence must pass the existing gate in `src/wefik/evidence.py` — source URL plus a snippet
  that is verifiably present and contains the value. No exception for this signal.
- New `scoring_weights` key, with the points explained in the score note like every other
  component, so a team member reading the Sheet can see where the points came from.
- A rejection reason for records where the signal was looked for and not found, consistent
  with "nothing is silently dropped".

## A separate note on the rest of the source material

The same source also suggests contacting these businesses by telling them their website is bad
and that they are wasting their money. The engine's existing discipline around DNC, draft-first
sending, daily caps and permanent unsubscribes already governs how outreach happens here, and
nothing in this proposal changes it. A cold opener built on insulting the recipient's current
site is also, separately, a bad opener.
