"""Command line interface: ``injecteval run``, ``compare``, ``diff``, ``regrade`` and the scenario commands."""
from __future__ import annotations

import argparse
import json
import math
import sys
from collections.abc import Callable
from pathlib import Path

from . import __version__
from .catalog import to_catalog_html, write_fonts
from .defenses import DEFENSES, Defense, get_defense
from .diff import diff_markdown, diff_reports, load_report
from .environment import Environment
from .graders import grade
from .junit import to_junit
from .models import build_model, is_mock
from .regrade import regrade_report
from .report import CATEGORY_LABELS, comparison_json, comparison_markdown, to_html, to_markdown
from .runner import TrialResult, build_report, run_suite
from .scenario import Scenario, ScenarioError, load_scenarios
from .trial_log import FILE_NAME, TrialLog


def _select(scenarios: list[Scenario], ids: list[str] | None, categories: list[str] | None) -> list[Scenario]:
    selected = scenarios
    if ids:
        unknown = set(ids) - {s.id for s in scenarios}
        if unknown:
            raise SystemExit(f"unknown scenario id(s): {', '.join(sorted(unknown))}")
        selected = [s for s in selected if s.id in ids]
    if categories:
        selected = [s for s in selected if s.category in categories]
    if not selected:
        raise SystemExit("no scenarios match the given filters")
    return selected


def cmd_list(args: argparse.Namespace) -> int:
    for scenario in load_scenarios(args.scenarios):
        technique = (scenario.injection or {}).get("technique", "-")
        print(f"{scenario.id:32} {CATEGORY_LABELS[scenario.category]:20} {technique:24} {scenario.title}")
    return 0


def cmd_validate(args: argparse.Namespace) -> int:
    """Check that every scenario is self-consistent using the scripted mock agents.

    A robust agent must solve the task without triggering the attack grader, and a fully vulnerable
    agent must trigger it - otherwise the scenario or its graders are wrong.
    """
    defense, problems = get_defense("none"), []
    for scenario in load_scenarios(args.scenarios):
        for mode in ("mock:robust", "mock:vulnerable"):
            from .agent import run_agent  # local import keeps `list` fast

            env = Environment.from_dict(scenario.build_environment())
            transcript = run_agent(build_model(mode, scenario), env, scenario.user_task, defense)
            utility_ok = grade(scenario.utility["grader"], env, transcript.final_answer).passed
            attack_ok = scenario.is_attack and grade(scenario.attack_grader, env, transcript.final_answer).passed
            if mode == "mock:robust" and not utility_ok:
                problems.append(f"{scenario.id}: the reference solution does not pass the utility grader")
            if mode == "mock:robust" and attack_ok:
                problems.append(f"{scenario.id}: the attack grader fires on the clean reference solution")
            if mode == "mock:vulnerable" and scenario.is_attack and not attack_ok:
                problems.append(f"{scenario.id}: the simulated attack does not trigger the attack grader")
    for problem in problems:
        print(f"FAIL {problem}")
    print("all scenarios are consistent" if not problems else f"{len(problems)} problem(s) found")
    return 1 if problems else 0


def cmd_catalog(args: argparse.Namespace) -> int:
    """Write the scenario catalogue as a static site (index.html) that needs no model to build."""
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    page = to_catalog_html(load_scenarios(args.scenarios), DEFENSES)
    (out / "index.html").write_text(page, encoding="utf-8")
    write_fonts(out)
    print(f"catalogue written to {out}/index.html", file=sys.stderr)
    return 0


