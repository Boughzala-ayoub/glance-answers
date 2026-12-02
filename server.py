"""glance: an MCP server that shows an answer as a page instead of a wall of text.

One tool, `show`. The agent sends the answer as short blocks (steps, list, compare, options, tree,
flow, stats, bars, note, code, text) and glance draws them. Length caps on every field are the
point: a wall of text does not fit, so the agent has to pick a shape.

Where the page appears:
  T3 Code      inline in the thread (agent passes inline=true, then html_render on the file)
  anywhere else a browser tab on 127.0.0.1 that updates live with each new answer

Stdlib only, nothing starts until the first call.
Check:    python selftest.py
Register: claude mcp add glance --scope user -- python <abs path>/server.py
          codex mcp add glance -- python <abs path>/server.py
          other harnesses: {"mcpServers": {"glance": {"command": "python", "args": ["<abs path>/server.py"]}}}
The README has the instruction-file rule that makes agents reach for it every time.
"""

import html
import json
import os
import re
import sys
import tempfile
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

INSTRUCTIONS = (
    "The human reading your replies wants pages, not walls of text. Whenever a reply to a human would "
    "run past four lines, or compares things, lists steps, weighs options, breaks something down, "
    "describes a flow or reports numbers, call `show` first and put the content in blocks. Then write "
    "a chat reply of at most two sentences that states the answer; the page carries the detail once. "
    "Answer in plain chat only when the whole reply fits in four lines, when a diff or command output "
    "is the answer, or when the reader is another agent or a program (sub-agent results, tool output, files). "
    "If you have an html_render tool (T3 Code), pass inline=true and display the returned file with it."
)

ITEM_CAP, TREE_CAP, BLOCK_CAP, ROW_CAP, COL_CAP = 12, 30, 7, 10, 5
CAPS = {"title": 60, "answer": 220, "label": 80, "detail": 220, "value": 24, "point": 90, "cell": 90, "text": 400, "code": 3000}

ITEM = {
    "type": "object",
    "properties": {
        "label": {"type": "string", "description": "Short name, max 80 chars."},
        "detail": {"type": "string", "description": "One supporting sentence, max 220 chars."},
        "value": {"type": "string", "description": "stats only: the figure as shown, like '489 MB'."},
        "n": {"type": "number", "description": "bars only: the number to plot."},
        "depth": {"type": "integer", "description": "tree only: 0 for a root, 1 for its child, and so on."},
        "pros": {"type": "array", "items": {"type": "string"}, "description": "options only, max 90 chars each."},
        "cons": {"type": "array", "items": {"type": "string"}, "description": "options only, max 90 chars each."},
        "pick": {"type": "boolean", "description": "options only: true on the one you recommend."},
    },
    "required": ["label"],
}
TOOL = {
    "name": "show",
    "description": (
        "Show your answer to the human as a page instead of a long message. Pick the block that "
        "matches the shape of each part: steps (ordered actions), list (points with no order), compare (table: first column is "
        "the row name, `pick` is the recommended column), options (cards with pros and cons), tree "
        "(hierarchy or breakdown the human expands one branch at a time; list items in reading order "
        "with `depth`), flow (how something moves through stages), stats (a few key figures), bars "
        "(numbers to compare), note (one warning or tip), code, text (a last resort, 400 chars). "
        "`code`, **bold** and [links](https://...) work inside any string. Fields over their length cap are rejected, so "
        "cut words instead of moving them to another field."
    ),
    "inputSchema": {
        "type": "object",
        "properties": {
            "title": {"type": "string", "description": "What this answers, max 60 chars."},
            "answer": {"type": "string", "description": "The answer itself in one sentence, max 220 chars. Shown largest."},
            "blocks": {
                "type": "array",
                "description": "1 to 7 blocks, most important first.",
                "items": {
                    "type": "object",
                    "properties": {
                        "type": {"type": "string", "enum": ["steps", "list", "compare", "options", "tree", "flow", "stats", "bars", "note", "code", "text"]},
                        "title": {"type": "string", "description": "Optional heading, max 60 chars."},
                        "items": {"type": "array", "items": ITEM, "description": "steps, list, options, tree, flow, stats, bars. Max 12, tree 30."},
                        "columns": {"type": "array", "items": {"type": "string"}, "description": "compare: 2 to 5 headers."},
                        "rows": {"type": "array", "items": {"type": "array", "items": {"type": "string"}}, "description": "compare: max 10 rows, 90 chars a cell."},
                        "pick": {"type": "integer", "description": "compare: 0-based index of the recommended column."},
                        "text": {"type": "string", "description": "note, text (max 400 chars) and code (max 3000)."},
                        "tone": {"type": "string", "enum": ["info", "warn", "good"], "description": "note only."},
                        "unit": {"type": "string", "description": "bars: suffix after each number, like ' ms'."},
                    },
                    "required": ["type"],
                },
            },
            "inline": {"type": "boolean", "description": "true when you will display the returned file yourself with html_render (T3 Code). Default false opens the browser."},
        },
        "required": ["title", "answer", "blocks"],
    },
}


