import uuid
from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.auth.errors import (
    AuthenticationFailed,
    EmailAlreadyRegistered,
    TenantChoice,
    TenantSelectionRequired,
    WeakPassword,
)
from app.core.audit import write_audit
from app.core.config import Settings
from app.core.db import set_db_context
from app.core.security import (
    create_access_token,
    generate_refresh_token,
    hash_password,
    hash_refresh_token,
    password_needs_rehash,
    verify_password,
)
from app.models import Role

MIN_PASSWORD_LENGTH = 12
MAX_PASSWORD_LENGTH = 128


@dataclass(frozen=True)
class RegisteredAccount:
    user_id: uuid.UUID
    tenant_id: uuid.UUID


@dataclass(frozen=True)
class TokenPair:
    access_token: str
    refresh_token: str
    expires_in: int
    tenant_id: uuid.UUID
    # OAuth token type, not a credential
    token_type: str = "bearer"  # noqa: S105


@dataclass(frozen=True)
class _Failure:
    reason: str
    choices: tuple[TenantChoice, ...] = ()


def normalize_email(email: str) -> str:
    return email.strip().lower()


def validate_password(password: str) -> None:
    if not MIN_PASSWORD_LENGTH <= len(password) <= MAX_PASSWORD_LENGTH:
        raise WeakPassword


def _issue_refresh_token(
    session: Session,
    settings: Settings,
    *,
    family_id: uuid.UUID,
    user_id: uuid.UUID,
    tenant_id: uuid.UUID,
) -> str:
    raw, token_hash = generate_refresh_token()
    session.execute(
        text(
            """
            INSERT INTO refresh_tokens (id, family_id, user_id, tenant_id, token_hash, expires_at)
            VALUES (:id, :family, :user, :tenant, :hash, now() + make_interval(days => :days))
            """
        ),
        {
            "id": uuid.uuid4(),
            "family": family_id,
            "user": user_id,
            "tenant": tenant_id,
            "hash": token_hash,
            "days": settings.refresh_token_ttl_days,
        },
    )
    return raw


def _revoke_family(session: Session, family_id: uuid.UUID) -> None:
    session.execute(
        text(
            """UPDATE refresh_tokens SET revoked_at = now()
            WHERE family_id = :f AND revoked_at IS NULL"""
        ),
        {"f": family_id},
    )


# --- registration ------------------------------------------------------------


def register(
    session: Session,
    *,
    email: str,
    password: str,
    tenant_name: str,
    request_id: str | None = None,
) -> RegisteredAccount:
    email = normalize_email(email)
    validate_password(password)
    password_hash = hash_password(password)  # slow on purpose, so done outside the transaction
    user_id, tenant_id = uuid.uuid4(), uuid.uuid4()
    try:
        with session.begin():
            session.execute(
                text("INSERT INTO users (id, email, password_hash) VALUES (:id, :email, :hash)"),
                {"id": user_id, "email": email, "hash": password_hash},
            )
            # New tenant bootstrap: the server picks the ID and sets it as the context.
            set_db_context(session, tenant_id=tenant_id, user_id=user_id)
            session.execute(
                text("INSERT INTO tenants (id, name) VALUES (:id, :name)"),
                {"id": tenant_id, "name": tenant_name.strip()},
            )
            session.execute(
                text("INSERT INTO memberships (user_id, tenant_id, role) VALUES (:u, :t, :r)"),
                {"u": user_id, "t": tenant_id, "r": Role.OWNER.value},
            )
            session.execute(
                text(
                    "INSERT INTO locations (tenant_id, name, is_default) VALUES (:t, 'Main', true)"
                ),
                {"t": tenant_id},
            )
            write_audit(
                session,
                action="tenant.created",
                outcome="success",
                tenant_id=tenant_id,
                actor_user_id=user_id,
                entity_type="tenant",
                entity_id=str(tenant_id),
                request_id=request_id,
            )
            write_audit(
                session,
                action="user.registered",
                outcome="success",
                tenant_id=tenant_id,
                actor_user_id=user_id,
                entity_type="user",
                entity_id=str(user_id),
                request_id=request_id,
            )
    except IntegrityError as exc:
        diag = getattr(exc.orig, "diag", None)
        if diag is not None and diag.constraint_name == "uq_users_email":
            with session.begin():
                write_audit(
                    session,
                    action="user.register",
                    outcome="failure",
                    request_id=request_id,
                    details={"reason": "email_taken"},
                )
            raise EmailAlreadyRegistered from exc
        raise
    return RegisteredAccount(user_id=user_id, tenant_id=tenant_id)


