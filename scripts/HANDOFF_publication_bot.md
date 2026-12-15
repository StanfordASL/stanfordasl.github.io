# Hand-off: ASL publication reminder bot and its watchdog

Purpose: keep the lab website (`StanfordASL/stanfordasl.github.io`, Next.js static export on GitHub Pages) current with
Marco Pavone's Google Scholar papers. When a paper that has a current PhD student or postdoc is missing from
`content/bibliography/ASL_Bib.bib`, the bot adds it as a preprint and emails the member closest to first author
(Marco cc'd, from the bot's Gmail account) every day until they reply.

## Everything runs on GitHub Actions, nothing depends on one machine
| Workflow | When | What |
|---|---|---|
| `publication-reminders.yml` | daily cron 14:00 UTC (fires a few hours late) | reads replies (IMAP), sends reminders from state, weekly Scholar scan, commits state/bib with `[skip ci]`, dispatches `deploy.yml` if the bib changed |
| `reminder-watchdog.yml` | Mondays 16:00 UTC | `scripts/reminder_watchdog.py`: health digest by email, exit 1 if anything needs attention |
| `deploy.yml` | push to main / dispatch | builds and publishes the site |

Code: `scripts/publication_reminders.py` (bot), `scripts/reminder_watchdog.py`, state in
`scripts/publication_reminders_state.json` (per-paper status pending / validated / dismissed / not-lab / removed).
Secrets (repo settings, never commit): `SERPAPI_KEY`, `GMAIL_USER`, `GMAIL_APP_PASSWORD`, and `WATCHER_EMAIL` (the owner's
address for the watchdog digest; NOT SET YET, see below). Repo variable `REMINDER_MODE` = `send` (anything else = dry-run,
no emails). Pause: `gh variable set REMINDER_MODE --body dry-run -R StanfordASL/stanfordasl.github.io`.

## How members reply (matched by phrase, tolerant of signatures and quoted text)
- "I have validated this entry." -> status validated, a confirmation email is sent.
- "This paper does not belong on the lab website." -> status dismissed and the bot entry is removed (members should only use it after talking to Marco).
- A reply applies only to the paper named in its subject line. If the subject matches nothing, it applies to the sender's only pending paper.
- Members with several pending papers must reply once per email. Hugo Buurmeijer replied to one email and still has two pending.

## Matching and budget rules (do not loosen)
- A member counts as an author only if the paper is on their own Scholar profile (`gscholar` ID in `public/_people/<name>.markdown`) or, with no ID, a full-name match. Jacky Kwok and Pranit Mohnot now have IDs; Yousef Liang does not yet.
- SerpAPI free plan: 250 searches/month, resets on the 9th. Daily runs use no searches. One Scholar scan a week, capped to (searches left - 5) / scans before the reset. Never query SerpAPI daily.
- `SKIP_TITLES` in the script excludes papers (NVIDIA Nemotron report). "Towards spatial supersensing in the wild" is marked not-lab (name collision).

## Site behaviour you may be asked about
- Preprints (`keywords = {sub}`) show under the Publications tab tagged "(Submitted)"; the separate Preprints tab was removed. When a member adds a venue and removes `sub`, the tag disappears.
- Personal pages match papers by last name + first initial (see `src/lib/publications.ts`), which can pull in other people's papers with the same name and initial.
- `deploy.yml` sometimes fails on a Google Fonts fetch; `gh run rerun <id> --failed` fixes it.

## Weekly routine for the monitoring agent
1. `gh run list -R StanfordASL/stanfordasl.github.io -w publication-reminders.yml -L 10` : one success per day.
2. `gh run list ... -w reminder-watchdog.yml -L 2`; to read a report, `gh workflow run reminder-watchdog.yml` then open the log.
3. Read `scripts/publication_reminders_state.json`: pending papers, reminder counts, `_meta.last_scan` (should be within ~8 days).
4. Anything pending past ~21 reminders needs a human nudge to that person (tell the owner, do not email Marco).
5. Fix real failures; commit only the specific files you changed. The owner has unrelated uncommitted work in the website repo (`src/app/page.tsx`, lab photos, `src/components/lab-gallery.tsx`); never commit or discard it, and use `git pull --rebase --autostash`.

## Rules
- Do not send emails or push to main without the owner's go-ahead, except the bot's own scheduled runs.
- Do not put the owner's email address in the repo (it is public) or in URLs.
- The SerpAPI key and Gmail app password were pasted into a chat once; rotating them is recommended (update the repo secrets afterwards).

## Open items (as of 2026-12-15)
- `WATCHER_EMAIL` secret not set, awaiting the owner's approval, so the Monday digest is only visible in the Actions log; the run is marked failed when something needs attention.
- Pending, unanswered after ~15 reminders: Luis Pabon (2 papers), Jacky Kwok (2), Hugo Buurmeijer (2), Daniel Morton (1 more recent).
- Possible backfill of older papers from Scholar (about 10-15 searches), not done yet.
- Yousef Liang's Scholar ID missing.
