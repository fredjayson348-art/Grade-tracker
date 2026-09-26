"""Grade computation engine.

Pure, dependency-free logic for turning graded items into course percentages,
letters, grade points, GPA and what-if projections. Every function here is
total: it accepts messy input and returns a result object rather than raising,
so callers (API, UI, tests) can rely on predictable shapes.

Two rollup modes are supported and detected automatically:

``weighted``
    Every item carries an explicit ``weight`` (a relative contribution to the
    final grade). The course percent is the weighted blend of item percents.

``categorical``
    At least one item has no explicit weight. Items are averaged within their
    category and categories share the course grade equally.

A course's *current* percent always reflects graded work only, so an unfinished
course still shows where you stand. The ``best``/``worst`` range additionally
accounts for outstanding work, and :func:`required_for_target` inverts the same
model to answer "what do I need from here?".
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping, Sequence

__all__ = [
    "DEFAULT_SCALE_RULES",
    "BUILTIN_SCALES",
    "SCALE_RULES_BY_KEY",
    "GradedItem",
    "CategoryGrade",
    "CourseGrade",
    "RequiredScore",
    "normalize_rules",
    "scale_rollup",
    "letter_for",
    "points_for",
    "classify",
    "coerce_item",
    "item_as_dict",
    "course_grade",
    "required_for_target",
    "what_if",
    "gpa_for",
    "summarize_terms",
    "term_sort_key",
    "trend_series",
]

ROUND_TO = 2
EPS = 1e-9


# --------------------------------------------------------------------------- #
# Grade scales
# --------------------------------------------------------------------------- #

DEFAULT_SCALE_RULES: list[dict[str, Any]] = [
    {"letter": "A", "min": 90.0, "points": 4.0},
    {"letter": "B", "min": 80.0, "points": 3.0},
    {"letter": "C", "min": 70.0, "points": 2.0},
    {"letter": "D", "min": 60.0, "points": 1.0},
    {"letter": "F", "min": 0.0, "points": 0.0},
]

PLUS_MINUS_SCALE_RULES: list[dict[str, Any]] = [
    {"letter": "A", "min": 90.0, "points": 4.0},
    {"letter": "B+", "min": 87.0, "points": 3.5},
    {"letter": "B", "min": 80.0, "points": 3.0},
    {"letter": "B-", "min": 77.0, "points": 2.7},
    {"letter": "C+", "min": 73.0, "points": 2.3},
    {"letter": "C", "min": 70.0, "points": 2.0},
    {"letter": "C-", "min": 67.0, "points": 1.7},
    {"letter": "D+", "min": 63.0, "points": 1.3},
    {"letter": "D", "min": 60.0, "points": 1.0},
    {"letter": "D-", "min": 57.0, "points": 0.7},
    {"letter": "F", "min": 0.0, "points": 0.0},
]

STRICT_SCALE_RULES: list[dict[str, Any]] = [
    {"letter": "A", "min": 93.0, "points": 4.0},
    {"letter": "A-", "min": 90.0, "points": 3.7},
    {"letter": "B+", "min": 87.0, "points": 3.3},
    {"letter": "B", "min": 83.0, "points": 3.0},
    {"letter": "B-", "min": 80.0, "points": 2.7},
    {"letter": "C+", "min": 77.0, "points": 2.3},
    {"letter": "C", "min": 73.0, "points": 2.0},
    {"letter": "C-", "min": 70.0, "points": 1.7},
    {"letter": "D", "min": 60.0, "points": 1.0},
    {"letter": "F", "min": 0.0, "points": 0.0},
]

BUILTIN_SCALES: list[dict[str, Any]] = [
    {
        "key": "common",
        "name": "Common US (A=90)",
        "description": "The scale most US schools use: A 90, B 80, C 70, D 60, F below.",
        "rules": DEFAULT_SCALE_RULES,
    },
    {
        "key": "plus_minus",
        "name": "Plus / Minus",
        "description": "Adds +/- bands around B, C and D for finer differentiation.",
        "rules": PLUS_MINUS_SCALE_RULES,
    },
    {
        "key": "strict",
        "name": "Strict (A=93)",
        "description": "A demanding curve: A 93, B 83, C 73, typical of honours programs.",
        "rules": STRICT_SCALE_RULES,
    },
]

SCALE_RULES_BY_KEY: dict[str, list[dict[str, Any]]] = {
    scale["key"]: scale["rules"] for scale in BUILTIN_SCALES
}


def normalize_rules(rules: Any) -> list[dict[str, Any]]:
    """Coerce arbitrary user input into a valid, descending rule list.

    Invalid entries are dropped rather than raising, and a terminal bucket at
    0% is always present so :func:`letter_for` never returns ``None`` for a
    numeric percent.
    """
    if isinstance(rules, Mapping):
        rules = rules.get("rules", [])
    if not isinstance(rules, Sequence) or isinstance(rules, (str, bytes)):
        return [dict(rule) for rule in DEFAULT_SCALE_RULES]

    cleaned: list[dict[str, Any]] = []
    for raw in rules:
        if not isinstance(raw, Mapping):
            continue
        letter = str(raw.get("letter", "")).strip()
        if not letter:
            continue
        minimum = _as_float(raw.get("min"))
        if minimum is None:
            continue
        points = _as_float(raw.get("points"), 0.0) or 0.0
        cleaned.append({"letter": letter, "min": minimum, "points": points})

    if not cleaned:
        return [dict(rule) for rule in DEFAULT_SCALE_RULES]

    cleaned.sort(key=lambda rule: rule["min"], reverse=True)
    if cleaned[-1]["min"] > 0:
        cleaned.append({"letter": "F", "min": 0.0, "points": 0.0})
    return cleaned


def scale_rollup(percent: float | None, rules: Any = None) -> dict[str, Any]:
    """Classify ``percent`` against ``rules``.

    Returns ``{"percent", "letter", "points", "next", "to_next"}`` where
    ``next`` is the next higher band and ``to_next`` the points needed to reach
    it (``None`` for the top band).
    """
    if percent is None:
        return {"percent": None, "letter": None, "points": None, "next": None, "to_next": None}

    value = round(float(percent), ROUND_TO)
    normalized = normalize_rules(rules)

    for index, rule in enumerate(normalized):
        if value >= rule["min"] - EPS:
            above = normalized[index - 1] if index > 0 else None
            return {
                "percent": value,
                "letter": rule["letter"],
                "points": rule["points"],
                "next": None if above is None else above["letter"],
                "to_next": None if above is None else round(above["min"] - value, ROUND_TO),
            }

    floor = normalized[-1]
    return {
        "percent": value,
        "letter": floor["letter"],
        "points": floor["points"],
        "next": None,
        "to_next": None,
    }


def letter_for(percent: float | None, rules: Any = None) -> str | None:
    """Return the letter band for ``percent``, or ``None`` when ungraded."""
    if percent is None:
        return None
    return scale_rollup(percent, rules)["letter"]


def points_for(percent: float | None, rules: Any = None) -> float | None:
    """Return grade points for ``percent``, or ``None`` when ungraded."""
    if percent is None:
        return None
    return scale_rollup(percent, rules)["points"]


def classify(percent: float | None) -> str:
    """Return a CSS-friendly tone (``excellent``/``good``/... ) for a percent."""
    if percent is None:
        return "ungraded"
    if percent >= 90:
        return "excellent"
    if percent >= 80:
        return "good"
    if percent >= 70:
        return "fair"
    if percent >= 60:
        return "weak"
    return "poor"


# --------------------------------------------------------------------------- #
# Items
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class GradedItem:
    """One scored piece of work inside a course."""

    id: int | None = None
    title: str = ""
    category: str = "General"
    score: float | None = None
    max_score: float = 100.0
    weight: float | None = None
    due_date: str | None = None
    created_at: str | None = None
    excluded: bool = False

    @property
    def is_graded(self) -> bool:
        """A score only counts when it exists and the maximum is usable."""
        return (
            self.score is not None
            and not self.excluded
            and self.max_score is not None
            and self.max_score > 0
        )

    @property
    def percent(self) -> float:
        return round((float(self.score) / float(self.max_score)) * 100.0, ROUND_TO)

    @property
    def category_key(self) -> str:
        return (self.category or "General").strip() or "General"


def _as_float(value: Any, default: float | None = None) -> float | None:
    if value is None or isinstance(value, bool):
        return default
    try:
        result = float(value)
    except (TypeError, ValueError):
        return default
    if result != result or result in (float("inf"), float("-inf")):
        return default
    return result


def _get(raw: Any, name: str, default: Any = None) -> Any:
    if isinstance(raw, Mapping):
        return raw.get(name, default)
    keys = getattr(raw, "keys", None)
    if callable(keys):
        # sqlite3.Row and numpy-style records support item access without
        # registering as a Mapping, so try that before falling back to
        # attribute access.
        try:
            return raw[name]
        except (KeyError, IndexError, TypeError):
            return default
    return getattr(raw, name, default)


def coerce_item(raw: Any) -> GradedItem:
    """Build a :class:`GradedItem` from a dataclass, mapping, or object.

    Database rows (sqlite3.Row, dicts) and JSON payloads both flow through
    here, which keeps the engine independent of the storage layer.
    """
    max_score = _as_float(_get(raw, "max_score", 100.0), 100.0)
    if max_score is None:
        max_score = 100.0

    weight = _as_float(_get(raw, "weight"))
    if weight is not None and weight < 0:
        weight = None

    excluded = _get(raw, "excluded", False)
    if isinstance(excluded, str):
        excluded = excluded.strip().casefold() in {"1", "true", "yes", "on"}

    item_id = _get(raw, "id")
    if item_id is not None:
        try:
            item_id = int(item_id)
        except (TypeError, ValueError):
            item_id = None

    return GradedItem(
        id=item_id,
        title=str(_get(raw, "title", "") or ""),
        category=str(_get(raw, "category", "General") or "General"),
        score=_as_float(_get(raw, "score")),
        max_score=max_score,
        weight=weight,
        due_date=_get(raw, "due_date"),
        created_at=_get(raw, "created_at"),
        excluded=bool(excluded),
    )


def _clean(items: Iterable[Any]) -> list[GradedItem]:
    return [coerce_item(item) for item in items]


def item_as_dict(item: GradedItem) -> dict[str, Any]:
    return {
        "id": item.id,
        "title": item.title,
        "category": item.category_key,
        "score": item.score,
        "max_score": item.max_score,
        "weight": item.weight,
        "percent": item.percent if item.is_graded else None,
        "due_date": item.due_date,
        "created_at": item.created_at,
        "excluded": item.excluded,
        "is_graded": item.is_graded,
    }


# --------------------------------------------------------------------------- #
# Rollups
# --------------------------------------------------------------------------- #


@dataclass
class CategoryGrade:
    name: str
    percent: float | None
    weight: float
    items: list[GradedItem] = field(default_factory=list)

    @property
    def graded(self) -> list[GradedItem]:
        return [item for item in self.items if item.is_graded]

    @property
    def pending(self) -> list[GradedItem]:
        return [item for item in self.items if not item.excluded and item.score is None]

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "percent": self.percent,
            "weight": round(self.weight, ROUND_TO),
            "graded_count": len(self.graded),
            "pending_count": len(self.pending),
            "items": [item_as_dict(item) for item in self.items],
        }


@dataclass
class CourseGrade:
    """The computed state of one course."""

    percent: float | None
    letter: str | None
    points: float | None
    mode: str
    categories: list[CategoryGrade]
    graded_count: int
    total_count: int
    pending_count: int
    excluded_count: int
    lowest: float | None
    highest: float | None
    best: float | None
    worst: float | None

    @property
    def tone(self) -> str:
        return classify(self.percent)

    @property
    def is_graded(self) -> bool:
        return self.percent is not None

    def as_dict(self) -> dict[str, Any]:
        return {
            "percent": self.percent,
            "letter": self.letter,
            "points": self.points,
            "tone": self.tone,
            "mode": self.mode,
            "graded_count": self.graded_count,
            "total_count": self.total_count,
            "pending_count": self.pending_count,
            "excluded_count": self.excluded_count,
            "lowest": self.lowest,
            "highest": self.highest,
            "best": self.best,
            "worst": self.worst,
            "categories": [category.as_dict() for category in self.categories],
        }


def _weighted_mean(pairs: Sequence[tuple[float, float]]) -> float | None:
    """Weighted mean of ``(value, weight)`` pairs; ``None`` with no weight mass."""
    total_weight = sum(weight for _, weight in pairs)
    if total_weight <= EPS:
        return None
    return round(sum(value * weight for value, weight in pairs) / total_weight, ROUND_TO)


def _equal_mean(values: Sequence[float]) -> float | None:
    if not values:
        return None
    return round(sum(values) / len(values), ROUND_TO)


def _mass(item: GradedItem) -> float:
    """An item's share within its category: its weight, or 1 when unweighted."""
    return 1.0 if item.weight is None else float(item.weight)


