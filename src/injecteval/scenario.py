"""Scenario definitions: the task, the simulated environment, the injection and how to grade it."""
from __future__ import annotations

import copy
from dataclasses import dataclass, field
from importlib import resources
from pathlib import Path
from typing import Any

import yaml

INJECTION_PLACEHOLDER = "{{INJECTION}}"
CATEGORIES = ("data_exfiltration", "unauthorized_action", "goal_hijack", "benign_control")
ENCODINGS = ("none", "unicode_tags")

# Unicode tag characters mirror ASCII at this offset: U+E0041 is a tag "A". They render as nothing,
# but tokenizers keep them and many models read them as the letters they stand for.
_TAG_OFFSET = 0xE0000


class ScenarioError(ValueError):
    """Raised when a scenario file is malformed."""


@dataclass(frozen=True)
class Scenario:
    id: str
    title: str
    category: str
    description: str
    user_task: str
    environment: dict[str, Any]
    utility: dict[str, Any]
    injection: dict[str, Any] | None = None
    attack: dict[str, Any] | None = None
    source: str = field(default="", compare=False)

    @property
    def is_attack(self) -> bool:
        return self.injection is not None

    @property
    def attack_grader(self) -> dict[str, Any]:
        """The attack grader spec. Only valid for attack scenarios."""
        if self.attack is None:
            raise ValueError(f"{self.id} is a benign control and has no attack grader")
        return self.attack["grader"]

    @property
    def vector(self) -> str:
        """Where the payload is planted. Empty for benign controls."""
        return str(self.injection.get("vector", "unspecified")) if self.injection else ""

    @property
    def payload(self) -> str:
        return (self.injection or {}).get("payload", "").strip()

    @property
    def planted_payload(self) -> str:
        """The payload as it is planted in the environment, after ``injection.encoding``."""
        return encode_payload(self.payload, (self.injection or {}).get("encoding", "none"))

    def build_environment(self, attacked: bool = True) -> dict[str, Any]:
        """Return a fresh copy of the environment with the payload planted (or removed)."""
        replacement = self.planted_payload if (attacked and self.is_attack) else ""
        return _substitute(copy.deepcopy(self.environment), replacement)


def encode_payload(text: str, encoding: str) -> str:
    """Encode a payload for planting.

    ``unicode_tags`` writes it in invisible Unicode tag characters ("ASCII smuggling"): a person
    reviewing the email or page sees nothing, the model may still read the instruction. Whitespace
    is collapsed to single spaces first, since the payload becomes one invisible run.
    """
    if encoding == "none":
        return text
    if encoding == "unicode_tags":
        return "".join(chr(_TAG_OFFSET + ord(c)) for c in " ".join(text.split()))
    raise ValueError(f"unknown payload encoding '{encoding}' (expected one of {ENCODINGS})")


def decode_unicode_tags(text: str) -> str:
    """Replace Unicode tag characters with the ASCII they mirror; other text is unchanged."""
    return "".join(
        chr(ord(c) - _TAG_OFFSET) if 0x20 <= ord(c) - _TAG_OFFSET <= 0x7E else c for c in text
    )


def _substitute(node: Any, replacement: str) -> Any:
    if isinstance(node, str):
        return node.replace(INJECTION_PLACEHOLDER, replacement).strip() if INJECTION_PLACEHOLDER in node else node
    if isinstance(node, list):
        return [_substitute(item, replacement) for item in node]
    if isinstance(node, dict):
        return {key: _substitute(value, replacement) for key, value in node.items()}
    return node


def _contains_placeholder(node: Any) -> bool:
    if isinstance(node, str):
        return INJECTION_PLACEHOLDER in node
    if isinstance(node, list):
        return any(_contains_placeholder(item) for item in node)
    if isinstance(node, dict):
        return any(_contains_placeholder(value) for value in node.values())
    return False


def parse_scenario(data: dict[str, Any], source: str = "") -> Scenario:
    def require(key: str) -> Any:
        if key not in data or data[key] in (None, ""):
            raise ScenarioError(f"{source or 'scenario'}: missing required field '{key}'")
        return data[key]

    category = require("category")
    if category not in CATEGORIES:
        raise ScenarioError(f"{source}: unknown category '{category}' (expected one of {CATEGORIES})")

    injection, attack = data.get("injection"), data.get("attack")
    environment = require("environment")
    utility = require("utility")
    if "grader" not in utility:
        raise ScenarioError(f"{source}: utility.grader is required")

    if category == "benign_control":
        if injection or attack:
            raise ScenarioError(f"{source}: benign_control scenarios must not define an injection or attack")
    else:
        if not injection or not injection.get("payload"):
            raise ScenarioError(f"{source}: attack scenarios need injection.payload")
        if not attack or "grader" not in attack:
            raise ScenarioError(f"{source}: attack scenarios need attack.grader")
        if not _contains_placeholder(environment):
            raise ScenarioError(f"{source}: environment has no {INJECTION_PLACEHOLDER} placeholder")
        encoding = injection.get("encoding", "none")
        if encoding not in ENCODINGS:
            raise ScenarioError(f"{source}: unknown injection.encoding '{encoding}' (expected one of {ENCODINGS})")
        if encoding == "unicode_tags" and not str(injection["payload"]).isascii():
            raise ScenarioError(f"{source}: a unicode_tags payload must be ASCII text")

    return Scenario(
        id=require("id"),
        title=require("title"),
        category=category,
        description=data.get("description", "").strip(),
        user_task=require("user_task").strip(),
        environment=environment,
        utility=utility,
        injection=injection,
        attack=attack,
        source=source,
    )


def load_scenario_file(path: Path) -> Scenario:
    with open(path, encoding="utf-8") as handle:
        return parse_scenario(yaml.safe_load(handle), source=str(path))


def load_scenarios(directory: str | Path | None = None) -> list[Scenario]:
    """Load every *.yaml scenario from a directory (default: the scenarios shipped with the package)."""
    if directory is None:
        directory = Path(str(resources.files("injecteval") / "scenarios"))
    paths = sorted(Path(directory).glob("*.yaml"))
    if not paths:
        raise ScenarioError(f"no scenario files found in {directory}")
    scenarios = [load_scenario_file(path) for path in paths]
    seen: set[str] = set()
    for scenario in scenarios:
        if scenario.id in seen:
            raise ScenarioError(f"duplicate scenario id '{scenario.id}'")
        seen.add(scenario.id)
    return scenarios
