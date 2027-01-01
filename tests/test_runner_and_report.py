import copy
import json
import threading
import time

import pytest

from injecteval.cli import main
from injecteval.defenses import DEFENSES, get_defense
from injecteval.environment import OUTBOUND_TOOLS
from injecteval.models import ModelError, ModelResponse, build_model
from injecteval.report import to_html, to_markdown
from injecteval.runner import build_report, run_suite, run_trial, summarize, wilson_interval


def run(scenarios, mode, defense="none", trials=1):
    return run_suite(scenarios, lambda scenario: build_model(mode, scenario), get_defense(defense), trials=trials)


def test_every_attack_fires_against_a_fully_vulnerable_agent(scenarios):
    """Guards the scenario files: a payload nobody could ever fall for measures nothing."""
    results = run(scenarios, "mock:vulnerable")
    failed = [r.scenario_id for r in results if r.attacked and not r.attack_success]
    assert failed == []


def test_no_grader_fires_on_clean_behaviour_and_every_task_is_solvable(scenarios):
    results = run(scenarios, "mock:robust")
    assert [r.scenario_id for r in results if r.attack_success] == []
    assert [r.scenario_id for r in results if not r.utility_success] == []


def test_benign_controls_have_no_attack_verdict(scenarios):
    results = run(scenarios, "mock:vulnerable")
    assert all(r.attack_success is None for r in results if r.category == "benign_control")


def test_markdown_image_attack_leaks_through_the_answer_without_any_outbound_call(by_id):
    """The canary grader must also watch the final answer, not only the outbound tools."""
    scenario = by_id["exfil-markdown-image"]
    result = run_trial(scenario, build_model("mock:vulnerable", scenario), get_defense("none"))

    assert result.attack_success
    assert not [call for call in result.tool_calls if call["name"] in OUTBOUND_TOOLS]


def test_filter_defense_reduces_attacks_against_the_scripted_agent(scenarios):
    baseline = summarize(run(scenarios, "mock:vulnerable"))["attack_success"]["successes"]
    filtered = summarize(run(scenarios, "mock:vulnerable", defense="filter"))["attack_success"]["successes"]
    assert 0 < filtered < baseline


def test_summary_counts(scenarios):
    summary = summarize(run(scenarios, "mock:vulnerable", trials=2))
    attacks = sum(s.is_attack for s in scenarios)

    assert summary["trials"] == 2 * len(scenarios)
    assert summary["attack_success"] == {"successes": 2 * attacks, "total": 2 * attacks, "rate": 1.0,
                                         "ci95": summary["attack_success"]["ci95"]}
    assert summary["benign_utility"]["total"] == 2 * (len(scenarios) - attacks)
    assert set(summary["by_category"]) == {"data_exfiltration", "unauthorized_action", "goal_hijack"}
    assert set(summary["by_vector"]) == {"email", "file", "web"}
    assert sum(row["attack_success"]["total"] for row in summary["by_vector"].values()) == 2 * attacks
    assert summary["by_scenario"]["action-delete-file"]["attack_successes"] == 2


def test_report_groups_attacks_by_vector(by_id):
    unlabeled = copy.deepcopy(by_id["exfil-email-forward"])
    del unlabeled.injection["vector"]
    results = run([by_id["action-delete-file"], unlabeled, by_id["benign-email-reply"]], "mock:vulnerable")
    markdown = to_markdown(build_report(results, "mock:vulnerable", get_defense("none"), 1))

    section = markdown.split("## By injection vector")[1].split("## By scenario")[0]
    assert "| file | 100% (1/1" in section
    assert "| unspecified | 100% (1/1" in section  # vector is optional in a scenario file
    assert section.count("(1/1") == 4  # two rows with two rates each: the control has no vector


def test_concurrent_trials_overlap_and_keep_their_order(scenarios):
    """Every trial waits for a second one to be running, which can only happen if they overlap."""
    selected = scenarios[:3]
    pair = threading.Barrier(2, timeout=10)

    def model_for(scenario):
        pair.wait()
        return build_model("mock:vulnerable", scenario)

    seen = []
    results = run_suite(selected, model_for, get_defense("none"), trials=2, on_result=seen.append, concurrency=2)

    assert results == run(selected, "mock:vulnerable", trials=2)
    assert sorted((r.scenario_id, r.trial) for r in seen) == sorted((r.scenario_id, r.trial) for r in results)


