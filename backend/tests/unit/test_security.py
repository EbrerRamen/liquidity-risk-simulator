import uuid
from datetime import UTC, datetime, timedelta

import jwt
import pytest
from pydantic import ValidationError

from app.core.config import DEV_JWT_SECRET, Settings
from app.core.security import (
    InvalidToken,
    create_access_token,
    decode_access_token,
    hash_password,
    hash_refresh_token,
    new_refresh_token,
    verify_password,
)

SECRET = "s" * 64  # long enough for HS384 too
NOW = datetime(2026, 11, 12, 9, 0, tzinfo=UTC)


def test_passwords_hash_with_argon2id() -> None:
    hashed = hash_password("synthetic-demo-2026")
    assert hashed.startswith("$argon2id$")
    assert verify_password("synthetic-demo-2026", hashed)
    assert not verify_password("synthetic-demo-2027", hashed)


def test_an_unknown_user_never_verifies() -> None:
    assert not verify_password("anything", None)


def test_access_tokens_name_the_user() -> None:
    user_id = uuid.uuid4()
    token = create_access_token(user_id, SECRET, timedelta(minutes=15), datetime.now(UTC))
    assert decode_access_token(token, SECRET) == user_id


@pytest.mark.parametrize(
    "token",
    [
        create_access_token(uuid.uuid4(), SECRET, timedelta(minutes=15), NOW - timedelta(hours=1)),
        create_access_token(uuid.uuid4(), "x" * 64, timedelta(minutes=15), datetime.now(UTC)),
        jwt.encode(
            {"sub": str(uuid.uuid4()), "iss": "lrs", "typ": "refresh", "iat": NOW, "exp": datetime.now(UTC) + timedelta(hours=1)}, SECRET
        ),
        jwt.encode(
            {"sub": str(uuid.uuid4()), "iss": "lrs", "typ": "access", "iat": NOW, "exp": datetime.now(UTC) + timedelta(hours=1)},
            SECRET,
            algorithm="HS384",
        ),
        jwt.encode({"sub": "not-a-uuid", "iss": "lrs", "typ": "access", "iat": NOW, "exp": datetime.now(UTC) + timedelta(hours=1)}, SECRET),
        "not.a.token",
    ],
    ids=["expired", "other secret", "not an access token", "other algorithm", "bad subject", "garbage"],
)
def test_bad_access_tokens_are_refused(token: str) -> None:
    with pytest.raises(InvalidToken):
        decode_access_token(token, SECRET)


def test_refresh_tokens_are_random_and_stored_hashed() -> None:
    a, b = new_refresh_token(), new_refresh_token()
    assert a != b
    assert len(a) >= 40
    assert hash_refresh_token(a) == hash_refresh_token(a)
    assert len(hash_refresh_token(a)) == 64
    assert a not in hash_refresh_token(a)


def test_settings_refuse_a_short_secret_everywhere() -> None:
    with pytest.raises(ValidationError, match="at least 32"):
        Settings(app_env="development", jwt_secret="short")


def test_production_refuses_the_example_secret() -> None:
    with pytest.raises(ValidationError, match="random value"):
        Settings(app_env="production", jwt_secret=DEV_JWT_SECRET)
    assert Settings(app_env="production", jwt_secret="r" * 48).secure_cookies
