#!/usr/bin/env python3
"""Weekly health check for the publication reminder bot.

Emails a digest to WATCHER_EMAIL every week (silence therefore means the watchdog itself is
broken) and exits non-zero when something needs attention, so GitHub also notifies the repo
admins about the failed run.

Env: GMAIL_USER, GMAIL_APP_PASSWORD, WATCHER_EMAIL (required); SERPAPI_KEY, REMINDER_MODE,
GITHUB_TOKEN, GITHUB_REPOSITORY (optional).
"""
import datetime as dt
import email
import imaplib
import json
import os
import sys
import urllib.request
from email.utils import parsedate_to_datetime

sys.path.insert(0, os.path.dirname(__file__))
import publication_reminders as p  # noqa: E402

NOW = dt.datetime.now(dt.timezone.utc)
problems, notes = [], []


def gh(path):
    req = urllib.request.Request(f"https://api.github.com/repos/{os.environ.get('GITHUB_REPOSITORY', 'StanfordASL/stanfordasl.github.io')}/{path}")
    req.add_header("Accept", "application/vnd.github+json")
    if os.environ.get("GITHUB_TOKEN"):
        req.add_header("Authorization", "Bearer " + os.environ["GITHUB_TOKEN"])
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)


def age_h(ts):
    return (NOW - dt.datetime.fromisoformat(ts.replace("Z", "+00:00"))).total_seconds() / 3600


def check_runs():
    for wf, label, max_gap in (("publication-reminders.yml", "Reminder workflow", 36), ("deploy.yml", "Site deploy", None)):
        try:
            runs = gh(f"actions/workflows/{wf}/runs?per_page=10&status=completed")["workflow_runs"]
        except Exception as e:
            problems.append(f"{label}: could not read run history ({e})")
            continue
        if not runs:
            problems.append(f"{label}: no completed runs found")
            continue
        recent = [r for r in runs if age_h(r["created_at"]) < 24 * 8]
        fails = [r for r in recent if r["conclusion"] not in ("success", "skipped")]
        ok = [r for r in runs if r["conclusion"] == "success"]
        if fails:
            problems.append(f"{label}: {len(fails)} failed run(s) in the last 8 days (latest {fails[0]['created_at']}): {fails[0]['html_url']}")
        if max_gap and (not ok or age_h(ok[0]["created_at"]) > max_gap):
            problems.append(f"{label}: no successful run in the last {max_gap}h (last success: {ok[0]['created_at'] if ok else 'none'})")
        else:
            notes.append(f"{label}: last success {ok[0]['created_at'] if ok else 'n/a'}, {len(recent)} runs this week")


def check_mode():
    mode = os.environ.get("REMINDER_MODE", "")
    if mode != "send":
        problems.append(f"REMINDER_MODE is '{mode or 'unset'}', so scheduled runs are NOT sending emails")


def check_state():
    state = json.load(open(p.STATE))
    entries = {k: v for k, v in state.items() if not k.startswith("_")}
    pending = {k: v for k, v in entries.items() if v.get("status") == "pending"}
    done = sum(1 for v in entries.values() if v.get("status") in ("validated", "dismissed"))
    notes.append(f"Papers tracked: {len(entries)} ({done} validated/dismissed, {len(pending)} pending)")
    today = dt.date.today()
    for k, v in sorted(pending.items(), key=lambda kv: -kv[1].get("sent", 0)):
        last = dt.date.fromisoformat(v["last"]) if v.get("last") else None
        stale = last and (today - last).days > 2
        line = f"  - {v.get('title', k)[:70]} -> {v.get('recipient')}: {v.get('sent', 0)} reminders, last {v.get('last')}"
        notes.append(line)
        if stale:
            problems.append(f"Reminders look stalled for '{v.get('title', k)[:60]}' (last sent {v['last']})")
        if v.get("sent", 0) >= 21:
            problems.append(f"'{v.get('title', k)[:60]}' still unanswered after {v['sent']} reminders ({v.get('recipient')}); needs a personal nudge")
    meta = state.get("_meta", {})
    last_scan = meta.get("last_scan")
    notes.append(f"Last Scholar scan: {last_scan or 'never'}")
    ref = dt.date.fromisoformat(last_scan) if last_scan else p.SCAN_NOT_BEFORE
    if (today - ref).days > 14 and today > p.SCAN_NOT_BEFORE:
        problems.append(f"No Scholar scan in {(today - ref).days} days (expected weekly)")
    return state


