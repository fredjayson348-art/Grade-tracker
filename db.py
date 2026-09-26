"""SQLite storage for the grade tracker.

The schema is created on first use and every statement is idempotent, so the
same code path serves a fresh laptop database and a deployed instance. Column
additions are handled by a small migration table rather than by ``ALTER TABLE``
attempts in a bare ``try``, which keeps old databases upgradeable safely.
"""

from __future__ import annotations

import json
import os
import sqlite3
from datetime import datetime, timezone
from typing import Any, Iterable

import click
from flask import current_app, g

import grading

SCHEMA_VERSION = 2

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    username           TEXT    NOT NULL UNIQUE COLLATE NOCASE,
    password           TEXT    NOT NULL,
    display_name       TEXT    NOT NULL DEFAULT '',
    target_gpa         REAL,
    theme              TEXT    NOT NULL DEFAULT 'system',
    default_scale_id   INTEGER REFERENCES scales(id) ON DELETE SET NULL,
    created_at         TEXT    NOT NULL
);

CREATE TABLE IF NOT EXISTS scales (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    key         TEXT    NOT NULL DEFAULT 'custom',
    name        TEXT    NOT NULL,
    description TEXT    NOT NULL DEFAULT '',
    rules       TEXT    NOT NULL,
    is_default  INTEGER NOT NULL DEFAULT 0,
    created_at  TEXT    NOT NULL
);

CREATE TABLE IF NOT EXISTS courses (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name       TEXT    NOT NULL,
    code       TEXT    NOT NULL DEFAULT '',
    term       TEXT    NOT NULL DEFAULT '',
    credits    REAL    NOT NULL DEFAULT 1.0,
    scale_id   INTEGER REFERENCES scales(id) ON DELETE SET NULL,
    color      TEXT    NOT NULL DEFAULT 'indigo',
    archived   INTEGER NOT NULL DEFAULT 0,
    created_at TEXT    NOT NULL
);

CREATE TABLE IF NOT EXISTS assignments (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    course_id  INTEGER NOT NULL REFERENCES courses(id) ON DELETE CASCADE,
    user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title      TEXT    NOT NULL,
    category   TEXT    NOT NULL DEFAULT 'General',
    score      REAL,
    max_score  REAL    NOT NULL DEFAULT 100,
    weight     REAL,
    due_date   TEXT,
    excluded   INTEGER NOT NULL DEFAULT 0,
    created_at TEXT    NOT NULL,
    updated_at TEXT    NOT NULL
);

CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_courses_user ON courses(user_id, term);
CREATE INDEX IF NOT EXISTS idx_assignments_course ON assignments(course_id);
CREATE INDEX IF NOT EXISTS idx_assignments_user ON assignments(user_id);
CREATE UNIQUE INDEX IF NOT EXISTS idx_scales_user_key ON scales(user_id, key);
"""

#: Columns added after the initial release, applied via :func:`migrate`.
MIGRATIONS: dict[int, tuple[str, ...]] = {
    2: (
        "ALTER TABLE users ADD COLUMN display_name TEXT NOT NULL DEFAULT ''",
        "ALTER TABLE users ADD COLUMN target_gpa REAL",
        "ALTER TABLE users ADD COLUMN theme TEXT NOT NULL DEFAULT 'system'",
        "ALTER TABLE users ADD COLUMN default_scale_id INTEGER",
    ),
}

PALETTE = ("indigo", "teal", "amber", "rose", "violet", "emerald", "sky", "orange")


def utcnow() -> str:
    """Timestamp used for every ``created_at``/``updated_at`` column."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def today() -> str:
    return datetime.now(timezone.utc).date().isoformat()


def connect(database: str) -> sqlite3.Connection:
    """Open a tuned connection: dict rows, foreign keys enforced, WAL on."""
    conn = sqlite3.connect(database, detect_types=sqlite3.PARSE_DECLTYPES)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    if database != ":memory:":
        conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA busy_timeout = 5000")
    return conn


def get_db() -> sqlite3.Connection:
    """Return the request-scoped connection, opening it on first use."""
    if "db" not in g:
        g.db = connect(current_app.config["DATABASE"])
    return g.db


def close_db(_exc: BaseException | None = None) -> None:
    conn = g.pop("db", None)
    if conn is not None:
        conn.close()


def init_db(database: str) -> None:
    """Create or upgrade the schema at ``database``."""
    directory = os.path.dirname(os.path.abspath(database))
    if directory:
        os.makedirs(directory, exist_ok=True)
    conn = connect(database)
    try:
        conn.executescript(SCHEMA)
        _migrate(conn)
        conn.commit()
    finally:
        conn.close()


