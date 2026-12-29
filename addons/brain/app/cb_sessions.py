"""Built-in Claude Code session detector for the Consequences Brain (no hooks, no polling, no AI calls).

Every Claude Code session (CLI, desktop app, IDE) appends to its transcript ~/.claude/projects/<project>/<id>.jsonl as it
works. One thread blocks in ReadDirectoryChangesW on that folder tree; Windows wakes it with the names of the files that
changed. It reads only the newly appended bytes, follows each session's last assistant/user record and writes a beacon
only when a session's state changes:
  user prompt / tool result / assistant stop_reason "tool_use"  -> working (task = last prompt, model from the record)
  assistant stop_reason "end_turn"                               -> idle + one points ask per finished turn
                                                                    (with the "Suggested: +N (why)" line if present)
  "[Request interrupted by user"                                 -> idle
A session that stops writing mid-turn expires through the beacon TTL (crash, closed window).

Subagents (Agent tool) write their own transcripts next to the parent:
  <project>/<parent-session-id>/subagents/agent-<id>.jsonl   (+ agent-<id>.meta.json: description, model, finished)
Each one gets its own beacon ("Claude Code subagent (Sonnet 5.5)", key "Claude Code subagent"), so it counts under the
model that really ran it and shows under that runner as "<description> · in <parent title>", running or done. A subagent
never raises a points ask (the parent's finished turn does). Desktop app sessions (local_...) use the same folders.
"""
import datetime
import json
import os
import re
import threading
import time

import cb_activity

ROOT = os.environ.get("CB_CLAUDE_PROJECTS") or os.path.join(os.path.expanduser("~"), ".claude", "projects")
KEY = "Claude Code"
TTL = 15 * 60            # working beacon lifetime; refreshed while the transcript keeps growing
REFRESH = 120            # refresh at most every 2 min
FIRST_READ = 1 << 20
TYPE_RX = re.compile(r'"type":\s*"(?:assistant|user)"')     # first look at a transcript: its last 1 MB is plenty to find the state
SUB_KEY = "Claude Code subagent"
SUB_SHOW_DONE = 15 * 60  # a subagent that finished this recently is still shown (as done) when the window starts
SUB_DIR = os.sep + "subagents" + os.sep
_ALIAS = {"opus": "Opus", "sonnet": "Sonnet", "haiku": "Haiku", "fable": "Fable"}


def _model_name(mid):
    m = re.match(r"claude-([a-z]+)-(\d+)-(\d+)", mid or "")
    return "%s %s.%s" % (m.group(1).capitalize(), m.group(2), m.group(3)) if m else ""


def _meta_model(m):
    """meta.json "model": a full id ("claude-opus-5-5") or an alias ("sonnet"). Never pickedEffortModel."""
    m = str(m or "").strip().lower()
    return _model_name(m) or _ALIAS.get(m, "")


def _load_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            r = json.load(f)
        return r if isinstance(r, dict) else {}
    except (OSError, ValueError):
        return {}


def _when(iso):
    """Epoch seconds of a transcript record's ISO timestamp (0 if absent or unreadable)."""
    try:
        return datetime.datetime.fromisoformat(str(iso).replace("Z", "+00:00")).timestamp()
    except (TypeError, ValueError):
        return 0.0