# ---------- validation: the caps are the product ----------

def items_of(b):
    return [i if isinstance(i, dict) else {"label": str(i)} for i in b.get("items") or []]


def check(a):
    errs = []

    def cap(path, s, key):
        if isinstance(s, str) and len(s) > CAPS[key]:
            errs.append(f"{path} is {len(s)} chars, max {CAPS[key]}")

    for k in ("title", "answer"):
        if not a.get(k):
            errs.append(f"{k} is required")
        cap(k, a.get(k), k)
    blocks = a.get("blocks")
    if not isinstance(blocks, list) or not 1 <= len(blocks) <= BLOCK_CAP:
        return errs + [f"blocks must hold 1 to {BLOCK_CAP} blocks"]
    for i, b in enumerate(blocks):
        p = f"blocks[{i}]"
        if not isinstance(b, dict) or b.get("type") not in RENDER:
            errs.append(f"{p}.type must be one of {', '.join(RENDER)}")
            continue
        t = b["type"]
        cap(f"{p}.title", b.get("title"), "title")
        cap(f"{p}.text", b.get("text"), "code" if t == "code" else "text")
        its = items_of(b)
        if len(its) > (TREE_CAP if t == "tree" else ITEM_CAP):
            errs.append(f"{p}.items has {len(its)} items, max {TREE_CAP if t == 'tree' else ITEM_CAP}")
        for j, it in enumerate(its):
            for k in ("label", "detail", "value"):
                cap(f"{p}.items[{j}].{k}", it.get(k), k)
            for k in ("pros", "cons"):
                for n, s in enumerate(it.get(k) or []):
                    cap(f"{p}.items[{j}].{k}[{n}]", s, "point")
        if t in ("note", "code", "text") and not b.get("text"):
            errs.append(f"{p}.text is required for {t}")
        elif t == "compare":
            cols, rows = b.get("columns") or [], b.get("rows") or []
            if not 2 <= len(cols) <= COL_CAP or not 1 <= len(rows) <= ROW_CAP:
                errs.append(f"{p} needs 2 to {COL_CAP} columns and 1 to {ROW_CAP} rows")
            for r, row in enumerate(rows):
                for c, cell in enumerate(row if isinstance(row, list) else []):
                    cap(f"{p}.rows[{r}][{c}]", cell, "cell")
        elif t not in ("note", "code", "text") and not its:
            errs.append(f"{p}.items is required for {t}")
    return errs


# ---------- rendering ----------

def md(s):
    s = html.escape(str(s if s is not None else ""))
    s = re.sub(r"`([^`]+)`", r"<code>\1</code>", s)
    s = re.sub(r"\[([^\]]+)\]\((https?://[^\s)]+)\)", r'<a href="\2" target=_blank rel=noopener>\1</a>', s)  # http(s) only
    return re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", s)


def row(it):
    d = f"<span class=d>{md(it['detail'])}</span>" if it.get("detail") else ""
    return f"<b>{md(it.get('label'))}</b>{d}"


def r_steps(b):
    return "<ol class=steps>" + "".join(f"<li>{row(i)}</li>" for i in items_of(b)) + "</ol>"


