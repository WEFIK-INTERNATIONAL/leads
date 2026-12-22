# USER-GUIDE.md — for the team (5 minutes)

The Google Sheet is your whole tool. A worker program adds checked leads to it twice a day. You never install anything.

**Golden rule: never type a guess.** An empty cell is fine. A wrong one costs trust.

## Your day
1. **Follow-ups Due**: call back everyone you promised, most overdue first.
2. **Needs Review**: open the Maps / Site / Source links. In column A choose **Approve**, **Reject** or **Need more
   info**. Put your name in B2 once. Approve only what you could confirm yourself. Low-confidence leads never become
   Verified without you.
3. **Phone Contacts**: check the number on the TRAI DND register, then set column A to **Clear** or **On DND**. Call
   only rows that say **Ready to call**.
4. **Outreach Log**: add one row after every call, WhatsApp or email. Type the Lead ID, then pick Channel, Agent and Outcome.
   If someone says "don't contact me", pick **Asked not to contact**. They go to Do Not Contact permanently.
5. **Won or lost?** Change Lead Status in the Leads tab.

## What the columns mean
- Grey headers are written by the worker, so don't type there. Green headers are yours. Blue headers are formulas.
- **Phone / Email Status**
  - *Verified from official source*: found on the business's own website. The exact text is in "Evidence".
  - *Found, unconfirmed*: found only in an open dataset.
  - *Not available*: we found nothing, and nothing was guessed.
- **Website Status**: official site found / directory or social only / no official website (confirmed by a search) / no
  website in dataset (not fully confirmed) / site not working.
- **Lead Type**: A = no website, B = weak website (the measured issues are listed with their proof).
- **Score**: points from the website opportunity, verified contacts, how many sources agree, and category fit. The
  Daily Report explains the weights.
- **Stale**: last verified more than 90 days ago. The worker re-checks these by itself.

## Emails
1. Drafts are written only from verified facts. Read every draft and fix anything wrong (your edits are never
   overwritten). Then tick **Approved To Email**.
2. Menu **WEFIK → Create Gmail drafts for approved leads**. Review them in Gmail → Drafts.
3. Sending stays **OFF** until an admin switches it on in Config. Once it is on, an admin uses **WEFIK → Start sending**,
   which sends at most 20 a day, spaced out. A business this Gmail account has already written to is marked
   **Sent by hand** and skipped. If a row stays on **Sending**, the email may not have gone out: check Gmail → Sent.
4. **WEFIK → Check replies and bounces** marks replies and bounces. Anyone who asks to unsubscribe goes to Do Not Contact.

## Never
- Delete rows in Do Not Contact.
- Share the Sheet by link. Share it only with named people.
- Paste passwords or API keys into any cell.
