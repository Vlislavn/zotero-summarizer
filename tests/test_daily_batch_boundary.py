"""Add/Trash resolve a unique, valid batch before any side effect."""
import json
import sqlite3
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from zotero_summarizer.api.errors import APIError, install_error_handlers
from zotero_summarizer.api.routes import _daily_verdict, daily
from zotero_summarizer.services.triage import daily_actions
from zotero_summarizer.services.triage.feeds import _daily_materialize
from zotero_summarizer.services.library import _review_cache, review_materialize
from tests.test_daily_actions import env, _record  # noqa: F401 - shared isolated fixture


@pytest.fixture
def client():
    app = FastAPI()
    install_error_handlers(app)
    app.include_router(daily.router)
    with TestClient(app, raise_server_exceptions=False) as http:
        yield http


@pytest.mark.parametrize("action,counter", [("add-to-library", "added"), ("trash", "trashed")])
def test_duplicate_ids_have_one_effect_in_first_seen_order(env, monkeypatch, client, action, counter):
    db, labels = env
    first, second = _record(db, 101), _record(db, 202)
    writer = Mock()
    writer.apply_feed_materialization.side_effect = lambda **kw: {"item_key": kw["new_item_key"]}
    writer.mark_feed_items_read.side_effect = len
    monkeypatch.setattr(daily_actions, "ZoteroWriter", lambda _: writer)
    monkeypatch.setattr(review_materialize, "get_settings", daily_actions.get_settings)
    monkeypatch.setattr(
        _daily_materialize,
        "ZoteroReader",
        lambda _: Mock(get_feed_items=lambda **_: []),
    )
    monkeypatch.setattr(daily_actions.deep_review, "copy_review", lambda *args: None)
    monkeypatch.setattr(daily_actions, "_attach_fulltext_best_effort", lambda _: {"attached": 0})
    monkeypatch.setattr(daily_actions, "_carry_renders_best_effort", lambda _: None)

    response = client.post(f"/api/daily/{action}", json={"item_ids": [second, first, second, first]})

    assert response.status_code == 200, response.text
    assert response.json()[counter] == 2
    assert response.json()["failed_count"] == 0
    assert [entry[0] for entry in labels] == [202, 101]
    if action == "add-to-library":
        assert writer.apply_feed_materialization.call_count == 2
        with sqlite3.connect(db) as conn:
            keys = [row[0] for row in conn.execute(
                "SELECT materialized_zotero_key FROM processed_feed_items ORDER BY id"
            )]
        assert all(keys) and len(set(keys)) == 2
    else:
        writer.mark_feed_items_read.assert_called_once_with([202, 101])


def test_negative_today_verdict_cancels_unmaterialized_add(env, monkeypatch, client):
    db, _labels = env
    pk = _record(db, 350)
    monkeypatch.setattr(daily, "_db_path", lambda: db)
    monkeypatch.setattr(review_materialize, "get_settings", daily_actions.get_settings)
    monkeypatch.setattr(daily_actions, "ZoteroWriter", lambda *_: (_ for _ in ()).throw(RuntimeError("offline")))
    added = client.post("/api/daily/add-to-library", json={"item_ids": [pk]})
    assert added.status_code == 200 and added.json()["pending_sync"] == 1
    rejected = client.post("/api/daily/verdict", json={"item_id": pk, "user_priority": "dont_read"})
    assert rejected.status_code == 200, rejected.text
    with sqlite3.connect(db) as conn:
        row = conn.execute("SELECT decision, zotero_sync_status FROM processed_feed_items WHERE id=?", (pk,)).fetchone()
    assert row == ("user_rejected", "cancelled")
    from zotero_summarizer.services.library import review
    assert review.apply_all_approved()["pending_sync"] == 0