# --- login -------------------------------------------------------------------


def login(
    session: Session,
    settings: Settings,
    *,
    email: str,
    password: str,
    tenant_id: uuid.UUID | None = None,
    request_id: str | None = None,
) -> TokenPair:
    result = _attempt_login(
        session,
        settings,
        email=normalize_email(email),
        password=password,
        tenant_id=tenant_id,
        request_id=request_id,
    )
    if isinstance(result, _Failure):
        if result.choices:
            raise TenantSelectionRequired(result.choices)
        raise AuthenticationFailed
    return result


def _attempt_login(
    session: Session,
    settings: Settings,
    *,
    email: str,
    password: str,
    tenant_id: uuid.UUID | None,
    request_id: str | None,
) -> TokenPair | _Failure:
    with session.begin():
        user = session.execute(
            text("SELECT id, password_hash, is_active FROM users WHERE email = :email"),
            {"email": email},
        ).one_or_none()
        # Always spends one argon2 verification, even for unknown emails.
        password_ok = verify_password(user.password_hash if user else None, password)
        if user is None or not password_ok or not user.is_active:
            reason = (
                "unknown_user"
                if user is None
                else "bad_password"
                if not password_ok
                else "user_inactive"
            )
            write_audit(
                session,
                action="auth.login",
                outcome="failure",
                actor_user_id=user.id if user else None,
                request_id=request_id,
                details={"reason": reason},
            )
            return _Failure(reason)

        # Stage 1: identity is proven, so the user context is safe to set.
        set_db_context(session, user_id=user.id)
        memberships = session.execute(
            text(
                """
                SELECT m.tenant_id, t.name, m.role
                FROM memberships m JOIN tenants t ON t.id = m.tenant_id
                WHERE m.user_id = :user AND m.is_active AND t.is_active
                ORDER BY t.name, m.tenant_id
                """
            ),
            {"user": user.id},
        ).all()

        if tenant_id is None:
            if len(memberships) > 1:
                return _Failure(
                    "tenant_selection_required",
                    choices=tuple(TenantChoice(r.tenant_id, r.name, r.role) for r in memberships),
                )
            chosen = memberships[0] if memberships else None
        else:
            chosen = next((r for r in memberships if r.tenant_id == tenant_id), None)

        if chosen is None:
            write_audit(
                session,
                action="auth.login",
                outcome="failure",
                actor_user_id=user.id,
                request_id=request_id,
                details={
                    "reason": "no_active_membership",
                    "requested_tenant_id": str(tenant_id) if tenant_id else None,
                },
            )
            return _Failure("no_active_membership")

        # Stage 2: the tenant is now validated against the user's real memberships.
        set_db_context(session, tenant_id=chosen.tenant_id)
        if password_needs_rehash(user.password_hash):
            session.execute(
                text("UPDATE users SET password_hash = :h WHERE id = :id"),
                {"h": hash_password(password), "id": user.id},
            )
        raw_refresh = _issue_refresh_token(
            session,
            settings,
            family_id=uuid.uuid4(),
            user_id=user.id,
            tenant_id=chosen.tenant_id,
        )
        write_audit(
            session,
            action="auth.login",
            outcome="success",
            tenant_id=chosen.tenant_id,
            actor_user_id=user.id,
            request_id=request_id,
        )
        return TokenPair(
            access_token=create_access_token(user.id, chosen.tenant_id, settings),
            refresh_token=raw_refresh,
            expires_in=settings.access_token_ttl_minutes * 60,
            tenant_id=chosen.tenant_id,
        )


# --- refresh -----------------------------------------------------------------


def refresh(
    session: Session,
    settings: Settings,
    *,
    refresh_token: str,
    request_id: str | None = None,
) -> TokenPair:
    result = _attempt_refresh(session, settings, refresh_token=refresh_token, request_id=request_id)
    if isinstance(result, _Failure):
        raise AuthenticationFailed
    return result


