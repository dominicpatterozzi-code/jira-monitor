"""Tests for pagination, transition detection, and state store."""

from __future__ import annotations

import json
import pytest
import respx
import httpx
from pathlib import Path

from jira_monitor import store
from jira_monitor.store import detect_transitions, apply_poll, load_state, save_state


# ── Helpers ──────────────────────────────────────────────────────────────────

def _make_issue(key: str, status: str = "To Do", summary: str = "Test issue") -> dict:
    return {
        "key": key,
        "summary": summary,
        "status": status,
        "priority": "Medium",
        "issuetype": "Story",
        "project": key.split("-")[0],
        "updated": "2026-02-24T10:00:00.000+0000",
        "created": "2026-01-01T00:00:00.000+0000",
        "url": f"https://example.atlassian.net/browse/{key}",
    }


def _jira_response(keys: list[str], start_at: int = 0, total: int | None = None) -> dict:
    issues = []
    for key in keys:
        issues.append(
            {
                "key": key,
                "fields": {
                    "summary": f"Summary for {key}",
                    "status": {"name": "To Do"},
                    "priority": {"name": "Medium"},
                    "issuetype": {"name": "Story"},
                    "project": {"key": key.split("-")[0]},
                    "updated": "2026-02-24T10:00:00.000+0000",
                    "created": "2026-01-01T00:00:00.000+0000",
                },
            }
        )
    return {
        "issues": issues,
        "total": total if total is not None else len(issues),
        "startAt": start_at,
        "maxResults": len(issues),
    }


# ── detect_transitions ────────────────────────────────────────────────────────

class TestDetectTransitions:
    def test_no_change_returns_empty(self):
        old = {"PROJ-1": _make_issue("PROJ-1", status="To Do")}
        new = {"PROJ-1": _make_issue("PROJ-1", status="To Do")}
        assert detect_transitions(old, new) == []

    def test_status_change_detected(self):
        old = {"PROJ-1": _make_issue("PROJ-1", status="To Do")}
        new = {"PROJ-1": _make_issue("PROJ-1", status="In Progress")}
        result = detect_transitions(old, new)
        assert len(result) == 1
        assert result[0]["from"] == "To Do"
        assert result[0]["to"] == "In Progress"
        assert result[0]["key"] == "PROJ-1"

    def test_new_issue_not_a_transition(self):
        old: dict = {}
        new = {"PROJ-2": _make_issue("PROJ-2", status="In Progress")}
        assert detect_transitions(old, new) == []

    def test_multiple_transitions(self):
        old = {
            "PROJ-1": _make_issue("PROJ-1", status="To Do"),
            "PROJ-2": _make_issue("PROJ-2", status="In Progress"),
            "PROJ-3": _make_issue("PROJ-3", status="Done"),
        }
        new = {
            "PROJ-1": _make_issue("PROJ-1", status="In Progress"),
            "PROJ-2": _make_issue("PROJ-2", status="Done"),
            "PROJ-3": _make_issue("PROJ-3", status="Done"),  # unchanged
        }
        result = detect_transitions(old, new)
        assert len(result) == 2
        keys = {t["key"] for t in result}
        assert keys == {"PROJ-1", "PROJ-2"}

    def test_transition_record_shape(self):
        old = {"PROJ-1": _make_issue("PROJ-1", status="To Do", summary="My issue")}
        new = {"PROJ-1": _make_issue("PROJ-1", status="Done", summary="My issue")}
        result = detect_transitions(old, new)
        t = result[0]
        assert set(t.keys()) == {"key", "summary", "from", "to", "at"}
        assert t["summary"] == "My issue"


# ── apply_poll / store ────────────────────────────────────────────────────────

