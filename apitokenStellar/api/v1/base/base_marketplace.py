from datetime import datetime

from fastapi import HTTPException
from sqlalchemy import desc, or_
from sqlalchemy.orm import Session
from starlette import status

from api.v1 import const
from api.v1.base.base import Object
from api.v1.base.base_invest import _get_users_invest_active_group

from api.v1.models import models_user, models_invest
from api.v1.services.money import display_minor


def _get_user_invest_my_tokens(
        db: Session,
        
        user_id: int,
        invest_id: int = 0
):
    current_datetime = datetime.now()

    # listado de mis inversiones
    list_my_invest_active = _get_users_invest_active_group(db=db, user_id=user_id, invest_id=invest_id)
    list_my_invest = []
    for item in list_my_invest_active:
        # solo se cogen para poder vender los tokens que estan sus inversiones en fase de financiacion o en progreso
        if item.status == const.INVEST_STATUS_IN_PROGRESS or item.status == const.INVEST_STATUS_FINANCING_PHASE:
            # se recupera el ultimo precio de la fase
            q = db.query(models_invest.InvestMintPhases.price_fiat)
            q = q.filter(models_invest.InvestMintPhases.invest_id == item.id)
            q = q.filter(models_invest.InvestMintPhases.date_start <= current_datetime)
            last_price = q.order_by(desc(models_invest.InvestMintPhases.date_end)).first()
            aux = Object()
            aux.price_token = display_minor(last_price.price_fiat, "EUR")
            aux.invest_id = item.id
            aux.name = item.name
            aux.slug = item.slug
            aux.num_tokens = item.num_tokens
            aux.category_id = item.category_id
            list_my_invest.append(aux)

    # listado de inversiones en venta que son mias
    q = db.query(
        models_user.UsersInvest.id,
        models_user.UsersInvest.invest_id,
        models_user.UsersInvest.num_tokens)
    q = q.filter(models_user.UsersInvest.user_id == user_id)
    q = q.filter(models_user.UsersInvest.invest_id == models_invest.Invest.id)
    q = q.filter(models_user.UsersInvest.type == const.USERS_INVEST_TYPE_PUT_ON_SALE)
    
    list_my_current_sales = q.order_by(desc(models_user.UsersInvest.date_created)).all()

    # a mis tokens actuales le resto los tokens que tengo en venta menos los que he retirado de la venta
    for sale in list_my_current_sales:
        # se busca si esa venta se ha retirado o ya esta esperando la compra de otro usuario, es asi si tiene parent_id
        q = db.query(models_user.UsersInvest.id, models_user.UsersInvest.invest_id, models_user.UsersInvest.type)
        q = q.filter(models_user.UsersInvest.invest_id == sale.invest_id)
        q = q.filter(models_user.UsersInvest.parent_id == sale.id)
        item_retired = q.first()
        for my_invest in list_my_invest:
            if sale.invest_id == my_invest.invest_id:
                if not item_retired:
                    my_invest.num_tokens = my_invest.num_tokens - sale.num_tokens
                elif item_retired.type == const.USERS_INVEST_TYPE_WAITING_OTHER_USER_FOR_SALE:
                    # si se habia puesto a la venta hay que ver si se vendio despues
                    q = db.query(models_user.UsersInvest.id, models_user.UsersInvest.invest_id, models_user.UsersInvest.type)
                    q = q.filter(models_user.UsersInvest.parent_id == item_retired.id)
                    q = q.filter(or_(models_user.UsersInvest.type == const.USERS_INVEST_TYPE_SOLD, models_user.UsersInvest.type == const.USERS_INVEST_TYPE_SALE_REJECTED))
                    item_child = q.first()
                    # si tiene hijo pero es una venta entonces no se le resta
                    if not item_child:
                        my_invest.num_tokens = my_invest.num_tokens - sale.num_tokens

    return [x for x in list_my_invest if x.num_tokens > 0]
