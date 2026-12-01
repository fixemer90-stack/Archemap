"""Billing schemas."""

from typing import Literal

from pydantic import BaseModel


class CheckoutDisabledResponse(BaseModel):
    """New checkout is temporarily unavailable, not a payment result."""

    detail: str
    code: Literal["checkout_disabled"]
