"""Portable communication settings only. No credentials, remote permissions or samples."""
import hashlib
import ipaddress
import json
import os
import re
import time

from gateway.remote import VERSION

FIELDS=("modbus","modbus_port","bacnet","bacnet_port","local","mqtt","mqtt_port","prefix")
DEFAULTS=dict(modbus_port=502,bacnet_port=47808,mqtt_port=8883,prefix="larix/")


def settings(cfg):
    return {k:cfg.get(k,DEFAULTS.get(k,"")) for k in FIELDS}


def validate(fields,entries,portable=False):
    new={k:str(fields[k]).strip() for k in FIELDS}
    for key in ("modbus","bacnet","local"):
        if new[key]:
            ip=ipaddress.IPv4Address(new[key])
            if ip.is_unspecified or ip.is_multicast or int(ip)==4294967295:
                raise ValueError()
    if new["bacnet"] and not new["local"]:
        raise ValueError()
    for key in ("modbus_port","bacnet_port","mqtt_port"):
        new[key]=int(new[key])
        if not 1<=new[key]<=65535:
            raise ValueError()
    if new["mqtt"] and (not re.fullmatch("[a-zA-Z0-9._-]{1,253}",new["mqtt"])
                        or not re.fullmatch("[a-zA-Z0-9_./-]{1,180}",new["prefix"])):
        raise ValueError()
    if not isinstance(entries,list) or len(entries)>64:
        raise ValueError()
    links={}
    for item in entries:
        name,driver=item["id"],item["driver"]
        if not re.fullmatch("[a-z][a-z0-9_-]{0,31}",name) or name in links:
            raise ValueError()
        if driver=="rtu":
            path=item["path"]
            pattern=r"COM[1-9][0-9]{0,2}" if os.name=="nt" else r"/dev/tty(USB|ACM|S|AMA)[0-9]{1,4}"
            if portable:
                pattern=r"(?:COM[1-9][0-9]{0,2}|/dev/tty(?:USB|ACM|S|AMA)[0-9]{1,4})"
            baud,parity,stop=int(item["baud"]),item["parity"],int(item["stop"])
            if (not re.fullmatch(pattern,path) or any(v.get("path")==path for v in links.values())
                    or baud not in (1200,2400,4800,9600,19200,38400,57600,115200)
                    or parity not in ("N","E","O") or stop not in (1,2)):
                raise ValueError()
            links[name]=dict(driver=driver,path=path,baud=baud,parity=parity,stop=stop)
            continue
        host=ipaddress.IPv4Address(item["host"])
        port=int(item["port"])
        if (driver not in ("modbus","bacnet") or not 1<=port<=65535
                or host.is_multicast or host.is_unspecified or int(host)==4294967295
                or (driver=="bacnet" and not new["local"])):
            raise ValueError()
        links[name]=dict(driver=driver,host=str(host),port=port)
    new["links"]=links
    return new


def digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(",",":")).encode()).hexdigest()


def binding(cfg):
    return digest([cfg["base"].strip().rstrip("/"),cfg["gid"]])


def backup(cfg):
    entries=[dict(item,id=name) for name,item in cfg.get("links",{}).items()]
    safe=validate(settings(cfg),entries)
    data=dict(format="larix-settings-1",gid=cfg["gid"],site=binding(cfg),
              created=int(time.time()),version=VERSION,fields=settings(safe),links=safe["links"],
              mqtt_login=bool(cfg.get("username") or cfg.get("password")))
    return dict(data=data,checksum=digest(data))


def inspect_backup(cfg,package):
    if not isinstance(package,dict) or set(package)!={"data","checksum"}:
        raise ValueError()
    data=package["data"]
    if (not isinstance(data,dict) or set(data)!={"format","gid","site","created","version","fields","links","mqtt_login"}
            or data["format"]!="larix-settings-1" or package["checksum"]!=digest(data)
            or data["gid"]!=cfg["gid"] or data["site"]!=binding(cfg)
            or type(data["created"]) is not int or not 0<data["created"]<10000000000
            or not re.fullmatch(r"[0-9]{1,6}\.[0-9]{1,6}\.[0-9]{1,6}",data["version"])
            or type(data["mqtt_login"]) is not bool or not isinstance(data["links"],dict)
            or not isinstance(data["fields"],dict) or set(data["fields"])!=set(FIELDS)):
        raise ValueError()
    entries=[dict(item,id=name) for name,item in data["links"].items()]
    safe=validate(data["fields"],entries,portable=True)
    if digest(safe)!=digest(dict(data["fields"],links=data["links"])):
        raise ValueError()
    return data
