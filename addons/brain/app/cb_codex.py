#!/usr/bin/env python3
"""Codex bridge: shows every live Codex session (desktop app or CLI, every CODEX_HOME) in the Consequences Brain.

Codex does not send heartbeats, so a thread in the window process reads only the bytes appended to the newest session
rollouts every few seconds and writes the normal activity beacons: "working" while a turn is open and recently active,
then "idle" plus one points ask when the turn completes. The model name comes from the session's own turn_context.
Standard library only; read-only on the Codex files.
"""
import datetime
import glob
import json
import os
import re
import threading
import time

import cb_activity
import cb_evidence

EVERY = 10
OPEN_TTL = 12 * 60          # an open turn with no new event for this long stops counting as working
FRESH_FILE = 3 * 24 * 3600
SKIP_CWD = re.compile(r"store-chat|job-keeper[\\/]state|usage-probe", re.I)   # scheduled jobs and probes, not agents


def homes():
    return [d for d in glob.glob(os.path.join(os.path.expanduser("~"), ".codex*")) if os.path.isdir(os.path.join(d, "sessions"))]


def recent_rollouts(now):
    for home in homes():
        for back in range(4):
            day = datetime.date.fromtimestamp(now - back * 86400)
            for path in glob.glob(os.path.join(home, "sessions", "%04d" % day.year, "%02d" % day.month, "%02d" % day.day, "rollout-*.jsonl")):
                yield path


def label(model):
    m = re.match(r"gpt-(\d+(?:\.\d+)*)-([a-z]+)", model or "", re.I)
    return "%s %s (Codex, %s)" % (m.group(2).capitalize(), m.group(1), model) if m else "Codex (%s)" % (model or "model unknown")


