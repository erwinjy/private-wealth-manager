from typing import Literal
from fastapi import APIRouter, Query, Request
from pydantic import BaseModel
from src.api.app import ERROR_RESPONSES
from src.api.errors import not_found, review_required
from src.api.schemas import DecimalString
from src.api.serialization import serialize
from src.application.services.client_portfolio import ClientPortfolioService

router=APIRouter(tags=['Evidence-backed portfolio detail'])
class Region(BaseModel):
    name:str
    value:DecimalString | None
    amount_status:str
    classification_status:str
class Product(BaseModel):
    ordinal:int
    account_name:str
    group_name:str
    name:str
    value:DecimalString | None
    source_value:DecimalString | None
    bucket:str
    asset_class:str
    style:str
    risk_level:str
    note:str
    amount_status:str
    classification_status:str
    confidence:str
    lookthrough:list[Region]
class PortfolioPage(BaseModel):
    module_id:str
    title:str
    status:Literal['PARTIAL','UNAVAILABLE']
    items:list[Product]
    next_cursor:int | None
    evidence_id:int | None
    snapshot_date:str | None
    source_file_sha256:str | None
    amount:DecimalString | None
    amount_status:str
    classification_status:str
    economic_as_of:str
    knowledge_as_of:str | None
    date_precision:Literal['DAY']
class PortfolioResponse(BaseModel):
    data:PortfolioPage

@router.get('/client/portfolio/{module_id}',response_model=PortfolioResponse)
def detail(request:Request,module_id:str,economic_as_of:str,knowledge_as_of:str|None=None,
           cursor:int=Query(0,ge=0),limit:int=Query(50,ge=1,le=50),evidence_id:int|None=Query(None,gt=0)):
    try:
        return {'data':serialize(request.app.state.client_portfolio.detail(identity=getattr(request.state,'identity',None),
            module_id=module_id,economic_as_of=economic_as_of,knowledge_as_of=knowledge_as_of,
            cursor=cursor,limit=limit,evidence_id=evidence_id))}
    except LookupError as exc:raise not_found('portfolio evidence unavailable') from exc
    except (ValueError,TypeError,KeyError) as exc:raise review_required('portfolio evidence cannot be safely projected at this cutoff') from exc

def attach_portfolio_operations(app):
    app.state.client_portfolio=ClientPortfolioService(app.state.service.db)
    app.include_router(router,responses=ERROR_RESPONSES)
