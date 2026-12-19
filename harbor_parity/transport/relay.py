"""Paired route from the 18 December local controller, without the private launcher."""
import http.server
import json
import secrets
import sys
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from roboescape import budget as fees

if not __debug__:
    raise RuntimeError("Run with checks enabled")
here = Path(__file__).resolve().parent


def report(**event):
    print(json.dumps(event), flush=True)


def safe_error(b):
    try:
        import re
        e=json.loads(b)['error']
        return {k:e[k] for k in ('type','code','param') if isinstance(e.get(k),str) and re.fullmatch(r'[\w.\[\]-]{1,55}',e[k]) and 'sk-' not in e[k]}
    except Exception:return {}
class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version='HTTP/1.0'
    def log_message(self,*a):pass
    def reply(self,status,data,mime='application/json'):
        self.send_response(status)
        self.send_header("Content-Type",mime)
        self.send_header("Content-Length",str(len(data)))
        self.send_header("Connection","close")
        self.end_headers()
        self.wfile.write(data)
    def do_GET(self):
        self.reply(404,b'{}')
    def do_POST(self):
        x=self.server
        if not secrets.compare_digest(self.headers.get('Authorization',''),'Bearer '+x.token) or self.path!='/v1/responses':
            report(tag=x.tag,event='unexpected_route',responses=self.path=='/v1/responses',auth=self.headers.get('Authorization')=='Bearer '+x.token)
            self.reply(403,b'{}');return
        if x.blocked or not x.mutex.acquire(False):
            self.reply(403,b'{}');return
        try:self.run_one()
        except Exception as e:
            x.blocked=True
            report(tag=x.tag,event='stopped',reason=type(e).__name__,line=__import__('traceback').extract_tb(e.__traceback__)[-1].lineno)
            try:self.reply(400,b'{"error":{"message":"Stopped by experiment controller","type":"invalid_request_error"}}')
            except OSError:pass
        finally:x.mutex.release()
    def run_one(self):
        x=self.server
        assert 'Transfer-Encoding' not in self.headers
        n=int(self.headers['Content-Length'])
        assert 0<n<100_000_000
        body=self.rfile.read(n)
        encoding=self.headers.get('Content-Encoding','identity')
        if encoding=='zstd':
            import zstandard
            body=zstandard.ZstdDecompressor().decompress(body,max_output_size=100000000)
        else:assert encoding=='identity'
        req=json.loads(body)
        is_stream=bool(req.get('stream'))
        if not x.count:
            report(event='request_shape',tag=x.tag,correct_model=req.get('model')==fees.MODEL,stream=is_stream,encoding=encoding,tools=sorted(set(t.get('type','') for t in req.get('tools',[]))))
        assert req.get('model')==fees.MODEL
        if x.dry or x.install:
            raise ValueError("Only paired episodes are supported")
        else:
            assert not is_stream and req['service_tier']=='default' and req['store']==False and req['max_output_tokens']==4096
            assert req.get('reasoning')=={'effort':'medium'} and all(t['type']=='function' for t in req['tools'])
            req['stream']=True
            body=json.dumps(req,separators=(',',':'),ensure_ascii=False).encode()
        assert time.time()<x.until and not x.blocked and not (here/'STOP').exists()
        assert not x.install and not is_stream and req['stream']
        from ws18 import Session
        if not getattr(x,'pool',None):x.pool=Session()
        idx,complete=x.pool.roundtrip(x,req,report,safe_error,here)
        data=json.dumps(complete,separators=(',',':')).encode()
        mime='application/json'
        assert complete.get('model','').startswith(fees.MODEL) and complete.get('service_tier') in (None,'default')
        usage=complete.get('usage')
        if not isinstance(usage,dict):
            state=complete.get('status')
            err=safe_error(json.dumps({'error':complete.get('error') or {}}))
            report(tag=x.tag,event='missing_usage',state=state if state in ('failed','completed','incomplete') else 'unknown',error=err,pending=idx)
            x.ledger.diagnostic(idx,'unknown usage '+str(err))
            raise ValueError('unverified usage')
        paid=x.ledger.settle(idx,usage,complete['id'])
        x.count+=1
        x.cost+=paid
        if x.count==1 or x.count%10==0 or x.install:
            report(event='settled',tag=x.tag,requests=x.count,job_usd=round(x.cost,6),total_held_usd=round(x.ledger.total(),6),inputs=usage['input_tokens'],outputs=usage['output_tokens'])
        assert complete['status']=='completed'
        self.reply(200,data,mime)
class Server(http.server.ThreadingHTTPServer):
    daemon_threads=False
    def handle_error(self,*_):self.blocked=True


class Meter(fees.Ledger):
    def diagnostic(self, idx, status):
        # The ledger keeps the pending reservation if terminal usage is missing.
        report(event="unsettled", index=idx, status=status)


@contextmanager
def episode(*, key, token, ledger, tag, until):
    """One loopback server per episode. Supply a unique tunnel token and a persistent meter."""
    if not key or not token or len(token) < 32 or key == token or time.time() >= until:
        raise ValueError("Invalid credentials or time window")
    with Server(("127.0.0.1", 0), Handler) as srv:
        srv.tag, srv.token, srv.key, srv.ledger = tag, token, key, ledger
        srv.install = srv.dry = srv.blocked = False
        srv.until, srv.count, srv.cost = until, 0, 0.0
        srv.mutex = threading.Lock()
        worker = threading.Thread(target=srv.serve_forever, daemon=True)
        worker.start()
        try:
            yield srv
        finally:
            srv.shutdown()
            worker.join()
            srv.server_close()
            if getattr(srv, "pool", None):
                srv.pool.close()
