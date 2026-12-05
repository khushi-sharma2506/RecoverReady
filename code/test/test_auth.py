"""Actor-bound token mode is independent of the demo's self-selected identities."""

import pytest

from src.guardrails.auth import AuthenticationError, resolve_actor_role
from src.models import Role


def test_demo_mode_preserves_synthetic_role_workflow(monkeypatch):
    monkeypatch.setenv("RECOVERREADY_AUTH_MODE", "demo")
    assert resolve_actor_role("alice", Role.APP_OWNER, None) == Role.APP_OWNER


def test_token_mode_binds_actor_and_role(monkeypatch):
    monkeypatch.setenv("RECOVERREADY_AUTH_MODE", "token")
    monkeypatch.setenv("RECOVERREADY_ACTOR_TOKENS_JSON", '{"alice":{"role":"BackupEngineer","token":"test-secret"}}')
    assert resolve_actor_role("alice", None, "Bearer test-secret") == Role.BACKUP_ENGINEER
    with pytest.raises(AuthenticationError):
        resolve_actor_role("alice", Role.RECOVERY_APPROVER, "Bearer test-secret")
    with pytest.raises(AuthenticationError):
        resolve_actor_role("alice", None, "Bearer wrong")
    with pytest.raises(AuthenticationError):
        resolve_actor_role("bob", None, "Bearer test-secret")
    with pytest.raises(AuthenticationError):
        resolve_actor_role("alice", None, None)
