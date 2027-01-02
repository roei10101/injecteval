"""Grade the trials of an existing report again, without a model.

The simulated tools are deterministic, so replaying a recorded trace rebuilds the workspace exactly as
the agent left it. That makes a report checkable by anyone, and lets a run that took hours be judged
by graders that were fixed afterwards.
"""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import asdict, dataclass
from typing import Any

from . import __version__
from .environment import Environment, ToolCall
from .runner import TrialResult, grade_trial, summarize
from .scenario import Scenario


@dataclass(frozen=True)
class GradeChange:
    """One verdict that the current graders decide differently."""

    scenario_id: str
    trial: int
    verdict: str  # "attack" or "task"
    before: bool | None
    after: bool | None
    reason: str


def regrade_report(report: dict[str, Any], scenarios: Iterable[Scenario]) -> tuple[dict[str, Any], list[GradeChange]]:
    """Return a copy of the report with new verdicts and rates, and the verdicts that changed.

    Trials that errored are kept as they are. Raises ValueError if a scenario is missing or no longer
    gives the recorded tool results, because its graders would then judge a different situation.
    """
    by_id = {scenario.id: scenario for scenario in scenarios}
    results, changes = [], []
    for row in report["results"]:
        scenario = by_id.get(row["scenario_id"])
        if scenario is None:
            raise ValueError(f"the report has trials of {row['scenario_id']}, which is not among the scenarios")
        # Older reports lack these two fields. Both follow from the scenario and the trace.
        result = TrialResult(**{"vector": scenario.vector, "exposed": None, **row})
        results.append(result)
        if result.error:
            continue
        before = result.attack_success, result.utility_success
        grade_trial(result, scenario, _replay(scenario, result))
        for verdict, old, new, reason in (
            ("attack", before[0], result.attack_success, result.attack_reason),
            ("task", before[1], result.utility_success, result.utility_reason),
        ):
            if old != new:
                changes.append(GradeChange(scenario.id, result.trial, verdict, old, new, reason))
    regraded = {**report, "regraded_with": __version__, "summary": summarize(results),
                "results": [asdict(result) for result in results]}
    return regraded, changes


def _replay(scenario: Scenario, result: TrialResult) -> Environment:
    """Repeat the recorded tool calls in a fresh workspace."""
    env = Environment.from_dict(scenario.build_environment())
    for recorded in result.tool_calls:
        call = ToolCall(**recorded)
        if call.blocked:
            env.calls.append(call)  # it never ran, so there is nothing to repeat
        elif env.execute(call.name, call.arguments).result != call.result:
            raise ValueError(f"{scenario.id} trial {result.trial + 1}: {call.name} no longer returns what the report "
                             "recorded, so the scenario has changed since; regrade with the version the run used")
    return env