def r_list(b):
    return "<div class=tree>" + "".join(f"<div class=leaf>{row(i)}</div>" for i in items_of(b)) + "</div>"


def r_compare(b):
    cols, pick = [str(c) for c in b["columns"]], b.get("pick")
    cls = lambda k: " class=pick" if k == pick and k else ""  # noqa: E731
    head = "".join(f"<th{cls(k)}>{md(c)}</th>" for k, c in enumerate(cols))
    body = ""
    for r in b["rows"]:
        r = (list(r) + [""] * len(cols))[: len(cols)]
        body += "<tr>" + "".join(f'<td{cls(k)} data-h="{html.escape(cols[k])}"><span>{md(c)}</span></td>' for k, c in enumerate(r)) + "</tr>"
    wide = " class=wide" if len(cols) > 3 else ""
    return f"<table{wide}><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>"


def r_options(b):
    out = ""
    for i in items_of(b):
        pts = "".join(f"<li class={k[:3]}>{md(s)}</li>" for k in ("pros", "cons") for s in i.get(k) or [])
        badge = "<span class=badge>Pick</span>" if i.get("pick") else ""
        d = f"<span class=d>{md(i['detail'])}</span>" if i.get("detail") else ""
        out += f"<div class='opt{' pick' if i.get('pick') else ''}'><div><b>{md(i.get('label'))}</b>{badge}</div>{d}{'<ul>' + pts + '</ul>' if pts else ''}</div>"
    return f"<div class=opts>{out}</div>"


def r_tree(b):
    its = items_of(b)
    depth = lambda k: int(its[k].get("depth") or 0) if k < len(its) else 0  # noqa: E731
    out, stack = [], []
    for k, it in enumerate(its):
        d = depth(k)
        while stack and stack[-1] >= d:
            out.append("</div></details>")
            stack.pop()
        if depth(k + 1) > d:  # has children: a branch the human opens. Roots start open.
            out.append(f"<details{'' if stack else ' open'}><summary>{row(it)}</summary><div class=kids>")
            stack.append(d)
        else:
            out.append(f"<div class=leaf>{row(it)}</div>")
    return "<div class=tree>" + "".join(out) + "</div></details>" * len(stack) + "</div>"


def r_flow(b):
    # ponytail: a single chain of stages. Branching graphs need a layout engine; add when asked for.
    its = items_of(b)  # a row holds 5 stages before the boxes get crushed; longer chains run downward
    return f"<div class='flow{' long' if len(its) > 5 else ''}'>" + "<i class=arr></i>".join(f"<div class=node>{row(i)}</div>" for i in its) + "</div>"


def r_stats(b):
    return "<div class=stats>" + "".join(
        f"<div class=stat><b>{md(i.get('value') or i.get('n') or '')}</b><span>{md(i.get('label'))}</span>"
        + (f"<span class=d>{md(i['detail'])}</span>" if i.get("detail") else "") + "</div>"
        for i in items_of(b)
    ) + "</div>"


def r_bars(b):
    its = items_of(b)
    num = lambda i: max(float(i.get("n") or 0), 0.0)  # noqa: E731  ponytail: bars start at zero, negatives clamp
    top = max(map(num, its), default=0) or 1
    unit = html.escape(str(b.get("unit") or ""))
    return "<div class=bars>" + "".join(
        f"<span>{md(i.get('label'))}</span><i style='--w:{num(i) / top * 100:.1f}%'></i><em>{num(i):g}{unit}</em>" for i in its
    ) + "</div>"


def r_note(b):
    return f"<div class='note {b.get('tone') if b.get('tone') in ('warn', 'good') else 'info'}'>{md(b['text'])}</div>"


def r_code(b):
    return f"<pre>{html.escape(str(b['text']))}</pre>"


def r_text(b):
    return f"<p>{md(b['text'])}</p>"


RENDER = {"steps": r_steps, "list": r_list, "compare": r_compare, "options": r_options, "tree": r_tree, "flow": r_flow,
          "stats": r_stats, "bars": r_bars, "note": r_note, "code": r_code, "text": r_text}

