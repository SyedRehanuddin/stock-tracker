"""Personal subscription transactions over the existing shared product catalog."""
from sqlalchemy import func,select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from ..auth.service import AuthFailure
from ..database.models import Product,UserSubscription
from ..database.session import build_session_factory,session_scope
from ..providers.models import ProductIdentity,OfferContext
from .catalog import resolve
from .schemas import AmazonItem,CatalogItem,ContextInput,EntryResponse,WatchlistResponse
from ..observations.tracking import ensure_tracking_stream,tracking_product
from ..providers.models import AmazonTrackingScope,TrackingMode
from ..notifications.coordination import coordinate
from ..notifications.storage import cancel_subscription
from ..settings.service import new_subscription_interval
from ..settings.schemas import TrackingResponse


def entry_response(subscription,product):
    return EntryResponse(subscription_id=subscription.id,label=subscription.label,created_at=subscription.created_at,
        product=(CatalogItem if product.simulated else AmazonItem)(namespace=product.namespace,product_id=product.external_id,
            display_name=product.display_name if product.simulated else 'Amazon India · '+product.external_id,simulated=product.simulated,
            context=ContextInput(seller_id=product.seller_id,delivery_region=product.delivery_region,condition=product.condition)))


def not_found():
    return AuthFailure(404,'Watchlist entry not found.')


def tracking_response(subscription):
    return TrackingResponse(subscription_id=subscription.id,status=subscription.status,
        paused=subscription.status=='PAUSED',interval_seconds=subscription.check_interval_seconds,
        next_check_at=subscription.next_check_at)


