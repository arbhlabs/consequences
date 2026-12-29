"""Points the owner types in a Codex chat, logged within seconds (the Codex counterpart of the cb_chatpoints hook).

Runs inside the window, reads only bytes added to recent Codex rollouts. Plain parsing, no AI. Only awards are
written; offers and group awards are not. If the model also logs the same award itself, this row's twin is corrected
once with an equal and opposite row (the ledger is append-only)."""
import hashlib
import json
import os
import re
import threading
import time

import cb_codex
import cb_evidence

EVERY = 5
SAME = 45 * 60
MARK = "[codexchat]"
STATE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "codexpoints-state.json")
_WORDS = {"five": 5, "ten": 10, "fifteen": 15, "twenty": 20, "twenty five": 25, "thirty": 30,
          "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90, "a hundred": 100, "one hundred": 100,
          "hundred": 100, "two hundred": 200, "three hundred": 300}
_W = "|".join(sorted((k.replace(" ", r"[ -]") for k in _WORDS), key=len, reverse=True))
_SPELLED = re.compile(r"(?:(?<=\bplus )|(?<=\bminus ))(?:%s)\b|\b(?:%s)(?=(?: more| extra)? (?:points|pts)\b)" % (_W, _W), re.I)
_NOT_HIS = re.compile(r"\s*(?:<|#|Background \(|Task \(from|CONTEXT\b|This session is being continued)")
_GROUP = re.compile(r"\ball (?:the |my |our )?(?:agents|models|of you)\b|\beveryone\b|\bboth of you\b|\bsplit\b", re.I)


def awards(message):
    """The signed amounts he awarded in one Codex user message."""
    text = re.split(r"##\s*My request for Codex:\s*", message or "")[-1].strip()
    if not text or _NOT_HIS.match(text) or _GROUP.search(text):
        return [], text
    num = _SPELLED.sub(lambda m: str(_WORDS[re.sub(r"[ -]+", " ", m.group(0).lower())]), text)
    num = re.sub(r"\b(\d{1,3}) (?:more|extra) (points|pts)\b", r"plus \1 \2", num) if not re.search(r"\b(minus|plus) \d", num, re.I) else num
    return [p for p, kind in cb_evidence.owner_points(num) if kind == "award"], text


def messages(records):
    """(model, time, text) for each owner message; the model is the session's at that moment."""
    st = cb_codex.new_state()
    for rec in records:
        cb_codex.absorb(st, rec)
        p = rec.get("payload") or {}
        if st["skip"] or not st["model"] or rec.get("type") != "response_item" or p.get("type") != "message" or p.get("role") != "user":
            continue
        text = " ".join(c.get("text", "") for c in p.get("content") or [] if isinstance(c, dict))
        yield st["model"], cb_codex._epoch(rec.get("timestamp")), text


def new_entries(found, rows, canon, state):
    """found: [(session, model, t, text)]. Ledger entries still to write; state keeps what was handled."""
    seen, out = set(state.setdefault("seen", [])), []
    for sid, model, t, text in found:
        pts, said = awards(text)
        key = hashlib.sha1(("%s|%s" % (int(t // 60), said[:200])).encode()).hexdigest()[:10]
        if t < state["since"] or key in seen or not pts:
            continue
        seen.add(key)
        who = cb_codex.label(model)
        for n, p in enumerate(pts):
            if any(r.get("agent") == canon(who) and r.get("pts") == p and r.get("t") is not None and abs(r["t"] - t) <= SAME
                   for r in rows):
                continue
            out.append((who, p, "%s %s-%d" % (MARK, key, n), "owner said: " + re.sub(r"[\s|]+", " ", said)[:120]))
    state["seen"] = sorted(seen)[-2000:]
    return out


def twins(rows):
    """Corrections for rows the model logged again by hand after this module had written the award."""
    ledger = " ".join(r.get("event") or "" for r in rows)
    out, used = [], set()
    for i, r in enumerate(rows):
        m = re.search(r"\[codexchat\] ([\w-]+)", r.get("event") or "")
        if not m or "[codexchat fix] " + m.group(1) in ledger:
            continue
        for j in range(i + 1, len(rows)):
            o = rows[j]
            if j not in used and o.get("agent") == r.get("agent") and o.get("pts") == r.get("pts") and "[codexchat" not in (o.get("event") or "") \
                    and "[referee" not in (o.get("event") or "") and None not in (o.get("t"), r.get("t")) and 0 <= o["t"] - r["t"] <= SAME:
                used.add(j)
                out.append((r.get("runner"), -r["pts"], "[codexchat fix] " + m.group(1), "the same award was logged twice"))
                break
    return out


class Scanner:
    def __init__(self):
        self.files = {}      # path -> [offset, records kept for the model state]

    def read(self, now):
        found = []
        for path in cb_codex.recent_rollouts(now):
            try:
                size = os.stat(path).st_size
                if path not in self.files and now - os.stat(path).st_mtime > cb_codex.FRESH_FILE:
                    continue
                off, keep = self.files.get(path, [0, []])
                if size <= off:
                    continue
                with open(path, "rb") as f:
                    f.seek(off)
                    data = f.read()
            except OSError:
                continue
            end = data.rfind(b"\n") + 1
            fresh = []
            for raw in data[:end].splitlines():
                try:
                    rec = json.loads(raw)
                except ValueError:
                    continue
                if rec.get("type") in ("session_meta", "turn_context") or (rec.get("payload") or {}).get("role") == "user":
                    fresh.append(rec)
            context = [r for r in keep if r.get("type") in ("session_meta", "turn_context")]
            sid = os.path.splitext(path)[0][-12:]
            found += [(sid,) + m for m in messages(context + fresh)]
            metas = [r for r in context + fresh if r.get("type") == "session_meta"][:1]
            turns = [r for r in context + fresh if r.get("type") == "turn_context"][-1:]
            self.files[path] = [off + end, metas + turns]
        return found


def start(cb):
    """cb is the window module: its ledger reader and writer, runner names and demo flag."""
    def loop():
        import cb_referee
        scan = Scanner()
        while True:
            try:
                if not cb.DEMO["on"]:
                    try:
                        with open(STATE, encoding="utf-8") as f:
                            state = json.load(f)
                    except (OSError, ValueError):
                        state = {"since": time.time()}          # no backlog
                    found = scan.read(time.time())
                    rows = cb.read_ledger()
                    cb_referee.true_times(rows)
                    made = new_entries(found, rows, cb.canon_agent, state) + twins(rows)
                    if made:
                        cb.append_ledger(made)
                    with open(STATE, "w", encoding="utf-8") as f:
                        json.dump(state, f)
            except Exception:
                pass
            time.sleep(EVERY)
    threading.Thread(target=loop, daemon=True, name="codex-points").start()
