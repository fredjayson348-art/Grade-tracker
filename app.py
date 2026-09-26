"""Grade Tracker -- a weighted grade and GPA tracker.

Application factory, page routes and JSON API. All grade math lives in
:mod:`grading`; all SQL lives in :mod:`db`. This module wires the two to Flask.

Run locally with ``flask --app app run`` or ``python app.py``.
"""

from __future__ import annotations

import csv
import io
import json
import os
import re
import secrets
from datetime import date, datetime, timedelta, timezone
from typing import Any

import click
from flask import (
    Flask,
    Response,
    abort,
    jsonify,
    redirect,
    render_template,
    request,
    session,
    url_for,
)

import db
import grading
import security
from security import csrf_protect, login_required

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_DATABASE = os.environ.get("GRADE_TRACKER_DB", os.path.join(BASE_DIR, "instance", "grades.db"))

DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
MAX_NAME = 80
MAX_CATEGORY = 40
MAX_TERM = 40

#: Sample data used by the "load demo" button; also doubles as documentation.
DEMO_COURSES: list[dict[str, Any]] = [
    {
        "name": "Data Structures & Algorithms",
        "code": "CS 201",
        "term": "Fall 2026",
        "credits": 4.0,
        "color": "indigo",
        "assignments": [
            ("Lab 1: Linked lists", "Labs", 92, 100, 8, "2026-09-04"),
            ("Lab 2: Stacks & queues", "Labs", 88, 100, 8, "2026-09-18"),
            ("Problem set 1", "Problem sets", 85, 100, 10, "2026-09-11"),
            ("Problem set 2", "Problem sets", 91, 100, 10, "2026-09-25"),
            ("Midterm", "Exams", 78, 100, 30, "2026-10-16"),
            ("Final exam", "Exams", None, 100, 34, "2026-12-11"),
        ],
    },
    {
        "name": "Linear Algebra",
        "code": "MATH 221",
        "term": "Fall 2026",
        "credits": 3.0,
        "color": "teal",
        "assignments": [
            ("Homework 1-3", "Homework", 95, 100, 15, "2026-09-08"),
            ("Homework 4-6", "Homework", 89, 100, 15, "2026-09-22"),
            ("Quiz 1", "Quizzes", 100, 100, 10, "2026-09-15"),
            ("Midterm", "Exams", 84, 120, 30, "2026-10-20"),
            ("Final exam", "Exams", None, 100, 30, "2026-12-14"),
        ],
    },
    {
        "name": "Intro to Psychology",
        "code": "PSY 101",
        "term": "Fall 2026",
        "credits": 3.0,
        "color": "amber",
        "assignments": [
            ("Reading quiz 1", "Quizzes", 12, 15, 5, "2026-09-03"),
            ("Reading quiz 2", "Quizzes", 14, 15, 5, "2026-09-17"),
            ("Research paper", "Papers", 88, 100, 25, "2026-10-02"),
            ("Final exam", "Exams", None, 100, 65, "2026-12-15"),
        ],
    },
    {
        "name": "Calculus II",
        "code": "MATH 122",
        "term": "Spring 2026",
        "credits": 4.0,
        "color": "rose",
        "assignments": [
            ("Exam 1", "Exams", 88, 100, 30, "2026-02-20"),
            ("Exam 2", "Exams", 94, 100, 30, "2026-04-03"),
            ("Final exam", "Exams", 91, 100, 40, "2026-05-08"),
        ],
    },
]


# --------------------------------------------------------------------------- #
# Input helpers
# --------------------------------------------------------------------------- #


class ValidationError(ValueError):
    """Raised with a user-facing message when a payload is unacceptable."""


def payload() -> dict[str, Any]:
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return {}
    return data


def text_field(data: dict[str, Any], key: str, *, required: bool = False, max_length: int = MAX_NAME,
               default: str = "") -> str:
    raw = data.get(key, default)
    value = "" if raw is None else str(raw).strip()
    if required and not value:
        raise ValidationError(f"{key.replace('_', ' ').capitalize()} is required.")
    if len(value) > max_length:
        raise ValidationError(f"{key.replace('_', ' ').capitalize()} must be {max_length} characters or fewer.")
    return value


def number_field(
    data: dict[str, Any],
    key: str,
    *,
    required: bool = False,
    minimum: float | None = None,
    maximum: float | None = None,
    default: float | None = None,
) -> float | None:
    if key not in data or data.get(key) in (None, ""):
        if required:
            raise ValidationError(f"{key.replace('_', ' ').capitalize()} is required.")
        return default
    try:
        value = float(data.get(key))
    except (TypeError, ValueError):
        raise ValidationError(f"{key.replace('_', ' ').capitalize()} must be a number.") from None
    if value != value or value in (float("inf"), float("-inf")):
        raise ValidationError(f"{key.replace('_', ' ').capitalize()} must be a finite number.")
    if minimum is not None and value < minimum:
        raise ValidationError(f"{key.replace('_', ' ').capitalize()} cannot be below {minimum:g}.")
    if maximum is not None and value > maximum:
        raise ValidationError(f"{key.replace('_', ' ').capitalize()} cannot be above {maximum:g}.")
    return value


