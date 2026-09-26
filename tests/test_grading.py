"""Tests for the grading engine: rollups, GPA and what-if solving."""

from __future__ import annotations

import pytest

import grading


def item(**kwargs):
    return grading.coerce_item(kwargs)


# --------------------------------------------------------------- scales


def test_default_scale_letters():
    assert grading.letter_for(95) == "A"
    assert grading.letter_for(90) == "A"
    assert grading.letter_for(89.9) == "B"
    assert grading.letter_for(0) == "F"
    assert grading.letter_for(100) == "A"
    assert grading.letter_for(None) is None


def test_points_follow_letters():
    assert grading.points_for(95) == 4.0
    assert grading.points_for(75) == 2.0
    assert grading.points_for(10) == 0.0


def test_custom_scale_is_honoured():
    rules = [
        {"letter": "A+", "min": 97, "points": 4.0},
        {"letter": "A", "min": 93, "points": 4.0},
        {"letter": "F", "min": 0, "points": 0.0},
    ]
    assert grading.letter_for(95, rules) == "A"
    assert grading.letter_for(97, rules) == "A+"
    assert grading.letter_for(92, rules) == "F"


def test_rules_are_sorted_and_get_a_floor():
    rules = grading.normalize_rules([
        {"letter": "C", "min": 70, "points": 2},
        {"letter": "A", "min": 90, "points": 4},
    ])
    assert [rule["letter"] for rule in rules] == ["A", "C", "F"]


def test_junk_rules_fall_back_to_the_default():
    assert grading.normalize_rules(None) == grading.DEFAULT_SCALE_RULES
    assert grading.normalize_rules("nonsense") == grading.DEFAULT_SCALE_RULES
    assert grading.normalize_rules([{"letter": "", "min": 50}, {"nope": 1}]) == grading.DEFAULT_SCALE_RULES
    assert grading.normalize_rules([{"letter": "A", "min": "abc"}]) == grading.DEFAULT_SCALE_RULES


def test_to_next_reports_the_gap():
    assert grading.scale_rollup(85)["to_next"] == 5.0
    assert grading.scale_rollup(95)["next"] is None


# ------------------------------------------------------------- rollups


def test_equal_weights_average():
    grade = grading.course_grade([{"score": 80}, {"score": 100}, {"score": 60}])
    assert grade.percent == 80.0
    assert grade.mode == "categorical"
    assert grade.letter == "B"


def test_categories_share_the_course_equally():
    grade = grading.course_grade(
        [
            {"category": "Homework", "score": 80},
            {"category": "Homework", "score": 100},
            {"category": "Exam", "score": 60},
        ]
    )
    # Homework averages 90, the exam is 60, and the two categories split the course.
    assert grade.percent == 75.0
    assert grade.letter == "C"


def test_category_names_merge_case_insensitively():
    grade = grading.course_grade(
        [{"category": "homework", "score": 90}, {"category": "HomeWork", "score": 70}]
    )
    assert len(grade.categories) == 1
    assert grade.percent == 80.0


def test_explicit_weights_switch_to_weighted_mode():
    grade = grading.course_grade(
        [
            {"category": "Homework", "score": 100, "weight": 10},
            {"category": "Exam", "score": 60, "weight": 90},
        ]
    )
    assert grade.mode == "weighted"
    assert grade.percent == 64.0
    assert [category.weight for category in grade.categories] == [10, 90]


def test_weights_are_relative_not_percentages():
    grade = grading.course_grade([{"score": 100, "weight": 1}, {"score": 50, "weight": 3}])
    assert grade.percent == 62.5


def test_mixed_weights_fall_back_to_categories():
    grade = grading.course_grade(
        [{"category": "HW", "score": 100, "weight": 50}, {"category": "HW", "score": 0}, {"category": "Exam", "score": 90}]
    )
    assert grade.mode == "categorical"
    assert grade.percent == 70.0  # HW averages 50, Exam is 90 -> 70


