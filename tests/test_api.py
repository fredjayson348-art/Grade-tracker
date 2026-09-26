"""End-to-end tests for the HTTP layer: auth, CRUD, analysis and data tools."""

from __future__ import annotations

import io

import pytest

from conftest import PASSWORD


# -------------------------------------------------------------------- auth


def test_pages_render_for_anonymous_visitors(client):
    assert client.get("/").status_code == 302
    assert client.get("/login").status_code == 200
    assert client.get("/register").status_code == 200


def test_protected_pages_redirect_to_login(client):
    response = client.get("/dashboard")
    assert response.status_code == 302
    assert "/login" in response.headers["Location"]


def test_api_returns_401_json_when_signed_out(client):
    response = client.get("/api/overview")
    assert response.status_code == 401
    assert response.get_json()["error"]


def test_registration_then_login(client):
    from conftest import csrf_from

    token = csrf_from(client.get("/register"))
    response = client.post(
        "/api/register",
        json={"username": "alex", "password": PASSWORD},
        headers={"X-CSRF-Token": token},
    )
    assert response.status_code == 201

    # The same username is refused, case-insensitively.
    assert client.post(
        "/api/register", json={"username": "ALEX", "password": PASSWORD}, headers={"X-CSRF-Token": token}
    ).status_code == 409

    token = csrf_from(client.get("/login"))
    assert client.post(
        "/api/login", json={"username": "alex", "password": "wrong-password"}, headers={"X-CSRF-Token": token}
    ).status_code == 401
    assert client.post(
        "/api/login", json={"username": "alex", "password": PASSWORD}, headers={"X-CSRF-Token": token}
    ).status_code == 200


def test_weak_passwords_are_refused(auth):
    # A brand new user, so the username check passes and only the password fails.
    response = auth.post("/api/register", {"username": "someone", "password": "short"})
    assert response.status_code == 400
    assert "8 characters" in response.get_json()["error"]


@pytest.mark.parametrize("username", ["ab", "has space", "way" * 20, "sym!bol"])
def test_bad_usernames_are_refused(auth, username):
    response = auth.post("/api/register", {"username": username, "password": PASSWORD})
    assert response.status_code == 400


def test_csrf_token_is_required(client):
    from conftest import csrf_from

    token = csrf_from(client.get("/register"))
    assert client.post("/api/register", json={"username": "nocsrf", "password": PASSWORD}).status_code == 400
    assert client.post(
        "/api/register", json={"username": "nocsrf", "password": PASSWORD}, headers={"X-CSRF-Token": "wrong"}
    ).status_code == 400
    assert client.post(
        "/api/register", json={"username": "nocsrf", "password": PASSWORD}, headers={"X-CSRF-Token": token}
    ).status_code == 201


def test_password_change_requires_the_current_password(auth):
    assert auth.post("/api/password", {"current_password": "nope", "new_password": "another-good-one"}).status_code == 400
    assert auth.post(
        "/api/password", {"current_password": PASSWORD, "new_password": "another-good-one"}
    ).status_code == 200


def test_logout_clears_the_session(auth):
    assert auth.post("/api/logout").status_code == 200
    assert auth.get("/api/overview").status_code == 401


# ---------------------------------------------------------------- courses


def make_course(auth, **overrides):
    payload = {"name": "Calculus", "code": "MATH 101", "term": "Fall 2026", "credits": 3}
    payload.update(overrides)
    response = auth.post("/api/courses", payload)
    assert response.status_code == 201, response.get_json()
    return response.get_json()["course"]


def test_create_and_read_a_course(auth):
    course = make_course(auth)
    assert course["name"] == "Calculus"
    assert course["grade"]["percent"] is None
    assert course["grade"]["letter"] is None

    detail = auth.get(f"/api/courses/{course['id']}").get_json()["course"]
    assert detail["id"] == course["id"]
    assert auth.get("/api/courses/9999").status_code == 404


