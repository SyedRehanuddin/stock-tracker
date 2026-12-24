"""Actual HTTP saved-check reads across server/operator process restarts."""
import os,subprocess,sys
import pytest
from backend.tests.integration.test_auth_http import local_server,request
from backend.tests.integration.test_observation_postgresql import observations,watch,ORBIT
from backend.app.observations.schemas import Observation

pytestmark=pytest.mark.db_integration


def operator(w,count):
    environment=os.environ.copy()
    environment['TEST_DATABASE_URL']=w.databases.app_target.settings.url.render_as_string(hide_password=False)
    result=subprocess.run([sys.executable,'-m','backend.app.observations.check','--target','test',
        '--product-id',ORBIT,'--count',str(count)],env=environment,capture_output=True,text=True,timeout=30)
    assert result.returncode==0,'Operator process failed; private output withheld.'
    return [Observation.model_validate_json(line) for line in result.stdout.splitlines()]


def test_real_http_latest_history_shared_ownership_and_process_restart(observations):
    w,a,b=observations
    path='/api/watchlist/'+a['subscription_id'];other='/api/watchlist/'+b['subscription_id']
    with local_server(w.databases.app_target.settings) as base:
        assert request(base,'/health')[0]==200
        assert request(base,path+'/latest-check',token=w.tokens[0])[1]=={'check':None}
        assert request(base,path+'/history',token=w.tokens[0])[1]=={'items':[],'next_cursor':None}
        assert [x.sequence for x in operator(w,2)]==[1,2]
        latest=request(base,path+'/latest-check',token=w.tokens[0])
        assert latest[0]==200 and latest[1]['check']['availability']=='UNAVAILABLE'
        assert latest[2]['Cache-Control']=='no-store'
        page=request(base,path+'/history?limit=1',token=w.tokens[0])[1]
        assert page['items'][0]['sequence']==2 and page['next_cursor'] is not None
        assert request(base,path+'/history',token=w.tokens[0])[1]==request(base,other+'/history',token=w.tokens[1])[1]
        assert request(base,other+'/history',token=w.tokens[0])[0]==404
        assert request(base,path+'/history')[0]==401
        assert request(base,path+'/latest-check',token='A'*43)[0]==401
        assert request(base,path+'/latest-check',method='POST',token=w.tokens[0])[0]==405
    with local_server(w.databases.app_target.settings) as base:
        third=operator(w,1)[0]
        assert third.sequence==3 and third.availability=='AVAILABLE'
        assert third.price.amount==__import__('decimal').Decimal('12.50')
        latest=request(base,path+'/latest-check',token=w.tokens[0])[1]['check']
        assert latest['sequence']==3 and latest['simulated'] is True and latest['price']['currency']=='SIM'
        assert [x['sequence'] for x in request(base,path+'/history',token=w.tokens[0])[1]['items']]==[3,2,1]
        assert request(base,'/api/auth/logout',method='POST',token=w.tokens[0])[0]==204
        assert request(base,path+'/latest-check',token=w.tokens[0])[0]==401
        assert request(base,other+'/history',token=w.tokens[1])[0]==200
