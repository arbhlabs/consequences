"""Per-response scoring: every finished answer from an eligible runner gets a small plus or minus by itself.

Rules only, no AI. Order of truth: the owner's own points (this module then stays out), then his next message
(a plain complaint or plain praise), then what the turn itself proves. No evidence means no row. Claude Code turns come
from the transcript index; Codex turns are read here from the session rollouts. Rows are marked [referee], capped,
revertible, taken back when the owner says otherwise, and never written for a never-auto runner.
"""
import hashlib
import os
import re
import time

import cb_codex
import cb_evidence

SETTLE = 10 * 60                  # wait this long for the owner's own reaction before scoring on proof alone
MAX_AGE = 6 * 3600
UP, UP_SMALL, DOWN_COMPLAINT = 2, 1, -2
DAY_UP, DAY_DOWN = 20, -10        # per runner per day, response rows only
MARK = "[referee]"
REVERT = "[referee revert]"
# a minus needs words about the delivered work failing, or open contempt: a new bug report is not a complaint
_COMPLAINT = re.compile(r"\bstill (?:not|broken|doesn'?t|isn'?t|won'?t|can'?t|the same)\b|\bsame thing\b|\bnot working\b|\b(?:doesn'?t|didn'?t|isn'?t) work(?:ing)?\b|"
                        r"\byou said .{0,60}\b(?:fixed|works|working|done)\b|\bridiculous\b|\bwtf\b|\bdumbass\b|\bamateur\b|\bunacceptable\b|\bnot okay\b|"
                        r"\bwhat the (?:fuck|hell)\b|\bso done with\b", re.I)
# any sign he is unhappy: never a plus, though not enough for a minus
_UPSET = re.compile(r"frustrat|\bcome on\b|\block in\b|\bdumb\b|\bdisappoint|\bsad\b|\bbroke\b", re.I)
_PRAISE = re.compile(r"\bfuck yeah\b|\bnice(?: work)?\b|\bgreat (?:work|job)\b|\bperfect(?:ly)?\b|\bawesome\b|\bbeautiful(?:ly)?\b|\bgood job\b|\bwell done\b|"
                     r"\bflawless(?:ly)?\b|\bit works\b|\bworks (?:now|great|perfect(?:ly)?|beautifully)\b|\blove it\b", re.I)
_NOT_HIS = re.compile(r"\s*(?:CONTEXT\b|#|MODEL:|<)")
_CODEX_ASK = re.compile(r"##\s*My request for Codex:\s*", re.I)


def mood(text):
    """"complaint", "praise", "upset" or None for one owner message. Mixed or merely unhappy: no plus, no minus."""
    text = text or ""
    if _NOT_HIS.match(text):
        return None
    bad, good = bool(_COMPLAINT.search(text)), bool(_PRAISE.search(text))
    calm = re.sub(r"\bfuck(?:ing)? yeah\b", " ", text, flags=re.I)
    upset = bool(_UPSET.search(calm) or cb_evidence.tone(calm)["anger"])
    if bad:
        return "upset" if good else "complaint"
    if upset:
        return "upset"
    return "praise" if good else None


# ---------------------------------------------------------------- Codex turns, in the same shape as Claude turns
def _words(rec):
    p = rec.get("payload") or {}
    if rec.get("type") == "event_msg" and p.get("type") == "user_message":
        return str(p.get("message") or "")
    if rec.get("type") == "response_item" and p.get("type") == "message" and p.get("role") == "user":
        return " ".join(c.get("text", "") for c in p.get("content") or [] if isinstance(c, dict))
    return ""


