"""Speak MCP to server.py the way a harness does and check every block type, both display
routes and the length caps. Run: python selftest.py   (writes sample.html next to this file)"""

import json
import os
import re
import subprocess
import sys
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
SAMPLE = {
    "title": "Every block type",
    "answer": "Use **glance** when the answer has a shape, and plain chat when it is one line.",
    "blocks": [
        {"type": "stats", "items": [{"label": "Block types", "value": "11"}, {"label": "Dependencies", "value": "0", "detail": "stdlib only"}, {"label": "Display routes", "value": "2", "detail": "browser tab or inline file"}]},
        {"type": "steps", "title": "Set it up", "items": [{"label": "Register the server", "detail": "`claude mcp add glance --scope user -- python server.py`"}, {"label": "Ask a question"}, {"label": "Read the page", "detail": "The chat reply stays at two sentences."}]},
        {"type": "compare", "title": "Where it shows", "columns": ["", "T3 Code", "Claude Code", "Codex"], "pick": 1,
         "rows": [["Display", "Inline in the thread", "Browser tab", "Browser tab"], ["Opens on", "Whatever shows the thread", "The machine running the agent", "The machine running the agent"], ["Extra calls", "html_preview + html_render", "None", "None"]]},
        {"type": "options", "title": "Ways to build it", "items": [
            {"label": "MCP server", "pick": True, "detail": "One process, one tool.", "pros": ["One server for every MCP harness", "Length caps refuse a wall of text"], "cons": ["Register once per harness"]},
            {"label": "Prompt rule only", "pros": ["Zero code"], "cons": ["Still text", "Nothing enforces it"]}]},
        {"type": "tree", "title": "What is in a page", "items": [
            {"label": "Answer", "detail": "One sentence, shown largest", "depth": 0},
            {"label": "Blocks", "depth": 0}, {"label": "Shaped", "depth": 1}, {"label": "steps, list, compare, options", "depth": 2}, {"label": "tree, flow", "depth": 2},
            {"label": "Numbers", "depth": 1}, {"label": "stats, bars", "depth": 2}, {"label": "Escape hatches", "depth": 1, "detail": "note, code, text"}]},
        {"type": "flow", "title": "One call", "items": [{"label": "Agent", "detail": "sends blocks"}, {"label": "glance", "detail": "checks caps, draws"}, {"label": "Page"}, {"label": "Human"}]},
        {"type": "bars", "title": "Words in the demo answer", "unit": " words", "items": [{"label": "glance page, all of it", "n": 397}, {"label": "Same answer as text", "n": 342}, {"label": "Bold lines of the page", "n": 105}]},
    ],
}
EXTRA = {"title": "Leftover block types", "answer": "Note, code and text <b>escape</b> their content.", "blocks": [
    {"type": "note", "tone": "warn", "text": "A tab on the PC shows nothing on a phone. [Docs](https://example.com/a?b=1&c=2) [bad](javascript:alert(1))"},
    {"type": "list", "title": "Switch when", "items": [{"label": "A second app server", "detail": "Two machines cannot share one file"}, "Writes queue up"]},
    {"type": "code", "text": "for line in sys.stdin.buffer:\n    msg = json.loads(line)  # <one> & only"},
    {"type": "text", "text": "A last resort paragraph with a_very_long_unbroken_identifier_that_must_wrap_" + "x" * 120}]}

p = subprocess.Popen([sys.executable, os.path.join(HERE, "server.py")], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                     env={**os.environ, "GLANCE_NO_OPEN": "1"})
n = 0


def rpc(method, params=None):
    global n
    n += 1
    p.stdin.write(json.dumps({"jsonrpc": "2.0", "id": n, "method": method, "params": params or {}}).encode() + b"\n")
    p.stdin.flush()
    r = json.loads(p.stdout.readline())
    assert r["id"] == n, r
    return r


def call(args):
    r = rpc("tools/call", {"name": "show", "arguments": args})["result"]
    return r["isError"], r["content"][0]["text"]


init = rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "selftest", "version": "0"}})["result"]
assert init["protocolVersion"] == "2025-06-18" and "`show`" in init["instructions"]
p.stdin.write(b'{"jsonrpc":"2.0","method":"notifications/initialized"}\n')  # must produce no reply
assert rpc("tools/list")["result"]["tools"][0]["name"] == "show"
assert "error" in rpc("resources/list")

# inline route: a file that meets html_render's contract
err, text = call({**SAMPLE, "inline": True})
assert not err, text
path = re.search(r"Page written to (.+\.html)", text).group(1)
page = open(path, encoding="utf-8").read()
for cls in ("stats", "steps", "<table class=wide", "opt pick", "<details open>", "class='flow'", "bars"):
    assert cls in page, cls
assert "background:Canvas" not in page, "inline page must not paint a page background"
open(os.path.join(HERE, "sample.html"), "w", encoding="utf-8").write(page)

# browser route: served page holds both answers, newest first, content escaped
for a in (SAMPLE, EXTRA):
    err, text = call(a)
    assert not err, text
url = re.search(r"http://127\.0\.0\.1:\d+/", text).group(0)
served = urllib.request.urlopen(url).read().decode()
assert served.index("Leftover block types") < served.index("Every block type")
assert "&lt;b&gt;escape&lt;/b&gt;" in served and "&lt;one&gt; &amp; only" in served and "<b>escape</b>" not in served
assert '<a href="https://example.com/a?b=1&amp;c=2"' in served and "href=\"javascript" not in served  # only http(s) links
ev = urllib.request.urlopen(url + "events?n=1")
assert json.loads(ev.readline().decode()[6:]).startswith("<article><h2>Leftover")
open(os.path.join(HERE, "sample-browser.html"), "w", encoding="utf-8").write(served)

# the caps: a wall of text is refused with the field named
err, text = call({"title": "t", "answer": "a", "blocks": [{"type": "text", "text": "word " * 200}]})
assert err and "blocks[0].text is 1000 chars, max 400" in text, text
err, text = call({"title": "t", "answer": "a", "blocks": [{"type": "steps", "items": [{"label": "x", "detail": "y" * 300}]}, {"type": "nope"}]})
assert err and "items[0].detail is 300 chars" in text and "blocks[1].type" in text, text
err, text = call({"title": "t", "answer": "a", "blocks": []})
assert err

p.stdin.close()
p.wait(5)

# the tab: opened once, and a second answer lands in the tab that is already open
sys.path.insert(0, HERE)
import server  # noqa: E402

opened = []
server.webbrowser.open = opened.append
os.environ.pop("GLANCE_NO_OPEN", None)
server.show(SAMPLE)
assert len(opened) == 1, opened
tab = urllib.request.urlopen(opened[0] + "events?n=1")  # the tab connects
assert tab.readline().startswith(b": ping")
server.show(EXTRA)
assert len(opened) == 1, "a second answer must not open a second tab"
line = tab.readline()
while not line.startswith(b"data:"):
    line = tab.readline()
assert b"Leftover block types" in line

# worst case for layout: long unbroken strings in 3 and 5 column tables (preview probe.html at 320 to 1280)
LONG = "C:/Users/someone/Projects/a-very-long-folder-name/with/no/spaces/anywhere/in/the/path/file.json"[:90]
probe = {"title": "Long cells", "answer": "Unbroken strings must wrap inside their column.", "blocks": [
    {"type": "compare", "columns": ["", "Path", "Note"], "rows": [["Config", LONG, "short"], ["Averyveryverylongrowlabelwithoutspaces", "x", LONG]]},
    {"type": "compare", "columns": ["", "A", "B", "C", "D"], "pick": 2, "rows": [["Row", LONG, "https://example.com/" + "p" * 60, "ok", LONG]]}]}
assert not server.check(probe), server.check(probe)
open(os.path.join(HERE, "probe.html"), "w", encoding="utf-8").write(server.inline_page(probe).replace(
    "</body>", "<script>console.log('scrollW', document.documentElement.scrollWidth, 'clientW', document.documentElement.clientWidth)</script></body>"))
print("ok: protocol, 11 block types, inline + browser routes, caps, one tab")