def _epoch(s):
    try:
        return datetime.datetime.fromisoformat(str(s).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


def new_state():
    return {"offset": 0, "model": "", "cwd": "", "skip": False, "open": False, "turn": "", "started": 0.0, "last": 0.0,
            "task": "", "final": "", "pending": {}, "ev": {}, "done": []}


def absorb(st, rec):
    """One rollout record into the session state."""
    kind, p = rec.get("type"), rec.get("payload") or {}
    at = _epoch(rec.get("timestamp"))
    st["last"] = max(st["last"], at)
    sub = p.get("type")
    if kind == "session_meta":
        st["cwd"] = p.get("cwd") or ""
        st["skip"] = bool(SKIP_CWD.search(st["cwd"])) or isinstance(p.get("source"), dict)   # dict source = a subagent
    elif kind == "turn_context":
        st["model"] = p.get("model") or st["model"]
    elif kind == "event_msg" and sub == "task_started":
        st.update(open=True, turn=p.get("turn_id") or str(at), started=at, final="", pending={},
                  ev={"tests_pass": 0, "tests_fail": 0, "commits": 0, "screen_checks": 0, "device_checks": 0})
    elif kind == "event_msg" and sub in ("task_complete", "turn_aborted"):
        if st["open"]:
            st["done"].append({"turn": st["turn"], "ok": sub == "task_complete", "started": st["started"], "at": at,
                               "final": p.get("last_agent_message") or st["final"], "evidence": dict(st["ev"])})
        st["open"] = False
    elif kind == "event_msg" and sub == "user_message":
        task = cb_activity.clean_task(p.get("message"), 90)
        st["task"] = task or st["task"]
    elif kind == "response_item" and sub == "message" and p.get("role") == "user":
        text = " ".join(c.get("text", "") for c in p.get("content") or [] if isinstance(c, dict)).strip()
        if text and not text.startswith(("<", "# AGENTS.md")):   # injected context is not his request
            st["task"] = cb_activity.clean_task(text, 90) or st["task"]
    elif kind == "response_item" and sub == "message" and p.get("role") == "assistant":
        text = " ".join(c.get("text", "") for c in p.get("content") or [] if isinstance(c, dict))
        if text.strip():
            st["final"] = text[-1500:]
    elif kind == "response_item" and sub in ("custom_tool_call", "function_call"):
        blob = str(p.get("input") or p.get("arguments") or "")[:4000]
        st["pending"][p.get("call_id")] = (bool(cb_evidence._TESTCMD.search(blob)), "git commit" in blob)
        st["ev"]["screen_checks"] = st["ev"].get("screen_checks", 0) + bool(cb_evidence._SCREEN.search(blob))
        st["ev"]["device_checks"] = st["ev"].get("device_checks", 0) + bool(cb_evidence._DEVICE.search(blob))
    elif kind == "response_item" and sub in ("custom_tool_call_output", "function_call_output"):
        istest, iscommit = st["pending"].pop(p.get("call_id"), (False, False))
        if istest or iscommit:
            txt = json.dumps(p.get("output"))[-6000:].replace("\\n", "\n")
            if iscommit and cb_evidence._COMMIT.search(txt):
                st["ev"]["commits"] = st["ev"].get("commits", 0) + 1
            if istest:
                bad = any(r.search(txt) for r in cb_evidence._TEST_BAD)
                if bad or any(r.search(txt) for r in cb_evidence._TEST_OK):
                    key = "tests_fail" if bad else "tests_pass"
                    st["ev"][key] = st["ev"].get(key, 0) + 1


def read_new(path, st):
    size = os.stat(path).st_size            # a direct stat is current even while Codex holds the file open
    if size < st["offset"]:
        st.update(new_state())
    if size == st["offset"]:
        return
    with open(path, "rb") as f:
        f.seek(st["offset"])
        data = f.read()
    end = data.rfind(b"\n") + 1
    for raw in data[:end].splitlines():
        try:
            absorb(st, json.loads(raw))
        except (ValueError, AttributeError, TypeError):
            continue
    st["offset"] += end


class Bridge:
    def __init__(self, folder=None):
        self.folder = folder or cb_activity.activity_dir()
        self.states = {}

    def step(self, now=None):
        now = time.time() if now is None else now
        for path in recent_rollouts(now):
            st = self.states.get(path)
            first = st is None
            try:
                if first:
                    if now - os.stat(path).st_mtime > FRESH_FILE:
                        continue
                    st = self.states[path] = new_state()
                read_new(path, st)
            except OSError:
                continue
            if st["skip"] or not st["model"]:
                st["done"] = []
                continue
            if first:                       # history read on start-up raises no old asks
                st["done"] = [d for d in st["done"] if now - d["at"] < 15 * 60]
            self.publish(path, st, now)

    def publish(self, path, st, now):
        session = os.path.splitext(path)[0][-12:]
        agent = label(st["model"])
        beacon = cb_activity.beacon_path(agent, session, self.folder, "codex")
        old = cb_activity._load(beacon) or {}
        for d in st["done"]:
            pts, why = cb_activity.suggestion(d["final"])
            if d["ok"] and pts is not None:
                name = cb_activity.ask_done(agent, st["task"], session, self.folder, "codex", pts, why, turn=d["turn"],
                                            started=d["started"])
                rec = cb_activity._load(name)
                if rec and rec.get("turn") == d["turn"] and "evidence" not in rec:
                    rec["evidence"] = d["evidence"]
                    cb_activity._atomic(name, rec)
        st["done"] = []
        if st["open"] and now - st["last"] < OPEN_TTL:
            task = st["task"] or "working"
            if old.get("state") != "working" or old.get("task") != task[:160] or now - float(old.get("ts", 0)) > 60:
                rec_path = cb_activity.write(agent, "working", task, session, OPEN_TTL, self.folder, key="codex")
                rec = cb_activity._load(rec_path)
                rec.update(started=st["started"], last_event=st["last"], source="codex")
                cb_activity._atomic(rec_path, rec)
        elif old.get("state") == "working":
            cb_activity.write(agent, "idle", "", session, OPEN_TTL, self.folder, key="codex")


def start():
    def loop():
        bridge = Bridge()
        while True:
            try:
                bridge.step()
            except Exception:
                pass
            time.sleep(EVERY)
    threading.Thread(target=loop, daemon=True, name="codex-bridge").start()