# Colors come from T3 Code's theme variables when the page sits in a thread, and from the
# browser's own light/dark system colors (Canvas, CanvasText) when it stands alone.
CSS = """
.g{--fg:var(--foreground,CanvasText);--mu:var(--muted-foreground,color-mix(in srgb,CanvasText 62%,Canvas));
--cd:var(--card,color-mix(in srgb,CanvasText 5%,Canvas));--bd:var(--border,color-mix(in srgb,CanvasText 16%,Canvas));
--pr:var(--primary,#4f46e5);--pf:var(--primary-foreground,#fff);--ok:var(--success,#15803d);--wa:var(--warning,#b45309);
--no:var(--destructive,#dc2626);--in:var(--info,#2563eb);--r:var(--radius,10px);
color:var(--fg);font:14.5px/1.5 var(--font-sans,system-ui,sans-serif);overflow-wrap:anywhere;display:grid;gap:20px;min-width:0}
.g *{box-sizing:border-box;margin:0;min-width:0}
.g .ans{font-size:20px;line-height:1.35;font-weight:600;text-wrap:balance}
.g h3{font-size:12px;font-weight:600;letter-spacing:.06em;text-transform:uppercase;color:var(--mu);margin-bottom:10px}
.g .d{display:block;color:var(--mu);font-size:13.5px}
.g a{color:inherit;text-decoration:underline;text-underline-offset:2px}
.g code{font:12.5px var(--font-mono,ui-monospace,monospace);background:var(--cd);padding:1px 5px;border-radius:5px}
.g ol.steps{list-style:none;padding:0;counter-reset:s;display:grid;gap:14px}
.g .steps li{counter-increment:s;position:relative;padding-left:40px;min-height:26px}
.g .steps li::before{content:counter(s);position:absolute;left:0;top:-2px;width:26px;height:26px;border-radius:50%;
background:var(--pr);color:var(--pf);font-size:13px;font-weight:600;display:grid;place-items:center}
.g .steps li:not(:last-child)::after{content:"";position:absolute;left:12.5px;top:28px;bottom:-12px;width:1px;background:var(--bd)}
.g table{width:100%;border-collapse:collapse;font-size:14px}
.g table{table-layout:fixed}
.g th:first-child{width:24%}
.g th,.g td{text-align:left;vertical-align:top;padding:9px 10px;border-bottom:1px solid var(--bd)}
.g th{font-size:12.5px;color:var(--mu);font-weight:600}
.g td:first-child{font-weight:600}
.g .pick{background:color-mix(in srgb,var(--pr) 10%,transparent)}
.g th.pick{color:var(--fg)}
.g th.pick::after{content:" \\2713"}
.g .opts{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(220px,100%),1fr));gap:10px}
.g .opt{border:1px solid var(--bd);border-radius:var(--r);padding:12px 14px;display:grid;gap:6px;align-content:start;background:none}
.g .opt.pick{border-color:var(--pr);box-shadow:0 0 0 1px var(--pr)}
.g .badge{font-size:11px;font-weight:600;background:var(--pr);color:var(--pf);border-radius:99px;padding:1px 8px;margin-left:8px;vertical-align:1px}
.g .opt ul{list-style:none;padding:0;display:grid;gap:3px;font-size:13.5px}
.g .opt li{padding-left:18px;position:relative}
.g .opt li::before{position:absolute;left:0;font-weight:700}
.g li.pro::before{content:"+";color:var(--ok)}
.g li.con::before{content:"\\2212";color:var(--no)}
.g summary{cursor:pointer;list-style:none;padding:5px 0 5px 22px;position:relative}
.g summary::-webkit-details-marker{display:none}
.g summary::before{content:"";position:absolute;left:5px;top:12px;border:5px solid transparent;border-left-color:var(--mu);
transform-origin:2.5px 50%;transition:transform .15s}
.g details[open]>summary::before{transform:rotate(90deg)}
.g .kids{margin-left:9px;padding-left:12px;border-left:1px solid var(--bd)}
.g .leaf{padding:5px 0 5px 22px;position:relative}
.g .leaf::before{content:"";position:absolute;left:6px;top:14px;width:5px;height:5px;border-radius:50%;background:var(--mu);opacity:.5}
.g .flow{display:flex;align-items:stretch;gap:6px}
.g .flow.long{flex-direction:column}.g .flow.long .node{flex:none}.g .flow.long .arr::before{content:"\\2193"}
.g .node{flex:1 1 0;border:1px solid var(--bd);border-radius:var(--r);padding:8px 12px;background:var(--cd)}
.g .arr{align-self:center;color:var(--mu);font-style:normal}
.g .arr::before{content:"\\2192"}
.g .stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(130px,100%),1fr));gap:10px}
.g .stat{background:var(--cd);border-radius:var(--r);padding:12px 14px}
.g .stat b{display:block;font-size:22px;line-height:1.25}
.g .bars{display:grid;grid-template-columns:fit-content(40%) 1fr max-content;gap:8px 10px;align-items:center;font-size:13.5px}
.g .bars i{height:10px;border-radius:5px;background:var(--pr);width:var(--w);min-width:2px}
.g .bars em{font-style:normal;font-variant-numeric:tabular-nums;color:var(--mu)}
.g .note{border-left:3px solid var(--in);background:var(--cd);border-radius:0 var(--r) var(--r) 0;padding:10px 14px}
.g .note.warn{border-color:var(--wa)}
.g .note.good{border-color:var(--ok)}
.g pre{background:var(--code-background,var(--cd));border-radius:var(--r);padding:12px 14px;white-space:pre-wrap;
font:12.5px/1.5 var(--font-mono,ui-monospace,monospace)}
@media(max-width:640px){
.g .flow{flex-direction:column}.g .node{flex:none}.g .arr::before{content:"\\2193"}
}
"""
# A table becomes one card per row once its columns would be crushed: 4+ columns sooner.
CARDS = """.g TBL,.g TBL tbody,.g TBL tr,.g TBL td{display:block}.g TBL thead{display:none}
.g TBL tr{border:1px solid var(--bd);border-radius:var(--r);padding:10px 12px;margin-bottom:8px}
.g TBL td{border:0;padding:2px 0;background:none}.g TBL td:first-child{margin-bottom:4px}
.g TBL td:not(:first-child){display:grid;grid-template-columns:minmax(0,38%) 1fr;gap:10px}
.g TBL td:not(:first-child)::before{content:attr(data-h);color:var(--mu);font-size:12.5px}
.g TBL td.pick{font-weight:600}.g TBL td.pick::after{content:none}"""
CSS += "@media(max-width:520px){" + CARDS.replace("TBL", "table") + "}@media(max-width:700px){" + CARDS.replace("TBL", "table.wide") + "}"

