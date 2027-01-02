"""One-session loopback configuration for an installed Larix gateway."""
import asyncio
import base64
from http.server import BaseHTTPRequestHandler, HTTPServer
import ipaddress
import json
import os
from pathlib import Path
import platform
import re
import secrets
import subprocess
import sys
import threading
import time
import webbrowser

from gateway.edge import Edge
from gateway.http_sender import Endpoint
from gateway.remote import VERSION
from gateway.upgrade import write
from gateway.transfer import inspect_backup, validate, settings

ROOT=Path.home()/".larix-iot"


def config(values):
    cfg={k:values.get(k,"").strip() for k in
         ("base","gid","key","modbus","bacnet","local","mqtt","prefix","username","public_key")}
    if not re.fullmatch("[a-z][a-z0-9_-]{1,47}",cfg["gid"]) or cfg["gid"]=="gw-01":
        raise ValueError("HTTP 게이트웨이 ID를 확인하세요.")
    if not cfg["key"] or not cfg["key"].isascii() or not cfg["key"].isprintable():
        raise ValueError("장비 키를 확인하세요.")
    Endpoint(cfg["base"],cfg["gid"],cfg["key"])
    if cfg["public_key"] and len(base64.b64decode(cfg["public_key"],validate=True))!=32:
        raise ValueError("OTA 공개키 형식 오류")
    for name in ("modbus","bacnet","mqtt"):
        if not cfg[name]:
            continue
        port=int(values[name+"_port"])
        if not 1<=port<=65535:
            raise ValueError("포트 범위 오류")
        cfg[name+"_port"]=port
        if name!="mqtt":
            ipaddress.IPv4Address(cfg[name])
    if cfg["bacnet"]:
        ipaddress.IPv4Address(cfg["local"])
    if cfg["mqtt"]:
        if not re.fullmatch(r"[A-Za-z0-9_.-]+",cfg["mqtt"]) or not cfg["prefix"]:
            raise ValueError("MQTT 호스트와 접두어를 확인하세요.")
        cfg["password"]=values.get("password","")
    if "backup" in values:
        data=inspect_backup(cfg,values["backup"])
        if data["mqtt_login"] and cfg["mqtt"] and not cfg["username"]:
            raise ValueError("MQTT 인증 정보를 다시 입력하세요.")
        entries=[]
        for name,item in data["links"].items():
            link=dict(item,id=name)
            if item["driver"]=="rtu":
                link["path"]=values["serial_"+name].strip()
            entries.append(link)
        cfg.update(validate(settings(cfg),entries))
    return cfg


async def read_bac(edge,channel):
    try:
        return await edge.bacnet({"channel":channel})
    finally:
        if edge.bac:
            edge.bac.close()


def broker(cfg):
    import paho.mqtt.client as mqtt
    bus=mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
    bus.tls_set()
    if cfg["username"]:
        bus.username_pw_set(cfg["username"],cfg["password"])
    done=threading.Event()
    result=[]
    def connected(client,userdata,flags,reason,props):
        result.append(not reason.is_failure)
        done.set()
    bus.on_connect=connected
    bus.connect_async(cfg["mqtt"],cfg["mqtt_port"])
    bus.loop_start()
    try:
        if not done.wait(6) or not result[0]:
            raise OSError("MQTT")
    finally:
        bus.disconnect()
        bus.loop_stop()


def check(cfg,values):
    results=[]
    def test(label,probe,tip):
        try:
            detail=probe()
            results.append([True,label,str(detail)])
        except Exception:
            results.append([False,label,tip])
    def server():
        code,_=Endpoint(cfg["base"],cfg["gid"],cfg["key"]).post("heartbeat","")
        if code!=200:
            raise OSError()
        return "인증 성공"
    test("플랫폼",server,"운영 주소, HTTPS 인증서, ID, 키와 수신 허용 상태를 확인하세요.")
    edge=Edge(ROOT,cfg["gid"],cfg)
    if cfg["modbus"]:
        channel,device=int(values["register"]),int(values["device"])
        if not 0<=channel<=65535 or not 1<=device<=247:
            raise ValueError("레지스터 또는 장치 번호 오류")
        test("Modbus TCP",lambda:"입력값 "+str(edge.modbus(dict(channel=channel,device=device))),
             "IP, 포트, 장치 번호와 FC04 입력 레지스터를 확인하세요.")
    if cfg["bacnet"]:
        channel=int(values["object"])
        if not 0<=channel<=65535:
            raise ValueError("객체 번호 오류")
        test("BACnet/IP",lambda:"현재값 "+str(asyncio.run(read_bac(edge,channel))),
             "로컬 IP, UDP 포트와 Analog Value 번호를 확인하세요.")
    if cfg["mqtt"]:
        test("MQTT",lambda:broker(cfg) or "TLS 및 브로커 인증 성공","호스트, TLS 인증서, 포트와 계정을 확인하세요.")
    if cfg.get("links"):
        results.append([True,"추가 장비 "+str(len(cfg["links"]))+"대","설정 형식 확인 · 실제 연결은 설치 후 센서 상태에서 확인하세요."])
    return results


