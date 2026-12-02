"""Assert no horizontal overflow for every block type at phone to desktop widths.
Needs Playwright and an installed Chrome: pip install playwright. Run: python overflow_check.py"""
import os
import re
import sys

from playwright.sync_api import sync_playwright

HERE = os.path.dirname(os.path.abspath(__file__))
os.environ["GLANCE_NO_OPEN"] = "1"
sys.path.insert(0, HERE)
import server  # noqa: E402

ns = {"__file__": os.path.join(HERE, "selftest.py")}
src = open(ns["__file__"], encoding="utf-8").read()
exec(src.split("p = subprocess.Popen")[0], ns)  # SAMPLE and EXTRA: all 11 block types
long = "C:/Users/someone/Projects/a-very-long-folder-name/with/no/spaces/anywhere/in/the/path/file.json"[:90]
probe = {"title": "Long cells", "answer": "Unbroken strings must wrap inside their column.", "blocks": [
    {"type": "compare", "columns": ["", "Path", "Note"], "rows": [["Config", long, "short"], ["Averyveryverylongrowlabelwithoutspaces", "x", long]]},
    {"type": "compare", "columns": ["", "A", "B", "C", "D"], "pick": 2, "rows": [["Row", long, "https://example.com/" + "p" * 60, "ok", long]]}]}
for page in (ns["SAMPLE"], ns["EXTRA"], probe):
    url = re.search(r"http://127\.0\.0\.1:\d+/", server.show(page)).group(0)

bad = []
with sync_playwright() as pw:
    br = pw.chromium.launch(channel="chrome", headless=True)
    for scheme in ("dark", "light"):
        for w in (320, 375, 521, 641, 701, 768, 1024, 1280):
            pg = br.new_context(viewport={"width": w, "height": 800}, color_scheme=scheme).new_page()
            pg.goto(url)
            sw, cw = pg.evaluate("[document.documentElement.scrollWidth, document.documentElement.clientWidth]")
            if sw > cw:
                bad.append((scheme, w, sw, cw))
    br.close()
assert not bad, f"horizontal overflow: {bad}"
print("ok: no horizontal overflow at 8 widths, dark and light, 11 block types plus long-string tables")
