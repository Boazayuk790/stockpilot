import uuid
from datetime import UTC, datetime, timedelta

import jwt
import pytest
from pydantic import SecretStr

from app.core.config import get_settings
from app.core.security import (
    InvalidTokenError,
    create_access_token,
    decode_access_token,
    generate_refresh_token,
    hash_password,
    hash_refresh_token,
    verify_password,
)

settings = get_settings()
KEY = settings.secret_key.get_secret_value()
USER, TENANT = uuid.uuid4(), uuid.uuid4()


def _payload(drop: str | None = None, **overrides: object) -> dict[str, object]:
    now = datetime.now(UTC)
    payload: dict[str, object] = {
        "sub": str(USER),
        "tid": str(TENANT),
        "iss": settings.jwt_issuer,
        "aud": settings.jwt_audience,
        "iat": now,
        "exp": now + timedelta(minutes=5),
    }
    payload.update(overrides)
    if drop:
        del payload[drop]
    return payload


# --- passwords ---------------------------------------------------------------


def test_password_round_trip():
    stored = hash_password("correct horse battery staple")
    assert verify_password(stored, "correct horse battery staple") is True


def test_wrong_password_is_rejected():
    stored = hash_password("correct horse battery staple")
    assert verify_password(stored, "wrong password entirely") is False


def test_hashes_are_argon2id_and_salted():
    first, second = hash_password("same password"), hash_password("same password")
    assert first.startswith("$argon2id$")
    assert first != second


def test_malformed_stored_hash_fails_closed():
    assert verify_password("not-a-real-hash", "anything") is False


def test_unknown_user_never_authenticates():
    assert verify_password(None, "anything") is False


# --- access tokens -----------------------------------------------------------


def test_access_token_round_trip():
    claims = decode_access_token(create_access_token(USER, TENANT, settings), settings)
    assert (claims.user_id, claims.tenant_id) == (USER, TENANT)


def test_expired_token_is_rejected():
    old = datetime.now(UTC) - timedelta(hours=1)
    with pytest.raises(InvalidTokenError):
        decode_access_token(create_access_token(USER, TENANT, settings, now=old), settings)


def test_token_signed_with_another_key_is_rejected():
    other = settings.model_copy(
        update={"secret_key": SecretStr("a-completely-different-secret-key-0123456789")}
    )
    token = create_access_token(USER, TENANT, other)
    with pytest.raises(InvalidTokenError):
        decode_access_token(token, settings)


def test_alg_none_is_rejected():
    token = jwt.encode(_payload(), None, algorithm="none")
    with pytest.raises(InvalidTokenError):
        decode_access_token(token, settings)


@pytest.mark.filterwarnings("ignore:The HMAC key")
def test_other_hmac_algorithm_is_rejected():
    token = jwt.encode(_payload(), KEY, algorithm="HS512")
    with pytest.raises(InvalidTokenError):
        decode_access_token(token, settings)


def test_wrong_audience_is_rejected():
    token = jwt.encode(_payload(aud="someone-else"), KEY, algorithm="HS256")
    with pytest.raises(InvalidTokenError):
        decode_access_token(token, settings)


def test_wrong_issuer_is_rejected():
    token = jwt.encode(_payload(iss="someone-else"), KEY, algorithm="HS256")
    with pytest.raises(InvalidTokenError):
        decode_access_token(token, settings)


@pytest.mark.parametrize("claim", ["exp", "iat", "sub", "tid", "iss", "aud"])
def test_token_missing_a_required_claim_is_rejected(claim):
    token = jwt.encode(_payload(drop=claim), KEY, algorithm="HS256")
    with pytest.raises(InvalidTokenError):
        decode_access_token(token, settings)


def test_non_uuid_subject_is_rejected():
    token = jwt.encode(_payload(sub="not-a-uuid"), KEY, algorithm="HS256")
    with pytest.raises(InvalidTokenError):
        decode_access_token(token, settings)


# --- refresh tokens ----------------------------------------------------------


def test_refresh_tokens_are_unique_and_long():
    (raw_a, _), (raw_b, _) = generate_refresh_token(), generate_refresh_token()
    assert raw_a != raw_b
    assert len(raw_a) >= 43  # 32 random bytes, base64url encoded


def test_refresh_token_hash_is_deterministic_and_not_the_raw_value():
    raw, stored = generate_refresh_token()
    assert stored == hash_refresh_token(raw)
    assert stored != raw
    assert len(stored) == 64


def test_different_refresh_tokens_have_different_hashes():
    (_, hash_a), (_, hash_b) = generate_refresh_token(), generate_refresh_token()
    assert hash_a != hash_b