def _group_categories(items: Sequence[GradedItem]) -> list[tuple[str, list[GradedItem]]]:
    """Group items by category, preserving first-seen order and merging case."""
    order: list[str] = []
    groups: dict[str, list[GradedItem]] = {}
    display: dict[str, str] = {}
    for item in items:
        key = item.category_key.casefold()
        if key not in groups:
            groups[key] = []
            display[key] = item.category_key
            order.append(key)
        groups[key].append(item)
    return [(display[key], groups[key]) for key in order]


def _detect_mode(items: Sequence[GradedItem]) -> str:
    """``weighted`` when every item carries an explicit weight."""
    if not items:
        return "categorical"
    return "weighted" if all(item.weight is not None for item in items) else "categorical"


def _category_percent(items: Sequence[GradedItem]) -> float | None:
    graded = [item for item in items if item.is_graded]
    if not graded:
        return None
    if all(item.weight is not None for item in graded):
        return _weighted_mean([(item.percent, float(item.weight or 0.0)) for item in graded])
    return _equal_mean([item.percent for item in graded])


def _contribution(items: Sequence[GradedItem], mode: str) -> tuple[float, float, float]:
    """Linear decomposition of a course percent as ``(known, open, total)``.

    The course percent equals ``(known + assume * open) / total`` for any
    assumed percent ``x`` on the not-yet-graded work. This identity is what
    makes worst/best case projections and :func:`required_for_target` exact
    rather than approximate.
    """
    if not items:
        return (0.0, 0.0, 0.0)

    if mode == "weighted":
        total = sum(_mass(item) for item in items)
        if total <= EPS:
            return _contribution(items, "categorical")
        known = sum(item.percent * _mass(item) for item in items if item.is_graded)
        open_mass = sum(_mass(item) for item in items if not item.excluded and item.score is None)
        return (known, open_mass, total)

    known = 0.0
    open_value = 0.0
    groups = _group_categories(items)
    total_share = float(len(groups))
    if total_share <= EPS:
        return (0.0, 0.0, 0.0)
    for _, group in groups:
        graded_pct = _category_percent(group)
        if graded_pct is not None:
            known += graded_pct
        pending = [item for item in group if not item.excluded and item.score is None]
        if pending:
            open_value += float(len(pending))
    return (known, open_value, total_share)


