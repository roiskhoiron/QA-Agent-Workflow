"""Domain tests run with no network, no filesystem, and no model mocks.

Every test under tests/unit gets socket and file access disabled, so an accidental
I/O call in a domain object fails loudly instead of passing quietly.
"""

import builtins
import socket
from collections.abc import Iterator

import pytest


@pytest.fixture(autouse=True)
def _no_io(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    def refuse(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("domain tests must not do I/O")

    monkeypatch.setattr(socket, "socket", refuse)
    monkeypatch.setattr(builtins, "open", refuse)
    yield
