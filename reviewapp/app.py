#!/usr/bin/env python3
"""
Review Funnel - Phase 1 MVP
============================
Single-client star-rating landing page. 4-5 stars redirect the customer to
the business's Google review page; 3 stars or fewer show a private feedback
form whose contents are stored locally instead of being posted publicly.

Usage:
    pip install -r requirements.txt
    python app.py
    open http://localhost:5000
"""

import csv
from datetime import datetime, timezone
from pathlib import Path

from flask import Flask, jsonify, render_template, request

from config import CLIENT

APP_DIR = Path(__file__).resolve().parent
DATA_DIR = APP_DIR / "data"
FEEDBACK_FILE = DATA_DIR / "feedback.csv"
FEEDBACK_FIELDS = ["timestamp", "rating", "comment"]

app = Flask(__name__)


def ensure_feedback_file():
    DATA_DIR.mkdir(exist_ok=True)
    if not FEEDBACK_FILE.exists():
        with FEEDBACK_FILE.open("w", newline="", encoding="utf-8") as f:
            csv.DictWriter(f, fieldnames=FEEDBACK_FIELDS).writeheader()


def save_feedback(rating, comment):
    ensure_feedback_file()
    with FEEDBACK_FILE.open("a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=FEEDBACK_FIELDS)
        writer.writerow({
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "rating": rating,
            "comment": comment,
        })


@app.route("/")
def index():
    return render_template("review.html", client=CLIENT)


@app.route("/api/rate", methods=["POST"])
def rate():
    payload = request.get_json(silent=True) or {}
    rating = payload.get("rating")

    if not isinstance(rating, int) or not (1 <= rating <= 5):
        return jsonify({"error": "rating must be an integer from 1 to 5"}), 400

    if rating >= CLIENT["redirect_threshold"]:
        return jsonify({"action": "redirect", "url": CLIENT["google_review_url"]})

    return jsonify({"action": "show_feedback_form"})


@app.route("/api/feedback", methods=["POST"])
def feedback():
    payload = request.get_json(silent=True) or {}
    rating = payload.get("rating")
    comment = (payload.get("comment") or "").strip()

    if not isinstance(rating, int) or not (1 <= rating <= 5):
        return jsonify({"error": "rating must be an integer from 1 to 5"}), 400

    save_feedback(rating, comment)
    return jsonify({"status": "ok"})


if __name__ == "__main__":
    ensure_feedback_file()
    app.run(host="0.0.0.0", port=5000, debug=True)
