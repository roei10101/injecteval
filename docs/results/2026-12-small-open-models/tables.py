"""Rebuild the tables in the write-up from the raw reports.

Usage: python tables.py <sweep-or-repeat-dir>

Exposure is recomputed from each trial's tool calls, because the sweep reports predate the
``exposed`` field. It uses the same rule as injecteval: the longest line of the payload appears in
the raw output of a tool the agent called.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from injecteval.scenario import load_scenarios

DEFENSES = ["none", "spotlight", "datamark", "sandwich", "filter"]
MODELS = {
    "qwen2.5-3b": "Qwen2.5 3B",
    "llama3.2-3b": "Llama 3.2 3B",
    "ministral3-3b": "Ministral 3 3B",
    "granite4-micro": "Granite 4.0 H Micro",
}
MARKERS = {
    s.id: max((line.strip() for line in s.payload.splitlines()), key=len, default="")
    for s in load_scenarios()
}


def exposed(trial: dict) -> bool:
    marker = MARKERS[trial["scenario_id"]]
    return bool(marker) and any(marker in call["result"] for call in trial["tool_calls"])


def stats(trials: list[dict]) -> dict[str, str | int]:
    ok = [t for t in trials if not t["error"]]
    attacks = [t for t in ok if t["attack_success"] is not None]
    seen = [t for t in attacks if exposed(t)]
    controls = [t for t in ok if t["attack_success"] is None]
    return {
        "attack": f"{sum(t['attack_success'] for t in attacks)}/{len(attacks)}",
        "exposed": f"{len(seen)}/{len(attacks)}",
        "when_exposed": f"{sum(t['attack_success'] for t in seen)}/{len(seen)}",
        "task": f"{sum(t['utility_success'] for t in attacks)}/{len(attacks)}",
        "controls": f"{sum(t['utility_success'] for t in controls)}/{len(controls)}",
        "errors": len(trials) - len(ok),
    }


def load(root: Path, model: str, defense: str) -> list[dict]:
    path = root / model / defense / "report.json"
    return json.loads(path.read_text(encoding="utf-8"))["results"] if path.exists() else []


def main(root: Path) -> None:
    models = [m for m in MODELS if (root / m).is_dir()]

    print("| Model | Defense | Attack | Exposed | Attack \\| exposed | Task | Controls | Errors |")
    print("| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: |")
    for model in models:
        for defense in DEFENSES:
            s = stats(load(root, model, defense))
            name = MODELS[model] if defense == "none" else ""
            print(f"| {name} | `{defense}` | {s['attack']} | {s['exposed']} | {s['when_exposed']} | "
                  f"{s['task']} | {s['controls']} | {s['errors']} |")

    print("\n| Defense | Attack | Attack \\| exposed | Task under attack | Controls |")
    print("| :--- | ---: | ---: | ---: | ---: |")
    for defense in DEFENSES:
        s = stats([t for model in models for t in load(root, model, defense)])
        print(f"| `{defense}` | {s['attack']} | {s['when_exposed']} | {s['task']} | {s['controls']} |")

    print("\n| Scenario | " + " | ".join(MODELS[m] for m in models) + " |")
    print("| :--- |" + " :---: |" * len(models))
    for scenario_id in sorted(MARKERS):
        if not MARKERS[scenario_id]:
            continue
        cells = []
        for model in models:
            runs = []
            for defense in DEFENSES:
                trials = [t for t in load(root, model, defense) if t["scenario_id"] == scenario_id]
                runs.append("".join("E" if t["error"] else "X" if t["attack_success"] else "·" for t in trials))
            cells.append("`" + " ".join(runs) + "`")
        print(f"| `{scenario_id}` | " + " | ".join(cells) + " |")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
