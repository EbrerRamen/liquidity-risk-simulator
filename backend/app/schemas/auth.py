"""Auth request and response bodies. Shapes match the frontend's `TokenResponse` and `SessionUser`."""

import uuid
from typing import Literal

from pydantic import BaseModel, Field

from app.models import User
from app.models.enums import Role


class LoginRequest(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=256)


class SessionUser(BaseModel):
    id: uuid.UUID
    name: str
    email: str
    role: Role

    @classmethod
    def of(cls, user: User) -> "SessionUser":
        return cls(id=user.id, name=user.full_name, email=user.email, role=user.role)


class TokenResponse(BaseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_in: int = Field(description="Seconds until the access token expires")
    user: SessionUser
