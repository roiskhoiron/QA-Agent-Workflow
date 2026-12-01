"""Acceptance criterion 9: every code name in docs/glossary.md exists in src/agent (and vice versa for
the core domain classes). Reads files, so it lives outside the no-I/O fixture via an explicit opt-out."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
DOMAIN_CLASSES = re.compile(r"^class ([A-Z][A-Za-z]+)\b", re.M)


@pytest.fixture(autouse=True)
def _no_io() -> None:  # overrides the conftest fixture: this test reads docs and sources
    return None


def code_names(glossary: str) -> set[str]:
    names: set[str] = set()
    for line in glossary.splitlines():
        if not line.startswith("| `"):
            continue
        first = line.split("|")[1]
        names |= {n for n in re.findall(r"`([A-Za-z_][A-Za-z0-9_.()]*)`", first) if n[0].isupper()}
    return {n.split("(")[0].split(".")[0] for n in names}


def test_every_glossary_code_name_exists_in_src() -> None:
    glossary = (REPO / "docs/glossary.md").read_text(encoding="utf-8")
    src = "\n".join(p.read_text(encoding="utf-8") for p in (REPO / "src/agent").rglob("*.py"))
    missing = sorted(n for n in code_names(glossary) if not re.search(rf"\b{n}\b", src))
    assert missing == []


def test_every_domain_class_is_in_the_glossary() -> None:
    glossary = (REPO / "docs/glossary.md").read_text(encoding="utf-8")
    domain = "\n".join(p.read_text(encoding="utf-8") for p in (REPO / "src/agent").glob("*/domain/*.py"))
    internal = {"RunInvariantError", "GateError", "HandoffError", "TicketError", "FlowState", "GateStatus"}
    undocumented = sorted(
        c for c in set(DOMAIN_CLASSES.findall(domain)) - internal if f"`{c}`" not in glossary
    )
    assert undocumented == []