def test_course_name_is_required(auth):
    assert auth.post("/api/courses", {"name": "  "}).status_code == 400


def test_courses_are_private_to_their_owner(auth, client):
    from conftest import csrf_from

    course = make_course(auth)
    assignment_id = auth.post(
        f"/api/courses/{course['id']}/assignments", {"title": "Secret", "score": 100}
    ).get_json()["assignment_id"]

    # Sign out and become a different user against the same database.
    auth.post("/api/logout")
    token = csrf_from(client.get("/register"))
    client.post("/api/register", json={"username": "intruder", "password": PASSWORD}, headers={"X-CSRF-Token": token})
    token = csrf_from(client.get("/login"))
    client.post("/api/login", json={"username": "intruder", "password": PASSWORD}, headers={"X-CSRF-Token": token})

    assert client.get(f"/api/courses/{course['id']}").status_code == 404
    assert client.patch(
        f"/api/courses/{course['id']}", json={"name": "Stolen"}, headers={"X-CSRF-Token": token}
    ).status_code == 404
    assert client.delete(
        f"/api/courses/{course['id']}", headers={"X-CSRF-Token": token}
    ).status_code == 404
    assert client.delete(
        f"/api/assignments/{assignment_id}", headers={"X-CSRF-Token": token}
    ).status_code == 404
    assert client.get("/api/overview").get_json()["courses"] == []


def test_update_and_delete_a_course(auth):
    course = make_course(auth)
    updated = auth.patch(f"/api/courses/{course['id']}", {"name": "Calculus II", "credits": 4}).get_json()
    assert updated["course"]["name"] == "Calculus II"
    assert updated["course"]["credits"] == 4

    assert auth.delete(f"/api/courses/{course['id']}").status_code == 200
    assert auth.get("/api/overview").get_json()["courses"] == []


def test_archived_courses_leave_the_dashboard(auth):
    course = make_course(auth)
    auth.patch(f"/api/courses/{course['id']}", {"archived": True})
    assert auth.get("/api/overview").get_json()["courses"] == []


# ------------------------------------------------------------ assignments


def test_add_and_grade_assignments(auth):
    course = make_course(auth)
    response = auth.post(
        f"/api/courses/{course['id']}/assignments",
        {"title": "Midterm", "category": "Exams", "score": 78, "max_score": 100, "weight": 60},
    )
    assert response.status_code == 201
    body = response.get_json()
    assert body["course"]["grade"]["percent"] == 78.0
    assert body["course"]["grade"]["letter"] == "C"
    assert body["course"]["grade"]["mode"] == "weighted"  # it carries an explicit weight

    response = auth.post(
        f"/api/courses/{course['id']}/assignments",
        {"title": "Final", "category": "Exams", "weight": 40},
    )
    graded = response.get_json()["course"]["grade"]
    assert graded["percent"] == 78.0
    assert graded["pending_count"] == 1
    assert graded["worst"] == 46.8


def test_score_is_validated_against_the_maximum(auth):
    course = make_course(auth)
    response = auth.post(
        f"/api/courses/{course['id']}/assignments", {"title": "Quiz", "score": 30, "max_score": 20}
    )
    assert response.status_code == 400
    assert "above 20" in response.get_json()["error"]


def test_negative_scores_are_refused(auth):
    course = make_course(auth)
    assert auth.post(f"/api/courses/{course['id']}/assignments", {"title": "Quiz", "score": -5}).status_code == 400