class WatchlistService:
    def __init__(self,auth,config_factory):
        self.auth=auth
        self.config_factory=config_factory

    def _scope(self):
        return session_scope(build_session_factory(self.auth.engine))

    @staticmethod
    def _owned(session,user_id,subscription_id):
        pair=session.execute(select(UserSubscription,Product).join(Product,UserSubscription.product_id==Product.id)
            .where(UserSubscription.id==subscription_id,UserSubscription.user_id==user_id)).one_or_none()
        if pair is None:raise not_found()
        return pair

    def add(self,token,data):
        with self._scope() as session:
            coordinate(session)
            principal=self.auth.authenticate_in_session(session,token,lock=True)
            try:
                context=OfferContext(**data.context.model_dump())
                fixture=resolve(ProductIdentity(data.namespace,data.product_id),context)
            except ValueError:
                fixture=None
            if fixture is None:
                raise AuthFailure(422,'Unsupported simulated product or offer context.')
            criteria=(Product.namespace==fixture.identity.namespace,Product.external_id==fixture.identity.product_id,
                Product.seller_id==context.seller_id,Product.delivery_region==context.delivery_region,Product.condition==context.condition)
            product=session.scalar(select(Product).where(*criteria))
            if product is not None and session.scalar(select(UserSubscription.id).where(
                UserSubscription.user_id==principal.account.id,UserSubscription.product_id==product.id)) is not None:
                raise AuthFailure(409,'Product is already on your watchlist.')
            count=session.scalar(select(func.count()).select_from(UserSubscription).where(UserSubscription.user_id==principal.account.id))
            if count>=self.config_factory().max_items:
                raise AuthFailure(409,'Watchlist capacity reached.')
            if product is None:
                statement=insert(Product).values(namespace=fixture.identity.namespace,external_id=fixture.identity.product_id,
                    seller_id=context.seller_id,delivery_region=context.delivery_region,condition=context.condition,
                    display_name=fixture.name,simulated=True).on_conflict_do_nothing(constraint='uq_products_identity_context')
                session.execute(statement)
                product=session.scalar(select(Product).where(*criteria))
            if product is None or not product.simulated or product.display_name!=fixture.name:
                raise AuthFailure(503,'Simulated catalog data is inconsistent.')
            try:
                subscription=UserSubscription(user_id=principal.account.id,product_id=product.id,label=data.label,
                    check_interval_seconds=new_subscription_interval(session,principal.account.id))
                session.add(subscription)
                session.flush()
            except IntegrityError as error:
                original=getattr(error,'orig',None)
                if getattr(original,'sqlstate',None)=='23505' and getattr(getattr(original,'diag',None),'constraint_name',None)=='uq_user_subscriptions_user_product':
                    raise AuthFailure(409,'Product is already on your watchlist.') from None
                raise
            result=entry_response(subscription,product)
        return result

    def add_amazon(self,token,data):
        """Owner admission only. No executor, quota, job, observation or delivery."""
        context=OfferContext(tracking=AmazonTrackingScope(TrackingMode.PIN_SPECIFIC,data.pin))
        return self._add_tracking_identity(token,data,context,'clair','clair-pin-provider-receipt-v1')

    def add_asa(self,token,data):
        context=OfferContext(tracking=AmazonTrackingScope(TrackingMode.GENERAL))
        return self._add_tracking_identity(token,data,context,'amazon-scraper-api','asa-general-provider-receipt-v1')

    def _add_tracking_identity(self,token,data,context,provider,baseline):
        candidate=tracking_product(ProductIdentity('amazon-in',data.input),context,'Amazon India · '+data.input)
        with self._scope() as session:
            coordinate(session)
            owner=self.auth.authenticate_in_session(session,token,lock=True).account.id
            criteria=(Product.namespace==candidate.namespace,Product.external_id==candidate.external_id,
                Product.seller_id.is_(None),Product.condition.is_(None),Product.delivery_region==candidate.delivery_region)
            product=session.scalar(select(Product).where(*criteria))
            if product is not None and session.scalar(select(UserSubscription.id).where(
                    UserSubscription.user_id==owner,UserSubscription.product_id==product.id)) is not None:
                raise AuthFailure(409,'Product is already on your watchlist.')
            count=session.scalar(select(func.count()).select_from(UserSubscription).where(UserSubscription.user_id==owner))
            if count>=self.config_factory().max_items:
                raise AuthFailure(409,'Watchlist capacity reached.')
            session.execute(insert(Product).values(namespace=candidate.namespace,external_id=candidate.external_id,
                seller_id=None,condition=None,delivery_region=candidate.delivery_region,
                display_name=candidate.display_name,simulated=False).on_conflict_do_nothing(constraint='uq_products_identity_context'))
            product=session.scalar(select(Product).where(*criteria).with_for_update().execution_options(populate_existing=True))
            if product is None or product.simulated:
                raise AuthFailure(503,'Stored tracking identity is inconsistent.')
            # This is the native receipt comparison baseline, not evidence that a
            # native request has ever run or that this PIN is provider-verified.
            ensure_tracking_stream(session,product,provider,baseline)
            subscription=UserSubscription(user_id=owner,product_id=product.id,label=data.label,status='PAUSED',
                check_interval_seconds=new_subscription_interval(session,owner))
            session.add(subscription)
            session.flush()
            result=entry_response(subscription,product)
        return result

    def list(self,token):
        with self._scope() as session:
            principal=self.auth.authenticate_in_session(session,token)
            rows=session.execute(select(UserSubscription,Product).join(Product,UserSubscription.product_id==Product.id)
                .where(UserSubscription.user_id==principal.account.id)
                .order_by(UserSubscription.created_at,UserSubscription.id)).all()
            return WatchlistResponse(items=[entry_response(s,p) for s,p in rows],capacity=self.config_factory().max_items)

    def get(self,token,subscription_id):
        with self._scope() as session:
            principal=self.auth.authenticate_in_session(session,token)
            return entry_response(*self._owned(session,principal.account.id,subscription_id))

    def get_tracking(self,token,subscription_id):
        with self._scope() as session:
            owner=self.auth.authenticate_in_session(session,token).account.id
            subscription,_=self._owned(session,owner,subscription_id)
            return tracking_response(subscription)

    def update_tracking(self,token,subscription_id,data):
        with self._scope() as session:
            coordinate(session)
            owner=self.auth.authenticate_in_session(session,token,lock=True).account.id
            subscription,product=self._owned(session,owner,subscription_id)
            if not product.simulated:
                raise AuthFailure(409,'Real tracking remains dormant pending separate execution approval.')
            if 'paused' in data.model_fields_set:subscription.status='PAUSED' if data.paused else 'ACTIVE'
            if 'interval_seconds' in data.model_fields_set:subscription.check_interval_seconds=data.interval_seconds
            # Preserve current due time, fairness and Product cooldown. Scheduler uses
            # the new explicit interval only after its next completed shared check.
            session.flush()
            result=tracking_response(subscription)
        return result

    def rename(self,token,subscription_id,data):
        with self._scope() as session:
            coordinate(session)
            principal=self.auth.authenticate_in_session(session,token,lock=True)
            subscription,product=self._owned(session,principal.account.id,subscription_id)
            subscription.label=data.label
            session.flush()
            result=entry_response(subscription,product)
        return result

    def remove(self,token,subscription_id):
        with self._scope() as session:
            coordinate(session)
            principal=self.auth.authenticate_in_session(session,token,lock=True)
            subscription,product=self._owned(session,principal.account.id,subscription_id)
            try:
                cancel_subscription(session,subscription.id)
                session.delete(subscription)
                session.flush()
            except IntegrityError as error:
                if getattr(getattr(error,'orig',None),'sqlstate',None) in {'23001','23503'}:
                    raise AuthFailure(409,'Watchlist entry has linked records and cannot be removed.') from None
                raise
