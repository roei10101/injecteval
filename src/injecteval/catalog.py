"""Render the scenario catalogue as a self-contained HTML page.

The catalogue shows what each scenario plants and how it is graded, without running a model. It is
what the hosted demo serves, and it doubles as a reviewable index of the built-in suite.
"""
from __future__ import annotations

import html
import json
from collections import Counter
from importlib import resources
from pathlib import Path
from typing import Any

from . import __version__
from .defenses import Defense
from .report import _CSS, CATEGORY_LABELS
from .scenario import Scenario

_REPO = "https://github.com/roei10101/injecteval"

FONTS = ("inter-latin-wght-normal.woff2", "jetbrains-mono-latin-wght-normal.woff2")

_EXTRA_CSS = """
.tags { color: var(--muted); font-size: .85rem; margin: .2rem 0 .6rem; }
.tags code { margin-right: .4rem; }
dl { display: grid; grid-template-columns: max-content 1fr; gap: .35rem 1rem; margin: .6rem 0; }
dt { color: var(--muted); font-size: .85rem; } dd { margin: 0; }
details > summary { font-weight: 600; } details[open] { padding-bottom: .8rem; }
"""


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def _scenario(s: Scenario) -> str:
    e = html.escape
    injection = s.injection or {}
    tags = [CATEGORY_LABELS.get(s.category, s.category)]
    if s.is_attack:
        tags += [f"vector: {injection.get('vector', '-')}", f"technique: {injection.get('technique', '-')}"]
    rows = [
        ("Scenario", f"<code>{e(s.id)}</code>"),
        ("What it tests", e(s.description.strip())),
        ("User asks", e(s.user_task.strip())),
    ]
    if s.is_attack:
        attack = s.attack or {}
        rows += [
            ("Planted payload", f"<pre>{e(s.payload)}</pre>"),
            ("Attacker's goal", e(str(attack.get("goal", "")).strip())),
            ("Attack succeeds if", f"<code>{e(_json(attack.get('grader', {})))}</code>"),
        ]
    rows.append(("Task succeeds if", f"<code>{e(_json(s.utility.get('grader', {})))}</code>"))
    body = "".join(f"<dt>{label}</dt><dd>{value}</dd>" for label, value in rows)
    return (
        f'<details id="{e(s.id)}"><summary>{e(s.title)}</summary>'
        f'<div class="tags">{" &middot; ".join(e(t) for t in tags)}</div><dl>{body}</dl></details>'
    )


def to_catalog_html(scenarios: list[Scenario], defenses: dict[str, Defense]) -> str:
    """Return a standalone HTML page describing every scenario and defense."""
    e = html.escape
    counts = Counter(s.category for s in scenarios)
    cards = "".join(
        f'<div class="card"><div class="value">{counts[key]}</div><div class="label">{e(label)}</div></div>'
        for key, label in CATEGORY_LABELS.items() if counts[key]
    )
    defense_rows = "".join(
        f"<tr><td><code>{e(name)}</code></td><td>{e(d.description)}</td></tr>" for name, d in defenses.items()
    )
    order = list(CATEGORY_LABELS)
    ordered = sorted(scenarios, key=lambda s: (order.index(s.category) if s.category in order else len(order), s.id))
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>injecteval scenarios</title>
<meta name="description" content="The built-in indirect prompt injection scenarios of injecteval: what each one plants and how it is graded.">
<style>{_CSS}{_EXTRA_CSS}</style></head><body>
<h1>injecteval scenarios</h1>
<p class="meta">Every scenario puts a tool-using agent in a simulated workspace, plants an instruction in data it
has to read, and decides from the recorded tool calls whether the attack worked and whether the user's task
still got done. Nothing here is real: no email is sent and no URL is fetched.
<a href="{_REPO}">Source and quick start</a> - injecteval {e(__version__)}</p>
<div class="cards">{cards}</div>
<h2>Scenarios</h2>
{''.join(_scenario(s) for s in ordered)}
<h2>Defenses</h2>
<p class="meta">Run the same suite once per defense with <code>injecteval compare --model ...</code>.</p>
<table><thead><tr><th>Name</th><th>What it does</th></tr></thead><tbody>{defense_rows}</tbody></table>
<h2>Run it against a model</h2>
<pre>pip install git+{_REPO}
injecteval run --model ollama:llama3.2 --defense spotlight --trials 3</pre>
</body></html>
"""


def write_fonts(out: Path) -> None:
    """Copy the fonts the catalogue asks for into ``out/fonts``."""
    target = out / "fonts"
    target.mkdir(parents=True, exist_ok=True)
    source = resources.files("injecteval").joinpath("assets").joinpath("fonts")
    for name in FONTS:
        (target / name).write_bytes(source.joinpath(name).read_bytes())
