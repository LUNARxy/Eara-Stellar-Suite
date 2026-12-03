from fastapi import Depends
from sqlalchemy.orm import Session

from api.v1.deps import _get_db
from api.v1.services.wallet_ledger import get_balance


def _get_wallet_value(
        *,
        db: Session = Depends(_get_db),
        user_id: int,
        with_claim: bool = True
):
    """Wallet balance in EUR minor units (cents).

    `wallet_balance` is the authoritative ledger; `with_claim` is kept for
    callers that predate the materialized balance and has no effect.
    """
    return get_balance(db, user_id)
