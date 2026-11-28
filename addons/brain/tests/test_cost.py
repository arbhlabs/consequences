"""Static compute guard (no browser, runs in CI). The behavioural checks are in cost_guard.py."""
import os
import re
import unittest

UI = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app", "ui")


def read(name):
    with open(os.path.join(UI, name), encoding="utf-8") as f:
        return f.read()


class Cost(unittest.TestCase):
    def test_no_blur_over_the_live_canvas(self):
        self.assertIsNone(re.search(r"backdrop-filter\s*:\s*blur", read("index.html")))

    def test_sky_is_baked_once(self):
        s = read("scene.js")
        self.assertIn("bakeSky();", s)
        self.assertIn("uniform samplerCube uSky", s)

    def test_loop_sleeps_between_ambient_frames(self):
        self.assertIn("timerId = setTimeout(", read("scene.js"))

    def test_unchanged_push_is_skipped(self):
        self.assertIn("if (sig === S.sig", read("scene.js"))


if __name__ == "__main__":
    unittest.main()
