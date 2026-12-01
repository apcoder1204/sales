from pydantic import BaseModel, Field


class WhatsAppSettingsResponse(BaseModel):
    number: str | None
    locked: bool
    enabled: bool
    connected: bool


class WhatsAppSettingsUpdate(BaseModel):
    number: str = Field(..., max_length=32)


class WhatsAppStatusResponse(BaseModel):
    enabled: bool
    configured: bool
    connected: bool


class WhatsAppSenderResponse(BaseModel):
    status: str
    phone: str | None = None
    name: str | None = None
    connected_at: str | None = None
    can_reconnect: bool
    can_change: bool


class WhatsAppSenderLinkRequest(BaseModel):
    number: str = Field(min_length=1, max_length=30)


class WhatsAppSenderLinkResponse(BaseModel):
    pairing_code: str
    phone: str