def _migrate(conn: sqlite3.Connection) -> None:
    row = conn.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()
    current = int(row["value"]) if row else 1
    for version in range(current, SCHEMA_VERSION + 1):
        for statement in MIGRATIONS.get(version, ()):
            try:
                conn.execute(statement)
            except sqlite3.OperationalError as exc:
                if "duplicate column name" not in str(exc).lower():
                    raise
    conn.execute(
        "INSERT INTO meta (key, value) VALUES ('schema_version', ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (str(SCHEMA_VERSION),),
    )


# --------------------------------------------------------------------------- #
# Scales
# --------------------------------------------------------------------------- #


def seed_scales(conn: sqlite3.Connection, user_id: int) -> int:
    """Give a new user the three built-in scales and return the default's id."""
    default_id: int | None = None
    for scale in grading.BUILTIN_SCALES:
        conn.execute(
            "INSERT INTO scales (user_id, key, name, description, rules, is_default, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT(user_id, key) DO NOTHING",
            (
                user_id,
                scale["key"],
                scale["name"],
                scale["description"],
                json.dumps(scale["rules"]),
                1 if scale["key"] == "common" else 0,
                utcnow(),
            ),
        )
    row = conn.execute(
        "SELECT id FROM scales WHERE user_id = ? AND key = 'common'", (user_id,)
    ).fetchone()
    default_id = row["id"] if row else None
    return default_id or 0


def rules_from_row(row: Any) -> list[dict[str, Any]]:
    """Decode a scale's stored JSON rules, tolerating corruption."""
    try:
        return grading.normalize_rules(json.loads(row["rules"]))
    except (TypeError, ValueError, KeyError, IndexError):
        return grading.normalize_rules(None)


def create_user(conn: sqlite3.Connection, username: str, password_hash: str, display_name: str = "") -> int:
    cursor = conn.execute(
        "INSERT INTO users (username, password, display_name, created_at) VALUES (?, ?, ?, ?)",
        (username, password_hash, display_name or username, utcnow()),
    )
    user_id = int(cursor.lastrowid)
    default_scale = seed_scales(conn, user_id)
    conn.execute("UPDATE users SET default_scale_id = ? WHERE id = ?", (default_scale, user_id))
    return user_id


def find_user(conn: sqlite3.Connection, user_id: int) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()


def default_rules_for(conn: sqlite3.Connection, user_id: int) -> Any:
    """The rule list a new course inherits from the user's default scale."""
    row = conn.execute(
        "SELECT s.rules FROM users u LEFT JOIN scales s ON s.id = u.default_scale_id WHERE u.id = ?",
        (user_id,),
    ).fetchone()
    if row and row["rules"]:
        return rules_from_row(row)
    return grading.DEFAULT_SCALE_RULES


def scale_rules_for_course(conn: sqlite3.Connection, course: Any) -> Any:
    """Rules for a course, falling back to the user default when unset."""
    if course["scale_id"]:
        row = conn.execute("SELECT rules FROM scales WHERE id = ?", (course["scale_id"],)).fetchone()
        if row:
            return rules_from_row(row)
    return default_rules_for(conn, course["user_id"])


# --------------------------------------------------------------------------- #
# Courses and assignments
# --------------------------------------------------------------------------- #


def list_courses(conn: sqlite3.Connection, user_id: int, include_archived: bool = False) -> list[sqlite3.Row]:
    """Courses for a user: active first, then newest term, then by name.

    Sorting happens in Python because term labels such as "Spring 2026" and
    "Fall 2026" are not chronological as plain strings; the engine already owns
    that rule, so reuse it instead of reimplementing it in SQL.
    """
    clause = "" if include_archived else " AND archived = 0"
    rows = conn.execute(
        f"SELECT * FROM courses WHERE user_id = ?{clause} ORDER BY archived, name COLLATE NOCASE",  # noqa: S608
        (user_id,),
    ).fetchall()

    def sort_key(row: sqlite3.Row) -> tuple[int, int, float, str]:
        year, season, _ = grading.term_sort_key(row["term"])
        return (row["archived"], -year, -season, row["name"].casefold())

    return sorted(rows, key=sort_key)


def get_course(conn: sqlite3.Connection, user_id: int, course_id: int) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM courses WHERE id = ? AND user_id = ?", (course_id, user_id)
    ).fetchone()


