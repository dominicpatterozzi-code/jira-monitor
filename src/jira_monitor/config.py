from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8")

    jira_url: str
    jira_email: str
    jira_api_token: str
    poll_interval_minutes: int = 30
    state_file: str = ".jira_state.json"
    max_transitions: int = 50


settings = Settings()
