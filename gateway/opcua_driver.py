"""Opt-in read-only OPC UA client. Network destinations stay on the gateway."""
import asyncio
from collections import deque
import hashlib
import json
import time
from urllib.parse import urlsplit

TYPES = {"Boolean","SByte","Byte","Int16","UInt16","Int32","UInt32","Int64","UInt64","Float","Double"}
LIMIT = 100


def endpoint(url):
    parsed = urlsplit(url)
    if (len(url)>512 or parsed.scheme!="opc.tcp" or not parsed.hostname or not parsed.port
            or parsed.username is not None or parsed.query or parsed.fragment
            or any(ord(c)<33 for c in url)):
        raise ValueError("OPC UA 주소를 확인하세요")
    return parsed.hostname


async def client_for(url, root):
    from asyncua import Client
    from asyncua.crypto.security_policies import SecurityPolicyBasic256Sha256
    host = endpoint(url)
    client = Client(url, timeout=4)
    if host not in ("127.0.0.1","::1"):
        await client.set_security(SecurityPolicyBasic256Sha256, str(root/"ua-client.der"),
                                  str(root/"ua-client.pem"), server_certificate=str(root/"ua-server.der"))
    return client


def scalar(dv):
    v = dv.Value
    if (dv.StatusCode.is_good() and v and v.VariantType.name in TYPES
            and isinstance(v.Value,(int,float))):
        return v.VariantType.name,v.Value
    return "",None


async def browse(url,root):
    from asyncua import ua
    async with await client_for(url,root) as client:
        namespaces = await client.get_namespace_array()
        todo = deque([(client.nodes.objects,"",0)])
        seen = set()
        refs = []
        limited = False
        for _ in range(64):
            if not todo or len(refs)>=LIMIT:
                break
            node,path,depth = todo.popleft()
            for ref in await node.get_children_descriptions():
                nid = ref.NodeId
                if nid in seen or getattr(nid,"ServerIndex",0) or nid.NamespaceIndex==0:
                    continue
                seen.add(nid)
                label = (path+"/"+(ref.DisplayName.Text or ref.BrowseName.Name or "?"))[-120:]
                child = client.get_node(nid)
                if ref.NodeClass==ua.NodeClass.Object:
                    if depth<6 and len(todo)<64:
                        todo.append((child,label,depth+1))
                    else:
                        limited=True
                elif ref.NodeClass==ua.NodeClass.Variable and isinstance(nid.Identifier,(str,int)):
                    refs.append((child,label))
                    if len(refs)>=LIMIT:
                        limited=True
                        break
        tags,lookup=[],{}
        for i in range(0,len(refs),25):
            chunk=refs[i:i+25]
            values=await client.read_attributes([n for n,_ in chunk])
            for (node,label),dv in zip(chunk,values):
                kind,_=scalar(dv)
                if not kind:
                    continue
                nid=node.nodeid
                identity=(url,namespaces[nid.NamespaceIndex],nid.Identifier,kind)
                key=hashlib.sha256(json.dumps(identity).encode()).hexdigest()
                lookup[key]=identity
                tags.append(dict(key=key,path=label,kind=kind))
        return dict(state="ready",tags=tags,limited=limited or bool(todo)),lookup


async def read(url,root,lookup,rows):
    from asyncua import ua
    async with await client_for(url,root) as client:
        namespaces=await client.get_namespace_array()
        wanted=[]
        for row in rows:
            key=row["edge"]["ua_tag"]
            if key in lookup:
                origin,uri,identifier,kind=lookup[key]
                if origin==url and uri in namespaces:
                    wanted.append((key,kind,client.get_node(ua.NodeId(identifier,namespaces.index(uri)))))
        result={}
        for i in range(0,len(wanted),25):
            chunk=wanted[i:i+25]
            values=await client.read_attributes([node for _,_,node in chunk])
            for (key,expected,_),dv in zip(chunk,values):
                kind,value=scalar(dv)
                if kind==expected:
                    result[key]=value
        return result


class Catalog:
    def __init__(self):
        self.report=dict(state="off",tags=[])
        self.lookup={}
        self.config=None
        self.next_scan=0

    def schedule(self,edge):
        cfg=edge.config
        url=cfg.get("ua_url")
        if self.config is not cfg:
            self.config=cfg
            self.report=dict(state="loading" if url else "off",tags=[])
            self.lookup={}
            self.next_scan=0
        if url and time.monotonic()>=self.next_scan and ("opcua",) not in edge.poller.tasks:
            edge.poller.tasks[("opcua",)]=asyncio.create_task(self.refresh(edge,cfg))

    async def refresh(self,edge,cfg):
        try:
            report,lookup=await asyncio.wait_for(browse(cfg["ua_url"],edge.folder.parent),25)
        except ImportError:
            report,lookup=dict(state="dependency",tags=[]),{}
        except Exception:
            report,lookup=dict(state="error",tags=[]),{}
        if cfg is edge.config:
            self.report=report
            if report["state"]=="ready":
                self.lookup=lookup
            self.next_scan=time.monotonic()+(300 if report["state"]=="ready" else 30)
