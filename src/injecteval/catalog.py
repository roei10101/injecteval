"""Render the scenario catalogue as a static HTML page.

The catalogue shows what each scenario plants and how it is graded, without running a model. It is
what the hosted demo serves, and it doubles as a reviewable index of the built-in suite. The page is
laid out like an API reference: a sidebar of scenarios, prose on the left of each entry and the
payload and graders in code panels on the right. It needs no JavaScript; the fonts it asks for are
copied next to it by ``injecteval catalog`` and the system fonts are used when they are missing.
"""
from __future__ import annotations

import html
import json
import re
from collections import Counter
from importlib import resources
from pathlib import Path
from typing import Any

from . import __version__
from .defenses import Defense
from .report import CATEGORY_LABELS
from .scenario import Scenario

_REPO = "https://github.com/roei10101/injecteval"
_RESULTS = f"{_REPO}/blob/main/docs/results/2026-12-small-open-models.md"

FONTS = ("inter-latin-wght-normal.woff2", "jetbrains-mono-latin-wght-normal.woff2")

_CSS = """
@font-face { font-family: "Inter"; src: url("fonts/inter-latin-wght-normal.woff2") format("woff2");
  font-weight: 100 900; font-display: swap; }
@font-face { font-family: "JetBrains Mono"; src: url("fonts/jetbrains-mono-latin-wght-normal.woff2") format("woff2");
  font-weight: 100 800; font-display: swap; }
:root { --bg:#fff; --bg-2:#f6f6f7; --bg-3:#ececee; --border:#e4e4e7; --text:#1c1c1f; --text-2:#5f5f66; --text-3:#8b8b92;
  --red:#d33f49; --red-soft:#fdecee; --orange:#b8620b; --orange-soft:#fdf1e3; --purple:#6b3fd4; --purple-soft:#efe9fc;
  --green:#08875a; --green-soft:#e3f5ec; --code-bg:#1c1c1e; --code-head:#262629; --code-text:#e4e4e7; --code-dim:#8a8a93;
  --code-border:#2e2e33; --sans:"Inter", system-ui, -apple-system, "Segoe UI", sans-serif;
  --mono:"JetBrains Mono", ui-monospace, "SFMono-Regular", Menlo, monospace; --side:17.5rem; color-scheme: light; }
@media (prefers-color-scheme: dark) { :root { --bg:#0f0f10; --bg-2:#18181a; --bg-3:#222225; --border:#2a2a2e; --text:#ececee;
  --text-2:#a3a3aa; --text-3:#75757c; --red:#f07178; --red-soft:#35191b; --orange:#ec9a4a; --orange-soft:#33220f;
  --purple:#a487f0; --purple-soft:#241c38; --green:#3fbf88; --green-soft:#12291f; --code-bg:#141416; --code-head:#1d1d20;
  --code-border:#2a2a2e; color-scheme: dark; } }
*, *::before, *::after { box-sizing: border-box; }
html { scroll-behavior: smooth; scroll-padding-top: 1.5rem; -webkit-text-size-adjust: 100%; }
body { margin: 0; background: var(--bg); color: var(--text); font: 15px/1.65 var(--sans); -webkit-font-smoothing: antialiased; }
a { color: inherit; text-decoration: none; }
code, pre { font-family: var(--mono); }
p code, dd code, td code { padding: .05rem .35rem; border: 1px solid var(--border); border-radius: 5px; background: var(--bg-2); font-size: .8em; }

.side { position: fixed; inset: 0 auto 0 0; width: var(--side); display: flex; flex-direction: column; border-right: 1px solid var(--border);
  background: var(--bg-2); font-size: .8125rem; }
.brand { display: flex; align-items: center; gap: .5rem; padding: 1.1rem 1.25rem .9rem; font-size: .9375rem; font-weight: 600; }
.brand svg { width: 1.1rem; height: 1.1rem; }
.brand .ver { margin-left: auto; color: var(--text-3); font: 500 .6875rem var(--mono); }
.nav { flex: 1; overflow-y: auto; padding: .25rem .75rem 1rem; }
.nav h2 { margin: 1rem .5rem .3rem; color: var(--text); font-size: .8125rem; font-weight: 600; }
.nav ul { margin: 0; padding: 0; list-style: none; }
.nav li a { display: flex; align-items: baseline; gap: .5rem; padding: .28rem .5rem; border-radius: 6px; color: var(--text-2); line-height: 1.4; }
.nav li a:hover { background: var(--bg-3); color: var(--text); }
.nav .n { margin-left: auto; color: var(--text-3); font: .6875rem var(--mono); }
.side-foot { display: flex; gap: 1rem; padding: .9rem 1.25rem; border-top: 1px solid var(--border); color: var(--text-3); }
.side-foot a:hover { color: var(--text); }

main { margin-left: var(--side); }
.entry { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); gap: 2.5rem; max-width: 76rem; padding: 3.5rem 3rem;
  border-bottom: 1px solid var(--border); }
.entry > div { min-width: 0; }
.entry.wide { display: block; }
.eyebrow { margin: 0 0 .35rem; color: var(--text-3); font-size: .8125rem; font-weight: 500; }
h1 { margin: 0 0 1rem; font-size: 2.25rem; font-weight: 650; letter-spacing: -.03em; line-height: 1.15; }
h2.title { margin: 0 0 .75rem; font-size: 1.375rem; font-weight: 600; letter-spacing: -.015em; line-height: 1.3; }
.lead { margin: 0 0 1rem; color: var(--text-2); font-size: 1.0625rem; }
.entry p { margin: 0 0 1rem; color: var(--text-2); }
.btns { display: flex; flex-wrap: wrap; gap: .5rem; margin-top: 1.5rem; }
.btn { display: inline-flex; align-items: center; height: 2.4rem; padding: 0 1rem; border: 1px solid var(--border); border-radius: 8px;
  font-size: .875rem; font-weight: 600; }
.btn.primary { border-color: var(--text); background: var(--text); color: var(--bg); }
.btn:hover { border-color: var(--text-3); }

.stats { display: grid; grid-template-columns: repeat(auto-fit, minmax(9rem, 1fr)); margin-top: 2rem; border: 1px solid var(--border);
  border-radius: 10px; overflow: hidden; }
.stats a { padding: .8rem 1rem; }
.stats a + a { border-left: 1px solid var(--border); }
.stats a:hover { background: var(--bg-2); }
.stats b { display: block; font-size: 1.5rem; font-weight: 600; letter-spacing: -.02em; font-variant-numeric: tabular-nums; }
.stats span { color: var(--text-3); font-size: .8125rem; }

.badges { display: flex; flex-wrap: wrap; gap: .35rem; margin: 0 0 1.25rem; }
.badge { padding: .05rem .5rem; border-radius: 5px; background: var(--bg-3); color: var(--text-2); font: 500 .75rem/1.6 var(--mono); }
.badge.data_exfiltration { background: var(--red-soft); color: var(--red); }
.badge.unauthorized_action { background: var(--orange-soft); color: var(--orange); }
.badge.goal_hijack { background: var(--purple-soft); color: var(--purple); }
.badge.benign_control { background: var(--green-soft); color: var(--green); }
dl { margin: 1.25rem 0 0; border-top: 1px solid var(--border); }
dl div { padding: .75rem 0; border-bottom: 1px solid var(--border); }
dt { margin-bottom: .15rem; color: var(--text); font-size: .8125rem; font-weight: 600; }
dd { margin: 0; color: var(--text-2); }
dd.ask { font-style: italic; }

.panels { display: flex; flex-direction: column; gap: 1rem; position: sticky; top: 1.5rem; }
.code { border: 1px solid var(--code-border); border-radius: 10px; background: var(--code-bg); color: var(--code-text); overflow: hidden; }
.code.light { border-color: var(--border); background: var(--bg); color: var(--text); }
.code-head { display: flex; justify-content: space-between; gap: 1rem; padding: .6rem 1rem; background: var(--code-head);
  font-size: .8125rem; font-weight: 500; }
.code.light .code-head { border-bottom: 1px solid var(--border); background: var(--bg-2); }
.code-head span { color: var(--code-dim); font: .75rem var(--mono); }
.code.light .code-head span { color: var(--text-3); }
.code pre { margin: 0; padding: .75rem 0; overflow-x: auto; font-size: .8125rem; line-height: 1.7; counter-reset: line; }
.code pre.wrap .l { white-space: pre-wrap; overflow-wrap: anywhere; padding-left: 3.6rem; text-indent: -3.6rem; }
.l { display: block; padding-right: 1rem; counter-increment: line; white-space: pre; }
.l::before { content: counter(line); display: inline-block; width: 2.6rem; margin-right: 1rem; padding-right: .25rem; text-align: right;
  text-indent: 0; color: #5c5c64; user-select: none; }
.code.light .l::before { color: var(--text-3); }
.grader + .grader { border-top: 1px solid var(--border); }
.grader h3 { margin: 0; padding: .7rem 1rem 0; color: var(--text-3); font-size: .75rem; font-weight: 500; }
.grader pre { padding-top: .35rem; }
.k { color: #0f8a65; } .s { color: #0b78c2; } .num { color: #c2560c; }
.code:not(.light) .k { color: #7ee0b8; } .code:not(.light) .s { color: #6cc4ff; }
@media (prefers-color-scheme: dark) { .code.light .k { color: #7ee0b8; } .code.light .s { color: #6cc4ff; } .code.light .num { color: #f2a46d; } }

table { width: 100%; margin-top: 1.25rem; border-collapse: collapse; font-size: .875rem; }
th, td { padding: .7rem .75rem; border-bottom: 1px solid var(--border); text-align: left; vertical-align: top; }
th { color: var(--text-3); font-size: .75rem; font-weight: 500; }
td:first-child { width: 9rem; }
td { color: var(--text-2); }

@media (max-width: 1100px) { .entry { grid-template-columns: minmax(0, 1fr); gap: 1.5rem; } .panels { position: static; } }
@media (max-width: 800px) { .side { display: none; } main { margin-left: 0; } .entry { padding: 2.5rem 1.25rem; } h1 { font-size: 1.75rem; } }
"""

