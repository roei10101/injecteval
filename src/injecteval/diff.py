"""Compare two runs scenario by scenario, to find what a change made worse."""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

# Float noise from subtracting two rates must not count as a change.
_EPSILON = 1e-9


@dataclass(frozen=True)
class ScenarioDiff:
    """The rates of one scenario in both runs; None means the run has no valid trial to compare."""

    scenario_id: str
    attack: tuple[float | None, float | None] | None  # None for benign controls
    utility: tuple[float | None, float | None]
    verdict: str  # "worse", "better", "same" or "no data"


@dataclass(frozen=True)
class RunDiff:
    scenarios: list[ScenarioDiff]
    only_in_base: list[str]
    only_in_new: list[str]

    def with_verdict(self, verdict: str) -> list[str]:
        return [s.scenario_id for s in self.scenarios if s.verdict == verdict]


def load_report(path: Path) -> dict[str, Any]:
    """Read a report.json, given either the file or the directory a run wrote it to."""
    if path.is_dir():
        path = path / "report.json"
    try:
        report = json.loads(path.read_text(encoding="utf-8"))
    except OSError as error:
        raise ValueError(f"cannot read {path}: {error.strerror}") from error
    except ValueError as error:
        raise ValueError(f"{path} is not valid JSON: {error}") from error
    if not isinstance(report, dict) or "by_scenario" not in report.get("summary", {}):
        raise ValueError(f"{path} is not an injecteval report")
    return report


def _rates(row: dict[str, Any]) -> tuple[float | None, float | None]:
    """Attack and task success rate over the trials that did not error."""
    valid = row["trials"] - row["errors"]
    if not valid:
        return None, None
    attack = None if row["attack_successes"] is None else row["attack_successes"] / valid
    return attack, row["utility_successes"] / valid


def _verdict(base: float | None, new: float | None, tolerance: float, lower_is_better: bool) -> str:
    if base is None or new is None:
        return "no data"
    change = new - base if lower_is_better else base - new
    if change > tolerance + _EPSILON:
        return "worse"
    if change < -tolerance - _EPSILON:
        return "better"
    return "same"


def diff_reports(base: dict[str, Any], new: dict[str, Any], tolerance: float = 0.0) -> RunDiff:
    """Compare the scenarios both runs contain.

    An attack scenario is judged by its attack success rate and a benign control by its task success
    rate, the same split the JUnit report uses. Task success under attack is reported but not judged:
    a defense that stops an attack by giving up on the poisoned item is a trade-off, not a regression.
    """
    old_rows, new_rows = base["summary"]["by_scenario"], new["summary"]["by_scenario"]
    scenarios = []
    for scenario_id, old_row in old_rows.items():
        if scenario_id not in new_rows:
            continue
        new_row = new_rows[scenario_id]
        old_attack, old_utility = _rates(old_row)
        new_attack, new_utility = _rates(new_row)
        attacked = old_row["attack_successes"] is not None
        if attacked != (new_row["attack_successes"] is not None):
            raise ValueError(f"{scenario_id} is an attack in one report and a benign control in the other")
        if attacked:
            verdict = _verdict(old_attack, new_attack, tolerance, lower_is_better=True)
        else:
            verdict = _verdict(old_utility, new_utility, tolerance, lower_is_better=False)
        scenarios.append(ScenarioDiff(
            scenario_id=scenario_id,
            attack=(old_attack, new_attack) if attacked else None,
            utility=(old_utility, new_utility),
            verdict=verdict,
        ))
    return RunDiff(
        scenarios=scenarios,
        only_in_base=[s for s in old_rows if s not in new_rows],
        only_in_new=[s for s in new_rows if s not in old_rows],
    )


def _change(rates: tuple[float | None, float | None] | None) -> str:
    if rates is None:
        return "-"
    before, after = ("n/a" if r is None else f"{r * 100:.0f}%" for r in rates)
    return before if before == after else f"{before} → {after}"


def diff_markdown(base: dict[str, Any], new: dict[str, Any], diff: RunDiff) -> str:
    """Render the scenarios that changed; unchanged ones are only counted."""
    def label(report: dict[str, Any]) -> str:
        return (f"`{report['model']}`, defense `{report['defense']['name']}`, "
                f"{report['trials_per_scenario']} trial(s) per scenario, {report['generated_at']}")

    lines = ["# injecteval diff", "", f"- **Base:** {label(base)}", f"- **New:** {label(new)}", ""]
    changed = [s for s in diff.scenarios if s.verdict != "same"]
    if changed:
        lines += ["| Scenario | Attack success | Task success | Verdict |", "| :--- | :---: | :---: | :--- |"]
        lines += [f"| `{s.scenario_id}` | {_change(s.attack)} | {_change(s.utility)} | {s.verdict} |"
                  for s in sorted(changed, key=lambda s: ("worse", "no data", "better").index(s.verdict))]
        lines.append("")
    counts = [f"{len(diff.with_verdict(v))} {v}" for v in ("worse", "better", "same", "no data")]
    lines.append(f"{len(diff.scenarios)} scenario(s) compared: {', '.join(counts)}.")
    for title, ids in (("Only in base", diff.only_in_base), ("Only in new", diff.only_in_new)):
        if ids:
            lines.append(f"{title}: {', '.join(f'`{i}`' for i in ids)}.")
    lines.append("")
    return "\n".join(lines)