def list_assignments(conn: sqlite3.Connection, user_id: int, course_id: int | None = None) -> list[sqlite3.Row]:
    if course_id is None:
        return conn.execute(
            "SELECT * FROM assignments WHERE user_id = ? "
            "ORDER BY (due_date IS NULL), due_date, id",
            (user_id,),
        ).fetchall()
    return conn.execute(
        "SELECT * FROM assignments WHERE user_id = ? AND course_id = ? "
        "ORDER BY (due_date IS NULL), due_date, id",
        (user_id, course_id),
    ).fetchall()


def course_payload(conn: sqlite3.Connection, course: Any, items: Iterable[Any] | None = None) -> dict[str, Any]:
    """Everything the UI needs about one course, with grades computed."""
    rules = scale_rules_for_course(conn, course)
    rows = list(items) if items is not None else list_assignments(conn, course["user_id"], course["id"])
    grade = grading.course_grade(rows, rules)
    return {
        "id": course["id"],
        "name": course["name"],
        "code": course["code"],
        "term": course["term"],
        "credits": course["credits"],
        "color": course["color"],
        "archived": bool(course["archived"]),
        "scale_id": course["scale_id"],
        "grade": grade.as_dict(),
        "trend": grading.trend_series(rows, rules),
        "assignments": [grading.item_as_dict(grading.coerce_item(row)) for row in rows],
    }


def recalculate_user(conn: sqlite3.Connection, user_id: int) -> dict[str, Any]:
    """Dashboard-level aggregate for a user."""
    courses = list_courses(conn, user_id, include_archived=False)
    payloads = [course_payload(conn, course) for course in courses]
    rules = default_rules_for(conn, user_id)

    records = [
        {
            "id": payload["id"],
            "name": payload["name"],
            "term": payload["term"],
            "credits": payload["credits"],
            "percent": payload["grade"]["percent"],
            "points": payload["grade"]["points"],
        }
        for payload in payloads
    ]

    stats = grading.gpa_for(records, rules)
    terms = grading.summarize_terms(records, rules)
    percents = [record["percent"] for record in records if record["percent"] is not None]

    upcoming = [
        {
            "id": row["id"],
            "title": row["title"],
            "category": row["category"],
            "due_date": row["due_date"],
            "max_score": row["max_score"],
            "weight": row["weight"],
            "course_id": row["course_id"],
            "course_name": row["course_name"] if "course_name" in row.keys() else "",
            "course_color": row["course_color"] if "course_color" in row.keys() else "indigo",
        }
        for row in conn.execute(
            "SELECT a.*, c.name AS course_name, c.color AS course_color FROM assignments a "
            "JOIN courses c ON c.id = a.course_id "
            "WHERE a.user_id = ? AND a.score IS NULL AND a.excluded = 0 AND c.archived = 0 "
            "ORDER BY (a.due_date IS NULL), a.due_date LIMIT 8",
            (user_id,),
        ).fetchall()
    ]

    target = find_user(conn, user_id)["target_gpa"]
    gap = None
    if target and stats["gpa"] is not None:
        gap = round(target - stats["gpa"], grading.ROUND_TO)

    return {
        "courses": payloads,
        "gpa": stats["gpa"],
        "earned_points": stats["earned_points"],
        "attempted_credits": stats["attempted_credits"],
        "graded_courses": stats["graded_courses"],
        "ungraded_courses": stats["ungraded_courses"],
        "average": round(sum(percents) / len(percents), grading.ROUND_TO) if percents else None,
        "best_course": max(
            (payload for payload in payloads if payload["grade"]["percent"] is not None),
            key=lambda payload: payload["grade"]["percent"],
            default=None,
        ),
        "worst_course": min(
            (payload for payload in payloads if payload["grade"]["percent"] is not None),
            key=lambda payload: payload["grade"]["percent"],
            default=None,
        ),
        "terms": terms["terms"],
        "best_term": terms["best_term"],
        "target_gpa": target,
        "target_gap": gap,
        "upcoming": upcoming,
    }


def next_color(conn: sqlite3.Connection, user_id: int) -> str:
    """Pick the least-used palette colour so new courses stay visually distinct."""
    used = {
        row["color"]
        for row in conn.execute("SELECT DISTINCT color FROM courses WHERE user_id = ?", (user_id,))
    }
    for color in PALETTE:
        if color not in used:
            return color
    return PALETTE[len(list_courses(conn, user_id, include_archived=True)) % len(PALETTE)]


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #


@click.command("init-db")
def init_db_command() -> None:
    """Create the database and its tables."""
    init_db(current_app.config["DATABASE"])
    click.echo(f"Initialised {current_app.config['DATABASE']}")