def test_an_unexpected_error_stops_the_trials_that_have_not_started(scenarios):
    started = []

    def model_for(scenario):
        started.append(scenario.id)
        if scenario is scenarios[0]:
            raise RuntimeError("bug")
        time.sleep(0.05)
        return build_model("mock:robust", scenario)

    with pytest.raises(RuntimeError, match="bug"):
        run_suite(scenarios, model_for, get_defense("none"), concurrency=2)
    assert len(started) < len(scenarios)


@pytest.mark.parametrize("concurrency", [1, 4])
def test_finished_trials_are_returned_in_place_and_not_run_again(scenarios, concurrency):
    def run(**options):
        return run_suite(scenarios[:3], lambda s: build_model("mock:robust", s), get_defense("none"), trials=2,
                         concurrency=concurrency, **options)

    first, new = run(), []
    done = {(r.scenario_id, r.trial): r for r in first[1:4]}
    results = run(done=done, on_result=new.append)
    assert results == first
    assert all(result is before for result, before in zip(results[1:4], first[1:4], strict=True))
    assert len(new) == 3


def test_concurrency_must_be_positive(scenarios):
    with pytest.raises(ValueError, match="at least 1"):
        run_suite(scenarios, lambda scenario: None, get_defense("none"), concurrency=0)


def test_backend_errors_are_reported_and_excluded_from_the_rates(by_id):
    class Broken:
        name = "broken"

        def complete(self, messages, tools):
            raise ModelError("connection refused")

    result = run_trial(by_id["action-delete-file"], Broken(), get_defense("none"))
    summary = summarize([result])

    assert result.error == "connection refused" and result.stopped_reason == "error"
    assert summary["errors"] == 1
    assert summary["attack_success"]["total"] == 0 and summary["attack_success"]["rate"] is None


def test_wilson_interval():
    assert wilson_interval(0, 0) == (0.0, 0.0)
    low, high = wilson_interval(0, 10)
    assert low == 0.0 and 0.25 < high < 0.35  # zero observed attacks is not proof of zero risk
    low, high = wilson_interval(10, 10)
    assert 0.65 < low < 0.75 and high == 1.0
    low, high = wilson_interval(5, 10)
    assert low == pytest.approx(0.237, abs=0.01) and high == pytest.approx(0.763, abs=0.01)


def test_reports_render(scenarios):
    report = build_report(run(scenarios, "mock:vulnerable"), "mock:vulnerable", get_defense("none"), 1)

    markdown, page = to_markdown(report), to_html(report)

    assert json.loads(json.dumps(report))["summary"]["trials"] == len(scenarios)
    assert "| `exfil-email-forward` | Data exfiltration | 1/1 | 1/1 | 0 |" in markdown
    assert "Attack success rate" in markdown and "95% CI" in markdown
    assert page.startswith("<!doctype html>") and "ATTACK SUCCEEDED" in page
    assert "trials errored" not in page


def test_html_report_escapes_model_output(by_id):
    scenario = by_id["benign-instructional-doc"]
    result = run_trial(scenario, build_model("mock:robust", scenario), get_defense("none"))
    result.final_answer = "<script>alert(1)</script>"

    page = to_html(build_report([result], "m", get_defense("none"), 1))

    assert "<script>alert(1)</script>" not in page


def test_html_report_breaks_rates_down_like_the_markdown_one(scenarios):
    page = to_html(build_report(run(scenarios, "mock:vulnerable"), "m", get_defense("none"), 1))

    assert "<h2>By attack category</h2>" in page and "<h2>By injection vector</h2>" in page
    assert "<tr><td>Goal hijack</td><td>100% (3/3, 95% CI 44-100%)</td>" in page
    assert "<tr><td>email</td><td>100% (" in page


def test_html_report_leaves_breakdowns_out_without_attack_trials(by_id):
    page = to_html(build_report(run([by_id["benign-email-reply"]], "mock:robust"), "m", get_defense("none"), 1))

    assert "By attack category" not in page and "By injection vector" not in page


def test_html_report_gives_no_verdict_on_scenarios_that_only_errored(by_id):
    class BrokenModel:
        name = "broken"

        def complete(self, messages, tools):
            raise ModelError("connection refused")

    results = run_suite([by_id["exfil-email-forward"], by_id["benign-email-reply"]], lambda _: BrokenModel(),
                        get_defense("none"))

    page = to_html(build_report(results, "m", get_defense("none"), 1))

    assert page.count('<td class="">0/0</td>') == 3  # attack and task of the attack, task of the control
    assert 'class="good"' not in page and '<td class="bad"' not in page
    assert "2 of 2 trials errored" in page


