"""Local simulator only. Use a dedicated demo gateway, never an existing device key."""
from datetime import datetime, timezone
from getpass import getpass
import json
from time import sleep
from urllib.request import Request, build_opener, HTTPRedirectHandler, ProxyHandler


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args):
        return None


base="http://127.0.0.1:8000/api/v1/gateways/gw-control-demo/commands/"
outputs=[dict(channel=kind+"1",kind=kind,name="모의 "+name)
         for kind,name in [("fan","팬"),("lamp","조명"),("pump","펌프"),("relay","릴레이")]]
opener=build_opener(ProxyHandler({}),NoRedirect())


def post(path,body,key):
    req=Request(base+path,data=json.dumps(body).encode(),
                headers={"Content-Type":"application/json","X-Gateway-Key":key})
    with opener.open(req,timeout=5) as response:
        return json.load(response)


def main():
    key=getpass("gw-control-demo 전용 장비 키 입력: ")
    states={}
    while True:
        for cmd in post("poll",{"outputs":outputs},key)["commands"]:
            if datetime.fromisoformat(cmd["expires_at"])<=datetime.now(timezone.utc):
                continue
            if {k:cmd[k] for k in ("channel","kind","name")} not in outputs:
                continue
            channel=cmd["channel"]
            states[channel]=cmd["desired"]
            print(channel,states[channel],flush=True)
            post(cmd["command_id"]+"/result",{"actual":states[channel],"note":"로컬 모의 결과"},key)
        sleep(3)


if __name__=="__main__":
    main()
