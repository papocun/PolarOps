"""Settings from the environment or an untracked `.env` file."""

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# The prefix keeps provisioning away from `sa` and other people's logins.
_LOGIN = r"^polarops_[A-Za-z0-9_]{1,55}$"
_SYSTEM_DATABASES = {"master", "model", "msdb", "tempdb"}


class SqlSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_ignore_empty=True,
        extra="ignore",
        # A refused value must not print the other settings, which include passwords.
        # It covers str(error) only: never log error.errors().
        hide_input_in_errors=True,
    )

    sql_server_host: str = "127.0.0.1"
    sql_server_port: int = Field(default=1433, ge=1, le=65535)
    sql_server_database: str = Field(default="polarops", pattern=r"^[A-Za-z][A-Za-z0-9_]{0,63}$")
    sql_odbc_driver: str = "ODBC Driver 17 for SQL Server"
    sql_admin_user: str = "sa"
    sql_admin_password: SecretStr = SecretStr("")
    # The logins created by `python -m polarops.db`, one per role.
    sql_loader_user: str = Field(default="polarops_loader_user", pattern=_LOGIN)
    sql_loader_password: SecretStr = SecretStr("")
    sql_reader_user: str = Field(default="polarops_reader_user", pattern=_LOGIN)
    sql_reader_password: SecretStr = SecretStr("")
    sql_audit_user: str = Field(default="polarops_audit_user", pattern=_LOGIN)
    sql_audit_password: SecretStr = SecretStr("")
    sql_app_user: str = Field(default="polarops_app_user", pattern=_LOGIN)
    sql_app_password: SecretStr = SecretStr("")
    sql_auditor_user: str = Field(default="polarops_auditor_user", pattern=_LOGIN)
    sql_auditor_password: SecretStr = SecretStr("")

    @model_validator(mode="after")
    def _safe(self) -> "SqlSettings":
        if self.sql_server_database.lower() in _SYSTEM_DATABASES:
            raise ValueError("SQL_SERVER_DATABASE must not be a system database")
        roles = ("loader", "reader", "audit", "app", "auditor")
        users = [getattr(self, f"sql_{role}_user").lower() for role in roles]
        if len({*users, self.sql_admin_user.lower()}) < len(roles) + 1:
            raise ValueError("each database role needs its own login")
        if set(users) & {f"polarops_{role}" for role in roles}:
            raise ValueError("a login cannot use the name of a database role")
        return self


class AppSettings(BaseSettings):
    """External services. Every live call is off until `LIVE_CALLS_ENABLED=true`."""

    model_config = SettingsConfigDict(
        env_file=".env", env_ignore_empty=True, extra="ignore", hide_input_in_errors=True
    )

    live_calls_enabled: bool = False
    ollama_model: str = Field(default="", pattern=r"^(?:[A-Za-z0-9_.:/-]+)?$")
    gemini_api_key: SecretStr = SecretStr("")
    gemini_model: str = "gemini-3.5-flash-lite"
    gemini_max_requests: int = Field(default=200, ge=1, le=1000)
    vector_store: str = Field(default="local", pattern="^(local|pinecone)$")
