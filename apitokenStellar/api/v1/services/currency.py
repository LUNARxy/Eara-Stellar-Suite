"""Resolve the single currency of a user/invest slice for legacy responses."""

from sqlalchemy.orm import Session

from api.v1.models import models_user


def currency_for(db: Session, user_id: int = 0, invest_id: int = 0) -> str:
    query = db.query(models_user.UsersInvest.currency).distinct()
    if user_id:
        query = query.filter(models_user.UsersInvest.user_id == user_id)
    if invest_id:
        query = query.filter(models_user.UsersInvest.invest_id == invest_id)
    currencies = [row[0] for row in query.all() if row[0]]
    return currencies[0] if len(currencies) == 1 else "EUR"