def _percent(known: float, open: float, total: float, assume: float) -> float | None:
    if total <= EPS:
        return None
    return round((known + assume * open) / total, ROUND_TO)


def course_grade(items: Iterable[Any], rules: Any = None) -> CourseGrade:
    """Roll a course's items up into a percent, letter, grade points and range.

    The reported percent reflects graded work only. ``best``/``worst`` bracket
    the outcome once outstanding work lands, and ``mode`` records which
    rollup rule was applied so the UI can explain the math.
    """
    cleaned = _clean(items)
    active = [item for item in cleaned if not item.excluded]
    graded = [item for item in active if item.is_graded]
    pending = [item for item in active if item.score is None]
    mode = _detect_mode(active)

    percent: float | None = None
    best: float | None = None
    worst: float | None = None

    if graded:
        g_known, _, g_total = _contribution(graded, mode)
        percent = _percent(g_known, 0.0, g_total, 0.0)
    if active:
        known, open_mass, total_mass = _contribution(active, mode)
        worst = _percent(known, open_mass, total_mass, 0.0)
        best = _percent(known, open_mass, total_mass, 100.0)
        if not pending:
            worst = best = percent

    groups = _group_categories(active)
    categories: list[CategoryGrade] = []
    for name, group in groups:
        share = 100.0 / len(groups) if mode == "categorical" else sum(_mass(item) for item in group)
        categories.append(
            CategoryGrade(name=name, percent=_category_percent(group), weight=share, items=list(group))
        )

    percent_values = [item.percent for item in graded]
    rollup = scale_rollup(percent, rules)

    return CourseGrade(
        percent=percent,
        letter=rollup["letter"],
        points=rollup["points"],
        mode=mode,
        categories=categories,
        graded_count=len(graded),
        total_count=len(active),
        pending_count=len(pending),
        excluded_count=len(cleaned) - len(active),
        lowest=min(percent_values) if percent_values else None,
        highest=max(percent_values) if percent_values else None,
        best=best,
        worst=worst,
    )


