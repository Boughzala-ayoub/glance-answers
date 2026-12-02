# glance

An MCP server that makes AI agents answer with a page instead of a wall of text.

![The same question answered as terminal text, then as a glance page](docs/demo.gif)

Both halves are real output from Claude Code for the same question. In the first run no MCP
servers were connected and my user settings were off. In the second, glance was connected. The
text is re-typeset for the recording, and one line where the agent said glance was missing is cut.

## What it does

The agent calls one tool, `show`, and sends its answer as short blocks: steps, a comparison table,
option cards, a tree, a flow, numbers. glance draws the page, and the agent follows up in chat with
two sentences.

- In a terminal harness such as Claude Code or Codex, the page opens in a browser tab on
  `127.0.0.1`. Later answers arrive in that same tab.
- In T3 Code, the page renders inline in the thread.

## Why it works

**Every field has a length cap.** A label gets 80 characters, a detail 220, a paragraph 400. `show`
rejects anything longer and names the field, so the agent has to pick a shape. A prompt that says
"be concise" has no such check.

**You read the bold lines and stop when you have enough.** In the demo, the top sentence, the
headings and the labels come to 105 words. The details sit under each label. glance does not
shorten the answer. The whole page is 397 words against 342 for the text version. What changes is
that you can scan it.

**One file, no dependencies.** `server.py` is 456 lines of Python standard library. There is no
`pip install`, no Node and no build step.

**It costs nothing while idle.** No port is opened and no thread starts until the first `show`.

**It fits a phone.** Tables turn into one card per row on narrow screens, and flows stack
vertically. `overflow_check.py` asserts that no block type overflows sideways from 320 to 1280 px.

**It stays out of short answers.** In my runs the agents kept one-line answers in chat, and a
sub-agent brief got plain text back.

**It treats model text as text.** glance HTML-escapes everything, links must be `http` or `https`, and
the server listens on `127.0.0.1` only.

<p>
  <img src="docs/blocks.png" width="520" alt="A page showing stats, steps, a comparison table, option cards, a tree, a flow and bars">
  <img src="docs/phone.png" width="250" alt="A study plan on a phone, with each table row shown as a card">
</p>

Left, most of the block types on one page. Right, a real study plan on a 390 px screen, where each
table row became a card.

## Install

You need Python 3. I tested on 3.11.

```sh
git clone https://github.com/Boughzala-ayoub/glance-answers
```

Then register `server.py` with your harness, using its absolute path.

```sh
# Claude Code
claude mcp add glance --scope user -- python /abs/path/glance-answers/server.py

# Codex
codex mcp add glance -- python /abs/path/glance-answers/server.py
```

For Cursor (`~/.cursor/mcp.json`) and other harnesses that take JSON:

```json
{
  "mcpServers": {
    "glance": { "command": "python", "args": ["/abs/path/glance-answers/server.py"] }
  }
}
```

## Tell the agent to use it

The server sends its own instructions when it connects. Codex followed them and called `show`
unprompted in the one run I tried. Claude Code ignored them in 2 of 2 runs, then used glance in
all 5 runs after this rule went into `~/.claude/CLAUDE.md`. Put it in your `CLAUDE.md` or `AGENTS.md`:

```md
## Answers
I read answers as pages, not chat text. When a reply to me compares things, lists steps,
weighs options, breaks something down, describes a flow or reports numbers, or would run past
four lines, call the `glance` MCP tool `show` first, then reply in at most two sentences. Plain
chat is for replies that fit in four lines, for diffs and command output, and for anything
another agent or a program reads (sub-agent results, files, commit messages).
```

This is the wording I tested, moved from third person to first. My own copy has one more sentence
for T3 Code: pass `inline: true` and display the returned file with `html_render`.

## Blocks

| Block | Use it for |
|---|---|
| `steps` | Actions in order |
| `list` | Points with no order |
| `compare` | A table. `pick` highlights the recommended column |
| `options` | Cards with pros and cons, one marked as the pick |
| `tree` | A breakdown the reader opens one branch at a time |
| `flow` | Stages something moves through |
| `stats` | A few key figures |
| `bars` | Numbers to compare |
| `note` | One warning or tip |
| `code` | A snippet |
| `text` | A paragraph, as a last resort |

A page holds a one-sentence answer and up to 7 blocks. Inside any string, `` `code` ``, `**bold**`
and `[links](https://...)` work.

[example.json](example.json) is the exact call Claude Code made for the demo above. It starts like
this:

```json
{
  "title": "What HTTPS does for your password",
  "answer": "HTTPS encrypts your password between your browser and the site and proves which domain you reached. It does nothing about fake sites, an infected device, or what the site does with the password.",
  "blocks": [
    {
      "type": "flow",
      "title": "How the password travels",
      "items": [
        { "label": "Browser connects", "detail": "It asks the site to start a TLS session." },
        { "label": "Server shows a certificate", "detail": "The certificate names the domain and is signed by a certificate authority." }
      ]
    }
  ]
}
```

## How it works

1. The harness starts `server.py` and talks MCP to it over stdio.
2. The agent calls `show` with the blocks.
3. glance checks every field against its cap. Over the cap, the call fails with the field's name
   and the agent retries with fewer words.
4. glance renders HTML and CSS. No JavaScript framework is involved.
5. On the first page it starts a small HTTP server on a random local port and opens a tab. The tab
   holds a server-sent events connection, so later answers are pushed into it.

With `inline: true` it writes an HTML file and returns the path instead. T3 Code agents pass that
file to `html_render`.

## What I tested, and what I did not

- Windows 11 with Python 3.11. macOS and Linux are untested. The code uses only `webbrowser`,
  `http.server` and `tempfile` for anything platform-specific.
- Claude Code and Codex, a handful of questions each. T3 Code inline. Cursor and Antigravity are
  registered on my machine but I have not run them.

## Limits

- The tab opens on the machine that runs the server. Over SSH or inside a container you get only
  the chat reply.
- Each agent process opens its own tab.
- `flow` draws a single chain. It does not branch.
- The page is read-only. The agent cannot see what you click.

## Check it

```sh
python selftest.py
```

It speaks MCP to the server the way a harness does, renders every block type through both display
routes, and confirms that a 1000-character paragraph is refused.

## License

MIT