def test_daily_positive_verdict_cannot_hide_unreviewed_feed_paper(env, monkeypatch, client):
    db, labels = env
    pk = _record(db, 304)
    monkeypatch.setattr(daily, "_db_path", lambda: db)
    monkeypatch.setattr(_review_cache, "get_current_review", lambda _: None)
    monkeypatch.setattr(_review_cache, "get_usable_review", lambda _: None)
    add = Mock(side_effect=AssertionError("unreviewed verdict reached Add"))
    monkeypatch.setattr(_daily_verdict, "_add_outcome", add)

    response = client.post("/api/daily/verdict", json={
        "item_id": pk, "user_priority": "must_read", "comment": "decided before review",
    })

    assert response.status_code == 200, response.text
    reply = response.json()
    expected_add = {"add_attempted": False, "add_status": "review_required", "added_to_library": False,
                    "add_error": None, "zotero_key": None}
    assert {field: reply[field] for field in expected_add} == expected_add
    add.assert_not_called()
    assert labels == [(304, "must_read", "feed_user_label")]
    with sqlite3.connect(db) as conn:
        item = conn.execute(
            "SELECT decision, final_outcome, zotero_sync_status, materialized_zotero_key "
            "FROM processed_feed_items WHERE id=?", (pk,),
        ).fetchone()
        verdict, proposal = conn.execute(
            "SELECT user_priority, proposal_json FROM label_verdicts WHERE item_key=?", (reply["item_key"],),
        ).fetchone()
    assert item == ("triaged_pending", "user_labeled", None, None)
    assert verdict == "must_read"
    assert json.loads(proposal)["review_ready"] is False


def test_direct_http_add_cannot_bypass_review_gate(env, monkeypatch, client):
    db, labels = env
    pk = _record(db, 303)
    monkeypatch.setattr(_review_cache, "get_current_review", lambda _: None)
    response = client.post("/api/daily/add-to-library", json={"item_ids": [pk]})
    assert response.status_code == 200
    assert response.json()["added"] == response.json()["pending_sync"] == 0
    assert response.json()["failed"] == [{"id": pk, "title": "P303",
        "code": "review_required", "error": "Generate a review before adding this paper to the library."}]
    assert not labels
    with sqlite3.connect(db) as conn:
        assert conn.execute("SELECT decision FROM processed_feed_items WHERE id=?", (pk,)).fetchone()[0] == "triaged_pending"


@pytest.mark.parametrize("action", ["add-to-library", "trash"])
@pytest.mark.parametrize("mixed", [False, True])
def test_missing_id_rejects_entire_batch_before_writes(env, monkeypatch, client, action, mixed):
    db, labels = env
    valid = _record(db, 101)
    missing = valid + 999
    writer = Mock(side_effect=AssertionError("writer opened before preflight"))
    monkeypatch.setattr(daily_actions, "_open_optional_writer", writer)

    response = client.post(f"/api/daily/{action}", json={"item_ids": [valid, missing] if mixed else [missing]})

    assert response.status_code == 404, response.text
    assert str(missing) in response.json()["message"]
    writer.assert_not_called()
    assert labels == []
    with sqlite3.connect(db) as conn:
        assert conn.execute("SELECT COUNT(*) FROM label_verdicts").fetchone()[0] == 0
        row = conn.execute("SELECT decision, materialized_zotero_key FROM processed_feed_items").fetchone()
    assert row == ("triaged_pending", None)


@pytest.mark.parametrize("action", ["add-to-library", "trash"])
@pytest.mark.parametrize("ids", [[], [0], [-1], [True], [1.0], ["1"], [2**63]])
def test_invalid_http_ids_do_not_reach_service(monkeypatch, client, action, ids):
    loader = Mock(side_effect=AssertionError("invalid input reached service"))
    monkeypatch.setattr(daily_actions, "_load_rows", loader)
    response = client.post(f"/api/daily/{action}", json={"item_ids": ids})
    assert response.status_code == 422
    loader.assert_not_called()


@pytest.mark.parametrize("action", [daily_actions.add_to_library, daily_actions.trash])
@pytest.mark.parametrize("ids", [[], [True], [1.5], ["1"], [0], [2**63]])
def test_direct_call_validates_ids_before_io(monkeypatch, action, ids):
    settings = Mock(side_effect=AssertionError("I/O setup before validation"))
    monkeypatch.setattr(daily_actions, "get_settings", settings)
    with pytest.raises(APIError) as caught:
        action(ids)
    assert caught.value.status_code == 422
    settings.assert_not_called()
