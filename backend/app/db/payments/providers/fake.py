# app/db/payments/providers/fake.py
import uuid


class FakeProvider:
    """In-memory stand-in for a payment provider, used by the test suite.
    Set `deposit_status` to control what a status query reports."""

    def __init__(self, name: str):
        self.name = name
        self.deposit_status = "succeeded"
        self.fail_payout = False

    async def create_deposit(self, *, user_id: int, amount_cents: int, phone: str, reference: str) -> dict:
        return {"provider_ref": f"{self.name}-{uuid.uuid4()}", "status": "PENDING"}

    async def capture_deposit(self, provider_ref: str) -> dict:
        return {"status": self.deposit_status}

    async def payout(self, *, user_id: int, amount_cents: int, phone: str, reference: str) -> dict:
        if self.fail_payout:
            raise RuntimeError("provider down")
        return {"provider_ref": f"{self.name}-payout-{uuid.uuid4()}"}
