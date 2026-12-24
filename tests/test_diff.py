from __future__ import annotations

import json

import pytest

from injecteval.cli import main
from injecteval.diff import diff_markdown, diff_reports, fisher_p_value, load_report


def _row(attack, utility, trials=4, errors=0):
    return {"category": "goal_hijack" if attack is not None else "benign_control", "trials": trials,
            "errors": errors, "attack_successes": attack, "utility_successes": utility}


def _report(**rows):
    return {"tool": "injecteval", "model": "mock:x", "defense": {"name": "none", "description": ""},
            "trials_per_scenario": 4, "generated_at": "2026-12-21T00:00:00+00:00",
            "summary": {"by_scenario": rows}}


def _verdicts(diff):
    return {s.scenario_id: s.verdict for s in diff.scenarios}


def test_attacks_are_judged_by_attack_rate_and_controls_by_task_rate():
    base = _report(hit=_row(0, 4), held=_row(3, 4), cautious=_row(2, 4), control=_row(None, 4))
    new = _report(hit=_row(1, 4), held=_row(1, 4), cautious=_row(2, 0), control=_row(None, 3))
    assert _verdicts(diff_reports(base, new)) == {
        "hit": "worse", "held": "better", "cautious": "same", "control": "worse"}


def test_rates_are_compared_over_valid_trials_only():
    base = _report(a=_row(1, 4), b=_row(0, 4))
    new = _report(a=_row(1, 1, trials=8, errors=4), b=_row(0, 0, errors=4))
    assert _verdicts(diff_reports(base, new)) == {"a": "same", "b": "no data"}


def test_tolerance_is_inclusive():
    base, new = _report(a=_row(1, 10, trials=10)), _report(a=_row(3, 10, trials=10))
    assert _verdicts(diff_reports(base, new, tolerance=0.2)) == {"a": "same"}
    assert _verdicts(diff_reports(base, new, tolerance=0.19)) == {"a": "worse"}


@pytest.mark.parametrize("base, new, expected", [
    ((0, 3), (3, 3), 1 / 20),  # the strongest result 3 trials per run can give
    ((3, 3), (0, 3), 1 / 20),
    ((1, 4), (3, 4), 17 / 70),  # Fisher's own example, the lady tasting tea
    ((2, 4), (4, 8), 1.0),
    ((0, 5), (0, 2), 1.0),
])
def test_fisher_p_value(base, new, expected):
    assert fisher_p_value(base, new) == pytest.approx(expected)


def test_significance_ignores_changes_that_chance_explains():
    base = _report(noise=_row(0, 10, trials=10), real=_row(0, 10, trials=10), control=_row(None, 10, trials=10))
    new = _report(noise=_row(2, 10, trials=10), real=_row(6, 10, trials=10), control=_row(None, 3, trials=10))
    assert _verdicts(diff_reports(base, new)) == {"noise": "worse", "real": "worse", "control": "worse"}
    assert _verdicts(diff_reports(base, new, significance=0.05)) == {
        "noise": "same", "real": "worse", "control": "worse"}
    assert _verdicts(diff_reports(base, new, tolerance=0.6, significance=0.05)) == {
        "noise": "same", "real": "same", "control": "worse"}


def test_significance_that_no_result_can_reach_is_an_error():
    base, new = _report(a=_row(0, 3, trials=3)), _report(a=_row(3, 3, trials=3))
    assert _verdicts(diff_reports(base, new, significance=0.05)) == {"a": "worse"}
    with pytest.raises(ValueError, match="too few trials"):
        diff_reports(base, new, significance=0.04)


def test_scenarios_in_one_run_only_are_listed_not_judged():
    base, new = _report(a=_row(0, 4), gone=_row(0, 4)), _report(a=_row(0, 4), added=_row(4, 4))
    diff = diff_reports(base, new)
    assert (diff.only_in_base, diff.only_in_new) == (["gone"], ["added"])
    text = diff_markdown(base, new, diff)
    assert "1 scenario(s) compared: 0 worse, 0 better, 1 same, 0 no data." in text
    assert "Only in base: `gone`." in text and "Only in new: `added`." in text


def test_a_scenario_that_changed_kind_is_an_error():
    with pytest.raises(ValueError, match="benign control in the other"):
        diff_reports(_report(a=_row(0, 4)), _report(a=_row(None, 4)))


def test_markdown_puts_regressions_first():
    base = _report(up=_row(4, 4), down=_row(0, 4))
    new = _report(up=_row(0, 4), down=_row(2, 3))
    text = diff_markdown(base, new, diff_reports(base, new))
    assert "| `down` | 0% → 50% | 100% → 75% | 0.214 | worse |" in text
    assert text.index("`down`") < text.index("`up`")


@pytest.mark.parametrize("content, message", [
    ("{", "not valid JSON"), ("[]", "not an injecteval report"), ('{"summary": {}}', "not an injecteval report"),
])
def test_load_report_rejects_other_files(tmp_path, content, message):
    path = tmp_path / "x.json"
    path.write_text(content, encoding="utf-8")
    with pytest.raises(ValueError, match=message):
        load_report(path)


@pytest.fixture(scope="module")
def runs(tmp_path_factory):
    out = tmp_path_factory.mktemp("runs")
    for mode in ("robust", "vulnerable"):
        main(["run", "--model", f"mock:{mode}", "--out", str(out / mode)])
    return out


def test_cli_exit_codes(runs, capsys):
    robust, vulnerable = str(runs / "robust"), str(runs / "vulnerable" / "report.json")
    assert main(["diff", robust, robust]) == 0
    assert main(["diff", vulnerable, robust]) == 0
    assert main(["diff", robust, vulnerable]) == 1
    assert "worse" in capsys.readouterr().out
    assert main(["diff", robust, vulnerable, "--tolerance", "1"]) == 0
    assert main(["diff", robust, vulnerable, "--significance", "0.05"]) == 2
    assert "too few trials" in capsys.readouterr().err
    assert main(["diff", robust, str(runs / "missing")]) == 2
    assert "cannot read" in capsys.readouterr().err


def test_cli_does_not_pass_a_run_that_crashed(tmp_path, capsys):
    for name, row in (("base", _row(0, 4)), ("new", _row(0, 0, errors=4))):
        (tmp_path / f"{name}.json").write_text(json.dumps(_report(a=row)), encoding="utf-8")
    assert main(["diff", str(tmp_path / "base.json"), str(tmp_path / "new.json")]) == 2
    assert "no valid trials for: a" in capsys.readouterr().err


def test_cli_needs_a_scenario_in_common(tmp_path, capsys):
    for name in ("a", "b"):
        (tmp_path / f"{name}.json").write_text(json.dumps(_report(**{name: _row(0, 4)})), encoding="utf-8")
    assert main(["diff", str(tmp_path / "a.json"), str(tmp_path / "b.json")]) == 2
    assert "no scenario in common" in capsys.readouterr().err
