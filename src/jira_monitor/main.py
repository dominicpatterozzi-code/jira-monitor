"""FastAPI application with background scheduler for Jira polling."""

from __future__ import annotations

import logging
import re
from contextlib import asynccontextmanager
from pathlib import Path

from markupsafe import Markup

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from fastapi import FastAPI
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from starlette.requests import Request

from jira_monitor.config import settings
from jira_monitor.jira import fetch_my_issues
from jira_monitor.store import apply_poll, load_state

logger = logging.getLogger(__name__)

_templates = Jinja2Templates(directory=Path(__file__).parent / "templates")

_STATUS_CLASS = {
    "to do": "badge-todo",
    "open": "badge-todo",
    "backlog": "badge-todo",
    "in progress": "badge-inprog",
    "in review": "badge-review",
    "code review": "badge-review",
    "done": "badge-done",
    "closed": "badge-done",
    "resolved": "badge-done",
    "blocked": "badge-blocked",
}


def _status_badge(status: str) -> Markup:
    key = status.lower()
    css = _STATUS_CLASS.get(key, "badge-default")
    return Markup(f'<span class="badge {css}">{status}</span>')


def _friendly_date(iso: str | None) -> str:
    if not iso:
        return "—"
    # Trim sub-second precision and timezone suffix for display
    trimmed = re.sub(r"\.\d+.*$", "", iso).replace("T", " ")
    return trimmed[:16]  # "YYYY-MM-DD HH:MM"


_templates.env.filters["status_badge"] = _status_badge
_templates.env.filters["friendly_date"] = _friendly_date
_scheduler = AsyncIOScheduler()


async def _poll() -> None:
    try:
        issues = await fetch_my_issues()
        apply_poll(issues)
        logger.info("Poll complete — %d issues", len(issues))
    except Exception:
        logger.exception("Poll failed")


@asynccontextmanager
async def lifespan(app: FastAPI):  # noqa: ARG001
    _scheduler.add_job(
        _poll,
        trigger="interval",
        minutes=settings.poll_interval_minutes,
        id="jira_poll",
        replace_existing=True,
    )
    _scheduler.start()
    # Fire immediately on startup so the dashboard isn't empty
    await _poll()
    try:
        yield
    finally:
        _scheduler.shutdown(wait=False)


app = FastAPI(title="Jira Monitor", lifespan=lifespan)


@app.get("/", response_class=HTMLResponse)
async def dashboard(request: Request) -> HTMLResponse:
    state = load_state()
    issues = sorted(state.get("issues", {}).values(), key=lambda i: i["updated"], reverse=True)
    return _templates.TemplateResponse(
        "dashboard.html",
        {
            "request": request,
            "issues": issues,
            "transitions": state.get("transitions", []),
            "last_polled": state.get("last_polled"),
            "jira_url": settings.jira_url,
        },
    )


@app.post("/refresh")
async def refresh() -> RedirectResponse:
    await _poll()
    return RedirectResponse(url="/", status_code=303)
