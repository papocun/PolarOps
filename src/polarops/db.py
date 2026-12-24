"""Connections and schema setup.

python -m polarops.db    create the database, apply migrations, create the role logins
"""

from collections.abc import Mapping
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import pyodbc
from alembic import command
from alembic.config import Config
from sqlalchemy import URL, Engine, create_engine, event, text
from sqlalchemy.exc import SQLAlchemyError

from polarops.config import SqlSettings
from polarops.domain import iso

ROOT = Path(__file__).resolve().parents[2]
ROLES = ("admin", "loader", "reader", "audit", "app", "auditor")
QUERY_TIMEOUT_SECONDS = 15
# SQLAlchemy pools already. A second ODBC pool would keep a dropped connection, and its
# session locks, alive.
pyodbc.pooling = False


def url_for(settings: SqlSettings, database: str, role: str = "admin") -> URL:
    if role not in ROLES:
        raise ValueError(f"unknown database role: {role!r}")
    password = getattr(settings, f"sql_{role}_password").get_secret_value()
    if not password:
        raise ValueError(f"SQL_{role.upper()}_PASSWORD is not set")
    return URL.create(
        "mssql+pyodbc",
        username=getattr(settings, f"sql_{role}_user"),
        password=password,
        host=settings.sql_server_host,
        port=settings.sql_server_port,
        database=database,
        # The container uses a self-signed certificate and listens on localhost only.
        query={
            "driver": settings.sql_odbc_driver,
            "Encrypt": "yes",
            "TrustServerCertificate": "yes",
        },
    )


def engine_for(settings: SqlSettings, database: str | None = None, role: str = "admin") -> Engine:
    engine = create_engine(
        url_for(settings, database or settings.sql_server_database, role),
        connect_args={"timeout": 5},
        fast_executemany=True,
        # Keeps row values out of error messages and tracebacks.
        hide_parameters=True,
    )
    if role == "reader":
        event.listen(engine, "connect", _limit_query_time)
    return engine


def _limit_query_time(dbapi_connection: Any, record: Any) -> None:
    dbapi_connection.timeout = QUERY_TIMEOUT_SECONDS


def json_row(row: Mapping[Any, Any]) -> dict[str, Any]:
    """A result row as JSON-compatible values. Stored times are naive UTC."""
    converted: dict[str, Any] = {}
    for name, value in row.items():
        if isinstance(value, datetime):
            value = iso(value.replace(tzinfo=UTC))
        elif isinstance(value, Decimal):
            value = float(value)
        converted[str(name)] = value
    return converted


def create_database(settings: SqlSettings, name: str, *, drop_first: bool = False) -> None:
    """`name` comes from validated settings or the test helper, never from user input."""
    if not name.replace("_", "").isalnum():
        raise ValueError(f"unsafe database name: {name!r}")
    if drop_first and not name.endswith("_test"):
        raise ValueError("only a test database may be dropped")
    master = engine_for(settings, "master")
    try:
        with master.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
            if drop_first:
                connection.execute(
                    text(
                        f"IF DB_ID('{name}') IS NOT NULL BEGIN "
                        f"ALTER DATABASE [{name}] SET SINGLE_USER WITH ROLLBACK IMMEDIATE; "
                        f"DROP DATABASE [{name}]; END"
                    )
                )
            connection.execute(text(f"IF DB_ID('{name}') IS NULL CREATE DATABASE [{name}]"))
            # Readers see the last committed rows instead of waiting for a writer.
            connection.execute(
                text(
                    f"IF (SELECT is_read_committed_snapshot_on FROM sys.databases "
                    f"WHERE name = '{name}') = 0 ALTER DATABASE [{name}] "
                    "SET READ_COMMITTED_SNAPSHOT ON WITH ROLLBACK IMMEDIATE"
                )
            )
    finally:
        master.dispose()


def provision_login(admin: Engine, user: str, password: str, role: str) -> None:
    """Create or re-password a server login, map it into this database and add it to `role`.

    CREATE LOGIN takes no parameters, so the server builds the statement from bound values
    with QUOTENAME. The password never appears in SQL text sent by this process.
    """
    for name in (user, role):
        if not (name.startswith("polarops_") and name.replace("_", "").isalnum()):
            raise ValueError(f"login and role names must start with polarops_: {name!r}")
    if not 0 < len(password) <= 128:
        raise ValueError("a login password needs 1 to 128 characters")
    statement = text(
        "DECLARE @user sysname = :user, @password nvarchar(128) = :password; "
        "DECLARE @verb nvarchar(10) = "
        "CASE WHEN SUSER_ID(@user) IS NULL THEN N'CREATE' ELSE N'ALTER' END; "
        "DECLARE @sql nvarchar(max) = @verb + N' LOGIN ' + QUOTENAME(@user) "
        "+ N' WITH PASSWORD = ' + QUOTENAME(@password, ''''); "
        "EXEC (@sql);"
    )
    try:
        with admin.begin() as connection:
            connection.execute(statement, {"user": user, "password": password})
            connection.execute(
                text(f"IF USER_ID('{user}') IS NULL CREATE USER [{user}] FOR LOGIN [{user}]")
            )
            connection.execute(text(f"ALTER USER [{user}] WITH LOGIN = [{user}]"))
            # A login moved between roles must not keep the old one.
            for other in (f"polarops_{name}" for name in ROLES[1:]):
                if other != role:
                    connection.execute(
                        text(
                            f"IF IS_ROLEMEMBER('{other}', '{user}') = 1 "
                            f"ALTER ROLE [{other}] DROP MEMBER [{user}]"
                        )
                    )
            connection.execute(text(f"ALTER ROLE [{role}] ADD MEMBER [{user}]"))
    except SQLAlchemyError as error:
        raise RuntimeError(
            f"could not create login {user}: {type(error).__name__}; "
            "check the password against the server's complexity policy"
        ) from None


def migrate(engine: Engine, target: str = "head") -> None:
    config = Config(str(ROOT / "alembic.ini"))
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, target)


def main() -> None:
    settings = SqlSettings()
    create_database(settings, settings.sql_server_database)
    engine = engine_for(settings)
    try:
        migrate(engine)
        print(f"database {settings.sql_server_database} is at head")
        for role in ROLES[1:]:
            password = getattr(settings, f"sql_{role}_password").get_secret_value()
            if not password:
                print(f"skipped the {role} login: SQL_{role.upper()}_PASSWORD is not set")
                continue
            user = getattr(settings, f"sql_{role}_user")
            provision_login(engine, user, password, f"polarops_{role}")
            print(f"login {user} has role polarops_{role}")
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