def check_serpapi():
    if not os.environ.get("SERPAPI_KEY"):
        problems.append("SERPAPI_KEY missing in watchdog environment")
        return
    try:
        left = p.searches_left()
        notes.append(f"SerpAPI searches left this month: {left}")
        if left is not None and left < 10:
            notes.append("  (low; weekly scans are capped to the remaining budget)")
    except Exception as e:
        problems.append(f"SerpAPI account check failed ({e})")


def check_inbox(state):
    used = {v.get("msgid") for v in state.values() if isinstance(v, dict)}
    odd = []
    try:
        M = imaplib.IMAP4_SSL("imap.gmail.com")
        M.login(os.environ["GMAIL_USER"], os.environ["GMAIL_APP_PASSWORD"])
    except Exception as e:
        problems.append(f"Cannot log in to the bot mailbox ({e}); replies are NOT being read")
        return
    since = (NOW - dt.timedelta(days=8)).strftime("%d-%b-%Y")
    for box in ("INBOX", '"[Gmail]/Spam"'):
        if M.select(box, readonly=True)[0] != "OK":
            continue
        for n in M.search(None, "SINCE", since)[1][0].split():
            m = email.message_from_bytes(M.fetch(n, "(RFC822)")[1][0][1])
            frm, subj = m.get("From", ""), m.get("Subject", "")
            if os.environ["GMAIL_USER"] in frm or m.get("Message-ID") in used:
                continue
            if subj.lower().startswith(("automatic reply", "out of office", "[asl website] recorded")):
                continue
            low = frm.lower()
            if "mailer-daemon" not in low and "postmaster" not in low and "stanford.edu" not in low:
                continue  # marketing / unrelated mail from outside Stanford
            txt = p.norm(p.top_of_reply(p.message_text(m)))
            if p.norm(p.VALIDATE_PHRASE) in txt or p.norm(p.DISMISS_PHRASE) in txt:
                continue  # parseable; the daily run handles it
            kind = "BOUNCE" if "mailer-daemon" in frm.lower() or "delivery status" in subj.lower() else "reply"
            odd.append(f"{kind} from {frm.split('<')[-1].strip('>')[:40]}: '{subj[:60]}' -> \"{' '.join(txt.split())[:80]}\"")
    M.logout()
    notes.append(f"Messages this week the bot could not interpret: {len(odd)}")
    for o in odd:
        notes.append("  - " + o)
    if odd:
        problems.append(f"{len(odd)} message(s) in the bot mailbox were not recognised as validate/dismiss or bounces (see below)")


def check_site():
    try:
        with urllib.request.urlopen(p.SITE_URL, timeout=30) as r:
            notes.append(f"Live publications page: HTTP {r.status}")
    except Exception as e:
        problems.append(f"Live publications page unreachable ({e})")


def main():
    state = {}
    for fn in (check_runs, check_mode, check_serpapi, check_site):
        try:
            fn()
        except Exception as e:
            problems.append(f"{fn.__name__} crashed: {e}")
    try:
        state = check_state()
    except Exception as e:
        problems.append(f"check_state crashed: {e}")
    try:
        check_inbox(state)
    except Exception as e:
        problems.append(f"check_inbox crashed: {e}")
    status = "ATTENTION" if problems else "OK"
    body = [f"Weekly health check of the ASL publication reminder bot: {status}", ""]
    if problems:
        body += ["Needs attention:"] + [f"  * {x}" for x in problems] + [""]
    body += ["Details:"] + notes + ["", "To pause the bot: gh variable set REMINDER_MODE --body dry-run -R StanfordASL/stanfordasl.github.io",
                                      "If you stop receiving this email every Monday, the watchdog itself is broken; check the Actions tab."]
    text = "\n".join(body)
    print(text)
    to = os.environ.get("WATCHER_EMAIL")
    if to and "--no-send" not in sys.argv:
        p.send(to, [], f"[ASL bot watchdog] {status}: weekly reminder check", text)
    else:
        print("(not emailed)")
    sys.exit(1 if problems else 0)


if __name__ == "__main__":
    main()
