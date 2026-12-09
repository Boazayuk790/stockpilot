import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager

import jwt
import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from app.auth import service
from app.auth.errors import (
    AuthenticationFailed,
    EmailAlreadyRegistered,
    TenantSelectionRequired,
    WeakPassword,
)
from app.core.config import get_settings
from app.core.security import decode_access_token
from tests.db.helpers import seed_membership, seed_tenant

settings = get_settings()
PASSWORD = "correct horse battery staple"


@contextmanager
def session_for(engine):
    with Session(engine) as session:
        yield session


def make_account(engine, *, tenant_name="Acme"):
    email = f"{uuid.uuid4()}@example.test"
    with session_for(engine) as s:
        account = service.register(s, email=email, password=PASSWORD, tenant_name=tenant_name)
    return account, email


def do_login(engine, email, *, password=PASSWORD, tenant_id=None, request_id=None):
    with session_for(engine) as s:
        return service.login(
            s, settings, email=email, password=password, tenant_id=tenant_id, request_id=request_id
        )


def do_refresh(engine, raw, request_id=None):
    with session_for(engine) as s:
        return service.refresh(s, settings, refresh_token=raw, request_id=request_id)


def owner_exec(owner_db, sql, **params):
    with owner_db.begin() as c:
        c.execute(text(sql), params)


def owner_scalar(owner_db, sql, **params):
    with owner_db.connect() as c:
        return c.execute(text(sql), params).scalar_one()


def audit_events(owner_db, request_id):
    sql = "SELECT action, outcome FROM audit_logs WHERE request_id = :r ORDER BY action"
    with owner_db.connect() as c:
        return [tuple(r) for r in c.execute(text(sql), {"r": request_id})]


DISABLE = {
    "user": ("UPDATE users SET is_active = false WHERE id = :id", "user_id"),
    "tenant": ("UPDATE tenants SET is_active = false WHERE id = :id", "tenant_id"),
    "membership": ("UPDATE memberships SET is_active = false WHERE user_id = :id", "user_id"),
}


# --- registration ------------------------------------------------------------


def test_register_creates_owner_membership_and_audit_trail(owner_db, app_db):
    rid, email = str(uuid.uuid4()), f"{uuid.uuid4()}@example.test"
    with session_for(app_db) as s:
        acct = service.register(
            s, email=email, password=PASSWORD, tenant_name="Acme", request_id=rid
        )
    role = owner_scalar(
        owner_db,
        "SELECT role FROM memberships WHERE user_id = :u AND tenant_id = :t",
        u=acct.user_id,
        t=acct.tenant_id,
    )
    stored = owner_scalar(owner_db, "SELECT password_hash FROM users WHERE id = :u", u=acct.user_id)
    assert role == "owner"
    assert stored.startswith("$argon2id$")
    assert audit_events(owner_db, rid) == [
        ("tenant.created", "success"),
        ("user.registered", "success"),
    ]


def test_duplicate_email_is_rejected_and_audited(owner_db, app_db):
    _, email = make_account(app_db)
    rid = str(uuid.uuid4())
    with pytest.raises(EmailAlreadyRegistered), session_for(app_db) as s:
        service.register(s, email=email.upper(), password=PASSWORD, tenant_name="X", request_id=rid)
    assert audit_events(owner_db, rid) == [("user.register", "failure")]


@pytest.mark.parametrize("password", ["short", "x" * 129])
def test_password_length_is_enforced(app_db, password):
    with pytest.raises(WeakPassword), session_for(app_db) as s:
        service.register(
            s, email=f"{uuid.uuid4()}@example.test", password=password, tenant_name="X"
        )


# --- login -------------------------------------------------------------------


def test_login_issues_tokens_and_stores_only_a_hash(owner_db, app_db):
    acct, email = make_account(app_db)
    pair = do_login(app_db, email)
    claims = decode_access_token(pair.access_token, settings)
    assert (claims.user_id, claims.tenant_id) == (acct.user_id, acct.tenant_id)
    raw_rows = owner_scalar(
        owner_db, "SELECT count(*) FROM refresh_tokens WHERE token_hash = :h", h=pair.refresh_token
    )
    assert raw_rows == 0


def test_access_token_carries_no_role_claim(app_db):
    _, email = make_account(app_db)
    pair = do_login(app_db, email)
    payload = jwt.decode(pair.access_token, options={"verify_signature": False})
    assert set(payload) == {"sub", "tid", "iss", "aud", "iat", "exp"}


def test_wrong_password_fails_and_audit_has_no_email(owner_db, app_db):
    _, email = make_account(app_db)
    rid = str(uuid.uuid4())
    with pytest.raises(AuthenticationFailed):
        do_login(app_db, email, password="definitely the wrong one", request_id=rid)
    assert audit_events(owner_db, rid) == [("auth.login", "failure")]
    dump = owner_scalar(
        owner_db, "SELECT details::text FROM audit_logs WHERE request_id = :r", r=rid
    )
    assert "bad_password" in dump
    assert email not in dump


def test_unknown_user_fails_the_same_way(owner_db, app_db):
    rid = str(uuid.uuid4())
    with pytest.raises(AuthenticationFailed):
        do_login(app_db, f"{uuid.uuid4()}@example.test", request_id=rid)
    assert audit_events(owner_db, rid) == [("auth.login", "failure")]