def apply(cfg,enable):
    profile=ROOT/"site.json"
    if profile.exists():
        raise ValueError("이미 설정된 장비입니다. 기존 설정을 덮어쓰지 않았습니다.")
    write(profile,cfg)
    write(ROOT/"active.json",dict(version=VERSION))
    if enable:
        try:
            subprocess.run([sys.executable,str(ROOT/VERSION/"service.py"),"enable"],check=True,timeout=30)
        except (OSError,subprocess.SubprocessError):
            return "설정 저장 완료 · 자동 실행 등록 실패. 사용자 세션에서 service.py enable을 다시 실행하세요."
        return "설정 저장 및 자동 실행 등록 완료. 원격 관리에서 첫 보고를 확인하세요."
    return "설정 저장 완료 · 자동 실행 꺼짐. 서비스 실행은 service.py run을 사용하세요."


class Wizard(BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass

    def reply(self,data,kind="application/json",status=200):
        raw=data if isinstance(data,bytes) else json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type",kind+"; charset=utf-8")
        self.send_header("Content-Length",str(len(raw)))
        self.send_header("Cache-Control","no-store")
        self.send_header("Referrer-Policy","no-referrer")
        self.send_header("Content-Security-Policy","default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'; form-action 'none'")
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        if self.headers.get("Host")!=self.server.host or self.path!="/":
            return self.reply({},status=404)
        self.reply(Path(__file__).with_name("wizard.html").read_bytes(),"text/html")

    def do_POST(self):
        if (self.headers.get("Host")!=self.server.host or self.headers.get("Origin")!="http://"+self.server.host
                or self.path not in ("/check","/apply","/preview") or not secrets.compare_digest(
                    self.headers.get("X-Session","").encode(),self.server.token.encode())):
            return self.reply({},status=403)
        try:
            size=int(self.headers.get("Content-Length","0"))
            if not 0<size<98304:
                raise ValueError()
            values=json.loads(self.rfile.read(size))
            if self.path=="/preview":
                self.server.verified=None
                return self.reply(inspect_backup(values,values["backup"]))
            cfg=config(values)
            if self.path=="/check":
                self.server.verified=None
                rows=check(cfg,values)
                if all(r[0] for r in rows):
                    self.server.verified=values
                return self.reply(dict(rows=rows))
            if values!=self.server.verified:
                return self.reply(dict(error="연결 진단을 먼저 완료하세요."))
            message=apply(cfg,values.get("enable")=="on")
            self.server.complete=True
            return self.reply(dict(message=message))
        except (KeyError,TypeError,AttributeError,ValueError,OverflowError,RecursionError):
            if self.path=="/preview":
                return self.reply(dict(error="백업 형식과 파일 손상 여부, 서버 주소, 게이트웨이 ID를 확인하세요."))
            self.reply(dict(error="서버 주소, 장비 ID와 키, IPv4, 번호 범위 및 공개키 형식을 확인하세요."))
        except OSError:
            self.reply(dict(error="로컬 폴더와 실행 권한을 확인하세요."))


if __name__=="__main__":
    os.umask(0o077)
    if hasattr(os,"geteuid") and not os.geteuid():
        sys.exit("일반 사용자로 실행하세요.")
    with HTTPServer(("127.0.0.1",0),Wizard) as server:
        server.host="127.0.0.1:"+str(server.server_port)
        server.token=secrets.token_urlsafe(32)
        server.complete=False
        server.verified=None
        server.timeout=2
        url="http://"+server.host+"/#"+server.token
        print("15분간 유효한 개인 설치 주소 (공유 금지)",url,flush=True)
        if platform.system()=="Windows" or os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"):
            webbrowser.open(url)
        end=time.monotonic()+900
        while not server.complete and time.monotonic()<end:
            server.handle_request()
