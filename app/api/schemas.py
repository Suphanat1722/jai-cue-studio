from pydantic import BaseModel, Field, field_validator


class StartRequest(BaseModel):
    voice_profile_id: str
    nfe_step: int = 32
    speed: float = Field(default=1.0, ge=0.5, le=2.0)

    @field_validator("nfe_step")
    @classmethod
    def supported_nfe(cls, value: int) -> int:
        if value not in {16, 32}:
            raise ValueError("nfe_step ต้องเป็น 16 หรือ 32")
        return value


class LocalSettings(BaseModel):
    nfe_step: int = 32
    inference_speed: float = Field(default=1.0, ge=0.5, le=2.0)
    max_start_delay_ms: int = Field(default=1000, ge=0, le=5000)
    allow_cpu: bool = True

    @field_validator("nfe_step")
    @classmethod
    def supported_nfe(cls, value: int) -> int:
        if value not in {16, 32}:
            raise ValueError("nfe_step ต้องเป็น 16 หรือ 32")
        return value