def codex_turns(records, session):
    """Finished and running turns of one rollout, each with the owner's words that opened it (or steered it)."""
    st, turns, waiting, cur = cb_codex.new_state(), [], [], None
    for rec in records:
        p = rec.get("payload") or {}
        text = _words(rec).strip()
        if text:
            parts = _CODEX_ASK.split(text)
            text = parts[-1].strip()
            if text and not text.startswith(("<", "# AGENTS.md")) and text not in waiting:
                if cur is None or cur["done"]:
                    waiting.append(text)
                elif text not in cur["owner_all"]:
                    cur["owner_all"].append(text)
        cb_codex.absorb(st, rec)
        sub = p.get("type")
        if rec.get("type") == "event_msg" and sub == "task_started":
            cur = {"uuid": st["turn"], "start": st["started"], "end": st["started"], "model": st["model"], "cwd": st["cwd"],
                   "owner_all": waiting, "done": False, "session": session, "n_tools": 0, "edits": 0}
            waiting = []
            turns.append(cur)
        if cur is None or cur["done"]:
            continue
        cur["end"], cur["model"] = st["last"] or cur["end"], st["model"] or cur["model"]
        if rec.get("type") == "response_item" and sub in ("custom_tool_call", "function_call"):
            cur["n_tools"] += 1
            cur["edits"] += "*** Begin Patch" in str(p.get("input") or p.get("arguments") or "") or p.get("name") == "apply_patch"
        cur.update(st["ev"])
        if rec.get("type") == "event_msg" and sub in ("task_complete", "turn_aborted"):
            cur.update(done=True, aborted=sub == "turn_aborted")
    if st["skip"]:
        return []
    for t in turns:                      # a message that arrived just before task_started is that turn's opener
        said = "\n".join(t.pop("owner_all"))
        t.update(owner=said[:240], owner_pts=cb_evidence.owner_points(said), owner_tone=cb_evidence.tone(said))
    return turns


def codex_sessions(now):
    import json
    out = {}
    for path in cb_codex.recent_rollouts(now):
        try:
            if now - os.stat(path).st_mtime > MAX_AGE * 2:
                continue
            with open(path, "rb") as f:
                records = []
                for raw in f:
                    try:
                        records.append(json.loads(raw))
                    except ValueError:
                        continue
        except OSError:
            continue
        sid = os.path.splitext(path)[0][-12:]
        turns = codex_turns(records, sid)
        if turns:
            out[sid] = cb_evidence.label_turns(turns)
    return out


# ---------------------------------------------------------------- the score
def verdict(t):
    """(points, plain reason) for one labelled turn; points 0 means nothing to score."""
    lab = t.get("label") or {}
    said = lab.get("said") or ""
    m = mood(said)
    if m == "complaint":
        return DOWN_COMPLAINT, "your next message was a complaint"
    if m == "praise":
        return UP, "your next message was praise"
    if m == "upset":
        return 0, "you sounded unhappy: your call"
    if t.get("aborted"):
        return 0, "turn was stopped"
    ok, bad = t.get("tests_pass", 0) + t.get("commits", 0), t.get("tests_fail", 0)
    if bad and not ok:
        return 0, "a check failed and nothing passed"
    if ok:
        return (UP_SMALL if bad else UP), "%d passing check or commit%s" % (ok, ", after a failure" if bad else "")
    seen = t.get("device_checks", 0) + t.get("screen_checks", 0)
    if seen:
        return UP_SMALL, "%d device or screen check(s)" % seen
    return 0, "nothing proven either way"


def _blocked(runner, who, never_auto):
    both = ("%s %s" % (runner, who)).lower()
    return any(str(n).strip() and str(n).strip().lower() in both for n in never_auto)


def open_bounty(turns, i):
    """The newest amount the owner put up in this session before this turn was judged and has not paid since."""
    best = 0
    for t in turns[:i + 1]:
        for p, kind in t.get("owner_pts") or []:
            if p > 0:
                best = p if kind == "offer" else 0
    return best


