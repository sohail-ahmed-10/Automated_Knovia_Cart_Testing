"""
Small web UI for the catalog pipeline.

    python -m pipeline_app.server          (from the Automate_upto_catalog folder)
    open http://localhost:5050
"""

import os
from pathlib import Path

from flask import Flask, abort, jsonify, request, send_from_directory

from . import pipeline
from . import settings
from .conversation import gemini_available
from .uploader import DEFAULT_URL, health

STATIC = Path(__file__).resolve().parent / "static"
app = Flask(__name__, static_folder=None)


@app.get("/")
def index():
    return send_from_directory(STATIC, "index.html")


@app.get("/api/status")
def status():
    knovia = request.args.get("knovia_url") or DEFAULT_URL
    h = health(knovia)
    return jsonify({
        "gemini": {"configured": gemini_available(settings.gemini_api_key()),
                   "model": settings.gemini_model()},
        "knovia": {"url": knovia, "reachable": h is not None,
                   "catalog": (h or {}).get("catalog")},
        "job": pipeline.current_job.to_dict() if pipeline.current_job else None,
    })


@app.post("/api/jobs")
def create_job():
    data = request.get_json(force=True) or {}
    urls = [u.strip() for u in data.get("urls", []) if u and u.strip()]
    urls = list(dict.fromkeys(urls))
    if not urls:
        return jsonify({"error": "Enter at least one store URL."}), 400
    options = {
        "max_products": max(1, min(int(data.get("max_products") or 200), 2000)),
        "upload": bool(data.get("upload", True)),
        "headless": bool(data.get("headless", True)),
        "skip_invalid": bool(data.get("skip_invalid", False)),
        "use_llm": bool(data.get("use_llm", True)),
        "knovia_url": (data.get("knovia_url") or DEFAULT_URL).rstrip("/"),
    }
    job = pipeline.start_job(urls, options)
    if job is None:
        return jsonify({"error": "A job is already running. Wait for it to finish."}), 409
    return jsonify(job.to_dict()), 202


@app.get("/api/jobs/current")
def current():
    job = pipeline.current_job
    return jsonify(job.to_dict() if job else None)


@app.get("/api/outputs")
def outputs():
    """Files from earlier runs, so they can still be downloaded."""
    items = []
    if pipeline.OUTPUT.exists():
        for d in sorted(pipeline.OUTPUT.iterdir(), key=lambda p: -p.stat().st_mtime):
            if d.is_dir():
                files = [f.name for f in d.iterdir() if f.is_file()]
                items.append({"slug": d.name, "files": sorted(files)})
    return jsonify(items)


@app.get("/files/<path:rel>")
def download(rel):
    target = (pipeline.OUTPUT / rel).resolve()
    if pipeline.OUTPUT.resolve() not in target.parents or not target.is_file():
        abort(404)
    inline = request.args.get("view") == "1"
    return send_from_directory(target.parent, target.name, as_attachment=not inline)


def main():
    port = int(os.environ.get("PORT", 5050))
    print(f"Catalog pipeline UI: http://localhost:{port}")
    app.run(host="127.0.0.1", port=port, threaded=True, debug=False)


if __name__ == "__main__":
    main()
