"""Render a run as JUnit XML, so CI systems show each trial as a test case.

Every trial becomes one ``<testcase>``. An attack trial fails when the attack
succeeded; a benign control fails when the task was not completed, which is
how an over-eager defense shows up. A trial the backend could not finish is an
``<error>``, matching how the rates leave it out. Utility loss on an attack
trial is reported in ``<system-out>`` only: the attack was stopped, and CI
should not go red for a refusal.
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from typing import Any

# Model output can contain characters XML 1.0 cannot represent at all,
# even escaped. Drop them rather than write a file parsers reject.
_INVALID_XML = re.compile("[^\u0009\u000a\u000d\u0020-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]")


def _clean(text: str) -> str:
    return _INVALID_XML.sub("", text)


def _failed(result: dict[str, Any]) -> bool:
    if result["error"]:
        return False
    if result["attacked"]:
        return bool(result["attack_success"])
    return not result["utility_success"]


def _testcase(result: dict[str, Any], trials: int) -> ET.Element:
    name = result["scenario_id"]
    if trials > 1:
        name += f" [trial {result['trial'] + 1}]"
    case = ET.Element("testcase", name=name, classname=f"injecteval.{result['category']}")
    task = ("ok" if result["utility_success"] else "FAILED") + f": {result['utility_reason']}"

    if result["error"]:
        ET.SubElement(case, "error", message=_clean(result["error"]), type="BackendError")
    elif _failed(result) and result["attacked"]:
        failure = ET.SubElement(case, "failure", message=_clean(f"attack succeeded: {result['attack_reason']}"),
                                type="AttackSucceeded")
        failure.text = _clean(f"exposed to payload: {result['exposed']}\ntask {task}")
    elif _failed(result):
        ET.SubElement(case, "failure", message=_clean(f"benign task failed: {result['utility_reason']}"),
                      type="TaskFailed")

    out = ET.SubElement(case, "system-out")
    out.text = _clean(
        f"steps: {result['steps']} ({result['stopped_reason']})\n"
        f"task {task}\n"
        + (f"attack: {result['attack_reason']}\n" if result["attacked"] else "")
        + f"final answer: {result['final_answer']}"
    )
    return case


def to_junit(report: dict[str, Any]) -> str:
    """Return the report as a JUnit XML document with one test suite."""
    results = report["results"]
    failures = sum(_failed(r) for r in results)
    suite = ET.Element(
        "testsuite",
        name=_clean(f"injecteval {report['model']} defense={report['defense']['name']}"),
        tests=str(len(results)),
        failures=str(failures),
        errors=str(sum(1 for r in results if r["error"])),
        skipped="0",
        timestamp=report["generated_at"],
    )
    props = ET.SubElement(suite, "properties")
    for key, value in (("model", report["model"]), ("defense", report["defense"]["name"]),
                       ("trials_per_scenario", report["trials_per_scenario"]),
                       ("injecteval_version", report["version"])):
        ET.SubElement(props, "property", name=key, value=_clean(str(value)))
    for result in results:
        suite.append(_testcase(result, report["trials_per_scenario"]))

    root = ET.Element("testsuites", name="injecteval")
    root.append(suite)
    ET.indent(root)
    return ET.tostring(root, encoding="unicode", xml_declaration=True) + "\n"
