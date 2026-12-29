"""Compute guard for the Consequences Brain page: the real page in headless Chromium, never a window on screen.

    python addons/brain/tests/cost_guard.py [--app DIR]

It checks the things that made the window expensive, by behaviour rather than by CPU percentages (which vary by PC):
  * no live backdrop blur over the 3D canvas
  * the nebula sky is baked once, not computed per pixel per frame
  * between ambient frames the page sleeps: animation-frame callbacks stay close to the frames actually drawn
  * a data push that changes nothing on the map does not rebuild it or speed it up
  * a push that does change it still shows at once
  * hidden means stopped
Exit code 0 = every check passed. Sample data only; nothing is written to a ledger.
"""
import argparse
import functools
import http.server
import json
import os
import re
import sys
import tempfile
import threading

ap = argparse.ArgumentParser()
ap.add_argument("--app", default=os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app"))
ARGS = ap.parse_args()
APP = os.path.abspath(ARGS.app)
TMP = tempfile.mkdtemp(prefix="cb_cost_")
os.environ.update(CB_VAULT=TMP, CB_CONFIG=os.path.join(TMP, "none.json"), CB_ACTIVITY=os.path.join(TMP, "activity"),
                  CB_SKILLS=os.path.join(TMP, "skills"), CB_BACKUPS=os.path.join(TMP, "backups"), CB_GATE_DIR=os.path.join(TMP, "gate"),
                  CB_REFEREE_DIR=os.path.join(TMP, "referee"), CB_NO_REFEREE_WORKER="1")
os.environ.pop("CB_SHARED_ACTIVITY", None)
sys.path.insert(0, APP)
FAILED = []


def check(name, ok, detail=""):
    print("%s  %s%s" % ("PASS" if ok else "FAIL", name, "" if ok else "  " + str(detail)))
    if not ok:
        FAILED.append(name)


class Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a):
        pass


def read(name):
    with open(os.path.join(APP, "ui", name), encoding="utf-8") as f:
        return f.read()


INIT = """(() => { window.__raf = 0; const r = window.requestAnimationFrame.bind(window);
 window.requestAnimationFrame = f => { window.__raf++; return r(f); };
 window.__version = 1; window.__working = false;
 window.pywebview = {api: {data: () => window.cbData().then(d => { d.version = window.__version; d.now = Date.now() / 1000;
   d.activity = window.__working ? [{active: true, agent: d.__first, raw: d.__first, task: 'guard', ts: d.now, expires: d.now + 900}] : [];
   d.asks = []; return d; }), stats: () => Promise.resolve({})}}; })();"""


def rates(page, secs=4.0):
    a = page.evaluate("[window.__raf, window.CBScene.stats().renders, performance.now()]")
    page.wait_for_timeout(int(secs * 1000))
    b = page.evaluate("[window.__raf, window.CBScene.stats().renders, performance.now()]")
    el = (b[2] - a[2]) / 1000
    return (b[0] - a[0]) / el, (b[1] - a[1]) / el


def main():
    html, scene = read("index.html"), read("scene.js")
    check("no backdrop blur over the live canvas", not re.search(r"backdrop-filter\s*:\s*blur", html))
    check("sky is baked once and sampled", "bakeSky()" in scene and "samplerCube" in scene)

    import consequences_brain as cb
    from playwright.sync_api import sync_playwright
    cb.DEMO["on"] = True
    cb.STATE.refresh(force=True)
    data = cb.Api().data()
    data["__first"] = next(n["id"][2:] for n in data["nodes"] if n.get("type") == "agent")   # canonical runner name (node id 'a:<name>')
    data["sample"] = False
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Quiet, directory=os.path.join(APP, "ui")))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True, args=["--use-angle=d3d11", "--ignore-gpu-blocklist"] if os.name == "nt" else [])
        page = browser.new_page(viewport={"width": 960, "height": 700})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.expose_function("cbData", lambda: json.loads(json.dumps(data)))
        page.add_init_script(INIT)
        # a low ambient rate makes the sleeping visible even on a slow software renderer
        page.goto("http://127.0.0.1:%d/index.html?fps=10" % httpd.server_address[1])
        page.wait_for_function("window.CBScene && window.CBScene.stats && window.__cbTest && window.__cbTest.state().ready", timeout=60000)
        page.wait_for_function("window.CBScene.stats().mode === 'ambient'", timeout=90000)
        page.wait_for_timeout(1500)
        raf, fps = rates(page)
        check("ambient keeps drawing while visible", fps >= 3, "%.1f frames/s" % fps)
        check("page sleeps between ambient frames", raf <= fps * 1.8 + 4, "%.1f callbacks/s for %.1f frames/s" % (raf, fps))

        before = page.evaluate("[window.CBScene.stats().skipped || 0, window.__cbTest.state().loads]")
        page.evaluate("window.__version = 2; window.__cbChanged(2)")
        page.wait_for_function("n => window.__cbTest.state().loads > n", arg=before[1], timeout=20000)
        st = page.evaluate("window.CBScene.stats()")
        check("an unchanged push does not rebuild or speed up the map", st.get("skipped", 0) > before[0] and st["mode"] == "ambient",
              {"skipped": st.get("skipped"), "mode": st["mode"]})

        page.evaluate("window.__working = true; window.__version = 3; window.__cbChanged(3)")
        try:
            page.wait_for_function("window.CBScene.working().length === 1", timeout=20000)
            shown = True
        except Exception:
            shown = False
        check("a real change still shows on the map", shown, page.evaluate("window.CBScene.working()"))

        page.evaluate("window.CBScene.setVisible(false)")
        page.wait_for_timeout(500)
        raf, fps = rates(page, 2.0)
        check("hidden means stopped", fps == 0 and raf < 1, "%.1f callbacks/s, %.1f frames/s" % (raf, fps))
        page.evaluate("window.CBScene.setVisible(true)")
        page.wait_for_timeout(1500)
        check("drawing resumes when visible again", rates(page, 2.0)[1] > 0)
        check("no page errors", not errors, errors[:3])
        browser.close()
    httpd.shutdown()
    print("\n%s" % ("ALL PASS" if not FAILED else "%d FAILED" % len(FAILED)))
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
