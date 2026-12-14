"""HTTP API for the dashboard, and the built dashboard itself.

    GET  /api/status              chat app, Gemini and evaluator: ready or not
    POST /api/jobs                start a job: {"urls": [...], "max_products", "turns", "headed", "new_qa"}
    GET  /api/jobs/current        the current (or last) job, polled by the dashboard
    POST /api/jobs/current/stop   stop it
    GET  /api/runs                run history from data/runs/
    DELETE /api/runs/<dataset>/<run_id>   delete one run folder (not the one running now)
    GET  /files/<path>            a file under data/ (?view=1 opens it in the browser),
                                  downloaded as KNOVIA_CART_<name>

Binds to 127.0.0.1 only: the data is other shops' and stays on this machine.
"""

from __future__ import annotations

import json
import urllib.request

from flask import Flask, abort, jsonify, request, send_from_directory

from . import config
from .jobs import Pipeline, RunBusy, RunNotFound, delete_run, list_runs

app = Flask(__name__, static_folder=None)
pipeline = Pipeline()

MAX_URLS = 50

def download_name(rel: str) -> str:
    """The name a file under data/ is downloaded as. A run's files also carry the dataset
    and run id, as on the evaluator: runs/ippodo-tea/2026-12-10_075804/KNOVIA_CART_conversation.json
    -> KNOVIA_CART_ippodo-tea_2026-12-10_075804_conversation.json."""
    prefix = config.FILE_PREFIX
    parts = rel.split("/")
    name = parts[-1][len(prefix):] if parts[-1].startswith(prefix) else parts[-1]
    if len(parts) == 4 and parts[0] == "runs":
        name = f"{parts[1]}_{parts[2]}_{name}"
    return f"{prefix}{name}"


def _get_json(url: str, timeout: float = 3.0):
    # Windows tries IPv6 first for "localhost" and waits ~2 s before falling back.
    url = url.replace("://localhost:", "://127.0.0.1:")
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:  # noqa: S310 (local URLs from settings)
            return json.loads(resp.read().decode("utf-8"))
    except Exception:
        return None


@app.get("/api/status")
def status():
    from pipeline_app import settings as dataset_settings
    from pipeline_app.conversation import gemini_available

    health = _get_json(f"{config.chat_api_url()}/health")
    catalog = (health or {}).get("catalog") or {}
    if health is not None and "active" not in catalog:
        # OpenSearch: /health has no catalog state; /v1/categories answers 503 without an active catalog.
        categories = _get_json(f"{config.chat_api_url()}/v1/categories")
        total = (categories or {}).get("total_products") or 0
        catalog = {"active": bool(total), "total_products": total}
    evaluator = config.evaluator_url()
    evaluator_health = _get_json(f"{evaluator}/api/health") if evaluator else None
    return jsonify({
        "chat": {
            "ui_url": config.chat_ui_url(), "api_url": config.chat_api_url(),
            "reachable": health is not None,
            "model": ((health or {}).get("model") or {}).get("id"),
            "model_ready": ((health or {}).get("model") or {}).get("ready"),
            "catalog_active": bool(catalog.get("active")), "products": catalog.get("total_products"),
        },
        "gemini": {"configured": gemini_available(dataset_settings.gemini_api_key()),
                   "model": dataset_settings.gemini_model()},
        "evaluator": {"configured": bool(evaluator), "url": evaluator,
                      "reachable": evaluator_health is not None},
    })


@app.post("/api/jobs")
def create_job():
    data = request.get_json(silent=True) or {}
    urls = [u.strip() for u in data.get("urls", []) if isinstance(u, str) and u.strip()]
    urls = list(dict.fromkeys(urls))
    if not urls:
        return jsonify({"error": "Enter at least one shop URL."}), 400
    if len(urls) > MAX_URLS:
        return jsonify({"error": f"At most {MAX_URLS} URLs in one run."}), 400
    try:
        turns = int(data["turns"]) if data.get("turns") not in (None, "", 0, "0") else None
        options = {
            "max_products": max(1, min(int(data.get("max_products") or 200), 2000)),
            "turns": max(1, turns) if turns else None,
            "headed": bool(data.get("headed", False)),
            "new_qa": bool(data.get("new_qa", False)),
        }
    except (TypeError, ValueError):
        return jsonify({"error": "Products and turns must be whole numbers."}), 400
    job = pipeline.start(urls, options)
    if job is None:
        return jsonify({"error": "A run is already going. Wait for it to finish or stop it."}), 409
    return jsonify(job.to_dict()), 202


@app.get("/api/jobs/current")
def current_job():
    return jsonify(pipeline.job.to_dict() if pipeline.job else None)


@app.post("/api/jobs/current/stop")
def stop_job():
    if not pipeline.stop():
        return jsonify({"error": "No run is going."}), 409
    return jsonify(pipeline.job.to_dict())


@app.get("/api/runs")
def runs():
    return jsonify(list_runs())


@app.delete("/api/runs/<dataset>/<run_id>")
def remove_run(dataset: str, run_id: str):
    try:
        delete_run(dataset, run_id, pipeline.job)
    except RunNotFound as exc:
        return jsonify({"error": str(exc)}), 404
    except RunBusy as exc:
        return jsonify({"error": str(exc)}), 409
    return jsonify({"deleted": f"{dataset}/{run_id}"})


@app.get("/files/<path:rel>")
def data_file(rel: str):
    base = config.DATA.resolve()
    target = (base / rel).resolve()
    if base not in target.parents or not target.is_file():
        abort(404)
    return send_from_directory(target.parent, target.name, as_attachment=request.args.get("view") != "1",
                               download_name=download_name(target.relative_to(base).as_posix()))


# --- the dashboard (built with `npm run build` in dashboard/) ----------------------------

@app.get("/")
@app.get("/<path:asset>")
def dashboard(asset: str = "index.html"):
    dist = config.DASHBOARD_DIST
    if not (dist / "index.html").is_file():
        return ("The dashboard is not built yet. Run:  cd dashboard; npm ci; npm run build  "
                "and reload this page.", 503, {"Content-Type": "text/plain; charset=utf-8"})
    target = (dist / asset).resolve()
    if dist.resolve() in target.parents and target.is_file():
        return send_from_directory(dist, asset)
    return send_from_directory(dist, "index.html")


def main() -> None:
    import os

    port = int(os.environ.get("PORT", 5050))
    print(f"Knovia Cart test pipeline: http://localhost:{port}")
    app.run(host="127.0.0.1", port=port, threaded=True, debug=False)