def test_updating_an_assignment_recalculates(auth):
    course = make_course(auth)
    created = auth.post(
        f"/api/courses/{course['id']}/assignments", {"title": "Quiz", "score": 50}
    ).get_json()
    assignment_id = created["assignment_id"]

    updated = auth.patch(f"/api/assignments/{assignment_id}", {"score": 95}).get_json()
    assert updated["course"]["grade"]["percent"] == 95.0

    # Clearing the score returns the course to "ungraded" rather than zero.
    cleared = auth.patch(f"/api/assignments/{assignment_id}", {"score": None}).get_json()
    assert cleared["course"]["grade"]["percent"] is None

    # Renaming and re-dating does not disturb the arithmetic.
    renamed = auth.patch(
        f"/api/assignments/{assignment_id}", {"title": "Quiz 1", "due_date": "2026-10-01", "score": 70}
    ).get_json()
    assert renamed["course"]["assignments"][0]["title"] == "Quiz 1"
    assert renamed["course"]["grade"]["percent"] == 70.0


def test_excluding_an_assignment_ignores_it(auth):
    course = make_course(auth)
    ids = [
        auth.post(f"/api/courses/{course['id']}/assignments", {"title": name, "score": score}).get_json()["assignment_id"]
        for name, score in (("A", 100), ("B", 0))
    ]
    assert auth.get(f"/api/courses/{course['id']}").get_json()["course"]["grade"]["percent"] == 50.0

    result = auth.patch(f"/api/assignments/{ids[1]}", {"excluded": True}).get_json()
    assert result["course"]["grade"]["percent"] == 100.0
    assert result["course"]["grade"]["excluded_count"] == 1


def test_delete_an_assignment(auth):
    course = make_course(auth)
    created = auth.post(f"/api/courses/{course['id']}/assignments", {"title": "Quiz", "score": 50}).get_json()
    assert auth.delete(f"/api/assignments/{created['assignment_id']}").status_code == 200
    assert auth.get(f"/api/courses/{course['id']}").get_json()["course"]["assignments"] == []


def test_bulk_add(auth):
    course = make_course(auth)
    response = auth.post(
        "/api/assignments/bulk",
        {"course_id": course["id"], "title_base": "Homework", "category": "Homework", "scores": "88, 92\n95"},
    )
    assert response.status_code == 201
    payload = response.get_json()["course"]
    assert len(payload["assignments"]) == 3
    assert [item["title"] for item in payload["assignments"]] == ["Homework 1", "Homework 2", "Homework 3"]
    assert payload["grade"]["percent"] == 91.67


def test_bulk_add_rejects_bad_scores(auth):
    course = make_course(auth)
    response = auth.post("/api/assignments/bulk", {"course_id": course["id"], "scores": "88, banana"})
    assert response.status_code == 400
    assert auth.post("/api/assignments/bulk", {"course_id": course["id"], "scores": "500"}).status_code == 400
    assert auth.post("/api/assignments/bulk", {"course_id": course["id"], "scores": ""}).status_code == 400


# --------------------------------------------------------------- analysis


def test_overview_aggregates_gpa_and_terms(auth):
    fall = make_course(auth, name="Physics", term="Fall 2026", credits=4)
    spring = make_course(auth, name="History", term="Spring 2027", credits=3)
    auth.post(f"/api/courses/{fall['id']}/assignments", {"title": "Mid", "score": 96, "weight": 100})
    auth.post(f"/api/courses/{spring['id']}/assignments", {"title": "Essay", "score": 82, "weight": 100})

    overview = auth.get("/api/overview").get_json()
    assert overview["gpa"] == 3.57  # (4 credits * 4.0 + 3 credits * 3.0) / 7
    assert overview["attempted_credits"] == 7
    assert [term["term"] for term in overview["terms"]] == ["Spring 2027", "Fall 2026"]
    assert overview["terms"][0]["gpa"] == 3.0
    assert overview["best_term"]["term"] == "Fall 2026"


def test_courses_are_ordered_newest_term_first(auth):
    make_course(auth, name="Old spring", term="Spring 2026")
    make_course(auth, name="New fall", term="Fall 2026")
    make_course(auth, name="No term", term="")
    names = [course["name"] for course in auth.get("/api/overview").get_json()["courses"]]
    assert names == ["New fall", "Old spring", "No term"]


