"""Subagents (Claude Code Agent tool): a session with a subagents/ folder yields subagent beacons, under the
named model that ran them, attributed to the parent session, running vs done, and never a points ask."""
import json
import os
import shutil
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app"))
import cb_activity  # noqa: E402
import cb_sessions  # noqa: E402

PARENT = "1bfe3494-f9e3-41e9-8d6d-9f5e672745e3"


def rec(kind, sidechain=False, **k):
    r = {"type": kind, "isSidechain": sidechain, "cwd": "C:\\Users\\x\\Projects\\demo-app",
         "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime()), "uuid": "u%d" % time.perf_counter_ns()}
    r.update(k)
    return json.dumps(r) + "\n"


def write(path, *lines):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write("".join(lines))


class Subagents(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="cb_sub_")
        self.root = os.path.join(self.tmp, "projects")
        self.out = os.path.join(self.tmp, "activity")
        proj = os.path.join(self.root, "C--Users-x")
        self.parent = os.path.join(proj, PARENT + ".jsonl")
        write(self.parent,
              rec("user", message={"role": "user", "content": "build the thing"}),
              rec("assistant", message={"model": "claude-opus-5-5", "stop_reason": "tool_use", "content": []}))
        os.makedirs(os.path.join(proj, PARENT), exist_ok=True)
        with open(os.path.join(proj, PARENT, "custom-title.json"), "w", encoding="utf-8") as f:
            json.dump({"customTitle": "Sample airplane ship"}, f)
        self.sub_dir = os.path.join(proj, PARENT, "subagents")
        self.sub = os.path.join(self.sub_dir, "agent-a4ad2c8e80f074573.jsonl")
        write(self.sub,
              rec("user", True, agentId="a4ad2c8e80f074573", message={"role": "user", "content": "long brief text"}),
              rec("assistant", True, message={"model": "claude-sonnet-5-5", "stop_reason": "tool_use", "content": []}))
        self.meta = os.path.join(self.sub_dir, "agent-a4ad2c8e80f074573.meta.json")
        with open(self.meta, "w", encoding="utf-8") as f:   # pickedEffortModel says opus: it must never be used
            json.dump({"agentType": "general-purpose", "description": "Landscape home: no wasted space",
                       "model": "sonnet", "pickedEffortModel": "claude-opus-5-5"}, f)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def beacons(self):
        return {r["file"]: r for r in cb_activity.read(self.out)}

    def sub_beacon(self):
        b = [r for r in self.beacons().values() if r.get("subagent")]
        self.assertEqual(len(b), 1, self.beacons())
        return b[0]

    def test_session_with_subagents_folder_yields_subagent_row(self):
        c = cb_sessions.ClaudeSessions(out=self.out, root=self.root)
        c.scan_recent()
        sub = self.sub_beacon()
        self.assertEqual(sub["agent"], "Claude Code subagent (Sonnet 5.5)")
        self.assertIn("Landscape home: no wasted space", sub["task"])
        self.assertIn("Sample airplane ship", sub["task"])
        self.assertTrue(sub["active"])
        self.assertNotIn("suggested", sub)
        self.assertNotIn("points", sub)

    def test_finished_subagent_is_shown_done_and_never_asks(self):
        write(self.sub, rec("assistant", True, message={"model": "claude-sonnet-5-5", "stop_reason": "end_turn",
                                                        "content": [{"type": "text", "text": "done"}]}))
        c = cb_sessions.ClaudeSessions(out=self.out, root=self.root)
        c.scan_recent()
        sub = self.sub_beacon()
        self.assertFalse(sub["active"])
        self.assertNotIn("suggested", sub)

    def test_old_finished_subagent_is_not_shown(self):
        old = time.time() - 3600
        os.remove(self.sub)
        stamp = time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(old))
        write(self.sub, rec("user", True, timestamp=stamp, message={"role": "user", "content": "brief"}),
              rec("assistant", True, timestamp=stamp, message={"model": "claude-sonnet-5-5", "stop_reason": "end_turn", "content": []}))
        for p in (self.sub, self.meta, self.parent):
            os.utime(p, (old, old))
        c = cb_sessions.ClaudeSessions(out=self.out, root=self.root)
        c.scan_recent(minutes=120)
        self.assertFalse([r for r in self.beacons().values() if r.get("subagent")])

    def test_subagents_only_mode_leaves_sessions_alone(self):
        c = cb_sessions.ClaudeSessions(out=self.out, root=self.root, subagents_only=True)
        c.scan_recent()
        self.sub_beacon()
        self.assertFalse([r for r in self.beacons().values() if not r.get("subagent")])


if __name__ == "__main__":
    unittest.main(verbosity=2)