class TestStore:
    def test_load_state_returns_empty_when_missing(self, tmp_path, monkeypatch):
        monkeypatch.setattr(store.settings, "state_file", str(tmp_path / "missing.json"))
        result = load_state()
        assert result == {"last_polled": None, "issues": {}, "transitions": []}

    def test_load_state_returns_empty_on_corrupt_json(self, tmp_path, monkeypatch):
        f = tmp_path / "state.json"
        f.write_text("NOT JSON")
        monkeypatch.setattr(store.settings, "state_file", str(f))
        result = load_state()
        assert result["issues"] == {}

    def test_apply_poll_persists_state(self, tmp_path, monkeypatch):
        monkeypatch.setattr(store.settings, "state_file", str(tmp_path / "state.json"))
        issues = {"PROJ-1": _make_issue("PROJ-1", status="To Do")}
        state = apply_poll(issues)
        assert state["issues"]["PROJ-1"]["status"] == "To Do"
        assert state["last_polled"] is not None
        # Verify file was written
        assert Path(store.settings.state_file).exists()

    def test_apply_poll_records_transitions(self, tmp_path, monkeypatch):
        monkeypatch.setattr(store.settings, "state_file", str(tmp_path / "state.json"))
        monkeypatch.setattr(store.settings, "max_transitions", 50)

        # First poll
        apply_poll({"PROJ-1": _make_issue("PROJ-1", status="To Do")})
        # Second poll with status change
        state = apply_poll({"PROJ-1": _make_issue("PROJ-1", status="Done")})

        assert len(state["transitions"]) == 1
        assert state["transitions"][0]["from"] == "To Do"
        assert state["transitions"][0]["to"] == "Done"

    def test_transitions_capped_at_max(self, tmp_path, monkeypatch):
        monkeypatch.setattr(store.settings, "state_file", str(tmp_path / "state.json"))
        monkeypatch.setattr(store.settings, "max_transitions", 3)

        # Seed state with 3 existing transitions
        seed_state = {
            "last_polled": "2026-01-01T00:00:00Z",
            "issues": {"PROJ-1": _make_issue("PROJ-1", status="To Do")},
            "transitions": [
                {"key": "X-1", "summary": "a", "from": "A", "to": "B", "at": "t1"},
                {"key": "X-2", "summary": "b", "from": "A", "to": "B", "at": "t2"},
                {"key": "X-3", "summary": "c", "from": "A", "to": "B", "at": "t3"},
            ],
        }
        Path(store.settings.state_file).write_text(json.dumps(seed_state))

        state = apply_poll({"PROJ-1": _make_issue("PROJ-1", status="Done")})
        # Cap is 3, so new transition replaced the oldest
        assert len(state["transitions"]) == 3
        # Newest transition is first
        assert state["transitions"][0]["key"] == "PROJ-1"


# ── Pagination (jira.fetch_my_issues) ─────────────────────────────────────────

class TestPagination:
    @pytest.mark.asyncio
    async def test_single_page(self, monkeypatch):
        from jira_monitor import jira
        monkeypatch.setattr(jira.settings, "jira_url", "https://test.atlassian.net")
        monkeypatch.setattr(jira.settings, "jira_email", "test@example.com")
        monkeypatch.setattr(jira.settings, "jira_api_token", "token")

        with respx.mock(base_url="https://test.atlassian.net") as mock:
            mock.get("/rest/api/3/search").mock(
                return_value=httpx.Response(200, json=_jira_response(["PROJ-1", "PROJ-2"]))
            )
            result = await jira.fetch_my_issues()

        assert set(result.keys()) == {"PROJ-1", "PROJ-2"}

    @pytest.mark.asyncio
    async def test_multi_page_fetches_all(self, monkeypatch):
        from jira_monitor import jira
        monkeypatch.setattr(jira.settings, "jira_url", "https://test.atlassian.net")
        monkeypatch.setattr(jira.settings, "jira_email", "test@example.com")
        monkeypatch.setattr(jira.settings, "jira_api_token", "token")
        monkeypatch.setattr(jira, "_PAGE_SIZE", 2)

        page1 = _jira_response(["PROJ-1", "PROJ-2"], start_at=0, total=4)
        page2 = _jira_response(["PROJ-3", "PROJ-4"], start_at=2, total=4)

        call_count = 0

        def _side_effect(request: httpx.Request) -> httpx.Response:
            nonlocal call_count
            page = page1 if call_count == 0 else page2
            call_count += 1
            return httpx.Response(200, json=page)

        with respx.mock(base_url="https://test.atlassian.net") as mock:
            mock.get("/rest/api/3/search").mock(side_effect=_side_effect)
            result = await jira.fetch_my_issues()

        assert set(result.keys()) == {"PROJ-1", "PROJ-2", "PROJ-3", "PROJ-4"}
        assert call_count == 2

    @pytest.mark.asyncio
    async def test_http_error_propagates(self, monkeypatch):
        from jira_monitor import jira
        monkeypatch.setattr(jira.settings, "jira_url", "https://test.atlassian.net")
        monkeypatch.setattr(jira.settings, "jira_email", "test@example.com")
        monkeypatch.setattr(jira.settings, "jira_api_token", "bad-token")

        with respx.mock(base_url="https://test.atlassian.net") as mock:
            mock.get("/rest/api/3/search").mock(return_value=httpx.Response(401))

            with pytest.raises(httpx.HTTPStatusError):
                await jira.fetch_my_issues()
