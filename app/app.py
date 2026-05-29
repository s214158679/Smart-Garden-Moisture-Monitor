"""
Smart Garden — Flask hub: moisture readings API, SQLite storage, dashboard, SMTP alerts.
Run from project root:  python app/app.py
Or from app/:           python app.py
"""

from __future__ import annotations

import smtplib
import sqlite3
import time
from contextlib import closing
from datetime import datetime
from email.message import EmailMessage
from pathlib import Path

from flask import Flask, jsonify, redirect, render_template, request, url_for

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR / "smart_garden.db"

app = Flask(__name__)

PAGE_SIZE = 10
CHART_POINTS = 30


@app.template_filter("fmt_time")
def fmt_time(timestamp: float) -> str:
    return datetime.fromtimestamp(float(timestamp)).strftime("%Y-%m-%d %H:%M:%S")


def get_db() -> sqlite3.Connection:
    connection = sqlite3.connect(DB_PATH)
    connection.row_factory = sqlite3.Row
    return connection


def init_db() -> None:
    with closing(get_db()) as connection:
        connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS readings (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts REAL NOT NULL,
                device_id TEXT NOT NULL,
                moisture_raw INTEGER NOT NULL,
                moisture_percent INTEGER NOT NULL,
                below_threshold INTEGER NOT NULL DEFAULT 0
            );

            CREATE TABLE IF NOT EXISTS app_config (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                moisture_threshold INTEGER NOT NULL DEFAULT 30,
                smtp_host TEXT DEFAULT '',
                smtp_port INTEGER NOT NULL DEFAULT 587,
                smtp_user TEXT DEFAULT '',
                smtp_password TEXT DEFAULT '',
                email_from TEXT DEFAULT '',
                email_to TEXT DEFAULT '',
                alert_cooldown_sec INTEGER NOT NULL DEFAULT 300,
                last_alert_ts REAL NOT NULL DEFAULT 0
            );

            INSERT OR IGNORE INTO app_config (id) VALUES (1);
            """
        )
        connection.commit()


def get_config() -> sqlite3.Row:
    with closing(get_db()) as connection:
        return connection.execute("SELECT * FROM app_config WHERE id = 1").fetchone()


def update_config(form: dict) -> None:
    with closing(get_db()) as connection:
        connection.execute(
            """
            UPDATE app_config SET
                moisture_threshold = ?,
                smtp_host = ?,
                smtp_port = ?,
                smtp_user = ?,
                smtp_password = ?,
                email_from = ?,
                email_to = ?,
                alert_cooldown_sec = ?
            WHERE id = 1
            """,
            (
                int(form.get("moisture_threshold", 30)),
                form.get("smtp_host", "").strip(),
                int(form.get("smtp_port", 587) or 587),
                form.get("smtp_user", "").strip(),
                form.get("smtp_password", "").strip(),
                form.get("email_from", "").strip(),
                form.get("email_to", "").strip(),
                int(form.get("alert_cooldown_sec", 300) or 300),
            ),
        )
        connection.commit()


def send_alert_email(config: sqlite3.Row, device_id: str, moisture_percent: int) -> None:
    host = (config["smtp_host"] or "").strip()
    recipient = (config["email_to"] or "").strip()
    if not host or not recipient:
        return

    message = EmailMessage()
    message["Subject"] = "Smart Garden: low soil moisture"
    message["From"] = (
        (config["email_from"] or config["smtp_user"] or "").strip() or "garden@localhost"
    )
    message["To"] = recipient
    message.set_content(
        f"Alert: soil moisture is low.\n\n"
        f"Device: {device_id}\n"
        f"Moisture: {moisture_percent}%\n"
        f"(Threshold: {config['moisture_threshold']}%)\n"
    )

    port = int(config["smtp_port"] or 587)
    with smtplib.SMTP(host, port, timeout=30) as smtp:
        smtp.ehlo()
        if port == 587:
            smtp.starttls()
            smtp.ehlo()
        user = (config["smtp_user"] or "").strip()
        password = (config["smtp_password"] or "").strip()
        if user:
            smtp.login(user, password)
        smtp.send_message(message)


init_db()


@app.route("/")
def dashboard():
    config = get_config()
    page = max(1, request.args.get("page", 1, type=int))
    tab = request.args.get("tab", "dashboard")

    with closing(get_db()) as connection:
        total_count = connection.execute("SELECT COUNT(*) FROM readings").fetchone()[0]
        total_pages = max(1, (total_count + PAGE_SIZE - 1) // PAGE_SIZE)
        page = min(page, total_pages)
        offset = (page - 1) * PAGE_SIZE

        readings = connection.execute(
            "SELECT * FROM readings ORDER BY id DESC LIMIT ? OFFSET ?",
            (PAGE_SIZE, offset),
        ).fetchall()

        latest = connection.execute(
            "SELECT * FROM readings ORDER BY id DESC LIMIT 1"
        ).fetchone()

        stats = connection.execute(
            """
            SELECT
                COUNT(*) AS total,
                ROUND(AVG(moisture_percent), 1) AS avg_pct,
                SUM(below_threshold) AS alert_count
            FROM readings
            """
        ).fetchone()

        chart_rows = connection.execute(
            "SELECT ts, moisture_percent FROM readings ORDER BY id DESC LIMIT ?",
            (CHART_POINTS,),
        ).fetchall()

    chart_rows = list(reversed(chart_rows))
    chart_labels = [
        datetime.fromtimestamp(reading["ts"]).strftime("%H:%M") for reading in chart_rows
    ]
    chart_values = [reading["moisture_percent"] for reading in chart_rows]

    threshold = int(config["moisture_threshold"])
    page_data = {
        "tab": tab,
        "chartLabels": chart_labels,
        "chartValues": chart_values,
        "threshold": threshold,
    }

    return render_template(
        "index.html",
        readings=readings,
        cfg=config,
        page=page,
        total_pages=total_pages,
        total_count=total_count,
        latest=latest,
        stats=stats,
        threshold=threshold,
        page_data=page_data,
    )


@app.route("/config", methods=["POST"])
def config_post():
    update_config(request.form)
    return redirect(url_for("dashboard", tab="config"))


@app.route("/moisture-readings", methods=["POST"])
def moisture_readings():
    payload = request.get_json(force=True, silent=True)
    if not isinstance(payload, dict):
        return jsonify({"error": "invalid JSON"}), 400

    device_id = str(payload.get("device_id", "unknown"))
    try:
        moisture_raw = int(payload["moisture_raw"])
        moisture_percent = int(payload["moisture_percent"])
    except (KeyError, TypeError, ValueError):
        return jsonify({"error": "moisture_raw and moisture_percent required as integers"}), 400

    config = get_config()
    threshold = int(config["moisture_threshold"])
    is_below_threshold = 1 if moisture_percent < threshold else 0
    reading_time = time.time()

    with closing(get_db()) as connection:
        connection.execute(
            """
            INSERT INTO readings (ts, device_id, moisture_raw, moisture_percent, below_threshold)
            VALUES (?, ?, ?, ?, ?)
            """,
            (reading_time, device_id, moisture_raw, moisture_percent, is_below_threshold),
        )
        connection.commit()

    email_sent = False
    if is_below_threshold:
        cooldown_seconds = float(config["alert_cooldown_sec"] or 300)
        last_alert_time = float(config["last_alert_ts"] or 0)
        if reading_time - last_alert_time >= cooldown_seconds:
            try:
                send_alert_email(config, device_id, moisture_percent)
                email_sent = True
            except Exception as error:
                app.logger.exception("SMTP failed: %s", error)
            else:
                with closing(get_db()) as connection:
                    connection.execute(
                        "UPDATE app_config SET last_alert_ts = ? WHERE id = 1",
                        (reading_time,),
                    )
                    connection.commit()

    return jsonify(
        {
            "ok": True,
            "below_threshold": bool(is_below_threshold),
            "email_sent": email_sent,
        }
    )


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=True)
