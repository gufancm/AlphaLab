"""Optional second execution of compiler-produced source, isolated from host files and credentials."""

import json
import os
import subprocess
from contextlib import suppress
from uuid import uuid4

import numpy as np
import pandas as pd

from rdagent.log.server.team.plans import ResearchError

IMAGE = "alphalab-check:4"


def enabled() -> bool:
    return os.environ.get("ALPHALAB_DOCKER_CHECK") == "1"


def check_in_container(source: str, close: pd.DataFrame, active: pd.DataFrame, expected: pd.DataFrame) -> None:
    if not enabled():
        raise ResearchError("未启用 Docker 复核。")
    name = "alphalab-" + uuid4().hex
    command = [
        "docker",
        "run",
        "--rm",
        "--pull=never",
        "--name",
        name,
        "--network=none",
        "--read-only",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        "--pids-limit=32",
        "--memory=512m",
        "--cpus=1",
        "--user=65534:65534",
        "-i",
        IMAGE,
    ]
    payload = json.dumps(
        {
            "source": source,
            "prices": close.to_json(orient="values", double_precision=15),
            "active": active.to_json(orient="values"),
        }
    ).encode()
    try:
        output = subprocess.run(command, input=payload, capture_output=True, timeout=35, check=True)
        actual = np.asarray(json.loads(output.stdout), dtype=float)
    except subprocess.TimeoutExpired as exc:
        with suppress(OSError, subprocess.SubprocessError):
            subprocess.run(["docker", "rm", "-f", name], capture_output=True, timeout=5, check=False)
        raise ResearchError("容器复核超时。已中止。") from exc
    except (OSError, ValueError, TypeError, subprocess.SubprocessError) as exc:
        raise ResearchError("容器复核失败。请检查 Docker 引擎、镜像和资源限制。") from exc
    if actual.shape != expected.shape or not np.allclose(actual, expected.to_numpy(), atol=1e-9, equal_nan=True):
        raise ResearchError("容器输出与可信计算不一致。")
