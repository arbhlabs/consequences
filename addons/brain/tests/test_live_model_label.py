"""A working row names the model really running: 'Claude Code · Opus 4.8', not just 'Opus'."""
import os
import shutil
import subprocess
import unittest

HTML = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app", "ui", "index.html")


class LiveModelLabel(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_label(self):
        with open(HTML, encoding="utf-8") as f:
            src = f.read()
        cut = lambda a, b: src[src.index(a):src.index(b)]
        js = (cut("function modelsOf(w)", "/* the model(s) really running")
              + cut("function liveLabel(a)", "function setActivity(") + """
var work={},by={},a={name:'Opus',label:'Claude Code · Opus'};by['a:Opus']=a;
function on(){work={Opus:{raws:{}}};[].forEach.call(arguments,function(r){work.Opus.raws[r]=1;});return liveLabel(a)+'|'+liveName('Opus');}
console.log([liveLabel(a),on('Claude Code (Opus 4.8)'),on('Claude Code (Opus 5.5)','Claude Code (Opus 4.8)'),on('Claude Code')].join('\\n'));""")
        out = subprocess.run(["node", "-"], input=js, capture_output=True, text=True, encoding="utf-8", check=True).stdout
        self.assertEqual(out.splitlines(), [
            "Claude Code · Opus", "Claude Code · Opus 4.8|Opus 4.8",
            "Claude Code · Opus 4.8 + 5.5|Opus 4.8 + 5.5", "Claude Code · Opus|Opus"])
        self.assertIn("label:liveLabel(a)", src)          # 3D labels


if __name__ == "__main__":
    unittest.main()