@pytest.mark.parametrize("case", list(DISABLE))
def test_login_denied_when_user_tenant_or_membership_is_disabled(owner_db, app_db, case):
    acct, email = make_account(app_db)
    sql, attr = DISABLE[case]
    owner_exec(owner_db, sql, id=getattr(acct, attr))
    with pytest.raises(AuthenticationFailed):
        do_login(app_db, email)


def test_client_supplied_tenant_without_membership_is_rejected(owner_db, app_db):
    _, email = make_account(app_db)
    other, _ = make_account(app_db)
    with pytest.raises(AuthenticationFailed):
        do_login(app_db, email, tenant_id=other.tenant_id)


def test_multi_tenant_user_must_choose_a_tenant(owner_db, app_db):
    acct, email = make_account(app_db, tenant_name="Alpha")
    second = seed_tenant(owner_db, "Beta")
    seed_membership(owner_db, acct.user_id, second, "manager")
    with pytest.raises(TenantSelectionRequired) as exc:
        do_login(app_db, email)
    assert {c.tenant_id for c in exc.value.choices} == {acct.tenant_id, second}
    pair = do_login(app_db, email, tenant_id=second)
    assert decode_access_token(pair.access_token, settings).tenant_id == second


# --- refresh -----------------------------------------------------------------


def test_refresh_rotates_the_token(owner_db, app_db):
    _, email = make_account(app_db)
    first = do_login(app_db, email)
    second = do_refresh(app_db, first.refresh_token)
    third = do_refresh(app_db, second.refresh_token)
    assert len({first.refresh_token, second.refresh_token, third.refresh_token}) == 3


def test_replaying_a_used_token_revokes_the_whole_family(owner_db, app_db):
    acct, email = make_account(app_db)
    rid = str(uuid.uuid4())
    first = do_login(app_db, email)
    second = do_refresh(app_db, first.refresh_token)
    with pytest.raises(AuthenticationFailed):
        do_refresh(app_db, first.refresh_token, request_id=rid)  # replay
    with pytest.raises(AuthenticationFailed):
        do_refresh(app_db, second.refresh_token)  # the legitimate successor is dead too
    live = owner_scalar(
        owner_db,
        "SELECT count(*) FROM refresh_tokens WHERE user_id = :u AND revoked_at IS NULL",
        u=acct.user_id,
    )
    assert live == 0
    assert audit_events(owner_db, rid) == [("auth.refresh_replay_detected", "failure")]


def test_expired_refresh_token_is_rejected(owner_db, app_db):
    acct, email = make_account(app_db)
    pair = do_login(app_db, email)
    owner_exec(
        owner_db,
        "UPDATE refresh_tokens SET expires_at = now() - interval '1 minute' WHERE user_id = :u",
        u=acct.user_id,
    )
    with pytest.raises(AuthenticationFailed):
        do_refresh(app_db, pair.refresh_token)


def test_unknown_refresh_token_is_rejected(app_db):
    with pytest.raises(AuthenticationFailed):
        do_refresh(app_db, "x" * 43)


@pytest.mark.parametrize("case", list(DISABLE))
def test_refresh_denied_and_family_revoked_when_access_is_withdrawn(owner_db, app_db, case):
    acct, email = make_account(app_db)
    pair = do_login(app_db, email)
    sql, attr = DISABLE[case]
    owner_exec(owner_db, sql, id=getattr(acct, attr))
    with pytest.raises(AuthenticationFailed):
        do_refresh(app_db, pair.refresh_token)
    live = owner_scalar(
        owner_db,
        "SELECT count(*) FROM refresh_tokens WHERE user_id = :u AND revoked_at IS NULL",
        u=acct.user_id,
    )
    assert live == 0


def test_concurrent_refresh_with_one_token_has_exactly_one_winner(owner_db, app_db):
    acct, email = make_account(app_db)
    first = do_login(app_db, email)
    workers = 8
    pool = create_engine(app_db.url, pool_size=workers, max_overflow=0)
    barrier = threading.Barrier(workers)

    def attempt(_: int):
        with Session(pool) as s:
            barrier.wait(timeout=10)
            try:
                return service.refresh(s, settings, refresh_token=first.refresh_token)
            except AuthenticationFailed:
                return None

    try:
        with ThreadPoolExecutor(max_workers=workers) as executor:
            results = list(executor.map(attempt, range(workers)))
    finally:
        pool.dispose()

    winners = [r for r in results if r is not None]
    assert len(winners) == 1
    # The losers detected reuse, so the winner's new token must be revoked as well.
    with pytest.raises(AuthenticationFailed):
        do_refresh(app_db, winners[0].refresh_token)
    live = owner_scalar(
        owner_db,
        "SELECT count(*) FROM refresh_tokens WHERE user_id = :u AND revoked_at IS NULL",
        u=acct.user_id,
    )
    assert live == 0


# --- logout ------------------------------------------------------------------


def test_logout_revokes_the_session_and_is_idempotent(owner_db, app_db):
    _, email = make_account(app_db)
    pair = do_login(app_db, email)
    for _ in range(2):
        with session_for(app_db) as s:
            service.logout(s, refresh_token=pair.refresh_token)
    with pytest.raises(AuthenticationFailed):
        do_refresh(app_db, pair.refresh_token)


def test_logout_with_an_unknown_token_does_not_error(app_db):
    with session_for(app_db) as s:
        service.logout(s, refresh_token="y" * 43)