def optional_date(data: dict[str, Any], key: str = "due_date") -> str | None:
    raw = text_field(data, key, max_length=10)
    if not raw:
        return None
    if not DATE_RE.match(raw):
        raise ValidationError("Due date must look like YYYY-MM-DD.")
    try:
        date.fromisoformat(raw)
    except ValueError:
        raise ValidationError("That due date does not exist.") from None
    return raw


def truthy(data: dict[str, Any], key: str) -> bool:
    value = data.get(key)
    if isinstance(value, str):
        return value.strip().casefold() in {"1", "true", "yes", "on"}
    return bool(value)


# --------------------------------------------------------------------------- #
# Application factory
# --------------------------------------------------------------------------- #


def create_app(test_config: dict[str, Any] | None = None) -> Flask:
    app = Flask(__name__, instance_relative_config=False)
    app.config.from_mapping(
        SECRET_KEY=os.environ.get("SECRET_KEY") or secrets.token_hex(32),
        DATABASE=DEFAULT_DATABASE,
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=os.environ.get("COOKIE_SECURE", "").lower() in {"1", "true", "yes"},
        PERMANENT_SESSION_LIFETIME=timedelta(days=30),
        TEMPLATES_AUTO_RELOAD=app.debug,
    )
    if test_config:
        app.config.update(test_config)
    app.json.sort_keys = False

    if not os.environ.get("SECRET_KEY") and not app.config.get("TESTING"):
        app.logger.warning(
            "SECRET_KEY is not set; generated an ephemeral key. Sessions will not "
            "survive a restart -- set SECRET_KEY in the environment for deployment."
        )

    db.init_db(app.config["DATABASE"])
    app.teardown_appcontext(db.close_db)
    register_routes(app)
    register_template_helpers(app)
    app.cli.add_command(db.init_db_command)
    return app


def register_routes(app: Flask) -> None:
    """Page routes."""

    @app.context_processor
    def inject_globals() -> dict[str, Any]:
        user = None
        if session.get("user_id"):
            conn = db.get_db()
            row = db.find_user(conn, int(session["user_id"]))
            if row:
                user = dict(row)
        return {
            "csrf_token": security.csrf_token(),
            "current_user": user,
            "current_year": datetime.now(timezone.utc).year,
            "now_iso": datetime.now(timezone.utc).date().isoformat(),
        }

    @app.get("/healthz")
    def healthz() -> Response:
        conn = db.get_db()
        conn.execute("SELECT 1").fetchone()
        return jsonify({"status": "ok"})

    @app.get("/")
    def index():
        return redirect(url_for("dashboard") if session.get("user_id") else url_for("login_page"))

    @app.get("/login")
    def login_page():
        if session.get("user_id"):
            return redirect(url_for("dashboard"))
        return render_template("login.html", next_url=_safe_next(request.args.get("next")))

    @app.get("/register")
    def register_page():
        if session.get("user_id"):
            return redirect(url_for("dashboard"))
        return render_template("register.html")

    @app.get("/dashboard")
    @login_required
    def dashboard():
        return render_template(
            "dashboard.html",
            page="dashboard",
            overview=db.recalculate_user(db.get_db(), _uid()),
        )

    @app.get("/courses/<int:course_id>")
    @login_required
    def course_page(course_id: int):
        conn = db.get_db()
        course = db.get_course(conn, _uid(), course_id)
        if course is None:
            abort(404)
        return render_template("course.html", page="course", course_id=course_id)

    @app.get("/settings")
    @login_required
    def settings_page():
        return render_template("settings.html", page="settings")

    @app.errorhandler(404)
    def not_found(_error):
        if request.path.startswith("/api/"):
            return jsonify({"error": "Not found."}), 404
        return render_template("error.html", code=404, message="That page does not exist."), 404

    @app.errorhandler(400)
    def bad_request(error):
        message = getattr(error, "description", "Bad request.")
        if request.path.startswith("/api/"):
            return jsonify({"error": message}), 400
        return render_template("error.html", code=400, message=message), 400

    @app.errorhandler(ValidationError)
    def validation_failed(error: ValidationError):
        return jsonify({"error": str(error)}), 400

    @app.errorhandler(500)
    def server_error(error):  # pragma: no cover - safety net
        app.logger.exception("Unhandled error: %s", error)
        if request.path.startswith("/api/"):
            return jsonify({"error": "Something went wrong on our end."}), 500
        return render_template("error.html", code=500, message="Something went wrong on our end."), 500

    register_auth_api(app)
    register_course_api(app)
    register_analysis_api(app)
    register_data_api(app)