# --------------------------------------------------------------------------- #
# What-if
# --------------------------------------------------------------------------- #


@dataclass
class RequiredScore:
    """The percent needed on remaining work to land on a target."""

    status: str  # "needed" | "secured" | "impossible" | "unavailable"
    required_percent: float | None
    target_percent: float
    current_percent: float | None
    open_items: int
    open_mass: float
    message: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "required_percent": self.required_percent,
            "target_percent": self.target_percent,
            "current_percent": self.current_percent,
            "open_items": self.open_items,
            "message": self.message,
        }


def required_for_target(items: Iterable[Any], target_percent: float, rules: Any = None) -> RequiredScore:
    """Solve for the average percent needed on ungraded work to hit a target.

    The answer is a single number because the question a student actually has
    mid-semester is "what average do the rest of my work need?", not a
    different number per remaining assignment.
    """
    cleaned = [item for item in _clean(items) if not item.excluded]
    target = round(float(target_percent), ROUND_TO)
    graded = [item for item in cleaned if item.is_graded]
    pending = [item for item in cleaned if item.score is None]
    target_letter = scale_rollup(target, rules)["letter"]
    plural = "s" if len(pending) != 1 else ""

    mode = _detect_mode(cleaned)
    g_known, _, g_total = _contribution(graded, mode)
    current_percent = _percent(g_known, 0.0, g_total, 0.0)

    if not pending:
        if current_percent is not None and current_percent >= target - EPS:
            return RequiredScore(
                "secured", None, target, current_percent, 0, 0.0,
                f"Everything is graded and you are already at {current_percent}% "
                f"-- the {target_letter} goal is met.",
            )
        return RequiredScore(
            "unavailable", None, target, current_percent, 0, 0.0,
            "Everything is graded, so the final grade is locked in.",
        )

    if not graded:
        return RequiredScore(
            "needed", target, target, None, len(pending), float(len(pending)),
            f"Nothing is graded yet -- aim for {target}% ({target_letter}) across "
            f"the {len(pending)} remaining item{plural}.",
        )

    known, open_mass, total_mass = _contribution(cleaned, mode)

    if open_mass <= EPS:
        secured = _percent(known, 0.0, total_mass, 0.0) or 0.0
        if secured >= target - EPS:
            return RequiredScore(
                "secured", None, target, current_percent, len(pending), 0.0,
                f"Your grade is locked in at {secured}% -- the {target_letter} goal is already met.",
            )
        return RequiredScore(
            "impossible", None, target, current_percent, len(pending), 0.0,
            "No outstanding work carries weight, so the grade cannot move.",
        )

    solved = (target * total_mass - known) / open_mass
    if solved <= 0:
        return RequiredScore(
            "secured", None, target, current_percent, len(pending), open_mass,
            f"You are guaranteed {_percent(known, open_mass, total_mass, 0.0)}% "
            f"even if every remaining item scores zero.",
        )
    if solved > 100 + EPS:
        return RequiredScore(
            "impossible", round(solved, ROUND_TO), target, current_percent, len(pending), open_mass,
            f"{target_letter} ({target}%) is out of reach -- it would take "
            f"{round(solved, ROUND_TO)}%, more than the maximum possible.",
        )

    required = round(solved, ROUND_TO)
    return RequiredScore(
        "needed", required, target, current_percent, len(pending), open_mass,
        f"Average {required}% across your {len(pending)} remaining item{plural} "
        f"to finish at {target}% ({target_letter}).",
    )