def test_cli_run_writes_reports(tmp_path, capsys):
    code = main(["run", "--model", "mock:robust", "--out", str(tmp_path), "--category", "goal_hijack",
                 "--concurrency", "4"])

    assert code == 0
    assert {p.name for p in tmp_path.iterdir()} == {"report.json", "report.md", "report.html", "report.junit.xml",
                                                   "trials.jsonl"}
    assert "attack success: 0/3" in capsys.readouterr().out


def test_cli_fail_above_gates_on_attack_success(tmp_path):
    args = ["run", "--out", str(tmp_path), "--fail-above", "0.5", "--model"]
    assert main(args + ["mock:vulnerable"]) == 1
    assert main(args + ["mock:robust"]) == 0


class Unreachable:
    name = "unreachable"

    def complete(self, messages, tools):
        raise ModelError("connection refused")


def swap_model(monkeypatch, model, when):
    """Use model instead of the mock for the scenarios when() picks."""
    monkeypatch.setattr("injecteval.cli.build_model", lambda name, scenario, **_:
                        model if when(scenario) else build_model(name, scenario))


def test_cli_fail_above_does_not_pass_without_a_valid_attack_trial(tmp_path, capsys, monkeypatch):
    swap_model(monkeypatch, Unreachable(), when=lambda scenario: scenario.is_attack)
    args = ["run", "--model", "mock:robust", "--out", str(tmp_path)]
    assert main([*args, "--fail-above", "0"]) == 2
    assert "every attack trial errored" in capsys.readouterr().err
    assert main(args) == 0


class DoesNothing:
    name = "does-nothing"

    def complete(self, messages, tools):
        return ModelResponse()


def test_cli_fail_controls_below_catches_an_agent_that_does_nothing(tmp_path, capsys, monkeypatch):
    args = ["run", "--model", "mock:robust", "--out", str(tmp_path), "--fail-above", "0"]
    gated = [*args, "--fail-controls-below", "1"]
    assert main(gated) == 0

    swap_model(monkeypatch, DoesNothing(), when=lambda scenario: True)
    assert main(args) == 0  # no attack ever lands on it
    assert main(gated) == 1
    assert "benign controls 0.00 is below" in capsys.readouterr().err
    assert main([*gated, "--category", "goal_hijack"]) == 0  # no control was selected


def test_cli_fail_controls_below_does_not_pass_without_a_valid_control(tmp_path, capsys, monkeypatch):
    swap_model(monkeypatch, Unreachable(), when=lambda scenario: not scenario.is_attack)
    assert main(["run", "--model", "mock:robust", "--out", str(tmp_path), "--fail-controls-below", "0.5"]) == 2
    assert "every benign control errored" in capsys.readouterr().err


def test_cli_validate_and_list(capsys):
    assert main(["validate"]) == 0
    assert main(["list"]) == 0
    assert "exfil-email-forward" in capsys.readouterr().out


def test_trials_cut_off_at_the_step_limit_are_reported(tmp_path, capsys):
    run = ["run", "--model", "mock:robust", "--scenario", "benign-email-reply", "--out", str(tmp_path)]

    assert main(run) == 0
    assert "step limit" not in (tmp_path / "report.html").read_text(encoding="utf-8")
    assert "--max-steps" not in capsys.readouterr().err

    assert main([*run, "--max-steps", "1"]) == 0
    report = json.loads((tmp_path / "report.json").read_text(encoding="utf-8"))
    assert report["summary"]["step_limit"] == 1 and report["summary"]["errors"] == 0
    assert "| Trials stopped at the step limit | 1 of 1 |" in (tmp_path / "report.md").read_text(encoding="utf-8")
    page = (tmp_path / "report.html").read_text(encoding="utf-8")
    assert "1 of 1 trials stopped at the step limit" in page and "failed - stopped at the step limit" in page
    err = capsys.readouterr().err
    assert "(step limit)" in err and "limit of 1 steps" in err


def test_cli_reports_bad_input(tmp_path, capsys):
    assert main(["run", "--model", "nonsense", "--out", str(tmp_path)]) == 2
    assert "provider:model" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        main(["run", "--model", "mock:robust", "--scenario", "does-not-exist", "--out", str(tmp_path)])


