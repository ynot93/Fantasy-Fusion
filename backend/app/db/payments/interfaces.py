from typing import Protocol


class PaymentError(ValueError):
    """A payment request the user can fix (bad amount, no funds, limit hit). Maps to HTTP 400."""


class ProviderError(Exception):
    """The payment provider could not be reached or refused the request. Maps to HTTP 502."""


class PaymentProvider(Protocol):
    async def create_deposit(self, *, user_id: int, amount_cents: int, phone: str, reference: str) -> dict:
        """Ask the provider to collect a deposit; return a dict with at least provider_ref."""

    async def capture_deposit(self, provider_ref: str) -> dict:
        """Ask the provider for the state of a deposit.
        Returns {"status": "succeeded" | "failed" | "pending", ...}."""

    async def payout(self, *, user_id: int, amount_cents: int, phone: str, reference: str) -> dict:
        """Send a withdrawal to the user's phone; return a dict with at least provider_ref."""