def _attempt_refresh(
    session: Session, settings: Settings, *, refresh_token: str, request_id: str | None
) -> TokenPair | _Failure:
    token_hash = hash_refresh_token(refresh_token)
    with session.begin():
        # The atomic claim. Concurrent attempts block on this row; after the first commits,
        # the others re-check the WHERE clause, find used_at set, and update nothing.
        claimed = session.execute(
            text(
                """
                UPDATE refresh_tokens SET used_at = now()
                WHERE token_hash = :hash AND used_at IS NULL AND revoked_at IS NULL
                  AND expires_at > now()
                RETURNING family_id, user_id, tenant_id
                """
            ),
            {"hash": token_hash},
        ).one_or_none()
        if claimed is None:
            return _explain_unclaimed(session, token_hash, request_id)

        set_db_context(session, user_id=claimed.user_id)
        still_valid = session.execute(
            text(
                """
                SELECT 1 FROM users u
                JOIN memberships m ON m.user_id = u.id
                JOIN tenants t ON t.id = m.tenant_id
                WHERE u.id = :user AND m.tenant_id = :tenant
                  AND u.is_active AND m.is_active AND t.is_active
                """
            ),
            {"user": claimed.user_id, "tenant": claimed.tenant_id},
        ).first()
        set_db_context(session, tenant_id=claimed.tenant_id)  # value comes from our own row

        if still_valid is None:
            _revoke_family(session, claimed.family_id)
            write_audit(
                session,
                action="auth.refresh",
                outcome="failure",
                tenant_id=claimed.tenant_id,
                actor_user_id=claimed.user_id,
                request_id=request_id,
                details={"reason": "membership_no_longer_valid"},
            )
            return _Failure("membership_no_longer_valid")

        raw_refresh = _issue_refresh_token(
            session,
            settings,
            family_id=claimed.family_id,
            user_id=claimed.user_id,
            tenant_id=claimed.tenant_id,
        )
        write_audit(
            session,
            action="auth.refresh",
            outcome="success",
            tenant_id=claimed.tenant_id,
            actor_user_id=claimed.user_id,
            request_id=request_id,
        )
        return TokenPair(
            access_token=create_access_token(claimed.user_id, claimed.tenant_id, settings),
            refresh_token=raw_refresh,
            expires_in=settings.access_token_ttl_minutes * 60,
            tenant_id=claimed.tenant_id,
        )


def _explain_unclaimed(session: Session, token_hash: str, request_id: str | None) -> _Failure:
    """The claim updated nothing. Work out why, revoke the family on replay, and audit."""
    row = session.execute(
        text(
            """
            SELECT family_id, user_id, tenant_id, used_at, revoked_at,
                   expires_at <= now() AS expired
            FROM refresh_tokens WHERE token_hash = :hash
            """
        ),
        {"hash": token_hash},
    ).one_or_none()
    if row is None:
        write_audit(
            session,
            action="auth.refresh",
            outcome="failure",
            request_id=request_id,
            details={"reason": "unknown_token"},
        )
        return _Failure("unknown_token")

    set_db_context(session, tenant_id=row.tenant_id)  # value comes from our own row
    if row.used_at is not None:
        _revoke_family(session, row.family_id)
        action, reason = "auth.refresh_replay_detected", "token_reuse"
    elif row.revoked_at is not None:
        action, reason = "auth.refresh", "revoked"
    else:
        action, reason = "auth.refresh", "expired"
    write_audit(
        session,
        action=action,
        outcome="failure",
        tenant_id=row.tenant_id,
        actor_user_id=row.user_id,
        request_id=request_id,
        details={"reason": reason},
    )
    return _Failure(reason)


# --- logout ------------------------------------------------------------------


def logout(session: Session, *, refresh_token: str, request_id: str | None = None) -> None:
    """Revokes the whole session family. Idempotent, and never reveals whether the token existed."""
    token_hash = hash_refresh_token(refresh_token)
    with session.begin():
        row = session.execute(
            text(
                """
                UPDATE refresh_tokens SET revoked_at = now()
                WHERE revoked_at IS NULL AND family_id = (
                    SELECT family_id FROM refresh_tokens WHERE token_hash = :hash
                )
                RETURNING user_id, tenant_id
                """
            ),
            {"hash": token_hash},
        ).first()
        if row is not None:
            set_db_context(session, tenant_id=row.tenant_id)
            write_audit(
                session,
                action="auth.logout",
                outcome="success",
                tenant_id=row.tenant_id,
                actor_user_id=row.user_id,
                request_id=request_id,
            )