def register_template_helpers(app: Flask) -> None:
    @app.template_filter("pct")
    def pct_filter(value: Any) -> str:
        return "--" if value is None else f"{float(value):.1f}%"

    @app.template_filter("num")
    def num_filter(value: Any, places: int = 2) -> str:
        return "--" if value is None else f"{float(value):.{places}f}"

    @app.template_filter("gpa")
    def gpa_filter(value: Any) -> str:
        return "--" if value is None else f"{float(value):.2f}"

    @app.template_filter("days_until")
    def days_until_filter(value: Any) -> str:
        if not value or not DATE_RE.match(str(value)):
            return ""
        try:
            target = date.fromisoformat(str(value)[:10])
        except ValueError:
            return ""
        delta = (target - datetime.now(timezone.utc).date()).days
        if delta < 0:
            return f"{abs(delta)}d overdue"
        if delta == 0:
            return "due today"
        if delta == 1:
            return "due tomorrow"
        return f"in {delta}d"


def _uid() -> int:
    return int(session["user_id"])


def _safe_next(candidate: str | None) -> str:
    """Only allow same-site relative redirects after login."""
    if not candidate or not candidate.startswith("/") or candidate.startswith("//"):
        return url_for("dashboard")
    return candidate


# --------------------------------------------------------------------------- #
# API: auth
# --------------------------------------------------------------------------- #


def register_auth_api(app: Flask) -> None:
    @app.post("/api/register")
    @csrf_protect
    def api_register():
        data = payload()
        username = text_field(data, "username", required=True, max_length=32)
        password = str(data.get("password", ""))

        problem = security.validate_username(username)
        if problem:
            raise ValidationError(problem)
        problem = security.validate_password(password)
        if problem:
            raise ValidationError(problem)

        conn = db.get_db()
        if conn.execute("SELECT 1 FROM users WHERE username = ?", (username,)).fetchone():
            return jsonify({"error": "That username is taken."}), 409
        user_id = db.create_user(conn, username, security.hash_password(password), text_field(data, "display_name", max_length=60))
        conn.commit()
        return jsonify({"message": "Account created. Sign in to get started."}), 201

    @app.post("/api/login")
    @csrf_protect
    def api_login():
        data = payload()
        username = text_field(data, "username", required=True, max_length=64)
        password = str(data.get("password", ""))

        if security.login_locked_out(username):
            return jsonify({"error": "Too many attempts. Wait five minutes and try again."}), 429

        conn = db.get_db()
        row = conn.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()
        if row is None or not security.verify_password(row["password"], password):
            security.record_login_failure(username)
            return jsonify({"error": "Incorrect username or password."}), 401

        security.clear_login_failures(username)
        # Rotate the session on sign-in to prevent fixation, but carry the CSRF
        # token across so an in-flight page does not have to re-fetch it.
        csrf = session.get(security.SESSION_KEY)
        session.clear()
        session["user_id"] = row["id"]
        session["username"] = row["username"]
        session.permanent = True
        session[security.SESSION_KEY] = csrf or security.csrf_token()
        return jsonify({"message": f"Welcome back, {row['display_name'] or row['username']}."})

    @app.post("/api/logout")
    @csrf_protect
    def api_logout():
        session.clear()
        return jsonify({"message": "Signed out."})

    @app.post("/api/password")
    @login_required
    @csrf_protect
    def api_change_password():
        data = payload()
        current = str(data.get("current_password", ""))
        updated = str(data.get("new_password", ""))
        conn = db.get_db()
        row = db.find_user(conn, _uid())
        if row is None or not security.verify_password(row["password"], current):
            raise ValidationError("Your current password is not correct.")
        problem = security.validate_password(updated)
        if problem:
            raise ValidationError(problem)
        conn.execute("UPDATE users SET password = ? WHERE id = ?", (security.hash_password(updated), _uid()))
        conn.commit()
        return jsonify({"message": "Password updated."})


# --------------------------------------------------------------------------- #
# API: courses and assignments
# --------------------------------------------------------------------------- #


