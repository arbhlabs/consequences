"""A model family with its version is its own leaderboard runner; a bare family name stays as it was."""
import os
import sys
import tempfile
import unittest

_TMP = tempfile.mkdtemp(prefix="cb_mv_")
os.environ.setdefault("CB_CONFIG", os.path.join(_TMP, "config.json"))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app"))
import consequences_brain as cb  # noqa: E402


class ModelVersions(unittest.TestCase):
    def test_versions_are_separate_runners(self):
        self.assertEqual(cb.canon_agent("Claude Code (Opus 4.8)"), "Opus 4.8")
        self.assertEqual(cb.canon_agent("claude-opus-5-5"), "Opus 5.5")
        self.assertEqual(cb.canon_agent("Claude Code (Sonnet 5.5)"), "Sonnet 5.5")
        self.assertNotEqual(cb.canon_agent("Claude Code (Opus 4.8)"), cb.canon_agent("Claude Code (Opus 5.5)"))

    def test_bare_family_is_not_guessed(self):
        self.assertEqual(cb.canon_agent("Claude Code (Opus)"), "Opus")
        self.assertEqual(cb.canon_agent("Claude Code (Sonnet)"), "Sonnet")

    def test_program_name_does_not_beat_model(self):
        self.assertEqual(cb.canon_agent("Opus 5.5 (Claude Code, app 1.6.0)"), "Opus 5.5")


if __name__ == "__main__":
    unittest.main()
