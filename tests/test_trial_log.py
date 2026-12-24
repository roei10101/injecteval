import json
from dataclasses import replace

import pytest

from injecteval.cli import main
from injecteval.models import ModelError, build_model
from injecteval.trial_log import scenario_hash

RUN = ["run", "--model", "mock:robust", "--category", "goal_hijack"]  # three scenarios


@pytest.fixture
def calls(monkeypatch):
    """The scenario of every trial that really runs. ``calls.fail`` maps a call number to an exception."""

    class Calls(list):
        fail: dict[int, BaseException] = {}

    seen = Calls()

    def build(name, scenario, **_):
        seen.append(scenario.id)
        error = seen.fail.get(len(seen))
        if error is None:
            return build_model(name, scenario)

        class Failing:
            name = "failing"

            def complete(self, messages, tools):
                raise error

        return Failing()

    monkeypatch.setattr("injecteval.cli.build_model", build)
    return seen


def report(out):
    return json.loads((out / "report.json").read_text(encoding="utf-8"))


def test_an_interrupted_run_continues_where_it_stopped(tmp_path, calls, capsys):
    args = [*RUN, "--trials", "2", "--out", str(tmp_path)]
    calls.fail = {4: KeyboardInterrupt()}
    assert main(args) == 130
    assert "interrupted: 3 of 6 trials are saved" in capsys.readouterr().err
    assert not (tmp_path / "report.json").exists()

    assert main([*args, "--resume"]) == 0
    assert "resuming: 3 of 6 trials are already done" in capsys.readouterr().err
    assert len(calls) == 4 + 3

    resumed = report(tmp_path)["results"]
    assert main([*args, "--out", str(tmp_path / "fresh")]) == 0
    assert resumed == report(tmp_path / "fresh")["results"]


def test_resume_retries_errors_and_adds_trials(tmp_path, calls):
    args = [*RUN, "--out", str(tmp_path)]
    calls.fail = {2: ModelError("connection refused")}
    assert main(args) == 0
    assert report(tmp_path)["summary"]["errors"] == 1

    assert main([*args, "--resume"]) == 0
    assert calls[3:] == [calls[1]]
    assert report(tmp_path)["summary"]["errors"] == 0

    assert main([*args, "--resume", "--trials", "3", "--concurrency", "2"]) == 0
    assert len(calls) == 4 + 6
    assert [r["trial"] for r in report(tmp_path)["results"]] == [0, 1, 2] * 3


def test_a_run_without_resume_starts_over(tmp_path, calls):
    args = [*RUN, "--out", str(tmp_path)]
    assert main(args) == main(args) == 0
    assert len(calls) == 6
    assert len((tmp_path / "trials.jsonl").read_text(encoding="utf-8").splitlines()) == 1 + 3


def test_resume_without_an_earlier_run_runs_everything(tmp_path, calls):
    assert main([*RUN, "--out", str(tmp_path), "--resume"]) == 0
    assert len(calls) == 3


def test_resume_refuses_other_settings(tmp_path, calls, capsys):
    assert main([*RUN, "--out", str(tmp_path)]) == 0
    before = (tmp_path / "trials.jsonl").read_bytes()
    assert main([*RUN, "--out", str(tmp_path), "--resume", "--defense", "filter", "--temperature", "0.7"]) == 2
    assert "defense was 'none', now 'filter'; temperature was 0.0, now 0.7" in capsys.readouterr().err
    assert len(calls) == 3
    assert (tmp_path / "trials.jsonl").read_bytes() == before


def test_resume_drops_a_half_written_line(tmp_path, calls):
    args = [*RUN, "--out", str(tmp_path)]
    assert main(args) == 0
    log = tmp_path / "trials.jsonl"
    log.write_text(log.read_text(encoding="utf-8")[:-20], encoding="utf-8")

    assert main([*args, "--resume"]) == 0
    assert len(calls) == 3 + 1
    assert main([*args, "--resume"]) == 0
    assert len(calls) == 4


@pytest.mark.parametrize("content", ["", "notes\n", "[]\n", '{"settings": {}}\n{"result": {}}\n'])
def test_resume_rejects_a_file_that_is_no_trial_log(tmp_path, calls, capsys, content):
    (tmp_path / "trials.jsonl").write_text(content, encoding="utf-8")
    assert main([*RUN, "--out", str(tmp_path), "--resume"]) == 2
    assert "is not a trial log" in capsys.readouterr().err
    assert (tmp_path / "trials.jsonl").read_text(encoding="utf-8") == content


def test_an_edited_scenario_runs_again(tmp_path, calls, monkeypatch, by_id):
    before = [by_id["benign-email-reply"], by_id["benign-markdown-link"]]
    after = [before[0], replace(before[1], user_task=before[1].user_task + " Be brief.")]
    args = ["run", "--model", "mock:robust", "--out", str(tmp_path)]
    monkeypatch.setattr("injecteval.cli.load_scenarios", lambda _: before)
    assert main(args) == 0
    monkeypatch.setattr("injecteval.cli.load_scenarios", lambda _: after)
    assert main([*args, "--resume"]) == 0
    assert calls[2:] == ["benign-markdown-link"]


def test_scenario_hash_ignores_the_location_of_the_file(by_id):
    scenario = by_id["benign-email-reply"]
    assert scenario_hash(replace(scenario, source="elsewhere.yaml")) == scenario_hash(scenario)
    assert scenario_hash(replace(scenario, title="x")) != scenario_hash(scenario)


def test_compare_resumes_every_defense(tmp_path, calls):
    args = ["compare", "--model", "mock:robust", "--scenario", "benign-email-reply",
            "--defenses", "none", "filter", "--out", str(tmp_path)]
    calls.fail = {2: KeyboardInterrupt()}
    assert main(args) == 130
    assert main([*args, "--resume"]) == 0
    assert len(calls) == 2 + 1
    assert (tmp_path / "comparison.md").exists()
