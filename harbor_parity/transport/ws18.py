"""Private Responses transport, one connection for one independent episode."""
from wsprobe18 import open_ws
import hashlib,json,time
def digest(items):
    return hashlib.sha256(json.dumps(items,sort_keys=True,ensure_ascii=False,separators=(',',':')).encode()).digest()
def encode(req,prior):
    assert req['store'] is False and req['model']=='gpt-6.2-sol' and req.get('max_output_tokens')==4096
    assert not {'previous_response_id','background','conversation'}.intersection(req)
    event={k:v for k,v in req.items() if k!='stream'}
    event['type']='response.create'
    event['stream_id']='main'
    items=req['input']
    if prior is not None:
        n,h,rid=prior
        if len(items)>n and digest(items[:n])==h:
            event['previous_response_id']=rid
            event['input']=items[n:]
    return event
def save(req,complete):
    items=req['input']+complete['output']
    return len(items),digest(items),complete['id']
class Session:
    def __init__(self):
        self.ws=None
        self.prefix=None
        self.opened=0
    def close(self):
        if self.ws is not None:
            try:self.ws.close()
            except Exception:pass
        self.ws=None
        self.prefix=None
    def ready(self,key):
        if time.monotonic()-self.opened>3100:self.close()
        for attempt in range(6):
            try:
                if self.ws is None:
                    self.ws=open_ws(key)
                    self.opened=time.monotonic()
                if self.ws.socket.getpeername()[0]!='127.0.0.1':raise ValueError('wrong tunnel')
                if not self.ws.ping().wait(12):raise TimeoutError
                return
            except Exception:
                self.close()
                if attempt==5:raise
                time.sleep(min(12,1<<attempt))
    def roundtrip(self,x,req,report,safe_error,root):
        self.ready(x.key)
        wire=encode(req,self.prefix)
        cont='previous_response_id' in wire
        payload=json.dumps(wire,separators=(',',':'),ensure_ascii=False)
        if x.count<=1 or not cont or x.count%30==0:
            report(tag=x.tag,event='ws_input',incremental=cont,turn=x.count+1,items=len(wire['input']),bytes=len(payload.encode()))
        assert time.time()<x.until and not x.blocked and not (root/'STOP').exists()
        idx=x.ledger.reserve(x.tag)
        started=time.monotonic()
        eventn=0
        try:
            self.ws.send(payload)
            while True:
                remaining=720-(time.monotonic()-started)
                if remaining<=0:raise TimeoutError
                frame=json.loads(self.ws.recv(timeout=remaining))
                eventn+=1
                if frame.get('type')=='error':
                    err=safe_error(json.dumps({'error':frame.get('error') or {}}))
                    report(tag=x.tag,event='ws_error',error=err,pending=idx)
                    x.ledger.diagnostic(idx,'websocket error '+str(err))
                    raise RuntimeError('wire event error')
                if frame.get('type') in ('response.completed','response.failed','response.incomplete'):
                    result=frame['response']
                    if result.get('status')=='completed':
                        self.prefix=save(req,result)
                    if x.count==0:
                        setting=(result.get('image') or {}).get('context_compression')
                        report(tag=x.tag,event='ws_image',compression=setting if setting in ('enabled','disabled') else 'unspecified')
                    return idx,result
        except Exception:
            report(tag=x.tag,event='ws_no_terminal',events=eventn,elapsed=round(time.monotonic()-started),pending=idx)
            raise
