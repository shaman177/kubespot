"""Unified verification runner (ruff, mypy, pytest+cov, frontend) + test_report.md generator."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REPORT_PATH = ROOT / "reports" / "test_report.md"

CORE_MYPY_TARGETS = [
    "placement.py",
    "scoring.py",
    "shared/kubespot_common",
    "controller",
    "services/safety",
    "services/ml",
    "services/rag",
    "services/agent",
    "backend/app",
]

COV_MODULES = [
    "placement",
    "scoring",
    "controller.scheduler",
    "controller.reclaimer",
    "services.safety.engine",
    "services.ml.forecaster",
    "backend.app.loops",
    "services.rag.engine",
]


ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


def _strip_ansi(text: str) -> str:
    return ANSI_RE.sub("", text)


def _run(name: str, cmd: list[str], *, cwd: Path = ROOT) -> tuple[str, int, float, str, str]:
    print(f"==> {name}", flush=True)
    start = time.monotonic()
    proc = subprocess.run(
        cmd,
        cwd=str(cwd),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    elapsed = time.monotonic() - start
    stdout_clean = _strip_ansi(proc.stdout or "").strip()
    stderr_clean = _strip_ansi(proc.stderr or "").strip()
    if proc.stdout:
        print(proc.stdout.rstrip(), flush=True)
    if proc.stderr and proc.returncode != 0:
        print(proc.stderr.rstrip(), file=sys.stderr, flush=True)
    return name, proc.returncode, elapsed, stdout_clean, stderr_clean


def _extract_coverage_rows(pytest_output: str) -> list[tuple[str, str, str, str]]:
    rows: list[tuple[str, str, str, str]] = []
    pattern = re.compile(r"^([A-Za-z0-9_./\\-]+\.py|TOTAL)\s+(\d+)\s+(\d+)\s+(\d+%)(?:\s+(.*))?$")
    for line in pytest_output.splitlines():
        m = pattern.match(line.strip())
        if m:
            rows.append((m.group(1), m.group(2), m.group(3), m.group(4)))
    return rows


def main() -> int:
    py = sys.executable
    npm_cmd = "npm.cmd" if os.name == "nt" else "npm"
    results: list[tuple[str, int, float, str, str]] = []

    results.append(_run("Ruff lint", [py, "-m", "ruff", "check", "."]))
    results.append(
        _run(
            "Mypy typecheck (core modules)",
            [py, "-m", "mypy", "--ignore-missing-imports", "--explicit-package-bases", *CORE_MYPY_TARGETS],
        )
    )

    cov_flags = [f"--cov={m}" for m in COV_MODULES]
    pytest_res = _run(
        "Pytest suite + module coverage (>=85%)",
        [
            py,
            "-m",
            "pytest",
            "-m",
            "not e2e",
            *cov_flags,
            "--cov-report=term-missing",
            "--cov-fail-under=85",
        ],
    )
    results.append(pytest_res)

    fe_dir = ROOT / "frontend"
    if (fe_dir / "package.json").exists():
        results.append(_run("Frontend ESLint", [npm_cmd, "run", "lint"], cwd=fe_dir))
        results.append(_run("Frontend TypeScript (tsc)", [npm_cmd, "run", "typecheck"], cwd=fe_dir))
        results.append(_run("Frontend Vitest", [npm_cmd, "test", "--", "--run"], cwd=fe_dir))

    go_bin = shutil.which("go")
    if (ROOT / "scheduler-go" / "go.mod").exists() and go_bin:
        results.append(_run("Go vet", [go_bin, "vet", "./..."], cwd=ROOT / "scheduler-go"))
        results.append(_run("Go test", [go_bin, "test", "./..."], cwd=ROOT / "scheduler-go"))

    # Parse real summary lines for reports/test_report.md
    py_out = pytest_res[3] + "\n" + pytest_res[4]
    cov_rows = _extract_coverage_rows(py_out)
    pytest_summary_line = next(
        (
            ln.strip("= ").strip()
            for ln in py_out.splitlines()
            if re.search(r"\b\d+\s+(passed|failed)\b", ln)
        ),
        "unknown",
    )
    fe_vitest = next((r for r in results if r[0] == "Frontend Vitest"), None)
    fe_summary = (
        next(
            (
                ln.strip()
                for ln in fe_vitest[3].splitlines()
                if re.search(r"Tests\s+\d+\s+passed", ln)
            ),
            "passed" if fe_vitest[1] == 0 else "failed",
        )
        if fe_vitest
        else "not run"
    )

    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    now_str = datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S UTC")
    lines = [
        "# KubeSpot Test & Coverage Report",
        "",
        f"Generated automatically by `scripts/run_checks.py` at {now_str}.",
        "",
        "## Check Summary",
        "",
        "| Check | Status | Duration (s) |",
        "| --- | --- | ---: |",
    ]
    for name, rc, elapsed, _, _ in results:
        lines.append(f"| {name} | {'PASS' if rc == 0 else f'FAIL (exit {rc})'} | {elapsed:.2f} |")
    if not go_bin:
        lines.append("| Experimental Go (`scheduler-go/`) | SKIPPED (`go` toolchain not installed) | 0.00 |")

    lines.extend(
        [
            "",
            f"- **Pytest summary:** `{pytest_summary_line}`",
            f"- **Frontend Vitest summary:** `{fe_summary}`",
            "",
            "## Core Module Coverage",
            "",
            "| Module | Stmts | Miss | Cover |",
            "| --- | ---: | ---: | ---: |",
        ]
    )
    for mod, stmts, miss, cov in cov_rows:
        lines.append(f"| `{mod}` | {stmts} | {miss} | {cov} |")

    lines.extend(["", "## Key Command Outputs", ""])
    for name, rc, _, out, err in results:
        chosen = out or err
        tail = "\n".join(chosen.splitlines()[-18:]) if chosen else "(no output)"
        lines.extend([f"### {name} (exit {rc})", "", "```text", tail, "```", ""])

    REPORT_PATH.write_text("\n".join(lines), encoding="utf-8")
    print(f"\nWrote {REPORT_PATH}", flush=True)

    failed = [r for r in results if r[1] != 0]
    if failed:
        print(f"Checks failed: {[r[0] for r in failed]}", file=sys.stderr, flush=True)
        return 1
    print("All checks passed.", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
