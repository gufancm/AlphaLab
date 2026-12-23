"""Local API for rule-driven studies. Data downloads require an explicit JSON POST."""

import json
import re
import threading
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import requests
from flask import Blueprint, Response, current_app, jsonify, request
from pydantic import ValidationError

from rdagent.log.server.lab_market import atomic_write, load_close, refresh
from rdagent.log.server.lab_workflow import Plan, run_study

lab = Blueprint("lab", __name__, url_prefix="/studio/lab")
ROOT = Path(__file__).resolve().parents[3] / "git_ignore_folder" / "alphalab"
REFRESH_LOCK = threading.Lock()


def lab_root() -> Path:
    return Path(current_app.config.get("ALPHALAB_ROOT", ROOT))


def current_snapshot(universe: str) -> dict | None:
    if universe not in ("csi300", "sample16"):
        return None
    path = lab_root() / f"{universe}.json"
    return json.loads(path.read_bytes()) if path.is_file() else None


def _read_report(run_id: str) -> dict | None:
    if not re.fullmatch("[a-f0-9]{32}", run_id):
        return None
    path = lab_root() / "runs" / f"{run_id}.json"
    return json.loads(path.read_bytes()) if path.is_file() else None


@lab.get("")
def overview() -> Response:
    recent = sorted((lab_root() / "runs").glob("*.json"), key=lambda p: p.stat().st_mtime_ns, reverse=True)
    runs = []
    for path in recent[:20]:
        report = _read_report(path.stem)
        if report:
            runs.append({key: report[key] for key in ("id", "created", "plan", "verdict")})
    return jsonify(snapshots=[s for u in ("csi300", "sample16") if (s := current_snapshot(u))], runs=runs)


@lab.post("/refresh")
def refresh_prices() -> tuple[Response, int] | Response:
    if request.get_json(silent=True) != {"confirm": True}:
        return jsonify(error="需要明确请求同步行情。"), 400
    if not REFRESH_LOCK.acquire(blocking=False):
        return jsonify(error="正在同步行情。"), 409
    try:
        return jsonify(refresh(lab_root()))
    except requests.RequestException:
        return jsonify(error="行情源暂时不可用。保留原快照。"), 424
    except ValueError as exc:
        return jsonify(error=str(exc)), 422
    finally:
        REFRESH_LOCK.release()


@lab.get("/runs/<run_id>")
def read_report(run_id: str) -> Response | tuple[Response, int]:
    report = _read_report(run_id)
    if not report:
        return jsonify(error="没有找到研究报告。"), 404
    return jsonify(report)


@lab.post("/runs")
def create_report() -> tuple[Response, int]:
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return jsonify(error="研究参数必须为 JSON 对象。"), 400
    if "replay" in body:
        if set(body) != {"replay"} or not isinstance(body["replay"], str):
            return jsonify(error="复跑只接受原报告编号。"), 400
        original = _read_report(body["replay"])
        if not original:
            return jsonify(error="没有找到原报告。"), 404
        snapshot = original["snapshot"]
        plan = Plan.model_validate(original["plan"])
    else:
        snapshot = current_snapshot(body.pop("universe", ""))
        if not snapshot or body.get("snapshot") != snapshot["id"]:
            return jsonify(error="快照不存在或已变化。请刷新页面。"), 409
        try:
            plan = Plan.model_validate({key: value for key, value in body.items() if key != "snapshot"})
        except ValidationError:
            return jsonify(error="请使用支持的因子、回看期和评价周期。"), 400
    try:
        close = load_close(lab_root(), snapshot["id"])
    except (ValueError, FileNotFoundError):
        return jsonify(error="原行情快照缺失或校验失败。无法复现。"), 409
    result = run_study(plan, close)
    run_id = uuid4().hex
    result.update(
        id=run_id, created=datetime.now(UTC).isoformat(timespec="seconds"), snapshot=snapshot, replay=body.get("replay")
    )
    atomic_write(lab_root() / "runs" / f"{run_id}.json", json.dumps(result, allow_nan=False).encode())
    return jsonify(result), 201
