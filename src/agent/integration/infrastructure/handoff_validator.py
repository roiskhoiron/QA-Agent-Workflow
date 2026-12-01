"""HandoffValidatorPort over the existing `bin/qa-check.py` (rules stay in one place).

A staged document (dry-run) is checked together with the real files of its folder, so relative evidence
paths such as `img/TC1-01.png` resolve as they would after the write is applied."""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

CHECKS = {
    "validasi": ["validasi"],
    "report": ["report"],
    "report --final": ["report", "--final"],
    "bug": ["bug"],
    "signoff": ["signoff"],
}


class QaCheckValidator:
    def __init__(self, spec_root: Path, workspace: Path) -> None:
        self.script = spec_root / "bin" / "qa-check.py"
        self.workspace = workspace.resolve()
        self.staging = self.workspace / ".agent" / "staged"

    def problems(self, run_id: str, location: str, check: str) -> tuple[str, ...]:
        doc = Path(location)
        if not doc.is_file() or doc.stat().st_size == 0:
            return (f"{location} is missing or empty",)
        if check == "exists":
            return ()
        if check not in CHECKS:
            return (f"unknown check {check!r}",)
        with tempfile.TemporaryDirectory(prefix="qa-check-") as tmp:
            target = self._materialize(doc, Path(tmp))
            done = subprocess.run(  # fixed interpreter + script, no shell
                [sys.executable, "-I", str(self.script), *CHECKS[check][:1], str(target), *CHECKS[check][1:]],
                capture_output=True,
                text=True,
                timeout=60,
                check=False,
            )
        if done.returncode == 0:
            return ()
        lines = (done.stdout + done.stderr).splitlines()
        found = [
            ln.split(": ", 1)[-1]
            for ln in lines
            if ln.strip() and "peringatan:" not in ln and not ln.endswith(": ok")
        ]
        return tuple(found) or (f"qa-check exit {done.returncode}",)

    def _materialize(self, doc: Path, tmp: Path) -> Path:
        resolved = doc.resolve()
        if not resolved.is_relative_to(self.staging):
            return resolved
        rel_dir = resolved.parent.relative_to(self.staging)
        real_dir, staged_dir = self.workspace / rel_dir, resolved.parent
        out = tmp / "doc"
        if real_dir.is_dir():
            shutil.copytree(real_dir, out)
        shutil.copytree(staged_dir, out, dirs_exist_ok=True)
        return out / resolved.name