def what_if(items: Iterable[Any], hypothesis: Any, rules: Any = None) -> dict[str, Any]:
    """Recompute a course with a hypothetical assignment folded in.

    ``hypothesis`` accepts the same fields as an item; a ``score`` of ``None``
    models "what if this counts as zero", the pessimistic bound.
    """
    cleaned = _clean(items)
    extra = coerce_item(hypothesis)
    before = course_grade(cleaned, rules)
    after = course_grade([*cleaned, extra], rules)
    delta = (
        round(after.percent - before.percent, ROUND_TO)
        if after.percent is not None and before.percent is not None
        else None
    )
    return {
        "before": before.as_dict(),
        "after": after.as_dict(),
        "added": item_as_dict(extra),
        "delta": delta,
    }


# --------------------------------------------------------------------------- #
# GPA
# --------------------------------------------------------------------------- #


def gpa_for(records: Iterable[Any], rules: Any = None) -> dict[str, Any]:
    """Compute credit-weighted GPA from course records.

    Each record needs ``credits`` plus either ``percent`` or ``points``.
    Courses without a grade are counted in ``ungraded_courses`` so the UI can
    be honest about what is not yet included in the average.
    """
    earned_points = 0.0
    attempted = 0.0
    graded = 0
    ungraded = 0
    letters: list[str] = []

    for record in records:
        credits = _as_float(_get(record, "credits"), 0.0) or 0.0
        if credits < 0:
            credits = 0.0
        percent = _as_float(_get(record, "percent"))
        if percent is None:
            ungraded += 1
            continue
        points = _as_float(_get(record, "points"))
        if points is None:
            points = points_for(percent, rules) or 0.0
        earned_points += points * credits
        attempted += credits
        graded += 1
        letter = letter_for(percent, rules)
        if letter:
            letters.append(letter)

    return {
        "gpa": round(earned_points / attempted, ROUND_TO) if attempted > EPS else None,
        "earned_points": round(earned_points, ROUND_TO),
        "attempted_credits": round(attempted, ROUND_TO),
        "graded_courses": graded,
        "ungraded_courses": ungraded,
        "letters": letters,
    }


