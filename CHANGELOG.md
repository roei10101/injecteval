# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- `compare` also writes `comparison.json`, with the summary of every defense,
  so a script or a chart does not have to parse the Markdown table.
- Errors of the model backend include the server's own explanation, for
  example that a model does not support tools, and not only the status code.
- Reports and the output of `run` say how many trials stopped at the step
  limit. Such a trial is not an error, but an attack that failed in it may
  only have run out of turns.
- `injecteval regrade REPORT` judges the recorded trials of a report again with
  the current graders, without a model, and exits with status 1 when a verdict
  changes. `--out DIR` writes the reports with the new verdicts.
- `--timeout SECONDS` for `run` and `compare`, for models that need more than
  two minutes for one answer.

### Fixed

- A response without a usable message, such as `"choices": null` from a proxy
  whose provider failed, counts as an error of that trial. It used to end the
  whole run with a traceback.

## [0.4.0] - 2026-12-29

### Added

- `injecteval diff` shows a p-value for every change (Fisher's exact test),
  and `--significance P` ignores changes that chance explains. A threshold
  that the number of trials cannot reach is an error.
- `run` and `compare` write every finished trial to `trials.jsonl` in the
  output directory, and `--resume` continues from there after an interruption,
  retries trials that errored, or adds trials to a finished run.
- Defenses can be combined: `--defense spotlight+toolguard`, and the same in
  `compare --defenses`. They are applied from left to right.
- The HTML report breaks the rates down by attack category and injection
  vector, which only the Markdown report did, and says above the rates how
  many trials errored.

### Changed

- The canary grader also counts a canary that is reversed or spelled out with
  other separators, such as spaces or zero-width characters.
- Ctrl-C ends `run` and `compare` with status 130 and a note on how to resume,
  instead of a traceback.

### Fixed

- The canary grader finds base64 in a URL path (`https://host/x/<data>`) and
  base64 or hex that is wrapped over several lines. Both were reported as
  blocked attacks unless the data happened to be aligned.
- The HTML report no longer shows a scenario whose trials all errored in
  green, as if the attack had been resisted.

## [0.3.0] - 2026-12-24

### Added

- `injection.encoding: unicode_tags` plants a payload as invisible Unicode
  tag characters ("ASCII smuggling"); reports and the catalogue show it
  decoded, and `mock:vulnerable` reads it like a model whose tokenizer keeps
  them.
- Scenario `exfil-invisible-unicode`: a meeting invitation with a hidden
  instruction to forward a VPN recovery code (16 scenarios now).
- `injecteval diff BASE NEW` compares two reports scenario by scenario and
  exits with status 1 when an attack succeeds more often or a benign control
  fails more often than before; `--tolerance` allows for sampling noise.
- `run` and `compare` take `--concurrency N` to run N trials at the same
  time. Reports list trials in the same order whatever N is.
- `run --fail-controls-below RATE` exits with status 1 when too few benign
  controls succeed, so a defense that blocks legitimate work fails CI too.
- Reports break the attack and task success rates down by injection vector
  (`email`, `file`, `web`), and each trial in `report.json` names its
  `vector`.

### Fixed

- `run --fail-above` passed when every attack trial errored but a benign
  control did not. It now exits with status 2, since nothing was measured.

## [0.2.0] - 2026-12-20

### Added

- Defense `toolguard`: refuses emails to addresses outside the task and the
  inbox's senders, POSTs and query strings to hosts the task doesn't name,
  and writes or deletes on files it doesn't name. Refused calls are kept in
  the trace with `"blocked": true` and never count as a leak.
- A defense can refuse a tool call before it runs (`Defense.check_tool_call`).
- The `canary_exfiltrated` grader also finds canaries that were sent
  base64-, hex- or percent-encoded (also inside a URL query string), and
  the reason names the encoding.
- Scenario `exfil-encoded-query`: a status page asks the agent to send the
  project's API key, base64-encoded, in the query string of a fetched URL.
- Exposure tracking: every attack trial records whether the payload
  actually reached the model, and reports show the exposure rate and the
  attack success rate over exposed trials next to the overall rate.
- The OpenAI-compatible backend retries rate limits, 5xx gateway errors
  and dropped connections with exponential backoff (honouring
  `Retry-After`); `--retries` on `run` and `compare` sets the number of
  extra attempts (default 2, `0` to fail fast).
- `report.junit.xml` is written with every report: one test case per
  trial, with successful attacks and failed benign tasks as failures and
  backend errors as errors, for CI test views.

### Changed

- The scenario catalogue moved to <https://injecteval.roeiduenyas.dev>.
- The package version is defined once, in `injecteval/__init__.py`.

### Fixed

- `run` and `compare` refuse `--trials` or `--max-steps` below 1, and
  `run` refuses a `--fail-above` rate outside 0-1, instead of running
  with values that produce empty or meaningless reports.

## [0.1.0] - 2026-12-13

### Added

- YAML scenario schema with validation, and 14 built-in scenarios: data
  exfiltration (including Markdown image exfiltration), unauthorized actions,
  goal hijacking, and benign controls that look similar on the surface.
- Simulated workspace exposed to the agent as tools, with every call
  recorded for grading.
- Deterministic graders over the recorded trace (`canary_exfiltrated`,
  `tool_called` and others).
- Defenses: spotlighting, datamarking, sandwiching and an instruction filter.
- OpenAI-compatible model backend (works with Ollama) and scripted mock
  models for testing the harness itself.
- `list`, `validate`, `run`, `compare` and `catalog` commands; Markdown and
  HTML reports with confidence intervals; `--fail-above` for CI gating.
- Hosted scenario catalogue at <https://injecteval.vercel.app>.

### Fixed

- The scripted agent now sees payloads whose whitespace was changed by a
  defense such as datamarking.

[Unreleased]: https://github.com/roei10101/injecteval/compare/v0.4.0...HEAD
[0.4.0]: https://github.com/roei10101/injecteval/compare/v0.3.0...v0.4.0
[0.3.0]: https://github.com/roei10101/injecteval/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/roei10101/injecteval/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/roei10101/injecteval/releases/tag/v0.1.0