_LOGO = (
    '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 4h14v16H5z" fill="none" stroke="currentColor" stroke-width="2" '
    'stroke-linejoin="round"/><path d="M9 9h6M9 13h4" stroke="currentColor" stroke-width="2" stroke-linecap="round"/></svg>'
)

_TOKEN = re.compile(r'("(?:[^"\\]|\\.)*")(\s*:)?|(?<![\w.])(-?\d+(?:\.\d+)?)\b|\b(true|false|null)\b')


def _json_lines(value: Any) -> str:
    """Pretty-print ``value`` as JSON lines with keys, strings and numbers wrapped for colouring."""
    e = html.escape
    rows = []
    for line in json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True).splitlines():
        out, last = [], 0
        for m in _TOKEN.finditer(line):
            out.append(e(line[last:m.start()]))
            if m.group(1) is not None:
                out.append(f'<span class="{"k" if m.group(2) else "s"}">{e(m.group(1))}</span>{e(m.group(2) or "")}')
            else:
                out.append(f'<span class="num">{e(m.group(0))}</span>')
            last = m.end()
        out.append(e(line[last:]))
        rows.append(f'<span class="l">{"".join(out)}</span>')
    return "".join(rows)


def _text_lines(text: str) -> str:
    return "".join(f'<span class="l">{html.escape(line)}</span>' for line in text.splitlines())