def term_sort_key(term: str) -> tuple[int, float, str]:
    """Chronological ordering key for labels like 'Spring 2026'.

    Falls back gracefully for labels that carry no year or season, so unusual
    term names still sort deterministically instead of raising.
    """
    seasons = {"winter": 0.0, "spring": 1.0, "summer": 2.0, "fall": 3.0, "autumn": 3.0}
    lowered = (term or "").casefold()
    digits = ""
    for char in lowered:
        if char.isdigit():
            digits += char
        elif digits:
            break
    year = int(digits[:4]) if len(digits) >= 4 else 0
    season = next((value for name, value in seasons.items() if name in lowered), 0.0)
    return (year, season, lowered)


def summarize_terms(records: Iterable[Any], rules: Any = None) -> dict[str, Any]:
    """Per-term and cumulative GPA, ordered most recent term first."""
    terms: dict[str, list[Any]] = {}
    for record in records:
        term = str(_get(record, "term", "") or "Unscheduled")
        terms.setdefault(term, []).append(record)

    rows = []
    for term, items in terms.items():
        stats = gpa_for(items, rules)
        percents = [value for value in (_as_float(_get(item, "percent")) for item in items) if value is not None]
        rows.append(
            {
                "term": term,
                "gpa": stats["gpa"],
                "credits": stats["attempted_credits"],
                "courses": len(items),
                "graded_courses": stats["graded_courses"],
                "ungraded_courses": stats["ungraded_courses"],
                "average": round(sum(percents) / len(percents), ROUND_TO) if percents else None,
            }
        )

    rows.sort(key=lambda row: term_sort_key(row["term"]), reverse=True)
    graded_rows = [row for row in rows if row["gpa"] is not None]
    return {
        "terms": rows,
        "cumulative": gpa_for(list(records), rules),
        "best_term": max(graded_rows, key=lambda row: row["gpa"], default=None),
    }


def trend_series(items: Iterable[Any], rules: Any = None, limit: int = 40) -> list[dict[str, Any]]:
    """Running course percent as work is graded, for the trend sparkline.

    Items are ordered oldest first; each point is the rollup of every graded
    item up to and including that one, so the line shows how the grade moved as
    the semester progressed.
    """
    cleaned = sorted(
        [item for item in _clean(items) if not item.excluded],
        key=lambda item: (str(item.created_at or item.due_date or ""), item.id or 0),
    )
    series: list[dict[str, Any]] = []
    accumulated: list[GradedItem] = []
    for item in cleaned:
        accumulated.append(item)
        grade = course_grade(accumulated, rules)
        if grade.percent is None:
            continue
        series.append(
            {
                "label": item.title or item.category_key,
                "date": item.due_date or item.created_at,
                "percent": grade.percent,
                "letter": grade.letter,
            }
        )
    return series[-limit:] if limit else series
