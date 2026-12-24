"""Owner-scoped read-only saved attempts with bounded keyset pagination."""
from sqlalchemy import and_,or_,select,tuple_
from ..auth.service import AuthFailure
from ..database.models import StockCheckAttempt
from ..database.session import build_session_factory,session_scope
from ..watchlist.service import WatchlistService
from .cursor import Cursor,CursorError,decode_cursor,encode_cursor
from .schemas import HistoryResponse,LatestResponse
from .serialization import saved_observation


class ObservationReader:
    def __init__(self,auth):self.auth=auth

    def history(self,token,subscription_id,*,limit=20,cursor=None):
        with session_scope(build_session_factory(self.auth.engine)) as session:
            principal=self.auth.authenticate_in_session(session,token)
            subscription,product=WatchlistService._owned(session,principal.account.id,subscription_id)
            if type(limit) is not int or not 1<=limit<=100:raise AuthFailure(422,'Invalid history limit.')
            statement=select(StockCheckAttempt).where(StockCheckAttempt.product_id==product.id,
                StockCheckAttempt.provider_id=='mock-stock',StockCheckAttempt.simulated.is_(True))
            if cursor is not None:
                try:position=decode_cursor(cursor)
                except CursorError:raise AuthFailure(422,'Invalid history cursor.') from None
                if position.product_id!=product.id:raise AuthFailure(422,'Invalid history cursor.')
                older_time=tuple_(StockCheckAttempt.check_started_at,StockCheckAttempt.id)<tuple_(position.started_at,position.attempt_id)
                if position.sequence is None:
                    statement=statement.where(StockCheckAttempt.mock_sequence.is_(None),older_time)
                else:
                    statement=statement.where(or_(StockCheckAttempt.mock_sequence<position.sequence,
                        StockCheckAttempt.mock_sequence.is_(None),and_(StockCheckAttempt.mock_sequence==position.sequence,older_time)))
            rows=session.scalars(statement.order_by(StockCheckAttempt.mock_sequence.desc().nulls_last(),
                StockCheckAttempt.check_started_at.desc(),StockCheckAttempt.id.desc()).limit(limit+1)).all()
            more=len(rows)>limit;rows=rows[:limit]
            next_cursor=None
            if more:
                last=rows[-1]
                next_cursor=encode_cursor(Cursor(product_id=product.id,sequence=last.mock_sequence,
                    started_at=last.check_started_at,attempt_id=last.id))
            return HistoryResponse(items=[saved_observation(row) for row in rows],next_cursor=next_cursor)

    def latest(self,token,subscription_id):
        page=self.history(token,subscription_id,limit=1)
        return LatestResponse(check=page.items[0] if page.items else None)
