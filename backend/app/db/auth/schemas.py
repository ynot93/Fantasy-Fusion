from typing import Optional
from pydantic import BaseModel, EmailStr, ConfigDict, Field, field_validator


class UserCreate(BaseModel):
    """Schema for signup."""
    email: EmailStr
    # bcrypt only looks at the first 72 bytes, so reject longer rather than silently truncate
    password: str = Field(min_length=8, max_length=72)
    # The signup checkbox: "I am 18 or older and accept the Terms of Service and
    # Privacy Policy". Must be true; the moment is recorded on the user.
    accept_terms: bool = Field(default=False, validate_default=True)

    @field_validator("accept_terms")
    @classmethod
    def _must_accept_terms(cls, v: bool) -> bool:
        if not v:
            raise ValueError("You must be 18 or older and accept the Terms of Service to create an account.")
        return v


class PasswordResetRequest(BaseModel):
    email: EmailStr


class PasswordResetConfirm(BaseModel):
    token: str
    password: str = Field(min_length=8, max_length=72)


class EmailVerificationConfirm(BaseModel):
    token: str


class RefreshRequest(BaseModel):
    refresh_token: str


class ProfileUpdate(BaseModel):
    # Safaricom mobile number in international format, no plus sign: 2547XXXXXXXX or 2541XXXXXXXX
    phone_number: str = Field(pattern=r"^254[17]\d{8}$")


class UserLogin(BaseModel):
    """Schema for user login."""
    email: EmailStr
    password: str


class UserResponse(BaseModel):
    """A subset of User fields to be returned to the client."""
    id: int
    email: str
    username: str
    fpl_manager_id: Optional[int] = None
    fpl_verified: bool = False
    email_verified: bool = False
    phone_number: Optional[str] = None
    role: str
    model_config = ConfigDict(from_attributes=True)


class Token(BaseModel):
    """Schema for the JWT token response."""
    access_token: str
    refresh_token: str
    token_type: str = Field(default="bearer")
    user: UserResponse


class FplLinkRequest(BaseModel):
    """A bare FPL manager ID or a pasted Points-page URL (…/entry/<id>/event/<gw>)."""
    team: str = Field(min_length=1, max_length=300)


class FplTeamPreview(BaseModel):
    manager_id: int
    team_name: Optional[str] = None
    manager_name: Optional[str] = None
    overall_points: Optional[int] = None


class FplLinkResponse(BaseModel):
    user: UserResponse
    team: FplTeamPreview


class FplVerificationStatus(BaseModel):
    linked: bool
    verified: bool
    # Join code of the FPL classic league users join to prove ownership; null if not configured
    league_code: Optional[str] = None
