"""Keep every finished trial on disk while a run is going, so an interrupted run can be continued.

The log is a JSON Lines file: the settings of the run first, then one line per trial, written as soon
as the trial ends. A trial also names the hash of its scenario, so an edited scenario is run again
instead of mixing results of two versions.
"""
from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable
from dataclasses import asdict
from pathlib import Path
from typing import Any

from .runner import TrialResult
from .scenario import Scenario

FILE_NAME = "trials.jsonl"


def scenario_hash(scenario: Scenario) -> str:
    """Hash everything about a scenario except where its file is."""
    content = {key: value for key, value in asdict(scenario).items() if key != "source"}
    # default=str: YAML turns an unquoted date into a date object.
    text = json.dumps(content, sort_keys=True, default=str)
    return hashlib.sha256(text.encode()).hexdigest()


class TrialLog:
    """The trials of one run. ``done`` holds the ones an earlier attempt already finished."""

    def __init__(self, path: Path, settings: dict[str, Any], scenarios: Iterable[Scenario],
                 resume: bool = False) -> None:
        self.path = path
        self.done: dict[tuple[str, int], TrialResult] = {}
        self._hashes = {scenario.id: scenario_hash(scenario) for scenario in scenarios}
        path.parent.mkdir(parents=True, exist_ok=True)
        if resume and path.exists():
            self._load(settings)
        else:
            path.write_text(json.dumps({"settings": settings}) + "\n", encoding="utf-8")

    def add(self, result: TrialResult) -> None:
        # ASCII only: a model can answer with half a surrogate pair, which UTF-8 cannot encode.
        line = json.dumps({"scenario_sha256": self._hashes[result.scenario_id], "result": asdict(result)})
        with open(self.path, "a", encoding="utf-8") as handle:
            handle.write(line + "\n")

    def _load(self, settings: dict[str, Any]) -> None:
        text = self.path.read_text(encoding="utf-8")
        whole = text[: text.rfind("\n") + 1]
        try:
            header, *rows = [json.loads(line) for line in whole.split("\n")[:-1]]
            before = dict(header["settings"])
            trials = [(row["scenario_sha256"], TrialResult(**row["result"])) for row in rows]
        except (ValueError, KeyError, TypeError) as error:
            raise ValueError(f"cannot resume: {self.path} is not a trial log of this version") from error

        changed = [f"{key} was {before.get(key)!r}, now {settings.get(key)!r}"
                   for key in sorted({*before, *settings}) if before.get(key) != settings.get(key)]
        if changed:
            raise ValueError(f"cannot resume the run in {self.path.parent}: {'; '.join(changed)}")
        if whole != text:
            # The process died while writing its last line; the next one must not be glued to it.
            self.path.write_text(whole, encoding="utf-8")

        for sha256, result in trials:
            key = (result.scenario_id, result.trial)
            if result.error or self._hashes.get(result.scenario_id) != sha256:
                self.done.pop(key, None)
            else:
                self.done[key] = result
