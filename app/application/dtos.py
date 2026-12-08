from datetime import datetime
from typing import Any
from uuid import UUID
from pydantic import BaseModel, EmailStr, Field

from app.domain.enums import RoleEnum


class RegisterRequest(BaseModel):
    matricule: str | None = Field(default=None, max_length=50)
    email: EmailStr
    password: str = Field(min_length=8)
    role: RoleEnum = RoleEnum.STUDENT
    first_name: str = Field(min_length=1, max_length=120)
    last_name: str = Field(min_length=1, max_length=120)


class PasswordLoginRequest(BaseModel):
    identifier: str | None = None
    email: EmailStr | None = None
    password: str

    @property
    def login_identifier(self) -> str:
        value = self.identifier or (str(self.email) if self.email else "")
        return value.strip()


class RefreshTokenRequest(BaseModel):
    refresh_token: str


class FaceEnrollRequest(BaseModel):
    image_base64: str
    frame_2_base64: str | None = None
    consent_given: bool = True


class FaceLoginRequest(BaseModel):
    email: EmailStr
    image_base64: str
    frame_2_base64: str | None = None


class WebAuthnVerifyRequest(BaseModel):
    email: EmailStr | None = None
    credential: dict[str, Any]


class TokenPairResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    expires_in: int


class UserResponse(BaseModel):
    id: UUID
    matricule: str | None = None
    email: str
    role: RoleEnum
    first_name: str
    last_name: str
    must_change_password: bool = True
    created_at: datetime