def register_course_api(app: Flask) -> None:
    @app.get("/api/overview")
    @login_required
    def api_overview():
        return jsonify(db.recalculate_user(db.get_db(), _uid()))

    @app.get("/api/courses/<int:course_id>")
    @login_required
    def api_course_detail(course_id: int):
        conn = db.get_db()
        course = db.get_course(conn, _uid(), course_id)
        if course is None:
            abort(404)
        return jsonify({"course": db.course_payload(conn, course)})

    @app.post("/api/courses")
    @login_required
    @csrf_protect
    def api_create_course():
        data = payload()
        name = text_field(data, "name", required=True)
        conn = db.get_db()
        course_id = _insert_course(conn, _uid(), data, name)
        conn.commit()
        course = db.get_course(conn, _uid(), course_id)
        return jsonify({"message": f"{name} added.", "course": db.course_payload(conn, course)}), 201

    @app.patch("/api/courses/<int:course_id>")
    @login_required
    @csrf_protect
    def api_update_course(course_id: int):
        data = payload()
        conn = db.get_db()
        course = db.get_course(conn, _uid(), course_id)
        if course is None:
            abort(404)

        fields: dict[str, Any] = {}
        if "name" in data:
            fields["name"] = text_field(data, "name", required=True)
        if "code" in data:
            fields["code"] = text_field(data, "code", max_length=20)
        if "term" in data:
            fields["term"] = text_field(data, "term", max_length=MAX_TERM)
        if "credits" in data:
            fields["credits"] = number_field(data, "credits", minimum=0, maximum=30, default=1.0)
        if "color" in data:
            color = text_field(data, "color", max_length=20) or "indigo"
            fields["color"] = color if color in db.PALETTE else "indigo"
        if "archived" in data:
            fields["archived"] = 1 if truthy(data, "archived") else 0
        if "scale_id" in data:
            scale_id = data.get("scale_id")
            if scale_id in (None, "", 0):
                fields["scale_id"] = None
            else:
                scale = conn.execute(
                    "SELECT id FROM scales WHERE id = ? AND user_id = ?", (int(scale_id), _uid())
                ).fetchone()
                if scale is None:
                    raise ValidationError("Unknown grade scale.")
                fields["scale_id"] = scale["id"]

        if fields:
            assignments = ", ".join(f"{key} = ?" for key in fields)
            conn.execute(f"UPDATE courses SET {assignments} WHERE id = ?", (*fields.values(), course_id))
            conn.commit()
        course = db.get_course(conn, _uid(), course_id)
        return jsonify({"message": "Course updated.", "course": db.course_payload(conn, course)})

    @app.delete("/api/courses/<int:course_id>")
    @login_required
    @csrf_protect
    def api_delete_course(course_id: int):
        conn = db.get_db()
        course = db.get_course(conn, _uid(), course_id)
        if course is None:
            abort(404)
        conn.execute("DELETE FROM courses WHERE id = ? AND user_id = ?", (course_id, _uid()))
        conn.commit()
        return jsonify({"message": f"{course['name']} deleted."})

    @app.post("/api/courses/<int:course_id>/assignments")
    @login_required
    @csrf_protect
    def api_create_assignment(course_id: int):
        conn = db.get_db()
        course = db.get_course(conn, _uid(), course_id)
        if course is None:
            abort(404)
        title, values = _assignment_values(payload())
        assignment_id = _insert_assignment(conn, course, title, values)
        conn.commit()
        return jsonify(
            {"message": f"{title} added.", "assignment_id": assignment_id, "course": db.course_payload(conn, course)}
        ), 201

    @app.post("/api/assignments/bulk")
    @login_required
    @csrf_protect
    def api_bulk_assignments():
        """Add several assignments at once: a comma separated score list."""
        data = payload()
        conn = db.get_db()
        course = db.get_course(conn, _uid(), int(data.get("course_id", 0) or 0))
        if course is None:
            raise ValidationError("Pick a course first.")

        base_title = text_field(data, "title_base", max_length=60) or "Assignment"
        category = text_field(data, "category", max_length=MAX_CATEGORY) or "General"
        max_score = number_field(data, "max_score", minimum=0.01, maximum=100000, default=100.0) or 100.0
        scores = [
            chunk.strip()
            for chunk in str(data.get("scores", "")).replace("\n", ",").split(",")
            if chunk.strip()
        ]
        if not scores:
            raise ValidationError("Enter at least one score.")
        if len(scores) > 100:
            raise ValidationError("Add at most 100 scores at a time.")

        created = []
        for index, raw in enumerate(scores, start=1):
            try:
                score = float(raw)
            except ValueError:
                raise ValidationError(f"'{raw}' is not a number.") from None
            if score < 0 or score > max_score:
                raise ValidationError(f"{raw} is outside 0-{max_score:g}.")
            created.append(
                _insert_assignment(
                    conn,
                    course,
                    f"{base_title} {index}",
                    {"score": score, "max_score": max_score, "category": category, "weight": None, "due_date": None},
                )
            )
        conn.commit()
        return jsonify(
            {"message": f"Added {len(created)} assignments.", "course": db.course_payload(conn, course)}
        ), 201

    @app.patch("/api/assignments/<int:assignment_id>")
    @login_required
    @csrf_protect
    def api_update_assignment(assignment_id: int):
        data = payload()
        conn = db.get_db()
        row = conn.execute(
            "SELECT * FROM assignments WHERE id = ? AND user_id = ?", (assignment_id, _uid())
        ).fetchone()
        if row is None:
            abort(404)
        course = db.get_course(conn, _uid(), row["course_id"])

        if "score" in data or "max_score" in data or "weight" in data or "category" in data or "excluded" in data:
            merged = {
                "score": data.get("score", row["score"]),
                "max_score": data.get("max_score", row["max_score"]),
                "weight": data.get("weight", row["weight"]),
                "category": data.get("category", row["category"]),
                "excluded": data.get("excluded", row["excluded"]),
            }
            _, values = _assignment_values(merged, title=row["title"])
            fields = {**values, "excluded": 1 if truthy(merged, "excluded") else 0}
        else:
            fields = {}

        if "title" in data:
            fields["title"] = text_field(data, "title", required=True)
        if "due_date" in data:
            fields["due_date"] = optional_date(data)

        if fields:
            assignments = ", ".join(f"{key} = ?" for key in fields)
            conn.execute(
                f"UPDATE assignments SET {assignments}, updated_at = ? WHERE id = ?",  # noqa: S608 - fixed
                (*fields.values(), db.utcnow(), assignment_id),
            )
            conn.commit()
        return jsonify({"message": "Assignment updated.", "course": db.course_payload(conn, course)})

    @app.delete("/api/assignments/<int:assignment_id>")
    @login_required
    @csrf_protect
    def api_delete_assignment(assignment_id: int):
        conn = db.get_db()
        row = conn.execute(
            "SELECT * FROM assignments WHERE id = ? AND user_id = ?", (assignment_id, _uid())
        ).fetchone()
        if row is None:
            abort(404)
        course = db.get_course(conn, _uid(), row["course_id"])
        conn.execute("DELETE FROM assignments WHERE id = ? AND user_id = ?", (assignment_id, _uid()))
        conn.commit()
        return jsonify({"message": f"{row['title']} deleted.", "course": db.course_payload(conn, course)})