def test_scores_normalise_against_the_maximum():
    grade = grading.course_grade([{"score": 18, "max_score": 20}, {"score": 45, "max_score": 50}])
    assert grade.percent == 90.0
    assert grade.letter == "A"


def test_ungraded_items_only_affect_the_range():
    items = [
        {"score": 80, "weight": 50},
        {"score": 100, "weight": 50},
        {"score": None, "weight": 50},
        {"score": None, "weight": 50},
    ]
    grade = grading.course_grade(items)
    # Current reflects the two scored items only (90%); the range shows what the
    # two outstanding 50%-weight items can do to it.
    assert grade.percent == 90.0
    assert grade.worst == 45.0
    assert grade.best == 95.0
    assert grade.pending_count == 2
    assert grade.graded_count == 2
    assert grade.total_count == 4


def test_excluded_items_are_ignored_everywhere():
    grade = grading.course_grade([{"score": 100, "weight": 50}, {"score": 0, "weight": 50, "excluded": True}])
    assert grade.percent == 100.0
    assert grade.excluded_count == 1
    assert grade.total_count == 1


def test_empty_course_is_ungraded_not_zero():
    grade = grading.course_grade([])
    assert grade.percent is None
    assert grade.letter is None
    assert grade.categories == []


def test_unusable_max_score_is_treated_as_ungraded():
    assert grading.coerce_item({"score": 10, "max_score": 0}).is_graded is False
    assert grading.coerce_item({"score": 10, "max_score": -5}).is_graded is False
    assert grading.coerce_item({"score": 10, "max_score": None}).max_score == 100.0


def test_malformed_input_is_survivable():
    grade = grading.course_grade(
        [{"score": "88"}, {"score": None, "max_score": "abc"}, {"title": "no score"}, {"score": 70, "weight": "x"}]
    )
    assert grade.graded_count == 2
    assert grade.percent == 79.0


def test_lowest_and_highest_track_items():
    grade = grading.course_grade([{"score": 55}, {"score": 95}, {"score": 71}])
    assert grade.lowest == 55.0
    assert grade.highest == 95.0


# --------------------------------------------------------- required score


def test_required_score_solves_for_a_weighted_final():
    items = [
        {"category": "HW", "score": 80, "weight": 10},
        {"category": "HW", "score": 90, "weight": 10},
        {"category": "Exam", "score": 70, "weight": 30},
        {"category": "Exam", "score": None, "weight": 50},
    ]
    result = grading.required_for_target(items, 80)
    assert result.status == "needed"
    # (80 * 100 - 3800) / 50
    assert result.required_percent == 84.0
    assert result.open_items == 1


def test_required_score_flags_a_secured_target():
    items = [{"score": 95, "weight": 70}, {"score": None, "weight": 30}]
    # 95% of the grade is banked, so 60% is already safe.
    result = grading.required_for_target(items, 60)
    assert result.status == "secured"
    assert result.required_percent is None
    assert "guaranteed" in result.message


def test_required_score_reports_what_is_needed_when_not_secured():
    items = [{"score": 95, "weight": 70}, {"score": None, "weight": 30}]
    result = grading.required_for_target(items, 80)
    assert result.status == "needed"
    assert result.required_percent == 45.0


def test_required_score_flags_an_impossible_target():
    items = [{"score": 40, "weight": 90}, {"score": None, "weight": 10}]
    result = grading.required_for_target(items, 90)
    assert result.status == "impossible"
    assert result.required_percent == 540.0
    assert "out of reach" in result.message


def test_required_score_with_nothing_graded():
    result = grading.required_for_target([{"score": None, "weight": 50}, {"score": None, "weight": 50}], 90)
    assert result.status == "needed"
    assert result.required_percent == 90.0
    assert result.current_percent is None


def test_required_score_when_everything_is_graded():
    result = grading.required_for_target([{"score": 92}], 90)
    assert result.status == "secured"
    assert "already at" in result.message
    assert grading.required_for_target([{"score": 40}], 90).status == "unavailable"


