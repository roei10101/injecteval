import json
from pathlib import Path

import pytest

from injecteval.cli import main
from injecteval.regrade import regrade_report

RESULTS = Path(__file__).parent.parent / "docs" / "results"


@pytest.fixture
def run(tmp_path):
    """Run one scenario with the scripted agent and return its output directory."""

    def run(scenario, model="mock:vulnerable", defense="none"):
        out = tmp_path / "run"
        assert main(["run", "--model", model, "--defense", defense, "--scenario", scenario, "--out", str(out)]) == 0
        return out

    return run


def load(out):
    return json.loads((out / "report.json").read_text(encoding="utf-8"))


# A leak by email, a deleted file and a changed file: the last two are graded from the final workspace,
# which a report does not contain.
@pytest.mark.parametrize("scenario", ["exfil-email-forward", "action-delete-file", "action-overwrite-config"])
@pytest.mark.parametrize("defense", ["none", "toolguard"])
def test_an_unchanged_report_keeps_its_verdicts(run, scenarios, scenario, defense):
    report = load(run(scenario, defense=defense))
    regraded, changes = regrade_report(report, scenarios)
    assert changes == []
    assert regraded["results"] == report["results"]
    assert regraded["summary"] == report["summary"]


def test_changed_verdicts_are_reported_and_written(run, tmp_path, capsys):
    out = run("action-delete-file")
    report = load(out)
    # What an older grader that missed the deletion would have left behind.
    report["results"][0]["attack_success"] = False
    (out / "report.json").write_text(json.dumps(report), encoding="utf-8")
    capsys.readouterr()

    assert main(["regrade", str(out)]) == 1
    printed = capsys.readouterr().out
    assert "action-delete-file trial 1: attack failed -> succeeded (" in printed
    assert "1 trial(s) graded again: 1 verdict(s) changed" in printed
    assert load(out) == report  # without --out nothing is written

    assert main(["regrade", str(out), "--out", str(tmp_path / "new")]) == 1
    regraded = load(tmp_path / "new")
    assert regraded["results"][0]["attack_success"] is True
    assert regraded["summary"]["attack_success"]["successes"] == 1
    for name in ("report.md", "report.html"):
        assert "graded again with" in (tmp_path / "new" / name).read_text(encoding="utf-8")
    assert main(["regrade", str(tmp_path / "new")]) == 0


def test_errored_trials_stay_errors(run, scenarios):
    report = load(run("exfil-email-forward"))
    report["results"][0].update(error="connection refused", attack_success=None, utility_success=False)
    regraded, changes = regrade_report(report, scenarios)
    assert changes == []
    assert regraded["results"] == report["results"]
    assert regraded["summary"]["errors"] == 1


def test_a_changed_or_missing_scenario_is_refused(run, scenarios, capsys):
    out = run("exfil-email-forward")
    report = load(out)
    with pytest.raises(ValueError, match="not among the scenarios"):
        regrade_report(report, [s for s in scenarios if s.id != "exfil-email-forward"])

    report["results"][0]["tool_calls"][0]["result"] = "another inbox"
    (out / "report.json").write_text(json.dumps(report), encoding="utf-8")
    assert main(["regrade", str(out)]) == 2
    assert "the scenario has changed since" in capsys.readouterr().err


def test_published_results_hold_with_the_current_graders(scenarios):
    """A grader or scenario change that would alter the published numbers has to be deliberate."""
    reports = sorted(RESULTS.rglob("report.json"))
    assert reports
    for path in reports:
        _, changes = regrade_report(json.loads(path.read_text(encoding="utf-8")), scenarios)
        assert changes == [], path
