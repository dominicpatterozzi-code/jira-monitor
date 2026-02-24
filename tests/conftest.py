import os


def pytest_configure(config):  # noqa: ARG001
    """Set required env vars before module collection so Settings() can instantiate."""
    os.environ.setdefault("JIRA_URL", "https://test.atlassian.net")
    os.environ.setdefault("JIRA_EMAIL", "test@example.com")
    os.environ.setdefault("JIRA_API_TOKEN", "test-token")
