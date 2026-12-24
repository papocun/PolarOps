"""Append-only audit trail. A failed write raises, and the caller withholds the answer."""

import json
import uuid
from collections.abc import Sequence
from typing import Any

from sqlalchemy import Engine, text
from sqlalchemy.exc import SQLAlchemyError

from polarops.db import json_row


class AuditError(RuntimeError):
    """The event could not be recorded."""


class Audit:
    def __init__(self, writer: Engine) -> None:
        """`writer` is the audit login, which may only insert."""
        self._writer = writer

    def record(
        self,
        session_id: str,
        request_id: str,
        type: str,
        *,
        tool: str | None = None,
        input: Any = None,
        output: Any = None,
        rule_ids: Sequence[str] = (),
        chunk_ids: Sequence[str] = (),
    ) -> None:
        def dumped(value: Any) -> str | None:
            return None if value is None else json.dumps(value, default=str)[:100_000]

        try:
            with self._writer.begin() as connection:
                connection.execute(
                    text(
                        "INSERT INTO audit.events (audit_id, session_id, request_id, type, tool, "
                        "input, output, rule_ids, chunk_ids) VALUES (:id, :session, :request, "
                        ":type, :tool, :input, :output, :rules, :chunks)"
                    ),
                    {
                        "id": str(uuid.uuid4()),
                        "session": session_id,
                        "request": request_id,
                        "type": type,
                        "tool": tool,
                        "input": dumped(input),
                        "output": dumped(output),
                        "rules": dumped(list(rule_ids)),
                        "chunks": dumped(list(chunk_ids)),
                    },
                )
        except SQLAlchemyError as error:
            raise AuditError(type_name(error)) from None


def type_name(error: Exception) -> str:
    return type(error).__name__


def read(auditor: Engine, limit: int = 200) -> list[dict[str, Any]]:
    """Newest first, through the auditor login."""
    with auditor.connect() as connection:
        rows = connection.execute(
            text("SELECT TOP (:limit) * FROM audit_read.v_events ORDER BY at DESC"),
            {"limit": limit},
        ).mappings()
        return [json_row(row) for row in rows]
