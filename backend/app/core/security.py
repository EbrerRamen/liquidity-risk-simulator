"""Password hashing and tokens (TECHNICAL_PLAN D9, §4.2).

- Passwords: argon2id via pwdlib.
- Access tokens: HS256 JWTs that name the user. Role and activation are read
  from the database on every request, so a change applies at once.
- Refresh tokens: random strings, stored only as SHA-256 hashes.
"""

import hashlib
import secrets
import uuid
from datetime import datetime, timedelta

import jwt
from pwdlib import PasswordHash

PASSWORD_MIN_LENGTH = 12
JWT_ALGORITHM = "HS256"
JWT_ISSUER = "lrs"

_hasher = PasswordHash.recommended()
#: Verified against when the email is unknown, so a miss takes as long as a wrong password.
_DUMMY_HASH = _hasher.hash(secrets.token_urlsafe(16))


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password: str, password_hash: str | None) -> bool:
    if password_hash is None:
        _hasher.verify(password, _DUMMY_HASH)
        return False
    return _hasher.verify(password, password_hash)


class InvalidToken(Exception):
    pass


def create_access_token(user_id: uuid.UUID, secret: str, ttl: timedelta, now: datetime) -> str:
    claims = {"sub": str(user_id), "iss": JWT_ISSUER, "typ": "access", "iat": now, "exp": now + ttl, "jti": uuid.uuid4().hex}
    return jwt.encode(claims, secret, algorithm=JWT_ALGORITHM)


def decode_access_token(token: str, secret: str) -> uuid.UUID:
    """The user ID in a valid, unexpired access token. Raises InvalidToken otherwise."""
    try:
        claims = jwt.decode(
            token,
            secret,
            algorithms=[JWT_ALGORITHM],
            issuer=JWT_ISSUER,
            options={"require": ["sub", "exp", "iat", "iss"]},
        )
        if claims.get("typ") != "access":
            raise InvalidToken("not an access token")
        return uuid.UUID(claims["sub"])
    except (jwt.PyJWTError, ValueError) as e:
        raise InvalidToken(str(e)) from e


def new_refresh_token() -> str:
    return secrets.token_urlsafe(32)


def hash_refresh_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()
