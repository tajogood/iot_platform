import json
import os
import time
from urllib.request import Request,urlopen
from urllib.error import HTTPError

import pytest

from server.ingest import connect

pytestmark=pytest.mark.skipif(os.getenv("STAGE31_TEST")!="1",reason="clean isolated services only")
PID="mediaart.room2.env.temp_c"
SENSOR=dict(point_id=PID,name="전시실 2 온도",source="modbus",address=10,scale=0.1,
            unit="degC",interval_s=1,serial="T1")


def api(path,body=None,method=None,code=200,admin=True):
    headers={"X-Actor":"tester","X-Admin-Key":os.environ["ADMIN_API_KEY"]} if admin else {
        "X-API-Key":os.environ["READ_API_KEYS"]}
    if isinstance(body,str):
        headers["Content-Type"]="text/csv"
        body=body.encode()
    elif body is not None:
        headers["Content-Type"]="application/json"
        body=json.dumps(body).encode()
    req=Request("http://127.0.0.1:8000/api/v1/"+path,body,headers,method=method)
    try:
        with urlopen(req,timeout=12) as res:
            assert res.status==code
            return json.load(res)
    except HTTPError as e:
        assert e.code==code,(e.code,e.read())
        return json.load(e)


def test_hot():
    path="manage/sensors"
    api(path,SENSOR,code=403,admin=False)
    result=api("manage/probe",SENSOR)
    assert result["raw"]==235 and result["reading"]["value"]==23.5
    print("probe",result)
    found=api("manage/discover",{},method="POST")
    print("discovery",found)
    assert found["devices"][0]["address"]==2
    assert api("manage/probe",dict(SENSOR,source="bacnet",address=2,scale=1))["raw"]==24.5
    result=api(path,SENSOR)
    api(path,dict(SENSOR,name="duplicate",point_id="mediaart.room3.env.temp_c"),code=409)
    api(path+"/"+PID,dict(revision=result["revision"],state="operating",reason="invalid"),"PUT",422)
    result=api(path+"/"+PID,dict(revision=result["revision"],state="testing",reason="start"),"PUT")
    for _ in range(40):
        status=api(path)
        if (status["feedback"] or {}).get("body",{}).get("revision")==result["revision"]:
            break
        time.sleep(.2)
    assert status["feedback"]["body"]["revision"]==result["revision"]
    assert status["feedback"]["body"]["ok"]
    with connect() as db:
        for _ in range(30):
            row=db.execute("SELECT * FROM readings WHERE point_id=%s LIMIT 1",(PID,)).fetchone()
            if row:
                break
            time.sleep(.2)
        print("live",row)
        assert row["value"]==23.5
    result=api(path+"/"+PID,dict(revision=result["revision"],state="operating",reason="pass",
            verified=True,field_value=23.5,screen_value=23.5),"PUT")
    result=api(path+"/"+PID+"/replace",dict(revision=result["revision"],old_serial="T1",new_serial="T2"))
    assert result["state"]=="testing"
    assert api(path+"/"+PID+"/history")["point_configs"][0]["spec"]["serial"]=="T2"


def test_csv_template_and_restore():
    csv="point_id,name,source,address,unit,interval_s\nmediaart.a.env.rh,습도,modbus,11,%,60\n"
    bad=csv+"mediaart.b.env.rh,중복주소,modbus,11,%,60\nmediaart.b.env.c,잘못된단위,modbus,12,degC,60\n"
    response=api("manage/csv?dry_run=false",bad)
    assert not response["committed"] and [x["line"] for x in response["errors"]]==[3,4]
    assert not api("manage/csv",csv)["committed"]
    assert api("manage/csv?dry_run=false",csv)["committed"]
    api("manage/templates/model1",SENSOR,"PUT")
    assert api("manage/templates")[0]["spec"]["scale"]==0.1
    path="manage/sensors/mediaart.a.env.rh"
    v1=api(path+"/history")["point_configs"][0]
    changed=dict(v1["spec"],name="변경")
    v2=api(path,dict(revision=v1["revision"],reason="이름",spec=changed),"PUT")
    api(path,dict(revision=v1["revision"],reason="충돌",spec=changed),"PUT",409)
    api(path,dict(revision=v2["revision"],reason="복원",restore=v1["revision"]),"PUT")
    assert api(path+"/history")["point_configs"][0]["spec"]["name"]=="습도"


def test_audit_and_export():
    from datetime import datetime,timezone,timedelta
    from urllib.parse import urlencode
    with connect() as db:
        row=db.execute("SELECT ts FROM readings WHERE point_id=%s ORDER BY ts LIMIT 1",(PID,)).fetchone()
    t=row["ts"]
    api("manage/corrections",dict(point_id=PID,ts=t.isoformat(),value=25,reason="실측값 대조"))
    params=urlencode(dict(point_id=PID,start=t.isoformat(),end=(t+timedelta(seconds=1)).isoformat()))
    trend=api("trends?"+params,admin=False)
    assert trend["readings"][0]["raw_value"]==23.5 and trend["readings"][0]["value"]==25
    req=Request("http://127.0.0.1:8000/api/v1/readings.csv?"+params,
                headers={"X-API-Key":os.environ["READ_API_KEYS"]})
    with urlopen(req) as response:
        assert "23.5,good,25.0,보정" in response.read().decode()
    info=api("manage/sensors/"+PID+"/history")
    assert info["corrections"][0]["actor"]=="tester"
    change=dict(revision=info["point_configs"][0]["revision"],reason="퇴역",state="disabled")
    api("manage/sensors/"+PID,change,"PUT")
    assert api("trends?"+params,admin=False)["readings"][0]["value"]==25
    api("manage/limits",dict(normal=.98,warning=.92),"PUT")
    now=datetime.now(timezone.utc).replace(minute=0,second=0,microsecond=0)
    window=urlencode(dict(start=now.isoformat(),end=(now+timedelta(hours=1)).isoformat()))
    assert api("reception?"+window,admin=False)
    assert isinstance(api("interruptions?"+window,admin=False),list)