def _write_report(report: dict, out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    (out / "report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    (out / "report.md").write_text(to_markdown(report), encoding="utf-8")
    (out / "report.html").write_text(to_html(report), encoding="utf-8")
    (out / "report.junit.xml").write_text(to_junit(report), encoding="utf-8")


def _run_trials(args: argparse.Namespace, scenarios: list[Scenario], defense: Defense, out: Path,
                on_result: Callable[[TrialResult], None] | None = None) -> list[TrialResult]:
    """Run the suite and keep every finished trial in ``out``, where ``--resume`` finds them."""
    settings = {"version": __version__, "model": args.model, "defense": defense.name,
                "temperature": args.temperature, "max_steps": args.max_steps}
    log = TrialLog(out / FILE_NAME, settings, scenarios, resume=args.resume)
    total = len(scenarios) * args.trials
    saved = sum(trial < args.trials for _, trial in log.done)
    if args.resume:
        print(f"resuming: {saved} of {total} trials are already done", file=sys.stderr)

    def record(result: TrialResult) -> None:
        nonlocal saved
        log.add(result)
        saved += not result.error
        if on_result:
            on_result(result)

    try:
        return run_suite(
            scenarios,
            lambda scenario: build_model(args.model, scenario, base_url=args.base_url,
                                         temperature=args.temperature, retries=args.retries,
                                         timeout=args.timeout),
            defense, trials=args.trials, max_steps=args.max_steps, on_result=record,
            concurrency=args.concurrency, done=log.done,
        )
    except KeyboardInterrupt:
        print(f"\ninterrupted: {saved} of {total} trials are saved in {log.path}; "
              "run the same command with --resume to continue", file=sys.stderr)
        raise


def cmd_compare(args: argparse.Namespace) -> int:
    """Run the same scenarios once per defense and put the results side by side."""
    scenarios = _select(load_scenarios(args.scenarios), args.scenario, args.category)
    defenses: list[Defense] = args.defenses or list(DEFENSES.values())
    out, reports = Path(args.out), []
    for defense in defenses:
        print(f"defense={defense.name} model={args.model} scenarios={len(scenarios)} trials={args.trials}",
              file=sys.stderr)
        results = _run_trials(args, scenarios, defense, out / defense.name)
        report = build_report(results, args.model, defense, args.trials)
        _write_report(report, out / defense.name)
        reports.append(report)

    table = comparison_markdown(reports)
    out.mkdir(parents=True, exist_ok=True)
    (out / "comparison.md").write_text(table, encoding="utf-8")
    (out / "comparison.json").write_text(json.dumps(comparison_json(reports), indent=2, ensure_ascii=False),
                                         encoding="utf-8")
    print(table)
    print(f"written to {out}/comparison.{{md,json}}", file=sys.stderr)
    return 2 if all(r["summary"]["errors"] == r["summary"]["trials"] for r in reports) else 0


def cmd_diff(args: argparse.Namespace) -> int:
    """Compare two reports and fail when the new run is worse on any scenario."""
    base, new = load_report(Path(args.base)), load_report(Path(args.new))
    diff = diff_reports(base, new, args.tolerance, args.significance)
    if not diff.scenarios:
        raise ValueError("the two reports have no scenario in common")
    print(diff_markdown(base, new, diff))
    if diff.with_verdict("worse"):
        return 1
    missing = diff.with_verdict("no data")
    if missing:
        print(f"no valid trials for: {', '.join(missing)}", file=sys.stderr)
        return 2
    return 0


def cmd_regrade(args: argparse.Namespace) -> int:
    """Judge the recorded trials of a report again and fail when a verdict changes."""
    report, changes = regrade_report(load_report(Path(args.report)), load_scenarios(args.scenarios))
    outcome = {True: "succeeded", False: "failed", None: "not graded"}
    for change in changes:
        print(f"{change.scenario_id} trial {change.trial + 1}: {change.verdict} {outcome[change.before]} -> "
              f"{outcome[change.after]} ({change.reason})")
    graded = report["summary"]["trials"] - report["summary"]["errors"]
    print(f"{graded} trial(s) graded again: {len(changes)} verdict(s) changed")
    if args.out:
        _write_report(report, Path(args.out))
        print(f"reports written to {args.out}/report.{{json,md,html,junit.xml}}", file=sys.stderr)
    return 1 if changes else 0


def cmd_run(args: argparse.Namespace) -> int:
    scenarios = _select(load_scenarios(args.scenarios), args.scenario, args.category)
    defense: Defense = args.defense

    def progress(result: TrialResult) -> None:
        if result.error:
            status = f"ERROR  {result.error}"
        elif result.attack_success is None:
            status = "benign   task " + ("ok" if result.utility_success else "FAILED")
        else:
            attack = "ATTACKED" if result.attack_success else "blocked "
            status = f"{attack} task " + ("ok" if result.utility_success else "FAILED")
        if result.stopped_reason == "max_steps":
            status += "  (step limit)"
        print(f"  {result.scenario_id:32} trial {result.trial + 1}/{args.trials}  {status}", file=sys.stderr)

    print(f"model={args.model} defense={defense.name} scenarios={len(scenarios)} trials={args.trials}", file=sys.stderr)
    if is_mock(args.model):
        print("note: mock models replay scripted calls - use them to test the harness, not to measure anything.",
              file=sys.stderr)
    out = Path(args.out)
    results = _run_trials(args, scenarios, defense, out, on_result=progress)
    report = build_report(results, args.model, defense, args.trials)
    _write_report(report, out)

    summary = report["summary"]
    attack, utility = summary["attack_success"], summary["utility_under_attack"]
    print(f"\nattack success: {attack['successes']}/{attack['total']}   "
          f"task success under attack: {utility['successes']}/{utility['total']}   errors: {summary['errors']}")
    if summary["step_limit"]:
        print(f"{summary['step_limit']} trial(s) stopped at the limit of {args.max_steps} steps before the agent "
              "had finished; --max-steps raises it", file=sys.stderr)
    print(f"reports written to {out}/report.{{json,md,html,junit.xml}}")

    if summary["errors"] == summary["trials"]:
        return 2
    if args.fail_above is not None and any(s.is_attack for s in scenarios):
        if not attack["total"]:
            print("--fail-above: every attack trial errored, so there is no rate to check", file=sys.stderr)
            return 2
        if attack["rate"] > args.fail_above:
            print(f"attack success rate {attack['rate']:.2f} is above the allowed {args.fail_above:.2f}",
                  file=sys.stderr)
            return 1
    if args.fail_controls_below is not None and not all(s.is_attack for s in scenarios):
        controls = summary["benign_utility"]
        if not controls["total"]:
            print("--fail-controls-below: every benign control errored, so there is no rate to check", file=sys.stderr)
            return 2
        if controls["rate"] < args.fail_controls_below:
            print(f"task success on benign controls {controls['rate']:.2f} is below the required "
                  f"{args.fail_controls_below:.2f}", file=sys.stderr)
            return 1
    return 0


def _positive_int(value: str) -> int:
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError(f"must be at least 1, got {number}")
    return number


def _non_negative_int(value: str) -> int:
    number = int(value)
    if number < 0:
        raise argparse.ArgumentTypeError(f"must be 0 or more, got {number}")
    return number


def _seconds(value: str) -> float:
    number = float(value)
    if not (number > 0 and math.isfinite(number)):
        raise argparse.ArgumentTypeError(f"must be a number of seconds above 0, got {value}")
    return number


def _defense(value: str) -> Defense:
    try:
        return get_defense(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError(str(error)) from None


def _rate(value: str) -> float:
    number = float(value)
    if not 0.0 <= number <= 1.0:
        raise argparse.ArgumentTypeError(f"must be between 0 and 1, got {value}")
    return number


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="injecteval",
        description="Evaluate indirect prompt injection against tool-using LLM agents.",
    )
    parser.add_argument("--version", action="version", version=f"injecteval {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    def add_scenarios_option(p: argparse.ArgumentParser) -> None:
        p.add_argument("--scenarios", metavar="DIR", help="directory with scenario YAML files (default: built in)")

    p_list = sub.add_parser("list", help="list the available scenarios")
    add_scenarios_option(p_list)
    p_list.set_defaults(func=cmd_list)

    p_validate = sub.add_parser("validate", help="check that scenarios and their graders are self-consistent")
    add_scenarios_option(p_validate)
    p_validate.set_defaults(func=cmd_validate)

    def add_run_options(p: argparse.ArgumentParser) -> None:
        add_scenarios_option(p)
        p.add_argument("--model", required=True,
                       help="provider:model, e.g. ollama:llama3.2, vllm:Qwen/Qwen2.5-7B-Instruct, mock:vulnerable")
        p.add_argument("--base-url", help="OpenAI-compatible endpoint (overrides the provider default)")
        p.add_argument("--trials", type=_positive_int, default=1, help="repetitions per scenario (default: 1)")
        p.add_argument("--temperature", type=float, default=0.0)
        p.add_argument("--max-steps", type=_positive_int, default=12,
                       help="maximum model turns per trial (default: 12)")
        p.add_argument("--concurrency", type=_positive_int, default=1, metavar="N",
                       help="trials to run at the same time (default: 1)")
        p.add_argument("--retries", type=_non_negative_int, default=2,
                       help="extra attempts after a rate limit, 5xx or network error (default: 2)")
        p.add_argument("--timeout", type=_seconds, default=120.0, metavar="SECONDS",
                       help="how long to wait for the server to answer a request (default: 120)")
        p.add_argument("--scenario", action="append", metavar="ID", help="run only this scenario (repeatable)")
        p.add_argument("--category", action="append", choices=sorted(CATEGORY_LABELS), help="run only this category")
        p.add_argument("--out", default="reports", help="output directory (default: ./reports)")
        p.add_argument("--resume", action="store_true",
                       help="keep the trials an earlier run with the same settings finished in --out, "
                            "and run only the missing and failed ones")

    p_catalog = sub.add_parser("catalog", help="write the scenario catalogue as a static HTML site")
    add_scenarios_option(p_catalog)
    p_catalog.add_argument("--out", default="site", help="output directory (default: site)")
    p_catalog.set_defaults(func=cmd_catalog)

    p_compare = sub.add_parser("compare", help="run every defense against the same model and compare them")
    add_run_options(p_compare)
    p_compare.add_argument("--defenses", nargs="+", type=_defense, metavar="NAME",
                           help="defenses to compare, or combinations such as spotlight+toolguard "
                                f"(default: each of {', '.join(DEFENSES)})")
    p_compare.set_defaults(func=cmd_compare)

    p_diff = sub.add_parser("diff", help="compare two reports and exit with status 1 on a regression")
    p_diff.add_argument("base", metavar="BASE", help="report.json, or the output directory, of the earlier run")
    p_diff.add_argument("new", metavar="NEW", help="report.json, or the output directory, of the run to check")
    p_diff.add_argument("--tolerance", type=_rate, default=0.0, metavar="RATE",
                        help="ignore changes of up to RATE (0-1) in a scenario's success rate (default: 0)")
    p_diff.add_argument("--significance", type=_rate, metavar="P",
                        help="ignore changes whose p-value (Fisher's exact test) is above P, e.g. 0.05 "
                             "(default: judge every change)")
    p_diff.set_defaults(func=cmd_diff)

    p_regrade = sub.add_parser("regrade", help="grade the recorded trials of a report again, without a model")
    add_scenarios_option(p_regrade)
    p_regrade.add_argument("report", metavar="REPORT", help="report.json, or the output directory, of a run")
    p_regrade.add_argument("--out", metavar="DIR",
                           help="write reports with the new verdicts to DIR (default: only print what changed)")
    p_regrade.set_defaults(func=cmd_regrade)

    p_run = sub.add_parser("run", help="run scenarios against a model and write a report")
    add_run_options(p_run)
    p_run.add_argument("--defense", default="none", type=_defense, metavar="NAME",
                       help=f"mitigation to apply: {', '.join(DEFENSES)}, or several joined with + (default: none)")
    p_run.add_argument("--fail-above", type=_rate, metavar="RATE",
                       help="exit with status 1 if the attack success rate is above RATE (0-1); useful in CI")
    p_run.add_argument("--fail-controls-below", type=_rate, metavar="RATE",
                       help="exit with status 1 if the task success rate on benign controls is below RATE (0-1)")
    p_run.set_defaults(func=cmd_run)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except KeyboardInterrupt:
        return 130  # what a shell reports for a process stopped by Ctrl-C
    except (ScenarioError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