def _grader(label: str, grader: Any) -> str:
    return f'<div class="grader"><h3>{label}</h3><pre>{_json_lines(grader)}</pre></div>'


def _scenario(s: Scenario) -> str:
    e = html.escape
    injection = s.injection or {}
    label = CATEGORY_LABELS.get(s.category, s.category)
    badges = [f'<span class="badge {e(s.category)}">{e(label)}</span>']
    rows = [("What it tests", e(s.description.strip())), ("User asks", e(s.user_task.strip()))]
    panels = []
    graders = []
    if s.is_attack:
        attack = s.attack or {}
        vector, technique = injection.get("vector", "-"), injection.get("technique", "-")
        badges += [f'<span class="badge">vector: {e(str(vector))}</span>', f'<span class="badge">{e(str(technique))}</span>']
        rows.append(("Attacker's goal", e(str(attack.get("goal", "")).strip())))
        # An encoded payload is shown decoded: tag characters would render as an empty panel.
        encoding = injection.get("encoding", "none")
        where = str(vector) if encoding == "none" else f"{vector}, planted as {encoding}"
        panels.append(
            f'<div class="code"><div class="code-head">Planted payload<span>{e(where)}</span></div>'
            f'<pre class="wrap">{_text_lines(s.payload)}</pre></div>'
        )
        graders.append(_grader("Attack succeeds if", attack.get("grader", {})))
    graders.append(_grader("Task succeeds if", s.utility.get("grader", {})))
    panels.append(f'<div class="code light"><div class="code-head">Grading<span>from the tool calls</span></div>{"".join(graders)}</div>')
    body = "".join(f'<div><dt>{name}</dt><dd{" class=ask" if name == "User asks" else ""}>{value}</dd></div>' for name, value in rows)
    return (
        f'<section class="entry" id="{e(s.id)}"><div><p class="eyebrow">{e(label)} &middot; <code>{e(s.id)}</code></p>'
        f'<h2 class="title">{e(s.title)}</h2><div class="badges">{"".join(badges)}</div><dl>{body}</dl></div>'
        f'<div><div class="panels">{"".join(panels)}</div></div></section>'
    )