def _insert_course(conn, user_id: int, data: dict[str, Any], name: str) -> int:
    scale_id = data.get("scale_id") or None
    if scale_id:
        row = conn.execute("SELECT id FROM scales WHERE id = ? AND user_id = ?", (int(scale_id), user_id)).fetchone()
        if row is None:
            raise ValidationError("Unknown grade scale.")
        scale_id = row["id"]
    color = text_field(data, "color", max_length=20)
    cursor = conn.execute(
        "INSERT INTO courses (user_id, name, code, term, credits, scale_id, color, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            user_id,
            name,
            text_field(data, "code", max_length=20),
            text_field(data, "term", max_length=MAX_TERM),
            number_field(data, "credits", minimum=0, maximum=30, default=1.0),
            scale_id,
            color if color in db.PALETTE else db.next_color(conn, user_id),
            db.utcnow(),
        ),
    )
    return int(cursor.lastrowid)


def _assignment_values(data: dict[str, Any], title: str | None = None) -> tuple[str, dict[str, Any]]:
    name = title if title is not None else text_field(data, "title", required=True, max_length=MAX_NAME)
    max_score = number_field(data, "max_score", minimum=0.01, maximum=100000, default=100.0)
    score = number_field(data, "score", minimum=0, maximum=max_score or 100.0, default=None)
    if score is not None and max_score and score > max_score:
        raise ValidationError("Score cannot exceed the maximum possible score.")
    return name, {
        "category": text_field(data, "category", max_length=MAX_CATEGORY) or "General",
        "score": score,
        "max_score": max_score or 100.0,
        "weight": number_field(data, "weight", minimum=0, maximum=1000, default=None),
        "due_date": optional_date(data),
    }


def _insert_assignment(conn, course, title: str, values: dict[str, Any]) -> int:
    now = db.utcnow()
    cursor = conn.execute(
        "INSERT INTO assignments (course_id, user_id, title, category, score, max_score, weight, due_date, created_at, updated_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            course["id"],
            course["user_id"],
            title,
            values["category"],
            values["score"],
            values["max_score"],
            values["weight"],
            values["due_date"],
            now,
            now,
        ),
    )
    return int(cursor.lastrowid)


# --------------------------------------------------------------------------- #
# API: analysis (what-if, targets, scales)
# --------------------------------------------------------------------------- #


