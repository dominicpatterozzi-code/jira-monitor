"""File-based JSON state store for issues and transition history."""

import json
from datetime import datetime, timezone
from pathlib import Path

from jira_monitor.config import settings

_EMPTY_STATE: dict = {"last_polled": None, "issues": {}, "transitions": []}


def _state_path() -> Path:
    return Path(settings.state_file)


def load_state() -> dict:
    path = _state_path()
    if not path.exists():
        return dict(_EMPTY_STATE)
    try:
        return json.loads(path.read_text())
    except (json.JSONDecodeError, OSError):
        return dict(_EMPTY_STATE)


def save_state(state: dict) -> None:
    _state_path().write_text(json.dumps(state, indent=2, default=str))


def detect_transitions(old_issues: dict[str, dict], new_issues: dict[str, dict]) -> list[dict]:
    """Return transition records for issues whose status changed.

    Args:
        old_issues: Previously stored issue mapping (key → issue dict).
        new_issues: Freshly fetched issue mapping (key → issue dict).

    Returns:
        List of transition dicts with keys: key, summary, from, to, at.
    """
    now = datetime.now(timezone.utc).isoformat()
    transitions = []
    for key, new in new_issues.items():
        old = old_issues.get(key)
        if old and old["status"] != new["status"]:
            transitions.append(
                {
                    "key": key,
                    "summary": new["summary"],
                    "from": old["status"],
                    "to": new["status"],
                    "at": now,
                }
            )
    return transitions


def apply_poll(new_issues: dict[str, dict]) -> dict:
    """Merge freshly fetched issues into state and persist.

    Args:
        new_issues: Issue mapping returned by ``fetch_my_issues``.

    Returns:
        The updated state dict (also written to disk).
    """
    state = load_state()
    old_issues: dict[str, dict] = state.get("issues", {})

    new_transitions = detect_transitions(old_issues, new_issues)

    combined_transitions = new_transitions + state.get("transitions", [])
    combined_transitions = combined_transitions[: settings.max_transitions]

    state = {
        "last_polled": datetime.now(timezone.utc).isoformat(),
        "issues": new_issues,
        "transitions": combined_transitions,
    }
    save_state(state)
    return state