def test_required_score_endpoint(auth):
    course = make_course(auth)
    auth.post(f"/api/courses/{course['id']}/assignments", {"title": "Quiz", "score": 80, "weight": 50})
    auth.post(f"/api/courses/{course['id']}/assignments", {"title": "Final", "weight": 50})

    result = auth.get(f"/api/courses/{course['id']}/required?target=90").get_json()
    assert result["status"] == "needed"
    assert result["required_percent"] == 100.0
    assert len(result["pending"]) == 1
    assert result["pending"][0]["title"] == "Final"

    assert auth.get(f"/api/courses/{course['id']}/required?target=nope").status_code == 400


def test_whatif_endpoint(auth):
    course = make_course(auth)
    auth.post(f"/api/courses/{course['id']}/assignments", {"title": "Quiz", "score": 80, "weight": 50})
    auth.post(f"/api/courses/{course['id']}/assignments", {"title": "Final", "weight": 50})

    result = auth.post(
        f"/api/courses/{course['id']}/whatif", {"score": 100, "max_score": 100, "weight": 50, "category": "Exams"}
    ).get_json()
    assert result["before"]["percent"] == 80.0
    assert result["after"]["percent"] == 90.0
    assert result["after"]["letter"] == "A"
    assert result["delta"] == 10.0

    assert auth.post(f"/api/courses/{course['id']}/whatif", {"score": 500, "max_score": 100}).status_code == 400


def test_scales_are_seeded_and_custom_scales_work(auth):
    scales = auth.get("/api/scales").get_json()["scales"]
    assert [scale["key"] for scale in scales] == ["common", "plus_minus", "strict"]
    assert sum(scale["is_default"] for scale in scales) == 1

    created = auth.post(
        "/api/scales",
        {"name": "Ivy", "rules": [{"letter": "A", "min": 95, "points": 4}, {"letter": "B", "min": 85, "points": 3}]},
    )
    assert created.status_code == 201
    scale_id = created.get_json()["scale_id"]

    course = make_course(auth, scale_id=scale_id)
    auth.post(f"/api/courses/{course['id']}/assignments", {"title": "Final", "score": 90, "weight": 100})
    grade = auth.get(f"/api/courses/{course['id']}").get_json()["course"]["grade"]
    assert grade["letter"] == "B"  # 90 is only a B on the Ivy scale

    assert auth.delete(f"/api/scales/{scale_id}").status_code == 400  # still in use
    auth.patch(f"/api/courses/{course['id']}", {"scale_id": None})
    assert auth.delete(f"/api/scales/{scale_id}").status_code == 200


def test_builtin_scales_cannot_be_deleted(auth):
    scales = auth.get("/api/scales").get_json()["scales"]
    built_in = next(scale["id"] for scale in scales if scale["key"] == "common")
    assert auth.delete(f"/api/scales/{built_in}").status_code == 400
    assert auth.patch(f"/api/scales/{built_in}", {"name": "Hijack"}).status_code == 400


def test_default_scale_applies_to_new_courses(auth):
    scales = auth.get("/api/scales").get_json()["scales"]
    strict = next(scale["id"] for scale in scales if scale["key"] == "strict")
    assert auth.patch(f"/api/scales/{strict}", {"make_default": True}).status_code == 200

    course = make_course(auth, scale_id=None)
    auth.post(f"/api/courses/{course['id']}/assignments", {"title": "Final", "score": 91, "weight": 100})
    grade = auth.get(f"/api/courses/{course['id']}").get_json()["course"]["grade"]
    assert grade["letter"] == "A-"
    assert grade["points"] == 3.7


def test_settings_update(auth):
    result = auth.post("/api/settings", {"display_name": "Alex Rivera", "target_gpa": 3.5, "theme": "light"}).get_json()
    assert result["user"]["display_name"] == "Alex Rivera"
    assert result["user"]["target_gpa"] == 3.5
    assert "password" not in result["user"]

    assert auth.post("/api/settings", {"target_gpa": 9}).status_code == 400


