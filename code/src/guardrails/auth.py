"""Optional actor-bound API tokens for deployments beyond the self-asserted demo UI."""

from __future__ import annotations

import hmac
import json
import os
from typing import Optional

from src.models import Role


class AuthenticationError(PermissionError):
    pass


def authentication_mode() -> str:
    return os.getenv("RECOVERREADY_AUTH_MODE", "demo").strip().lower()


def resolve_actor_role(
    actor: str,
    claimed_role: Optional[Role],
    authorization: Optional[str],
    *,
    demo_default: Role = Role.BACKUP_ENGINEER,
) -> Role:
    """In token mode, bind both actor and role to a server-side credential.

    RECOVERREADY_ACTOR_TOKENS_JSON is a secret env value such as
    {"alice": {"role": "BackupEngineer", "token": "random-long-secret"}}.
    Never put real tokens in the repository or browser source.
    """
    mode = authentication_mode()
    if mode == "demo":
        return claimed_role or demo_default
    if mode != "token":
        raise AuthenticationError("Invalid RECOVERREADY_AUTH_MODE configuration")
    try:
        records = json.loads(os.getenv("RECOVERREADY_ACTOR_TOKENS_JSON", ""))
        record = records[actor]
        expected_role = Role(record["role"])
        expected_token = str(record["token"])
    except (ValueError, TypeError, KeyError) as exc:
        raise AuthenticationError("Actor is not configured for token authentication") from exc
    if not authorization or not authorization.startswith("Bearer "):
        raise AuthenticationError("Bearer token required")
    supplied_token = authorization.removeprefix("Bearer ").strip()
    if not expected_token or not hmac.compare_digest(supplied_token, expected_token):
        raise AuthenticationError("Invalid actor token")
    if claimed_role is not None and claimed_role != expected_role:
        raise AuthenticationError("Claimed role does not match authenticated actor")
    return expected_role
