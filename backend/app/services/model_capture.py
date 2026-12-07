"""Read capture receipts and apply optional archive scope to existing queries."""

from app.repositories.v2 import rows

IMPORT_SCOPE = "model-capture:import"


def receipt(conn, *, batch_id=None):
    results = rows(
        conn,
        """SELECT response_body FROM request_keys
        WHERE scope=:scope AND (CAST(:batch AS uuid) IS NULL OR resource_id=:batch)
        ORDER BY response_body->>'captured_until' DESC,key DESC LIMIT 1""",
        scope=IMPORT_SCOPE,
        batch=batch_id,
    )
    return results[0]["response_body"] if results else None


def filters(query, alias="e"):
    conditions, params = [], {}
    if query.capture_id is not None:
        conditions.append(f"{alias}.config->'capture'->>'id'=:capture_id")
        params["capture_id"] = str(query.capture_id)
    if query.capture_kind is not None:
        conditions.append(f"{alias}.config->'capture'->>'kind'=:capture_kind")
        params["capture_kind"] = query.capture_kind
    return conditions, params
