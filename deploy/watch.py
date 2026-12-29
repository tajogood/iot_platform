"""Run on a second host via an SSH tunnel. Optional outbound heartbeat on success only."""
import http.client
import os
import sys
from urllib.parse import urlsplit


def check():
    conn=http.client.HTTPConnection("127.0.0.1",int(os.getenv("PROBE_PORT","8000")),timeout=8)
    try:
        conn.request("GET","/healthz")
        response=conn.getresponse()
        if response.status!=200:
            print(response.read(1024).decode(),file=sys.stderr)
            return 1
    finally:
        conn.close()
    endpoint=os.getenv("HEARTBEAT_URL")
    if endpoint:
        url=urlsplit(endpoint)
        if url.scheme!="https" or not url.hostname or url.username:
            raise ValueError("Invalid heartbeat URL")
        conn=http.client.HTTPSConnection(url.hostname,url.port,timeout=8)
        try:
            conn.request("GET",(url.path or "/")+("?"+url.query if url.query else ""))
            if not 200<=conn.getresponse().status<300:
                return 1
        finally:
            conn.close()
    print("OK")
    return 0


if __name__=="__main__":
    try:
        sys.exit(check())
    except (OSError,ValueError,http.client.HTTPException):
        sys.exit("Health check or heartbeat failed")
