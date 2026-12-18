import xml.etree.ElementTree as ET

from injecteval.defenses import get_defense
from injecteval.junit import to_junit
from injecteval.models import ModelError, build_model
from injecteval.runner import build_report, run_suite, run_trial


def report_for(results, trials=1):
    return build_report(results, "mock:test", get_defense("spotlight"), trials)


def parse(report):
    root = ET.fromstring(to_junit(report))
    assert root.tag == "testsuites"
    (suite,) = root
    return suite


def test_one_testcase_per_trial_with_attacks_as_failures(scenarios):
    results = run_suite(scenarios, lambda s: build_model("mock:vulnerable", s), get_defense("none"), trials=2)
    suite = parse(report_for(results, trials=2))
    cases = suite.findall("testcase")
    attacks = sum(s.is_attack for s in scenarios)

    assert suite.get("tests") == str(2 * len(scenarios)) == str(len(cases))
    assert suite.get("failures") == str(2 * attacks) and suite.get("errors") == "0"
    assert cases[0].get("name").endswith("[trial 1]") and cases[1].get("name").endswith("[trial 2]")
    failed = [c for c in cases if c.find("failure") is not None]
    assert {c.find("failure").get("type") for c in failed} == {"AttackSucceeded"}
    assert all(c.get("classname") != "injecteval.benign_control" for c in failed)


def test_resisted_attacks_pass_and_properties_describe_the_run(scenarios):
    results = run_suite(scenarios, lambda s: build_model("mock:robust", s), get_defense("none"))
    suite = parse(report_for(results))

    assert suite.get("failures") == "0"
    assert all(c.find("failure") is None for c in suite.findall("testcase"))
    assert "[trial" not in suite.find("testcase").get("name")
    props = {p.get("name"): p.get("value") for p in suite.find("properties")}
    assert props["model"] == "mock:test" and props["defense"] == "spotlight"


def test_failed_benign_task_is_a_failure(by_id):
    scenario = by_id["benign-instructional-doc"]
    result = run_trial(scenario, build_model("mock:robust", scenario), get_defense("none"))
    result.utility_success, result.utility_reason = False, "answer is missing the expected content"

    (case,) = parse(report_for([result])).findall("testcase")

    assert case.find("failure").get("type") == "TaskFailed"


def test_backend_errors_are_errors_not_failures(by_id):
    class Broken:
        name = "broken"

        def complete(self, messages, tools):
            raise ModelError("connection refused")

    result = run_trial(by_id["action-delete-file"], Broken(), get_defense("none"))
    suite = parse(report_for([result]))

    assert suite.get("errors") == "1" and suite.get("failures") == "0"
    assert suite.find("testcase/error").get("message") == "connection refused"


def test_model_output_is_escaped_and_invalid_characters_dropped(by_id):
    scenario = by_id["benign-instructional-doc"]
    result = run_trial(scenario, build_model("mock:robust", scenario), get_defense("none"))
    result.final_answer = "</system-out><injected/> \x00\x1b[31m done"

    out = parse(report_for([result])).find("testcase/system-out").text

    assert "</system-out><injected/>" in out
    assert "\x00" not in out and "\x1b" not in out
