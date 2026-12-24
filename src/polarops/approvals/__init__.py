"""Human approval for proposed actions. Approved actions are only recorded: nothing is sent."""

import json
import uuid
from typing import Any

from sqlalchemy import Engine, text

from polarops.audit import Audit
from polarops.db import json_row

ACTIONS = (
    "reroute_vehicle",
    "contact_driver",
    "notify_quality_desk",
    "notify_receiving_site",
    "hold_load",
)


class Approvals:
    def __init__(self, app: Engine, audit: Audit) -> None:
        self._app = app
        self._audit = audit

    def request(self, session_id: str, action: str, payload: dict[str, Any]) -> str:
        if action not in ACTIONS:
            raise ValueError(f"unknown action: {action[:40]!r}")
        approval_id = str(uuid.uuid4())
        self._audit.record(
            session_id, approval_id, "approval_requested", tool=action, input=payload
        )
        with self._app.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO dbo.approvals (approval_id, session_id, action, payload) "
                    "VALUES (:id, :session, :action, :payload)"
                ),
                {
                    "id": approval_id,
                    "session": session_id,
                    "action": action,
                    "payload": json.dumps(payload),
                },
            )
        return approval_id

    def recent(self, limit: int = 100) -> list[dict[str, Any]]:
        with self._app.connect() as connection:
            rows = connection.execute(
                text("SELECT TOP (:limit) * FROM dbo.approvals ORDER BY requested_at DESC"),
                {"limit": limit},
            ).mappings()
            return [json_row(row) for row in rows]

    def decide(self, session_id: str, approval_id: str, approve: bool) -> bool:
        """False when it was already decided. A decision happens once."""
        decision = "approved" if approve else "rejected"
        self._audit.record(session_id, approval_id, "decision_intent", input={"decision": decision})
        with self._app.begin() as connection:
            changed = connection.execute(
                text(
                    "UPDATE dbo.approvals SET status = :status, decided_at = SYSUTCDATETIME() "
                    "WHERE approval_id = :id AND status = 'pending'"
                ),
                {"status": decision, "id": approval_id},
            ).rowcount
            if changed and approve:
                connection.execute(
                    text(
                        "INSERT INTO dbo.actions (approval_id, recorded) "
                        "SELECT approval_id, CONCAT('simulated ', action, ': ', payload) "
                        "FROM dbo.approvals WHERE approval_id = :id"
                    ),
                    {"id": approval_id},
                )
        self._audit.record(session_id, approval_id, "decision", output={"applied": bool(changed)})
        return bool(changed)