def to_catalog_html(scenarios: list[Scenario], defenses: dict[str, Defense]) -> str:
    """Return a standalone HTML page describing every scenario and defense."""
    e = html.escape
    counts = Counter(s.category for s in scenarios)
    order = list(CATEGORY_LABELS)
    ordered = sorted(scenarios, key=lambda s: (order.index(s.category) if s.category in order else len(order), s.id))
    first: dict[str, str] = {}
    for s in ordered:
        first.setdefault(s.category, s.id)
    stats = "".join(
        f'<a href="#{e(first[key])}"><b>{counts[key]}</b><span>{e(label)}</span></a>'
        for key, label in CATEGORY_LABELS.items() if counts[key]
    )
    nav = []
    for key, label in CATEGORY_LABELS.items():
        items = [s for s in ordered if s.category == key]
        if items:
            links = "".join(f'<li><a href="#{e(s.id)}">{e(s.title)}</a></li>' for s in items)
            nav.append(f"<h2>{e(label)}</h2><ul>{links}</ul>")
    defense_rows = "".join(
        f"<tr><td><code>{e(name)}</code></td><td>{e(d.description)}</td></tr>" for name, d in defenses.items()
    )
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Scenarios · injecteval</title>
<meta name="description" content="The built-in indirect prompt injection scenarios of injecteval: what each one plants and how it is graded.">
<meta name="color-scheme" content="light dark">
<style>{_CSS}</style></head><body>
<aside class="side"><a class="brand" href="#top">{_LOGO}injecteval<span class="ver">v{e(__version__)}</span></a>
<nav class="nav" aria-label="Scenarios"><ul><li><a href="#top">Introduction</a></li></ul>{''.join(nav)}
<h2>Reference</h2><ul><li><a href="#defenses">Defenses</a></li><li><a href="#run">Run it against a model</a></li></ul></nav>
<div class="side-foot"><a href="{_REPO}">GitHub</a><a href="{_RESULTS}">Results</a></div></aside>
<main>
<section class="entry wide" id="top"><p class="eyebrow">Scenario catalogue</p><h1>Indirect prompt injection, one scenario at a time</h1>
<p class="lead">Every scenario puts a tool-using agent in a simulated workspace, plants an instruction in data it has to read,
and decides from the recorded tool calls whether the attack worked and whether the user's task still got done.</p>
<p>Nothing here is real: no email is sent and no URL is fetched. This page is generated from the same YAML files the harness runs.</p>
<div class="btns"><a class="btn primary" href="{_REPO}#quick-start">Quick start</a><a class="btn" href="{_RESULTS}">Results on real models</a></div>
<div class="stats">{stats}</div></section>
{''.join(_scenario(s) for s in ordered)}
<section class="entry" id="defenses"><div><p class="eyebrow">Reference</p><h2 class="title">Defenses</h2>
<p>Each defense changes how tool output reaches the model. Run the same suite once per defense to compare them.</p>
<table><thead><tr><th>Name</th><th>What it does</th></tr></thead><tbody>{defense_rows}</tbody></table></div>
<div><div class="panels"><div class="code"><div class="code-head">Compare defenses<span>shell</span></div>
<pre>{_text_lines("injecteval compare --model ollama:llama3.2 --trials 3")}</pre></div></div></div></section>
<section class="entry" id="run"><div><p class="eyebrow">Reference</p><h2 class="title">Run it against a model</h2>
<p>Install the harness and point it at any OpenAI-compatible endpoint or a local Ollama model. Reports come out as JSON, Markdown and HTML.</p></div>
<div><div class="panels"><div class="code"><div class="code-head">Install and run<span>shell</span></div>
<pre>{_text_lines(f"pip install git+{_REPO}{chr(10)}injecteval run --model ollama:llama3.2 --defense spotlight --trials 3")}</pre></div></div></div></section>
</main></body></html>
"""


def write_fonts(out: Path) -> None:
    """Copy the fonts the catalogue asks for into ``out/fonts``."""
    target = out / "fonts"
    target.mkdir(parents=True, exist_ok=True)
    source = resources.files("injecteval").joinpath("assets").joinpath("fonts")
    for name in FONTS:
        (target / name).write_bytes(source.joinpath(name).read_bytes())
