"""Admission for new checkout only, never for payment settlement."""

from app.config import settings
from app.core.exceptions import CheckoutDisabledError


def require_checkout_enabled() -> None:
    if not settings.CHECKOUT_ENABLED:
        raise CheckoutDisabledError()