def _prompt_text(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        if any(isinstance(p, dict) and p.get("type") == "tool_result" for p in content):
            return None
        return " ".join(p.get("text", "") for p in content if isinstance(p, dict) and p.get("type") == "text")
    return None


class Session:
    __slots__ = ("path", "sid", "offset", "state", "model", "task", "cwd", "last_write", "turn", "ask_text", "started")

    def __init__(self, path):
        self.path, self.sid = path, os.path.splitext(os.path.basename(path))[0]
        self.offset, self.state, self.model, self.task, self.cwd = 0, "", "", "", ""
        self.last_write, self.turn, self.ask_text, self.started = 0.0, "", "", 0.0

    @property
    def agent(self):
        return "%s (%s)" % (KEY, self.model) if self.model else KEY

    def feed(self, text):
        """Update state from newly appended JSONL lines. Returns the 'finished turn' uuid if one just ended."""
        ended = None
        for line in text.splitlines():
            if not TYPE_RX.search(line):   # cheap pre-filter before json.loads
                continue
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if r.get("isSidechain"):
                continue
            msg = r.get("message") or {}
            self.cwd = r.get("cwd") or self.cwd
            if r.get("type") == "assistant":
                if r.get("isApiErrorMessage") or msg.get("model") == "<synthetic>":   # an error reply: nobody is working
                    self.state = "idle"
                    continue
                self.model = _model_name(msg.get("model")) or self.model
                sr = msg.get("stop_reason")
                if sr == "end_turn":
                    self.state = "idle"
                    parts = msg.get("content") if isinstance(msg.get("content"), list) else []
                    self.ask_text = "\n".join(p.get("text", "") for p in parts if isinstance(p, dict) and p.get("type") == "text")
                    ended = r.get("uuid") or str(time.time())
                else:
                    self.state = "working"
            else:
                c = msg.get("content")
                t = _prompt_text(c)
                if t is not None and "[Request interrupted by user" in t:
                    self.state = "idle"
                    continue
                self.state = "working"
                if t:   # a real prompt (not a tool result): becomes the task, and the turn starts here
                    self.started = _when(r.get("timestamp")) or time.time()
                    t = cb_activity.clean_task(t)
                    where = cb_activity.project_name(self.cwd)
                    if t or where:
                        self.task = where + (": " if where and t else "") + t
        return ended


class SubAgent:
    """One subagent transcript: running or done, its model, its description and when it last did something."""
    __slots__ = ("path", "aid", "parent", "offset", "state", "model", "desc", "cwd", "started", "last_event",
                 "last_write", "meta_sig", "finished", "written")

    def __init__(self, path):
        self.path = path
        self.aid = os.path.basename(path)[len("agent-"):-len(".jsonl")] if os.path.basename(path).startswith("agent-") \
            else os.path.splitext(os.path.basename(path))[0]
        self.parent = os.path.basename(os.path.dirname(os.path.dirname(path)))   # <parent-session-id>/subagents/x
        self.offset, self.state, self.model, self.desc, self.cwd = 0, "", "", "", ""
        self.started = self.last_event = self.last_write = 0.0
        self.meta_sig, self.finished, self.written = None, False, ""

    @property
    def agent(self):
        return "%s (%s)" % (SUB_KEY, self.model)

    def feed(self, text):
        for line in text.splitlines():
            if not TYPE_RX.search(line):
                continue
            try:
                r = json.loads(line)
            except ValueError:
                continue
            msg = r.get("message") or {}
            self.cwd = r.get("cwd") or self.cwd
            self.last_event = max(self.last_event, _when(r.get("timestamp")))
            if r.get("type") == "assistant":
                if r.get("isApiErrorMessage") or msg.get("model") == "<synthetic>":
                    self.state = "idle"
                    continue
                self.model = _model_name(msg.get("model")) or self.model
                self.state = "idle" if msg.get("stop_reason") == "end_turn" else "working"
            else:
                t = _prompt_text(msg.get("content"))
                self.state = "idle" if (t and "[Request interrupted by user" in t) else "working"

    def read_meta(self):
        meta = self.path[:-len(".jsonl")] + ".meta.json"
        try:
            st = os.stat(meta)
        except OSError:
            return
        sig = (st.st_mtime_ns, st.st_size)
        if sig == self.meta_sig:
            return
        self.meta_sig = sig
        m = _load_json(meta)
        self.desc = cb_activity.clean_task(m.get("description") or m.get("agentType") or "", 90)
        self.finished = bool(m.get("finished"))
        if not self.model:
            self.model = _meta_model(m.get("model"))


class ClaudeSessions(threading.Thread):
    def __init__(self, out=None, root=None, subagents_only=False):
        super().__init__(name="cb-claude-sessions", daemon=True)
        self.out, self.root = out or cb_activity.activity_dir(), root or ROOT
        self.subagents_only = subagents_only   # sidecar mode: the window's own detector still owns the sessions
        self.sessions = {}
        self.subs = {}
        self._titles = {}
        self.wakeups = 0
        self.mode = "starting"

    # ------------------------------------------------------------ subagents
    def parent_title(self, sub):
        """The parent session's name: its custom title, else the desktop app's session name, else its last prompt."""
        now = time.time()
        hit = self._titles.get(sub.parent)
        if hit and now - hit[0] < 60:
            return hit[1]
        title = ""
        folder = os.path.dirname(os.path.dirname(sub.path))
        title = _load_json(os.path.join(folder, "custom-title.json")).get("customTitle") or ""
        if not title:
            sdir = os.path.join(os.path.dirname(self.root), "sessions")
            try:
                for e in os.scandir(sdir):
                    if e.name.endswith(".json"):
                        r = _load_json(e.path)
                        if r.get("sessionId") == sub.parent and r.get("name"):
                            title = r["name"]
                            break
            except OSError:
                pass
        if not title:
            s = self.sessions.get(folder + ".jsonl")
            title = s.task if s else ""
        title = cb_activity.clean_task(title, 60) or "session " + sub.parent[:8]
        self._titles[sub.parent] = (now, title)
        return title

    def process_sub(self, path):
        s = self.subs.get(path)
        try:
            size, mtime = os.path.getsize(path), os.path.getmtime(path)
        except OSError:
            return
        first = s is None
        if first:
            s = self.subs[path] = SubAgent(path)
            s.offset = max(0, size - FIRST_READ)
            try:
                s.started = os.stat(path).st_ctime     # creation time = when the subagent was launched
            except OSError:
                s.started = mtime
        if size < s.offset:
            s.offset = max(0, size - FIRST_READ)
        if size > s.offset:
            with open(path, "rb") as f:
                f.seek(s.offset)
                data = f.read(size - s.offset)
            cut = data.rfind(b"\n") + 1
            if cut:
                s.offset += cut
                s.feed(data[:cut].decode("utf-8", "replace"))
        s.read_meta()
        if not s.model:     # unknown model: borrow the parent's, else write nothing (no unnamed runners)
            p = self.sessions.get(os.path.dirname(os.path.dirname(os.path.dirname(path))) + ".jsonl")
            s.model = p.model if p and p.model else ""
            if not s.model:
                return
        now = time.time()
        state = s.state or "working"
        if s.finished and state == "working" and mtime <= (s.meta_sig[0] / 1e9 if s.meta_sig else 0) + 2:
            state = "idle"                   # meta says finished and nothing was written after that
        if state == "working" and now - mtime > TTL:
            state = "idle"                   # stopped writing mid-turn long ago (crash, closed app)
        s.last_event = s.last_event or mtime
        if first and state == "idle" and now - s.last_event > SUB_SHOW_DONE:
            s.written = "idle"               # old history: nothing to show
            return
        sig = state + "|" + s.agent + "|" + s.desc
        if sig == s.written and not (state == "working" and now - s.last_write > REFRESH):
            return
        task = "↳ " + (s.desc or "subagent") + " · in " + self.parent_title(s)
        rec = {"agent": s.agent[:80], "state": state, "task": task[:160], "session": s.aid[:40],
               "ts": round(now, 3), "ttl": TTL, "started": round(s.started, 3), "last_event": round(s.last_event, 3),
               "project": cb_activity.project_name(s.cwd), "parent": s.parent[:40], "subagent": True,
               "desc": s.desc[:90]}
        os.makedirs(self.out, exist_ok=True)
        cb_activity._atomic(cb_activity.beacon_path(s.agent, s.aid, self.out, SUB_KEY), rec)
        s.written, s.last_write = sig, now

    # ------------------------------------------------------------ state -> beacons (only on change)
    def process(self, path):
        if path.endswith(".meta.json") and SUB_DIR in path:
            path = path[:-len(".meta.json")] + ".jsonl"
        if not path.endswith(".jsonl"):
            return
        if SUB_DIR in path:
            if os.path.basename(path).startswith("agent-"):
                self.process_sub(path)
            return
        if self.subagents_only:
            return
        s = self.sessions.get(path)
        try:
            size = os.path.getsize(path)
        except OSError:
            return
        if s is None:
            s = self.sessions[path] = Session(path)
            s.offset = max(0, size - FIRST_READ)
            first = True
        else:
            first = False
        if size < s.offset:          # rewritten / compacted
            s.offset = max(0, size - FIRST_READ)
        if size == s.offset:
            return
        with open(path, "rb") as f:
            f.seek(s.offset)
            data = f.read(size - s.offset)
        cut = data.rfind(b"\n") + 1  # only complete lines; the rest is read next time
        if cut == 0:
            return
        s.offset += cut
        before, label = s.state, s.agent
        ended = s.feed(data[:cut].decode("utf-8", "replace"))
        if first and s.state == "working" and time.time() - os.path.getmtime(path) > TTL:
            s.state = "idle"         # an old transcript that stopped mid-turn: not working now
        now = time.time()
        if s.state == "working" and (before != "working" or s.agent != label or now - s.last_write > REFRESH):
            cb_activity.write(s.agent, "working", s.task, s.sid[:12], TTL, folder=self.out, key=KEY)
            s.last_write = now
        elif s.state == "idle" and before != "idle":
            if not first or ended:
                cb_activity.write(s.agent, "idle", "", s.sid[:12], TTL, folder=self.out, key=KEY)
                s.last_write = now
        if ended and not first and ended != s.turn:
            s.turn = ended
            pts, why = cb_activity.suggestion(s.ask_text)
            cb_activity.ask_done(s.agent, s.task, s.sid[:12], folder=self.out, key=KEY, points=pts, why=why, turn=ended,
                                 started=s.started or None, project=cb_activity.project_name(s.cwd))
        elif ended:
            s.turn = ended           # history from before the window started: no ask

    def scan_recent(self, minutes=30):
        """At start: pick up sessions active in the last half hour (they may be mid-turn right now)."""
        cutoff = time.time() - minutes * 60
        try:
            projects = list(os.scandir(self.root))
        except OSError:
            return
        for p in projects:
            if not p.is_dir():
                continue
            try:
                entries = list(os.scandir(p.path))
            except OSError:
                continue
            subs = []
            for e in entries:
                try:
                    if e.name.endswith(".jsonl") and e.stat().st_mtime > cutoff:
                        self.process(e.path)
                    elif e.is_dir():
                        subs.append(os.path.join(e.path, "subagents"))
                except OSError:
                    pass
            for d in subs:        # parents first, so a subagent can borrow its parent's model; file mtime, not folder
                try:
                    for e in os.scandir(d):
                        if e.name.startswith("agent-") and e.name.endswith(".jsonl") and e.stat().st_mtime > cutoff:
                            self.process(e.path)
                except OSError:
                    pass

    # ------------------------------------------------------------ OS change notifications (blocking, 0 CPU idle)
    def run(self):
        try:
            self.scan_recent()
            self._run_native()
        except Exception:
            self.mode = "off"

    def _run_native(self):
        import ctypes
        from ctypes import wintypes
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateFileW.restype = wintypes.HANDLE
        k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
        k32.ReadDirectoryChangesW.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD, wintypes.BOOL, wintypes.DWORD,
                                               ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p, ctypes.c_void_p]
        h = k32.CreateFileW(self.root, 0x0001, 0x7, None, 3, 0x02000000, None)  # LIST_DIRECTORY, share all, OPEN_EXISTING, BACKUP_SEMANTICS
        if not h or h == wintypes.HANDLE(-1).value:
            raise OSError("cannot watch %s" % self.root)
        buf = ctypes.create_string_buffer(64 * 1024)
        got = wintypes.DWORD()
        self.mode = "native"
        pending = set()
        while True:
            ok = k32.ReadDirectoryChangesW(h, buf, len(buf), True, 0x0001 | 0x0008 | 0x0010, ctypes.byref(got), None, None)
            if not ok:
                raise OSError("ReadDirectoryChangesW failed")
            self.wakeups += 1
            if got.value == 0:   # overflow: rescan what is recent
                self.scan_recent(10)
                continue
            off = 0
            while True:
                nxt, _act, ln = ctypes.cast(ctypes.byref(buf, off), ctypes.POINTER(wintypes.DWORD * 3)).contents
                name = ctypes.wstring_at(ctypes.addressof(buf) + off + 12, ln // 2)
                if name.endswith(".jsonl") or (name.endswith(".meta.json") and SUB_DIR in os.sep + name):
                    pending.add(os.path.join(self.root, name))
                if not nxt:
                    break
                off += nxt
            time.sleep(0.3)      # coalesce a burst of appends into one read
            for p in list(pending):
                try:
                    self.process(p)
                except Exception:
                    pass
            pending.clear()


# ---------------------------------------------------------------- sidecar (hidden pythonw), until the window restarts
def _alive(pid):
    import ctypes
    k32 = ctypes.WinDLL("kernel32")
    h = k32.OpenProcess(0x1000, False, int(pid))    # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return False
    code = ctypes.c_ulong()
    ok = k32.GetExitCodeProcess(h, ctypes.byref(code))
    k32.CloseHandle(h)
    return bool(ok) and code.value == 259           # STILL_ACTIVE


def _wait_pid(pid):
    """Block (0 CPU) until that process ends."""
    import ctypes
    k32 = ctypes.WinDLL("kernel32")
    h = k32.OpenProcess(0x00100000, False, int(pid))  # SYNCHRONIZE
    if not h:
        return
    k32.WaitForSingleObject(h, 0xFFFFFFFF)
    k32.CloseHandle(h)


def main(argv=None):
    """python cb_sessions.py --subagents-only --until-pid <window pid>
    Writes subagent beacons for a window that started before subagent support; ends with that window (its successor
    runs the same detector itself, so there is never a second owner)."""
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--subagents-only", action="store_true")
    ap.add_argument("--until-pid", type=int, default=0)
    ap.add_argument("--out", default=None)
    a = ap.parse_args(argv)
    pidfile = os.path.join(os.path.dirname(cb_activity.activity_dir()), "cb_subagents.pid")
    try:
        with open(pidfile) as f:
            old = int(f.read().strip() or 0)
        if old and old != os.getpid() and _alive(old):
            return 0                                   # one sidecar only
    except (OSError, ValueError):
        pass
    os.makedirs(os.path.dirname(pidfile), exist_ok=True)
    with open(pidfile, "w") as f:
        f.write(str(os.getpid()))
    try:
        t = ClaudeSessions(out=a.out, subagents_only=a.subagents_only)
        t.start()
        if a.until_pid:
            _wait_pid(a.until_pid)
        else:
            t.join()
    finally:
        try:
            os.remove(pidfile)
        except OSError:
            pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
