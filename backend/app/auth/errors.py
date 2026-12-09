import uuid
from dataclasses import dataclass


class AuthError(Exception):
    """Base class for authentication and registration errors."""


class AuthenticationFailed(AuthError):
    """Generic on purpose. The specific reason is only recorded in the audit log."""


class EmailAlreadyRegistered(AuthError):
    pass


class WeakPassword(AuthError):
    pass


@dataclass(frozen=True)
class TenantChoice:
    tenant_id: uuid.UUID
    name: str
    role: str


class TenantSelectionRequired(AuthError):
    def __init__(self, choices: tuple[TenantChoice, ...]) -> None:
        super().__init__("tenant selection required")
        self.choices = choices
