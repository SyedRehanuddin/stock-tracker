"""Actual loopback watchlist HTTP with two authenticated fictional users."""
from uuid import uuid4
import secrets
import pytest
from sqlalchemy import delete,select
from backend.app.database import migrations as m
from backend.app.database.models import User,Product,UserSubscription,StockCheckAttempt
from backend.app.auth.models import AuthSession,PasswordCredential,AuthRateLimit
from backend.app.auth.service import login_keys, rate_key
from backend.tests.integration.test_auth_http import local_server,request

pytestmark=pytest.mark.db_integration


def test_real_http_two_user_watchlist_crud_isolation_and_cleanup(databases):
    emails=[f'fictional-watch-http-{uuid4().hex}@example.com' for _ in range(2)]
    password=secrets.token_urlsafe(24)
    keys=[rate_key(action,scope,value) for action in ('register','login')
        for scope,value in [('peer','127.0.0.1'),*[('account',email) for email in emails]]]+[login_keys(email,'127.0.0.1')[1] for email in emails]
    with databases.application.connect() as c:
        m.assert_identity(c,databases.app_target)
        assert c.scalar(select(AuthRateLimit.key_digest).where(AuthRateLimit.key_digest.in_(keys))) is None
        original_products=set(c.scalars(select(Product.id)).all())
    try:
        with local_server(databases.app_target.settings) as base:
            assert request(base,'/health')[0]==200
            catalog=request(base,'/api/mock-catalog')
            assert catalog[0]==200 and len(catalog[1])==3
            product=catalog[1][0]
            assert product['simulated'] and 'availability' not in product
            tokens=[]
            for email in emails:
                assert request(base,'/api/auth/register',method='POST',payload={'email':email,'password':password})[0]==201
                status,issued,_=request(base,'/api/auth/login',method='POST',payload={'email':email,'password':password})
                assert status==200
                tokens.append(issued['access_token'])
            assert request(base,'/api/watchlist')[0]==401
            payload={k:product[k] for k in ('namespace','product_id','context')}|{'label':'My simulated beacon'}
            status,a,_=request(base,'/api/watchlist',method='POST',payload=payload,token=tokens[0])
            assert status==201
            path='/api/watchlist/'+a['subscription_id']
            assert request(base,'/api/watchlist',method='POST',payload=payload,token=tokens[0])[0]==409
            status,b,_=request(base,'/api/watchlist',method='POST',payload=payload|{'label':'Second user label'},token=tokens[1])
            assert status==201
            other_path='/api/watchlist/'+b['subscription_id']
            assert request(base,'/api/watchlist',token=tokens[0])[1]['items']==[a]
            assert request(base,other_path,token=tokens[0])[0]==404
            assert request(base,other_path,method='PATCH',payload={'label':'Intrusion'},token=tokens[0])[0]==404
            assert request(base,other_path,method='DELETE',token=tokens[0])[0]==404
            assert request(base,'/api/watchlist',token=tokens[1])[1]['items']==[b]
            status,renamed,_=request(base,path,method='PATCH',payload={'label':'  Renamed locally  '},token=tokens[0])
            assert status==200 and renamed['label']=='Renamed locally'
            status,cleared,_=request(base,path,method='PATCH',payload={'label':None},token=tokens[0])
            assert status==200 and cleared['label'] is None
            assert request(base,path,method='DELETE',token=tokens[0])[0]==204
            assert request(base,path,method='DELETE',token=tokens[0])[0]==404
            assert request(base,other_path,token=tokens[1])[0]==200
            assert request(base,other_path,method='DELETE',token=tokens[1])[0]==204
            assert request(base,'/api/watchlist',token=tokens[0])[1]['items']==[]
            assert request(base,'/api/auth/me',token=tokens[0])[0]==200
            assert request(base,'/api/auth/logout',method='POST',token=tokens[0])[0]==204
            assert request(base,'/api/watchlist',token=tokens[0])[0]==401
    finally:
        with databases.application.begin() as c:
            m.assert_identity(c,databases.app_target)
            ids=select(User.id).where(User.email.in_(emails))
            c.execute(delete(UserSubscription).where(UserSubscription.user_id.in_(ids)))
            c.execute(delete(AuthSession).where(AuthSession.user_id.in_(ids)))
            c.execute(delete(PasswordCredential).where(PasswordCredential.user_id.in_(ids)))
            c.execute(delete(User).where(User.email.in_(emails)))
            c.execute(delete(AuthRateLimit).where(AuthRateLimit.key_digest.in_(keys)))
            c.execute(delete(Product).where(Product.id.not_in(original_products),Product.namespace=='mock',
                Product.external_id.in_([p['product_id'] for p in catalog[1]]),
                ~select(UserSubscription.id).where(UserSubscription.product_id==Product.id).exists(),
                ~select(StockCheckAttempt.id).where(StockCheckAttempt.product_id==Product.id).exists()))
