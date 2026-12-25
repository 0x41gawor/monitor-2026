# app/http.py
from __future__ import annotations

import hmac
import logging
from datetime import date, datetime
from functools import wraps
from pathlib import Path
from threading import Lock

import requests
from flask import Flask, jsonify, request, send_from_directory

from app.bootstrap import build_withings
from app.config import load_config
from app.run_log import RunLog
from app.run_once import run_once
from infra.withings.client import WithingsError


logger = logging.getLogger(__name__)

MAX_WEIGHT_DAYS = 366

# The built web UI (web/, see Dockerfile); without it only the API is served
WEB_DIR = Path(__file__).resolve().parent.parent / "web" / "dist"


def _parse_day(value: str | None) -> date:
    """Strictly YYYY-MM-DD (fromisoformat alone also takes 20261101)."""
    day = date.fromisoformat(value or "")
    if day.isoformat() != value:
        raise ValueError(value)
    return day


def _withings_failure(exc: Exception) -> str:
    """A short reason for the caller: no token, secret or Withings answer."""
    if isinstance(exc, WithingsError):
        return f"Withings refused: {exc.step} failed with status {exc.status}."
    if isinstance(exc, requests.Timeout):
        return "Withings did not answer in time."
    if isinstance(exc, requests.RequestException):
        return "Withings did not answer properly."
    return "Could not read the weight from Withings."


def create_http_app(scheduler) -> Flask:
    app = Flask(__name__, static_folder=None)
    run_lock = Lock()
    config = load_config()

    def require_api_key(view):
        @wraps(view)
        def wrapper(*args, **kwargs):
            provided = request.headers.get("X-API-Key", "")
            if not hmac.compare_digest(provided.encode("utf-8"), config.api_key.encode("utf-8")):
                return jsonify({"status": "fail", "error": "Unauthorized."}), 401
            return view(*args, **kwargs)

        return wrapper

    # The page itself is open and holds no data: everything it shows or does
    # goes through the API with the key that the user types in.
    @app.get("/")
    @app.get("/<path:name>")
    def web(name: str = "index.html"):
        response = send_from_directory(WEB_DIR, name)
        # Built files in assets/ carry a hash in their name
        hashed = name.startswith("assets/")
        response.headers["Cache-Control"] = (
            "public, max-age=31536000, immutable" if hashed else "no-cache"
        )
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; img-src 'self' data:; font-src 'self' data:; "
            "object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
        )
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        return response

    @app.get("/api/v1/health/live")
    def health_live():
        return jsonify(
            {
                "status": "ok",
                "service": "monitor-2026",
                "check": "live",
            }
        ), 200

    @app.get("/api/v1/health/ready")
    def health_ready():
        try:
            config = load_config()
        except Exception as exc:
            return jsonify(
                {
                    "status": "fail",
                    "service": "monitor-2026",
                    "check": "ready",
                    "reason": f"config error: {exc}",
                }
            ), 503

        scheduler_running = getattr(scheduler, "running", False)

        if not scheduler_running:
            return jsonify(
                {
                    "status": "fail",
                    "service": "monitor-2026",
                    "check": "ready",
                    "reason": "scheduler not running",
                    "timezone": config.timezone,
                }
            ), 503

        return jsonify(
            {
                "status": "ok",
                "service": "monitor-2026",
                "check": "ready",
                "scheduler_running": True,
                "timezone": config.timezone,
                "schedule_hour": config.schedule_hour,
                "schedule_minute": config.schedule_minute,
            }
        ), 200

    @app.get("/api/v1/runs")
    @require_api_key
    def api_runs():
        try:
            limit = min(max(int(request.args.get("limit", 20)), 1), 200)
        except ValueError:
            return jsonify({"status": "fail", "error": "Invalid limit."}), 400

        return jsonify({"runs": RunLog(config.run_log_db).recent(limit)}), 200

    @app.get("/api/v1/weight")
    def api_weight():
        # A key of its own: API_KEY starts runs, so it is not accepted here
        if config.weight_api_key is None:
            return jsonify({"status": "fail", "error": "WEIGHT_API_KEY is not configured."}), 503

        provided = request.headers.get("X-API-Key", "")
        if not hmac.compare_digest(provided.encode("utf-8"), config.weight_api_key.encode("utf-8")):
            return jsonify({"status": "fail", "error": "Unauthorized."}), 401

        try:
            first = _parse_day(request.args.get("from"))
            last = _parse_day(request.args.get("to"))
        except ValueError:
            return jsonify(
                {"status": "fail", "error": "Invalid from or to. Expected YYYY-MM-DD."}
            ), 400

        if last < first:
            return jsonify({"status": "fail", "error": "to is before from."}), 400

        if (last - first).days + 1 > MAX_WEIGHT_DAYS:
            return jsonify(
                {"status": "fail", "error": f"At most {MAX_WEIGHT_DAYS} days."}
            ), 400

        try:
            weights = build_withings(config).weights(first, last)
        except Exception as exc:
            logger.exception("Reading the weight failed")
            return jsonify({"status": "fail", "error": _withings_failure(exc)}), 502

        return jsonify(
            [{"date": day.isoformat(), "weight_kg": kg} for day, kg in weights.items()]
        ), 200

    @app.post("/api/v1/run")
    @app.get("/api/v1/run")
    @require_api_key
    def api_run():
        requested_date = request.args.get("date")

        if requested_date is not None:
            try:
                datetime.fromisoformat(requested_date)
            except ValueError:
                return jsonify(
                    {
                        "status": "fail",
                        "error": "Invalid date format. Expected YYYY-MM-DD.",
                    }
                ), 400

        acquired = run_lock.acquire(blocking=False)
        if not acquired:
            return jsonify(
                {
                    "status": "fail",
                    "error": "Run already in progress.",
                }
            ), 409

        try:
            run_once(requested_date, trigger="manual")
        except Exception as exc:
            logger.exception("Manual run failed")
            return jsonify(
                {
                    "status": "fail",
                    "error": str(exc),
                    "date": requested_date,
                }
            ), 500
        finally:
            run_lock.release()

        return jsonify(
            {
                "status": "ok",
                "message": "Run completed.",
                "date": requested_date,
            }
        ), 200

    return app