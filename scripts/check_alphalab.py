"""Run the AlphaLab quality gates from the repository root on Windows or Linux."""

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TARGETS = (
    *(path.relative_to(ROOT).as_posix() for path in sorted((ROOT / "rdagent/log/server/screener").glob("*.py"))),
    "test/log/server/test_screener.py",
    "test/log/server/test_pilot.py",
    *(path.relative_to(ROOT).as_posix() for path in sorted((ROOT / "rdagent/log/server/pilot").glob("*.py"))),
    "scripts/loop-sandbox/runner.py",
    *(path.relative_to(ROOT).as_posix() for path in sorted((ROOT / "rdagent/log/server/loop").glob("*.py"))),
    "rdagent/log/server/horizon_api.py",
    "rdagent/log/server/horizons.py",
    "test/log/server/test_horizons.py",
    "scripts/check_alphalab.py",
    "rdagent/log/server/lab_api.py",
    "rdagent/log/server/lab_workflow.py",
    "rdagent/log/server/lab_qlib.py",
    "rdagent/log/server/lab_market.py",
    "test/log/server/test_lab.py",
    "test/log/server/test_loop.py",
    "test/log/server/test_team.py",
    *(path.relative_to(ROOT).as_posix() for path in sorted((ROOT / "rdagent/log/server/team").glob("*.py"))),
)


def check_python() -> None:
    """Read source with Python so Ruff and pytest see the same UTF-8 content."""
    for filename in TARGETS:
        source = (ROOT / filename).read_bytes()
        for args in (
            ["format", "--check"],
            ["check", "--select", "E,F,W,I,B,UP,SIM,RUF,ANN"],
        ):
            subprocess.run(
                [
                    str(Path(sys.executable).with_name("ruff.exe" if os.name == "nt" else "ruff")),
                    *args,
                    "--isolated",
                    "--target-version",
                    "py311",
                    "--line-length",
                    "120",
                    "--stdin-filename",
                    filename,
                    "-",
                ],
                input=source,
                cwd=ROOT,
                check=True,
            )


def main() -> None:
    check_python()
    cache = ROOT / ".cache"
    cache.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=cache) as temp:
        env = dict(os.environ, TMP=temp, TEMP=temp, TMPDIR=temp, PYTHONUTF8="1", LITELLM_LOCAL_MODEL_COST_MAP="True")
        subprocess.run(
            [
                sys.executable,
                "-m",
                "pytest",
                "-q",
                "--tb=short",
                "test/log/server/test_screener.py",
                "test/log/server/test_pilot.py",
                "test/log/server/test_loop.py",
                "test/log/server/test_team.py",
                "test/log/server/test_lab.py",
                "test/log/server/test_horizons.py",
                "test/log/server/test_studio.py",
            ],
            env=env,
            cwd=ROOT,
            check=True,
        )
    npm = shutil.which("npm.cmd" if os.name == "nt" else "npm")
    if not npm:
        raise SystemExit("npm is required for Studio checks")
    for task in (["test"], ["run", "build"]):
        subprocess.run([npm, *task], cwd=ROOT / "studio", check=True)


if __name__ == "__main__":
    main()