def test_settings_feed_the_dashboard(auth):
    auth.post("/api/settings", {"target_gpa": 3.9})
    course = make_course(auth, credits=3)
    auth.post(f"/api/courses/{course['id']}/assignments", {"title": "Mid", "score": 80, "weight": 100})
    overview = auth.get("/api/overview").get_json()
    assert overview["target_gpa"] == 3.9
    assert overview["target_gap"] == 0.9


def test_upcoming_appear_in_the_overview(auth):
    course = make_course(auth)
    auth.post(
        f"/api/courses/{course['id']}/assignments",
        {"title": "Final", "due_date": "2026-12-01", "max_score": 100, "weight": 40},
    )
    overview = auth.get("/api/overview").get_json()
    assert [item["title"] for item in overview["upcoming"]] == ["Final"]
    assert overview["upcoming"][0]["course_name"] == "Calculus"


# ------------------------------------------------------------------- data


def test_export_csv(auth):
    course = make_course(auth)
    auth.post(f"/api/courses/{course['id']}/assignments", {"title": "Mid, final", "score": 90, "weight": 100})
    response = auth.get("/export.csv")
    assert response.status_code == 200
    assert "text/csv" in response.headers["Content-Type"]
    body = response.get_data(as_text=True)
    assert '"Mid, final"' in body  # commas are quoted
    assert "COURSE TOTAL" in body


def test_export_and_import_round_trip(auth):
    course = make_course(auth, name="Physics", credits=4)
    auth.post(
        f"/api/courses/{course['id']}/assignments",
        {"title": "Lab", "category": "Labs", "score": 18, "max_score": 20, "weight": 30},
    )
    backup = auth.get("/api/export").get_json()
    assert backup["courses"][0]["name"] == "Physics"
    assert "password" not in json_text(backup)
    assert backup["scales"][0]["rules"][0]["letter"] == "A"

    auth.delete("/api/data")
    assert auth.get("/api/overview").get_json()["courses"] == []

    restored = auth.post("/api/import", backup)
    assert restored.status_code == 200
    overview = restored.get_json()["overview"]
    assert len(overview["courses"]) == 1
    assert overview["courses"][0]["name"] == "Physics"
    assert overview["courses"][0]["grade"]["percent"] == 90.0  # 18/20


def test_import_rejects_a_foreign_file(auth):
    assert auth.post("/api/import", {"hello": "world"}).status_code == 400


def test_import_reuses_existing_scales(auth):
    backup = auth.get("/api/export").get_json()
    before = len(auth.get("/api/scales").get_json()["scales"])
    assert auth.post("/api/import", backup).status_code == 200
    assert len(auth.get("/api/scales").get_json()["scales"]) == before


def test_demo_data_loads(auth):
    result = auth.post("/api/demo")
    assert result.status_code == 200
    overview = result.get_json()["overview"]
    assert len(overview["courses"]) == 4
    assert overview["gpa"] is not None
    assert overview["target_gpa"] == 3.5
    assert len(overview["upcoming"]) > 0

    # Loading it twice must not duplicate anything.
    overview = auth.post("/api/demo").get_json()["overview"]
    assert len(overview["courses"]) == 4


def test_wipe_removes_everything(auth):
    make_course(auth)
    assert auth.delete("/api/data").status_code == 200
    assert auth.get("/api/overview").get_json()["courses"] == []


def test_healthz_is_public(client):
    response = client.get("/healthz")
    assert response.status_code == 200
    assert response.get_json() == {"status": "ok"}


def test_pages_render_when_signed_in(auth):
    course = make_course(auth)
    assert b"Your semester" in auth.get("/dashboard").data
    assert b"Loading" in auth.get(f"/courses/{course['id']}").data
    assert b"Grade scales" in auth.get("/settings").data
    assert auth.get("/courses/4242").status_code == 404


def json_text(value) -> str:
    import json

    return json.dumps(value)