def response_rows(sessions, rows, canon, row_sessions, never_auto, since, now, label):
    """Ledger entries for finished turns not scored yet. label(turn) names the runner."""
    day = time.strftime("%Y-%m-%d", time.localtime(now))
    up, down = {}, {}
    for r in rows:
        e = r.get("event") or ""
        if MARK in e and " response" in e and str(r.get("ts", "")).startswith(day):
            bucket = up if r.get("pts", 0) > 0 else down
            bucket[r.get("agent")] = bucket.get(r.get("agent"), 0) + int(r.get("pts") or 0)
    ledger = " ".join(r.get("event") or "" for r in rows)
    todo = []
    for sid, turns in sessions.items():
        for i, t in enumerate(turns):
            end, start = t.get("end") or 0, t.get("start") or 0
            if not t.get("model") or end < since or now - end > MAX_AGE or cb_codex.SKIP_CWD.search(t.get("cwd") or ""):
                continue
            todo.append((end, sid, i, turns))
    out = []
    for end, sid, i, turns in sorted(todo, key=lambda x: x[:2]):
        t = turns[i]
        lab = t.get("label") or {}
        if not lab and (now - end < SETTLE or t.get("done") is False and now - end < MAX_AGE / 2):   # still his turn to speak, or still running
            continue
        if lab.get("n_awards"):                       # he scored it himself
            continue
        tag = _tag(sid, t)
        if "k:" + tag in ledger:
            continue
        runner = label(t)
        who = canon(runner)
        if not who or _blocked(runner, who, never_auto):
            continue
        pts, why = verdict(t)
        if not pts:
            continue
        lo, hi = (t.get("start") or end) - 90, end + 120
        if any(r.get("agent") == who and MARK not in (r.get("event") or "") and r.get("t") is not None and lo <= r["t"] + 59 and r["t"] <= hi
               and row_sessions.get(r.get("key"), sid) == sid for r in rows):
            continue                                  # already scored by him, the gate or the runner
        full = pts
        room = DAY_UP - up.get(who, 0) if pts > 0 else DAY_DOWN - down.get(who, 0)
        pts = min(pts, room) if pts > 0 else max(pts, room)
        if not pts or (pts > 0) != (full > 0):
            continue
        bucket = up if pts > 0 else down
        bucket[who] = bucket.get(who, 0) + pts
        bounty = open_bounty(turns, i)
        if bounty:
            why += "; your %d-point offer in this chat is still your call" % bounty
        out.append((runner, pts, "%s k:%s s:%s response" % (MARK, tag, sid[:8]), why))
    return out


def reverts(rows, sessions, now, awarded=()):
    """Take an automatic row back, once, when he scores that work himself: his next message after that very answer, or
    an award on that chat's card. awarded: [(session, resolved time)] of cards he scored."""
    ledger = " ".join(r.get("event") or "" for r in rows)
    out = []
    for r in rows:
        m = re.search(r"\[referee\] k:(\w{8}) s:([\w-]{1,8}) response", r.get("event") or "")
        t, pts = r.get("t") or 0, r.get("pts", 0)
        if not m or not pts or now - t > 12 * 3600 or "%s %s" % (REVERT, r.get("id")) in ledger:
            continue
        hit = any(str(s).startswith(m.group(2)) and when >= t for s, when in awarded)
        for sid, turns in sessions.items():
            if hit or not sid.startswith(m.group(2)):
                continue
            for u, nxt in zip(turns, turns[1:]):
                if _tag(sid, u) != m.group(1) or (nxt.get("start") or 0) <= t + 60:
                    continue                  # a reply that came before the row was already weighed
                said = nxt.get("owner")
                hit = mood(said) in (("complaint", "upset") if pts > 0 else ("praise",)) or any(k == "award" for _, k in nxt.get("owner_pts") or [])
        if hit:
            out.append((r.get("runner") or r.get("agent"), -int(pts), "%s %s" % (REVERT, r.get("id")),
                        "your own verdict on that answer replaces this automatic row"))
    return out


def _tag(session, turn):
    return hashlib.sha1(("%s|%s" % (session, turn.get("uuid"))).encode()).hexdigest()[:8]
