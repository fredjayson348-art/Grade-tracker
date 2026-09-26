"""Shared fixtures: an isolated app instance backed by a temporary database."""

from __future__ import annotations

import os
import re
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import create_app  # noqa: E402

PASSWORD = "correct-horse-battery"


@pytest.fixture()
def app(tmp_path):
    application = create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "test-secret",
            "DATABASE": str(tmp_path / "test.db"),
        }
    )
    return application


@pytest.fixture()
def client(app):
    return app.test_client()


def csrf_from(response) -> str:
    match = re.search(r'name="csrf-token" content="([^"]+)"', response.get_data(as_text=True))
    assert match, "no CSRF token in the rendered page"
    return match.group(1)


@pytest.fixture()
def auth(client):
    """Register and sign in a user, returning a request helper bound to them."""

    class Session:
        token = ""

        def post(self, url, json=None, **kwargs):
            return client.post(url, json=json, headers={"X-CSRF-Token": self.token}, **kwargs)

        def patch(self, url, json=None, **kwargs):
            return client.patch(url, json=json, headers={"X-CSRF-Token": self.token}, **kwargs)

        def delete(self, url, json=None, **kwargs):
            return client.delete(url, json=json, headers={"X-CSRF-Token": self.token}, **kwargs)

        def get(self, url, **kwargs):
            return client.get(url, **kwargs)

    session = Session()
    session.token = csrf_from(client.get("/register"))
    response = session.post("/api/register", {"username": "tester", "password": PASSWORD})
    assert response.status_code == 201, response.get_json()

    session.token = csrf_from(client.get("/login"))
    response = session.post("/api/login", {"username": "tester", "password": PASSWORD})
    assert response.status_code == 200, response.get_json()
    # Re-read the token from a real page, exactly as the browser would.
    session.token = csrf_from(client.get("/dashboard"))
    return session