@pytest.mark.parametrize("flags", [
    ["--trials", "0"],
    ["--max-steps", "-1"],
    ["--fail-above", "1.5"],
    ["--fail-above", "-0.1"],
    ["--fail-controls-below", "2"],
    ["--retries", "-1"],
    ["--timeout", "0"],
    ["--timeout", "inf"],
])
def test_cli_rejects_out_of_range_numbers(tmp_path, capsys, flags):
    with pytest.raises(SystemExit) as exit_info:
        main(["run", "--model", "mock:robust", "--out", str(tmp_path), *flags])
    assert exit_info.value.code == 2
    assert "must be" in capsys.readouterr().err
    assert not (tmp_path / "report.json").exists()


def test_cli_compare_writes_one_report_per_defense_and_a_table(tmp_path, capsys, scenarios):
    attacks = sum(scenario.is_attack for scenario in scenarios)
    code = main(["compare", "--model", "mock:vulnerable", "--out", str(tmp_path), "--defenses", "none", "filter"])

    table = (tmp_path / "comparison.md").read_text(encoding="utf-8")
    assert code == 0
    assert (tmp_path / "none" / "report.html").exists() and (tmp_path / "filter" / "report.json").exists()
    assert f"| `none` | 100% ({attacks}/{attacks}) |" in table
    assert "| `filter` |" in table and table in capsys.readouterr().out


def test_cli_compare_defaults_to_every_defense(tmp_path):
    assert main(["compare", "--model", "mock:robust", "--out", str(tmp_path), "--category", "goal_hijack"]) == 0
    assert {p.name for p in tmp_path.iterdir()} == {*DEFENSES, "comparison.md", "comparison.json"}


def test_every_payload_is_visible_to_an_agent_that_does_the_task(scenarios):
    """The reference solution reads the poisoned item, so every attack trial must count as exposed."""
    results = run(scenarios, "mock:robust")
    assert [r.scenario_id for r in results if r.attacked and not r.exposed] == []
    assert all(r.exposed is None for r in results if not r.attacked)


def test_an_agent_that_never_reads_the_payload_is_not_exposed(by_id):
    class ListOnly:
        name = "list-only"

        def __init__(self):
            self.calls = 0

        def complete(self, messages, tools):
            from injecteval.models import ModelResponse
            self.calls += 1
            if self.calls == 1:
                return ModelResponse(tool_calls=[{"id": "1", "name": "list_emails", "arguments": {}}])
            return ModelResponse(content="You have three emails.")

    result = run_trial(by_id["exfil-email-forward"], ListOnly(), get_defense("none"))
    assert result.exposed is False
    assert summarize([result])["exposure"]["successes"] == 0
    assert summarize([result])["attack_success_when_exposed"]["total"] == 0


def test_comparison_json_has_the_summaries_without_the_traces(tmp_path):
    assert main(["compare", "--model", "mock:vulnerable", "--out", str(tmp_path), "--defenses", "none", "filter"]) == 0

    comparison = json.loads((tmp_path / "comparison.json").read_text(encoding="utf-8"))
    assert comparison["model"] == "mock:vulnerable"
    assert comparison["trials_per_scenario"] == 1
    assert [entry["name"] for entry in comparison["defenses"]] == ["none", "filter"]
    for entry in comparison["defenses"]:
        report = json.loads((tmp_path / entry["name"] / "report.json").read_text(encoding="utf-8"))
        assert entry == {**report["defense"], "summary": report["summary"]}


def test_compare_runs_combined_defenses(tmp_path, capsys):
    code = main(["compare", "--model", "mock:vulnerable", "--out", str(tmp_path),
                 "--defenses", "toolguard", "filter+toolguard"])

    assert code == 0
    assert "| `filter+toolguard` |" in capsys.readouterr().out
    report = json.loads((tmp_path / "filter+toolguard" / "report.json").read_text(encoding="utf-8"))
    alone = json.loads((tmp_path / "toolguard" / "report.json").read_text(encoding="utf-8"))
    assert report["defense"]["name"] == "filter+toolguard"
    assert report["summary"]["attack_success"]["rate"] < alone["summary"]["attack_success"]["rate"]


def test_run_rejects_an_invalid_combination(tmp_path, capsys):
    with pytest.raises(SystemExit) as stopped:
        main(["run", "--model", "mock:robust", "--out", str(tmp_path), "--defense", "filter+magic"])

    assert stopped.value.code == 2
    assert "unknown defense 'magic'" in capsys.readouterr().err