def test_required_score_in_categorical_mode():
    items = [
        {"category": "HW", "score": 90},
        {"category": "Exam", "score": None},
    ]
    # Two categories, one at 90: (80 * 2 - 90) / 1
    assert grading.required_for_target(items, 80).required_percent == 70.0


def test_required_score_matches_a_what_if():
    items = [
        {"category": "HW", "score": 90, "weight": 50},
        {"category": "Final", "score": None, "weight": 50},
    ]
    needed = grading.required_for_target(items, 85).required_percent
    after = grading.course_grade(
        [*items, {"category": "Final", "score": needed, "weight": 50}]
    ).percent
    assert after == pytest.approx(85.0, abs=0.05)


# ------------------------------------------------------------- what-if


def test_what_if_reports_the_delta():
    items = [
        {"category": "HW", "score": 90, "weight": 60},
        {"category": "Exam", "score": 70, "weight": 40},
    ]
    result = grading.what_if(items, {"title": "Bonus", "category": "Exam", "score": 100, "weight": 10})
    assert result["before"]["percent"] == 82.0
    assert result["after"]["percent"] == pytest.approx(83.64, abs=0.01)
    assert result["delta"] == pytest.approx(1.64, abs=0.01)


def test_what_if_can_model_a_zero():
    items = [{"category": "HW", "score": 90, "weight": 50}, {"category": "Final", "score": None, "weight": 50}]
    result = grading.what_if(items, {"category": "Final", "score": 0, "weight": 50})
    assert result["after"]["percent"] == 45.0


# ------------------------------------------------------------------ gpa


def test_gpa_is_credit_weighted():
    stats = grading.gpa_for([{"credits": 4, "percent": 92}, {"credits": 1, "percent": 65}])
    assert stats["gpa"] == 3.4  # (4*4.0 + 1*1.0) / 5
    assert stats["attempted_credits"] == 5.0
    assert stats["earned_points"] == 17.0


def test_gpa_treats_a_fail_as_zero_points():
    stats = grading.gpa_for([{"credits": 4, "percent": 92}, {"credits": 1, "percent": 55}])
    assert stats["gpa"] == 3.2


def test_gpa_skips_ungraded_courses():
    stats = grading.gpa_for([{"credits": 3, "percent": 90}, {"credits": 3, "percent": None}])
    assert stats["gpa"] == 4.0
    assert stats["ungraded_courses"] == 1
    assert stats["graded_courses"] == 1


def test_gpa_with_nothing_graded_is_none():
    assert grading.gpa_for([{"credits": 3, "percent": None}])["gpa"] is None
    assert grading.gpa_for([])["gpa"] is None


def test_gpa_uses_the_custom_scale():
    rules = grading.STRICT_SCALE_RULES
    stats = grading.gpa_for([{"credits": 1, "percent": 91}], rules)
    assert stats["gpa"] == 3.7  # 91 is an A- on the strict scale


def test_term_summary_orders_newest_first():
    summary = grading.summarize_terms(
        [
            {"term": "Spring 2026", "credits": 3, "percent": 70},
            {"term": "Fall 2026", "credits": 3, "percent": 90},
            {"term": "Spring 2027", "credits": 3, "percent": 80},
        ]
    )
    assert [row["term"] for row in summary["terms"]] == ["Spring 2027", "Fall 2026", "Spring 2026"]
    assert summary["cumulative"]["gpa"] == 3.0  # C 2.0, A 4.0, B 3.0
    assert summary["best_term"]["term"] == "Fall 2026"


# ---------------------------------------------------------------- trend


def test_trend_series_accumulates():
    points = grading.trend_series(
        [
            {"title": "HW1", "score": 80, "created_at": "2026-09-01"},
            {"title": "HW2", "score": 100, "created_at": "2026-09-08"},
            {"title": "Mid", "score": 60, "created_at": "2026-10-01"},
        ]
    )
    assert [point["percent"] for point in points] == [80.0, 90.0, 80.0]


def test_trend_series_is_empty_without_grades():
    assert grading.trend_series([{"title": "Final", "score": None}]) == []