def register_analysis_api(app: Flask) -> None:
    @app.get("/api/courses/<int:course_id>/required")
    @login_required
    def api_required(course_id: int):
        conn = db.get_db()
        course = db.get_course(conn, _uid(), course_id)
        if course is None:
            abort(404)
        rows = db.list_assignments(conn, _uid(), course_id)
        rules = db.scale_rules_for_course(conn, course)
        try:
            target = float(request.args.get("target", 90))
        except ValueError:
            raise ValidationError("Target must be a number.") from None

        pending_rows = [row for row in rows if row["score"] is None and not row["excluded"]]
        result = grading.required_for_target(rows, target, rules).as_dict()
        result["pending"] = [
            {
                "id": row["id"],
                "title": row["title"],
                "category": row["category"],
                "max_score": row["max_score"],
                "weight": row["weight"],
                "due_date": row["due_date"],
                "needed_percent": result["required_percent"],
            }
            for row in pending_rows
        ]
        return jsonify(result)

    @app.post("/api/courses/<int:course_id>/whatif")
    @login_required
    @csrf_protect
    def api_whatif(course_id: int):
        data = payload()
        conn = db.get_db()
        course = db.get_course(conn, _uid(), course_id)
        if course is None:
            abort(404)
        rows = db.list_assignments(conn, _uid(), course_id)
        rules = db.scale_rules_for_course(conn, course)

        hypothesis: dict[str, Any] = {
            "title": text_field(data, "title", max_length=MAX_NAME) or "Hypothetical",
            "category": text_field(data, "category", max_length=MAX_CATEGORY) or "General",
            "score": number_field(data, "score", minimum=0, maximum=100000, default=0.0),
            "max_score": number_field(data, "max_score", minimum=0.01, maximum=100000, default=100.0),
            "weight": number_field(data, "weight", minimum=0, maximum=1000, default=None),
        }
        if hypothesis["score"] is not None and hypothesis["score"] > hypothesis["max_score"]:
            raise ValidationError("Score cannot exceed the maximum possible score.")

        result = grading.what_if(rows, hypothesis, rules)
        result["before"]["letter"] = grading.letter_for(result["before"]["percent"], rules)
        result["after"]["letter"] = grading.letter_for(result["after"]["percent"], rules)
        return jsonify(result)

    @app.get("/api/scales")
    @login_required
    def api_scales():
        conn = db.get_db()
        rows = conn.execute(
            "SELECT s.*, (SELECT COUNT(*) FROM courses c WHERE c.scale_id = s.id) AS course_count "
            "FROM scales s WHERE s.user_id = ? ORDER BY s.id",
            (_uid(),),
        ).fetchall()
        scales = [
            {
                "id": row["id"],
                "key": row["key"],
                "name": row["name"],
                "description": row["description"],
                "rules": db.rules_from_row(row),
                "is_default": bool(row["is_default"]),
                "course_count": row["course_count"],
            }
            for row in rows
        ]
        return jsonify({"scales": scales, "palette": list(db.PALETTE)})

    @app.post("/api/scales")
    @login_required
    @csrf_protect
    def api_create_scale():
        data = payload()
        name = text_field(data, "name", required=True, max_length=60)
        rules = grading.normalize_rules(data.get("rules"))
        conn = db.get_db()
        cursor = conn.execute(
            "INSERT INTO scales (user_id, key, name, description, rules, created_at) VALUES (?, 'custom', ?, ?, ?, ?)",
            (_uid(), name, text_field(data, "description", max_length=160), json.dumps(rules), db.utcnow()),
        )
        scale_id = int(cursor.lastrowid)
        if truthy(data, "make_default"):
            _make_default_scale(conn, _uid(), scale_id)
        conn.commit()
        return jsonify({"message": f"{name} saved.", "scale_id": scale_id}), 201

    @app.patch("/api/scales/<int:scale_id>")
    @login_required
    @csrf_protect
    def api_update_scale(scale_id: int):
        data = payload()
        conn = db.get_db()
        row = conn.execute("SELECT * FROM scales WHERE id = ? AND user_id = ?", (scale_id, _uid())).fetchone()
        if row is None:
            abort(404)

        fields: dict[str, Any] = {}
        if any(key in data for key in ("name", "description", "rules")):
            if row["key"] != "custom":
                raise ValidationError("Built-in scales cannot be edited -- save a copy instead.")
            if "name" in data:
                fields["name"] = text_field(data, "name", required=True, max_length=60)
            if "description" in data:
                fields["description"] = text_field(data, "description", max_length=160)
            if "rules" in data:
                fields["rules"] = json.dumps(grading.normalize_rules(data.get("rules")))

        if fields:
            assignments = ", ".join(f"{key} = ?" for key in fields)
            conn.execute(f"UPDATE scales SET {assignments} WHERE id = ?", (*fields.values(), scale_id))
        if truthy(data, "make_default"):
            _make_default_scale(conn, _uid(), scale_id)
        conn.commit()
        return jsonify({"message": "Scale updated."})

    @app.delete("/api/scales/<int:scale_id>")
    @login_required
    @csrf_protect
    def api_delete_scale(scale_id: int):
        conn = db.get_db()
        row = conn.execute("SELECT * FROM scales WHERE id = ? AND user_id = ?", (scale_id, _uid())).fetchone()
        if row is None:
            abort(404)
        if row["key"] != "custom":
            raise ValidationError("Built-in scales cannot be deleted.")
        in_use = conn.execute("SELECT COUNT(*) AS n FROM courses WHERE scale_id = ?", (scale_id,)).fetchone()["n"]
        if in_use:
            raise ValidationError(f"{in_use} course(s) still use this scale. Switch them first.")
        conn.execute("DELETE FROM scales WHERE id = ? AND user_id = ?", (scale_id, _uid()))
        conn.commit()
        return jsonify({"message": "Scale deleted."})

    @app.post("/api/settings")
    @login_required
    @csrf_protect
    def api_settings():
        data = payload()
        conn = db.get_db()
        fields: dict[str, Any] = {}
        if "display_name" in data:
            fields["display_name"] = text_field(data, "display_name", max_length=60)
        if "target_gpa" in data:
            fields["target_gpa"] = number_field(data, "target_gpa", minimum=0, maximum=4.0, default=None)
        if "theme" in data:
            theme = text_field(data, "theme", max_length=10) or "system"
            fields["theme"] = theme if theme in {"light", "dark", "system"} else "system"

        if fields:
            assignments = ", ".join(f"{key} = ?" for key in fields)
            conn.execute(f"UPDATE users SET {assignments} WHERE id = ?", (*fields.values(), _uid()))
            conn.commit()
        user = db.find_user(conn, _uid())
        return jsonify(
            {
                "message": "Settings saved.",
                "user": {
                    "display_name": user["display_name"],
                    "target_gpa": user["target_gpa"],
                    "theme": user["theme"],
                },
            }
        )

    @app.get("/api/terms")
    @login_required
    def api_terms():
        conn = db.get_db()
        rows = conn.execute(
            "SELECT term, COUNT(*) AS courses FROM courses WHERE user_id = ? AND term != '' GROUP BY term",
            (_uid(),),
        ).fetchall()
        return jsonify({"terms": sorted({row["term"] for row in rows}, reverse=True)})


