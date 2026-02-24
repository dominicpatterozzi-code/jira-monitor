"""Async Jira Cloud REST API v3 client."""

import httpx

from jira_monitor.config import settings

_JQL = "assignee = currentUser() ORDER BY updated DESC"
_FIELDS = "summary,status,priority,issuetype,project,updated,created"
_PAGE_SIZE = 50


def _parse_issue(raw: dict) -> dict:
    fields = raw["fields"]
    return {
        "key": raw["key"],
        "summary": fields["summary"],
        "status": fields["status"]["name"],
        "priority": (fields.get("priority") or {}).get("name", "—"),
        "issuetype": fields["issuetype"]["name"],
        "project": fields["project"]["key"],
        "updated": fields["updated"],
        "created": fields["created"],
        "url": f"{settings.jira_url}/browse/{raw['key']}",
    }


async def fetch_my_issues() -> dict[str, dict]:
    """Fetch all issues assigned to the current user.

    Returns a mapping of issue key → issue dict.

    Raises:
        httpx.HTTPStatusError: on non-2xx responses from the Jira API.
    """
    auth = (settings.jira_email, settings.jira_api_token)
    base_url = settings.jira_url.rstrip("/")
    issues: dict[str, dict] = {}

    async with httpx.AsyncClient(auth=auth, timeout=30) as client:
        start_at = 0
        while True:
            response = await client.get(
                f"{base_url}/rest/api/3/search",
                params={
                    "jql": _JQL,
                    "fields": _FIELDS,
                    "maxResults": _PAGE_SIZE,
                    "startAt": start_at,
                },
                headers={"Accept": "application/json"},
            )
            response.raise_for_status()
            data = response.json()

            for raw in data.get("issues", []):
                issue = _parse_issue(raw)
                issues[issue["key"]] = issue

            total = data.get("total", 0)
            start_at += len(data.get("issues", []))
            if start_at >= total:
                break

    return issues
