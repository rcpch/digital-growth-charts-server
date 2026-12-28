"""Tests for the key that the API gateway sends with every call."""

import pytest
from fastapi.testclient import TestClient

import main


client = TestClient(main.app)
PATH = "/openapi-key-check"  # not a real route, so 404 means the key was accepted


@pytest.fixture
def set_keys(monkeypatch):
    def apply(current=None, following=None):
        for name, value in (
            ("AUTHORIZATION_KEY", current),
            ("AUTHORIZATION_KEY_NEXT", following),
        ):
            if value is None:
                monkeypatch.delenv(name, raising=False)
            else:
                monkeypatch.setenv(name, value)
        monkeypatch.setattr(main, "authorization_keys", main.load_authorization_keys())

    return apply


def status(authorization=None):
    headers = {} if authorization is None else {"Authorization": authorization}
    return client.get(PATH, headers=headers).status_code


@pytest.mark.parametrize("current, following", [(None, None), ("", "")])
def test_any_call_is_accepted_without_a_key_set(set_keys, current, following):
    set_keys(current, following)
    assert status() == 404


@pytest.mark.parametrize("following", [None, ""])
def test_only_the_current_key_is_accepted(set_keys, following):
    set_keys("old", following)
    assert status("Bearer old") == 404
    for rejected in (None, "", "Bearer ", "Bearer new", "old", "Bearer ol"):
        assert status(rejected) == 403


def test_both_keys_are_accepted_while_one_is_replaced(set_keys):
    set_keys("old", "new")
    assert status("Bearer old") == 404
    assert status("Bearer new") == 404
    for rejected in (None, "Bearer ", "Bearer other", "Bearer oldnew"):
        assert status(rejected) == 403


def test_the_next_key_is_enforced_on_its_own(set_keys):
    set_keys(None, "new")
    assert status("Bearer new") == 404
    assert status() == 403


def test_non_ascii_key_is_rejected(set_keys):
    set_keys("old")
    assert status("Bearer \u00e9".encode()) == 403


def test_homepage_is_always_open(set_keys):
    set_keys("old", "new")
    assert client.get("/").status_code == 200