def _make_default_scale(conn, user_id: int, scale_id: int) -> None:
    conn.execute("UPDATE scales SET is_default = 0 WHERE user_id = ?", (user_id,))
    conn.execute("UPDATE scales SET is_default = 1 WHERE id = ? AND user_id = ?", (scale_id, user_id))
    conn.execute("UPDATE users SET default_scale_id = ? WHERE id = ?", (scale_id, user_id))


# --------------------------------------------------------------------------- #
# API: backup, restore, demo data
# --------------------------------------------------------------------------- #


def register_data_api(app: Flask) -> None:
    @app.get("/api/export")
    @login_required
    def api_export():
        conn = db.get_db()
        user = db.find_user(conn, _uid())
        scales = conn.execute("SELECT * FROM scales WHERE user_id = ? ORDER BY id", (_uid(),)).fetchall()
        key_by_id = {row["id"]: row["key"] for row in scales}

        data = {
            "version": db.SCHEMA_VERSION,
            "exported_at": db.utcnow(),
            "user": {
                "display_name": user["display_name"] if user else "",
                "target_gpa": user["target_gpa"] if user else None,
                "theme": user["theme"] if user else "system",
            },
            "scales": [
                {
                    "id": row["id"],
                    "key": row["key"],
                    "name": row["name"],
                    "description": row["description"],
                    "rules": db.rules_from_row(row),
                    "is_default": bool(row["is_default"]),
                }
                for row in scales
            ],
            "courses": [
                {
                    **{key: value for key, value in dict(row).items() if key != "scale_id"},
                    "scale_key": key_by_id.get(row["scale_id"], "common"),
                }
                for row in conn.execute("SELECT * FROM courses WHERE user_id = ? ORDER BY id", (_uid(),)).fetchall()
            ],
            "assignments": [
                dict(row)
                for row in conn.execute("SELECT * FROM assignments WHERE user_id = ? ORDER BY id", (_uid(),)).fetchall()
            ],
        }
        return jsonify(data)

    @app.get("/export.csv")
    @login_required
    def export_csv():
        conn = db.get_db()
        buffer = io.StringIO()
        writer = csv.writer(buffer, lineterminator="\n")
        writer.writerow(["term", "course", "code", "credits", "category", "assignment", "score", "max", "percent", "due", "letter"])
        for course in db.list_courses(conn, _uid(), include_archived=True):
            rules = db.scale_rules_for_course(conn, course)
            rows = db.list_assignments(conn, _uid(), course["id"])
            for row in rows:
                item = grading.coerce_item(row)
                writer.writerow(
                    [
                        course["term"],
                        course["name"],
                        course["code"],
                        course["credits"],
                        item.category_key,
                        item.title,
                        "" if item.score is None else item.score,
                        item.max_score,
                        "" if not item.is_graded else item.percent,
                        item.due_date or "",
                        grading.letter_for(item.percent, rules) if item.is_graded else "",
                    ]
                )
            grade = grading.course_grade(rows, rules)
            writer.writerow(
                [course["term"], course["name"], course["code"], course["credits"], "COURSE TOTAL", "", "", 100,
                 "" if grade.percent is None else grade.percent, "", grade.letter or ""]
            )
        return Response(
            buffer.getvalue(),
            mimetype="text/csv",
            headers={"Content-Disposition": "attachment; filename=grades.csv"},
        )

    @app.post("/api/import")
    @login_required
    @csrf_protect
    def api_import():
        """Import a previously exported JSON backup, replacing current data."""
        data = payload()
        courses = data.get("courses")
        assignments = data.get("assignments")
        if not isinstance(courses, list) or not isinstance(assignments, list):
            raise ValidationError("That file does not look like a Grade Tracker backup.")

        conn = db.get_db()
        conn.execute("DELETE FROM assignments WHERE user_id = ?", (_uid(),))
        conn.execute("DELETE FROM courses WHERE user_id = ?", (_uid(),))

        # Reuse scales the account already has (same key), otherwise create them,
        # so re-importing a backup never piles up duplicate scales.
        scale_by_key: dict[str, int] = {}
        for row in conn.execute("SELECT id, key FROM scales WHERE user_id = ?", (_uid(),)).fetchall():
            scale_by_key[row["key"]] = row["id"]

        for row in data.get("scales") or []:
            if not isinstance(row, dict):
                continue
            key = str(row.get("key", "custom"))[:40] or "custom"
            rules = grading.normalize_rules(row.get("rules"))
            if key in scale_by_key:
                scale_id = scale_by_key[key]
                conn.execute(
                    "UPDATE scales SET name = ?, description = ?, rules = ?, is_default = ? WHERE id = ?",
                    (
                        str(row.get("name", "Imported scale"))[:60],
                        str(row.get("description", ""))[:160],
                        json.dumps(rules),
                        1 if row.get("is_default") else 0,
                        scale_id,
                    ),
                )
                continue
            cursor = conn.execute(
                "INSERT INTO scales (user_id, key, name, description, rules, is_default, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    _uid(),
                    key,
                    str(row.get("name", "Imported scale"))[:60],
                    str(row.get("description", ""))[:160],
                    json.dumps(rules),
                    1 if row.get("is_default") else 0,
                    db.utcnow(),
                ),
            )
            scale_by_key[key] = int(cursor.lastrowid)

        course_map: dict[Any, int] = {}
        for row in courses:
            if not isinstance(row, dict) or not row.get("name"):
                continue
            color = str(row.get("color", "indigo"))
            cursor = conn.execute(
                "INSERT INTO courses (user_id, name, code, term, credits, scale_id, color, archived, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    _uid(),
                    str(row["name"])[:MAX_NAME],
                    str(row.get("code", ""))[:20],
                    str(row.get("term", ""))[:MAX_TERM],
                    _safe_float(row.get("credits"), 1.0),
                    scale_by_key.get(str(row.get("scale_key", "common"))),
                    color if color in db.PALETTE else db.next_color(conn, _uid()),
                    1 if row.get("archived") else 0,
                    db.utcnow(),
                ),
            )
            course_map[row.get("id")] = int(cursor.lastrowid)

        imported = 0
        for row in assignments:
            if not isinstance(row, dict):
                continue
            course_id = course_map.get(row.get("course_id"))
            if course_id is None:
                continue
            max_score = _safe_float(row.get("max_score"), 100.0) or 100.0
            score = row.get("score")
            score = None if score in (None, "") else _safe_float(score, max_score)
            if score is not None:
                score = min(max(score, 0.0), max_score)
            weight = row.get("weight")
            weight = None if weight in (None, "") else _safe_float(weight, 0.0)
            conn.execute(
                "INSERT INTO assignments (course_id, user_id, title, category, score, max_score, weight, due_date, "
                "excluded, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    course_id,
                    _uid(),
                    str(row.get("title", "Assignment"))[:MAX_NAME],
                    str(row.get("category", "General"))[:MAX_CATEGORY] or "General",
                    score,
                    max_score,
                    weight,
                    str(row.get("due_date") or "")[:10] or None,
                    1 if row.get("excluded") else 0,
                    str(row.get("created_at") or db.utcnow()),
                    db.utcnow(),
                ),
            )
            imported += 1
        conn.commit()
        return jsonify(
            {
                "message": f"Imported {len(course_map)} course(s) and {imported} assignment(s).",
                "overview": db.recalculate_user(conn, _uid()),
            }
        )

    @app.post("/api/demo")
    @login_required
    @csrf_protect
    def api_demo():
        """Replace the account's data with a realistic sample semester."""
        conn = db.get_db()
        conn.execute("DELETE FROM assignments WHERE user_id = ?", (_uid(),))
        conn.execute("DELETE FROM courses WHERE user_id = ?", (_uid(),))

        for course in DEMO_COURSES:
            cursor = conn.execute(
                "INSERT INTO courses (user_id, name, code, term, credits, color, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (_uid(), course["name"], course["code"], course["term"], course["credits"], course["color"], db.utcnow()),
            )
            course_id = int(cursor.lastrowid)
            stamp = datetime(2026, 8, 20, tzinfo=timezone.utc)
            for offset, (title, category, score, max_score, weight, due) in enumerate(course["assignments"]):
                created = (stamp + timedelta(days=offset * 5)).isoformat(timespec="seconds")
                conn.execute(
                    "INSERT INTO assignments (course_id, user_id, title, category, score, max_score, weight, "
                    "due_date, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (course_id, _uid(), title, category, score, max_score, weight, due, created, created),
                )
        conn.execute("UPDATE users SET target_gpa = 3.5 WHERE id = ?", (_uid(),))
        conn.commit()
        return jsonify({"message": "Sample semester loaded.", "overview": db.recalculate_user(conn, _uid())})

    @app.delete("/api/data")
    @login_required
    @csrf_protect
    def api_wipe():
        conn = db.get_db()
        conn.execute("DELETE FROM assignments WHERE user_id = ?", (_uid(),))
        conn.execute("DELETE FROM courses WHERE user_id = ?", (_uid(),))
        conn.commit()
        return jsonify({"message": "All courses and assignments deleted."})


def _safe_float(value: Any, default: float) -> float:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return default
    if result != result or result in (float("inf"), float("-inf")):
        return default
    return result


app = create_app()


@app.cli.command("stats")
def stats_command() -> None:
    """Print row counts -- a quick sanity check on a deployed instance."""
    conn = db.get_db()
    users = conn.execute("SELECT COUNT(*) AS n FROM users").fetchone()["n"]
    courses = conn.execute("SELECT COUNT(*) AS n FROM courses").fetchone()["n"]
    click.echo(f"{users} user(s), {courses} course(s)")


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port, debug=os.environ.get("FLASK_DEBUG") == "1")
