from enum import StrEnum

from pydantic import BaseModel, ConfigDict


class Currency(StrEnum):
    NGN = "NGN"
    USD = "USD"
    GBP = "GBP"
    EUR = "EUR"
    GHS = "GHS"
    KES = "KES"
    ZAR = "ZAR"


class TenantSettings(BaseModel):
    # str, not Currency: the DB accepts any 3-letter code, and reads must never 500 on one.
    currency: str


class TenantSettingsUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    currency: Currency
