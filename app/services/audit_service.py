"""Write-once audit logging helper."""

import json
from app.db import execute, get_client_ip


def _to_json_str(value):
    if value is None:
        return None
    if isinstance(value, str):
        return value
    return json.dumps(value, default=str, ensure_ascii=False)


def log_audit(user_id, action, table_name, record_id=None, old_value=None, new_value=None):
    """Insert an immutable row into audit_log."""
    execute(
        """
        INSERT INTO audit_log
            (user_id, action, table_name, record_id, old_value, new_value, ip_address)
        VALUES (%s, %s, %s, %s, %s, %s, %s)
        """,
        (
            user_id,
            action[:30],
            table_name[:50],
            record_id,
            _to_json_str(old_value),
            _to_json_str(new_value),
            get_client_ip(),
        ),
    )
