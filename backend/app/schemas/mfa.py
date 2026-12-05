from pydantic import BaseModel, ConfigDict, Field, SecretStr, StrictBool


class PasswordProof(BaseModel):
    model_config = ConfigDict(extra="forbid")
    password: SecretStr = Field(min_length=1, max_length=1024)
    code: SecretStr | None = Field(default=None, max_length=80)
    use_recovery: StrictBool = False


class EnrollmentConfirm(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enrollment_id: str = Field(min_length=43, max_length=43, pattern=r"^[A-Za-z0-9_-]+$")
    code: SecretStr = Field(min_length=6, max_length=6)


class LoginVerification(BaseModel):
    model_config = ConfigDict(extra="forbid")
    challenge_id: str = Field(min_length=43, max_length=43, pattern=r"^[A-Za-z0-9_-]+$")
    code: SecretStr = Field(min_length=1, max_length=80)
    use_recovery: StrictBool = False


class MfaChallenge(BaseModel):
    mfa_required: bool = True
    challenge_id: str
    expires_in: int
