"""Local-only calculations for the AlphaLab horizon view. No model or file execution."""

from flask import Blueprint, Response, jsonify, request

from rdagent.log.server.horizons import evaluate, example_panel, read_panel

diagnostics = Blueprint("diagnostics", __name__, url_prefix="/studio/horizons")
MAX_BYTES = 4 * 1024 * 1024


@diagnostics.get("/example.csv")
def example_csv() -> Response:
    return Response(
        example_panel().to_csv(index=False, float_format="%.12g"),
        mimetype="text/csv",
        headers={"Content-Disposition": "attachment; filename=alphalab-example.csv"},
    )


@diagnostics.get("")
def example() -> Response:
    return jsonify(source="synthetic", **evaluate(example_panel()))


@diagnostics.post("")
def analyze_csv() -> tuple[Response, int] | Response:
    request.max_content_length = MAX_BYTES + 65536
    request.max_form_parts = 2
    if not request.content_length:
        return jsonify(error="请上传 CSV 文件。"), 400
    if request.content_length > request.max_content_length:
        return jsonify(error="请上传不超过 4 MB 的 CSV 文件。"), 413
    upload = request.files.get("file")
    if upload is None:
        return jsonify(error="请上传 CSV 文件。"), 400
    content = upload.stream.read(MAX_BYTES + 1)
    if len(content) > MAX_BYTES:
        return jsonify(error="CSV 文件不能超过 4 MB。"), 413
    try:
        frame = read_panel(content)
    except ValueError as exc:
        return jsonify(error=str(exc)), 400
    return jsonify(source="csv", **evaluate(frame))
