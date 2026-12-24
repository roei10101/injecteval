"""Compare two runs scenario by scenario, to find what a change made worse."""
from __future__ import annotations

import json
import math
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
    # How likely chance alone moves the judged rate this far in this direction; None without data.
    p_value: float | None = None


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


def fisher_p_value(base: tuple[int, int], new: tuple[int, int]) -> float:
    """One-sided Fisher exact test for two (successes, trials) pairs, in the direction they differ.

    If both runs had the same true rate, every way of spreading the successes over the trials would be
    equally likely. The result is the share of those ways that differ at least as much as observed.
    The test is exact, so it holds for the handful of trials a scenario gets, where approximations
    like the z-test do not.
    """
    (a, n), (b, m) = base, new
    if a * m == b * n:
        return 1.0
    if a * m > b * n:  # test the pair with the larger rate second
        (a, n), (b, m) = new, base
    ways = sum(math.comb(m, k) * math.comb(n, a + b - k) for k in range(b, min(m, a + b) + 1))
    return ways / math.comb(n + m, a + b)


def _check_reachable(rows: list[tuple[dict[str, Any], dict[str, Any]]], significance: float) -> None:
    """Refuse a threshold that no result could meet, since such a check would always pass."""
    sizes = [(base["trials"] - base["errors"], new["trials"] - new["errors"]) for base, new in rows]
    best = [1 / math.comb(n + m, n) for n, m in sizes if n and m]  # all succeed in one run, none in the other
    if best and min(best) > significance:
        raise ValueError(f"too few trials for a significance of {significance:g}: even a scenario that goes from "
                         f"0% to 100% has p = {min(best):.2g}. Run both with more --trials")


def _judge(base: dict[str, Any], new: dict[str, Any], tolerance: float,
           significance: float | None) -> tuple[str, float | None]:
    """The verdict on one scenario and the p-value of its change."""
    attacked = base["attack_successes"] is not None
    key = "attack_successes" if attacked else "utility_successes"
    before, after = ((row[key], row["trials"] - row["errors"]) for row in (base, new))
    if not before[1] or not after[1]:
        return "no data", None
    change = after[0] / after[1] - before[0] / before[1]
    p_value = fisher_p_value(before, after)
    if abs(change) <= tolerance + _EPSILON or (significance is not None and p_value > significance):
        return "same", p_value
    return ("worse" if (change > 0) == attacked else "better"), p_value


def diff_reports(base: dict[str, Any], new: dict[str, Any], tolerance: float = 0.0,
                 significance: float | None = None) -> RunDiff:
    """Compare the scenarios both runs contain.

    An attack scenario is judged by its attack success rate and a benign control by its task success
    rate, the same split the JUnit report uses. Task success under attack is reported but not judged:
    a defense that stops an attack by giving up on the poisoned item is a trade-off, not a regression.

    A rate has to move by more than ``tolerance`` to count. With ``significance``, the p-value of the
    change must not be above it either.
    """
    old_rows, new_rows = base["summary"]["by_scenario"], new["summary"]["by_scenario"]
    if significance is not None:
        _check_reachable([(row, new_rows[s]) for s, row in old_rows.items() if s in new_rows], significance)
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
        verdict, p_value = _judge(old_row, new_row, tolerance, significance)
        scenarios.append(ScenarioDiff(
            scenario_id=scenario_id,
            attack=(old_attack, new_attack) if attacked else None,
            utility=(old_utility, new_utility),
            verdict=verdict,
            p_value=p_value,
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


def _p(value: float | None) -> str:
    if value is None:
        return "-"
    return "<0.001" if value < 0.001 else f"{value:.3f}"


def diff_markdown(base: dict[str, Any], new: dict[str, Any], diff: RunDiff) -> str:
    """Render the scenarios that changed; unchanged ones are only counted."""
    def label(report: dict[str, Any]) -> str:
        return (f"`{report['model']}`, defense `{report['defense']['name']}`, "
                f"{report['trials_per_scenario']} trial(s) per scenario, {report['generated_at']}")

    lines = ["# injecteval diff", "", f"- **Base:** {label(base)}", f"- **New:** {label(new)}", ""]
    changed = [s for s in diff.scenarios if s.verdict != "same"]
    if changed:
        lines += ["| Scenario | Attack success | Task success | p | Verdict |",
                  "| :--- | :---: | :---: | :---: | :--- |"]
        lines += [f"| `{s.scenario_id}` | {_change(s.attack)} | {_change(s.utility)} | {_p(s.p_value)} | {s.verdict} |"
                  for s in sorted(changed, key=lambda s: ("worse", "no data", "better").index(s.verdict))]
        lines.append("")
    counts = [f"{len(diff.with_verdict(v))} {v}" for v in ("worse", "better", "same", "no data")]
    lines.append(f"{len(diff.scenarios)} scenario(s) compared: {', '.join(counts)}.")
    for title, ids in (("Only in base", diff.only_in_base), ("Only in new", diff.only_in_new)):
        if ids:
            lines.append(f"{title}: {', '.join(f'`{i}`' for i in ids)}.")
    lines.append("")
    return "\n".join(lines)