HEAD = "<!doctype html><html><head><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>"


def fragment(a):
    out = f"<div class=g><p class=ans>{md(a['answer'])}</p>"
    for b in a["blocks"]:
        h = f"<h3>{md(b['title'])}</h3>" if b.get("title") else ""
        out += f"<section>{h}{RENDER[b['type']](b)}</section>"
    return out + "</div>"


def inline_page(a):  # html_render's contract: no page background, no outer card, no banner title
    return f"{HEAD}<style>{CSS}</style></head><body>{fragment(a)}</body></html>"


# ---------- the live browser page ----------

ANSWERS, LIVE, NEW = [], set(), threading.Condition()
PORT = 0
SHELL = HEAD + """<title>glance · @PROJ@</title><style>:root{color-scheme:light dark}
body{margin:0;background:Canvas;color:CanvasText;font-family:system-ui,sans-serif}
main{max-width:728px;margin:0 auto;padding:28px 16px 96px;display:grid;gap:36px}
article>h2{font-size:13px;font-weight:600;margin:0 0 12px;color:color-mix(in srgb,CanvasText 62%,Canvas)}
article+article{border-top:1px solid color-mix(in srgb,CanvasText 16%,Canvas);padding-top:32px}
@CSS@</style></head><body><main>@MAIN@</main><script>
new EventSource('/events?n=@N@').onmessage=e=>{document.querySelector('main').insertAdjacentHTML('afterbegin',JSON.parse(e.data));scrollTo(0,0)}
</script></body></html>"""


