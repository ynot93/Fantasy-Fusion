from pydantic import BaseModel, Field, ConfigDict
from typing import Optional, Annotated
from datetime import datetime

# Money is KES in cents, moved through M-Pesa only - so requests carry an
# amount and nothing else to choose. Unknown fields (older clients still send
# `currency`/`provider`/`destination`) are ignored.

class WalletResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    user_id: int
    balance_cents: int

class DepositRequest(BaseModel):
    amount_cents: Annotated[int, Field(gt=0)]
    idempotency_key: Optional[str] = Field(default=None, min_length=8, max_length=40)

class WithdrawRequest(BaseModel):
    amount_cents: Annotated[int, Field(gt=0)]
    idempotency_key: Optional[str] = Field(default=None, min_length=8, max_length=40)

class DepositInitResponse(BaseModel):
    transaction_id: int
    status: str  # "PENDING"

class WithdrawResponse(BaseModel):
    transaction_id: int
    status: str  # "PENDING" | "AWAITING_APPROVAL"

class TransactionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    league_id: Optional[int] = None
    type: str
    provider: Optional[str] = None
    amount_cents: int
    currency: str
    status: str
    created_at: datetime
