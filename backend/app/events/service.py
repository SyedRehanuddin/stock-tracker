"""Owner-scoped shared event reads; no stock check or notification side effects."""
from sqlalchemy import select,tuple_
from ..auth.service import AuthFailure
from ..database.models import StockEvent
from ..database.session import build_session_factory,session_scope
from ..watchlist.service import WatchlistService
from .cursor import EventCursor,CursorError,encode_cursor,decode_cursor
from .schemas import EventResponse,EventsResponse


class EventReader:
    def __init__(self,auth):self.auth=auth

    def history(self,token,subscription_id,*,limit=20,cursor=None):
        with session_scope(build_session_factory(self.auth.engine)) as session:
            principal=self.auth.authenticate_in_session(session,token)
            subscription,product=WatchlistService._owned(session,principal.account.id,subscription_id)
            if type(limit) is not int or not 1<=limit<=100:raise AuthFailure(422,'Invalid event limit.')
            statement=select(StockEvent).where(StockEvent.product_id==product.id)
            if cursor is not None:
                try:position=decode_cursor(cursor)
                except CursorError:raise AuthFailure(422,'Invalid event cursor.') from None
                if position.product_id!=product.id:raise AuthFailure(422,'Invalid event cursor.')
                statement=statement.where(tuple_(StockEvent.triggering_sequence,StockEvent.id)<tuple_(position.sequence,position.event_id))
            rows=session.scalars(statement.order_by(StockEvent.triggering_sequence.desc(),StockEvent.id.desc()).limit(limit+1)).all()
            more=len(rows)>limit;rows=rows[:limit]
            next_cursor=None
            if more:
                last=rows[-1];next_cursor=encode_cursor(EventCursor(product_id=product.id,sequence=last.triggering_sequence,event_id=last.id))
            return EventsResponse(items=[EventResponse.model_validate(row) for row in rows],next_cursor=next_cursor)