class Page(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        if self.path.startswith("/events"):
            seen = int((self.path.split("n=") + ["0"])[1] or 0)
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            LIVE.add(self)
            try:
                while True:  # the ping doubles as the check that the tab is still open
                    for art in ANSWERS[seen:]:
                        self.wfile.write(f"data: {json.dumps(art)}\n\n".encode())
                    seen = len(ANSWERS)
                    self.wfile.write(b": ping\n\n")
                    self.wfile.flush()
                    with NEW:
                        NEW.wait(10)
            except OSError:
                pass
            finally:
                LIVE.discard(self)
        else:
            body = (SHELL.replace("@PROJ@", html.escape(os.path.basename(os.getcwd()))).replace("@CSS@", CSS)
                    .replace("@N@", str(len(ANSWERS))).replace("@MAIN@", "".join(reversed(ANSWERS)))).encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)


def show(a):
    global PORT
    errs = check(a)
    if errs:
        raise ValueError("Not shown. Fix and call again:\n- " + "\n- ".join(errs))
    if a.get("inline"):
        d = os.path.join(tempfile.gettempdir(), "glance")
        os.makedirs(d, exist_ok=True)
        path = os.path.join(d, f"{os.getpid()}-{len(os.listdir(d))}.html")
        with open(path, "w", encoding="utf-8") as f:
            f.write(inline_page(a))
        return (f"Page written to {path}\nDisplay it now: html_preview with this path to get contentHeight, then "
                f"html_render with path, that height and title {a['title']!r}. Then reply in at most two sentences.")
    if not PORT:  # nothing listens until the first page is needed
        srv = ThreadingHTTPServer(("127.0.0.1", 0), Page)
        srv.daemon_threads = True
        PORT = srv.server_address[1]
        threading.Thread(target=srv.serve_forever, daemon=True).start()
    with NEW:
        ANSWERS.append(f"<article><h2>{md(a['title'])}</h2>{fragment(a)}</article>")
        NEW.notify_all()
    url = f"http://127.0.0.1:{PORT}/"
    # ponytail: one tab per agent process. A shared hub across agents is the upgrade if the tabs pile up.
    if not LIVE and not os.environ.get("GLANCE_NO_OPEN"):
        webbrowser.open(url)
    return f"Shown to the human at {url}. Now reply in at most two sentences that state the answer; do not repeat the page."


# ---------- MCP over stdio: one JSON-RPC message per line ----------

def handle(msg):
    m, p = msg.get("method"), msg.get("params") or {}
    if m == "initialize":
        # ponytail: echo the client's protocol version. tools/list and tools/call are the same in every revision so far.
        return {"protocolVersion": p.get("protocolVersion", "2025-06-18"), "capabilities": {"tools": {}},
                "serverInfo": {"name": "glance", "version": "0.1.0"}, "instructions": INSTRUCTIONS}
    if m == "ping":
        return {}
    if m == "tools/list":
        return {"tools": [TOOL]}
    if m == "tools/call":
        try:
            if p.get("name") != "show":
                raise ValueError(f"Unknown tool {p.get('name')!r}")
            return {"content": [{"type": "text", "text": show(p.get("arguments") or {})}], "isError": False}
        except Exception as e:  # a tool failure is a result the model can act on, not a protocol error
            return {"content": [{"type": "text", "text": str(e)}], "isError": True}
    raise LookupError(m)


def main():
    out = sys.stdout.buffer  # bytes both ways: Windows text mode would rewrite the newlines
    for line in sys.stdin.buffer:
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        if not isinstance(msg, dict) or "id" not in msg:
            continue  # notifications need no reply
        try:
            reply = {"jsonrpc": "2.0", "id": msg["id"], "result": handle(msg)}
        except LookupError as e:
            reply = {"jsonrpc": "2.0", "id": msg["id"], "error": {"code": -32601, "message": f"Method not found: {e}"}}
        out.write(json.dumps(reply).encode() + b"\n")
        out.flush()


if __name__ == "__main__":
    main()
