import json
from hashlib import sha256
from datetime import timedelta

from sqlalchemy import func
from sqlalchemy.dialects.postgresql import insert

from src.models.model_activity import PostReceipt
from src.database.config import settings
from src.exceptions.exceptions import CreationConflictError


def fingerprint(value) -> str:
    return sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


async def claim(session, key, scope, payload=None):
    """Reserve inside the caller's transaction. Auth operations never replay secrets."""
    if key is None:
        return None
    signature = fingerprint(payload)
    receipt, fresh = await reserve(session, fingerprint([scope, key]), signature, settings.app.receipt_hours)
    if fresh:
        return receipt
    if receipt.fingerprint != signature:
        raise CreationConflictError()
    if receipt.resource_id is None:
        raise CreationConflictError("Operation already completed. Use a new key for a new action.")
    return receipt


async def reserve(session, digest, fingerprint, hours):
    """A competing INSERT waits for the owner to commit or roll back."""
    stmt = insert(PostReceipt).values(digest=digest, fingerprint=fingerprint)
    stmt = stmt.on_conflict_do_update(
        index_elements=[PostReceipt.digest],
        set_={"fingerprint": fingerprint, "resource_id": None, "created_at": func.now()},
        where=PostReceipt.created_at <= func.now() - timedelta(hours=hours),
    )
    created = await session.scalar(stmt.returning(PostReceipt))
    if created is not None:
        return created, True
    return await session.get(PostReceipt, digest), False
