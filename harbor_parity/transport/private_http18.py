"""Route only the paired Responses request over an SSH socket. No API key in the simulator."""
import os,urllib.request,http.client,socket
from pathlib import Path
class Wire(http.client.HTTPConnection):
    def connect(self):
        self.sock=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM)
        self.sock.settimeout(1020)
        self.sock.connect(os.environ['RB_PRIVATE_SOCKET'])
class Local(urllib.request.AbstractHTTPHandler):
    handler_order=150
    def https_open(self,req):
        if req.full_url!='https://api.openai.com/v1/responses':raise ValueError('unexpected API route')
        if req.get_method()!='POST':raise ValueError('expected POST')
        return self.do_open(Wire,req)
def setup():
    from roboescape import budget
    import types
    def opener(*handlers):
        return urllib.request.build_opener(urllib.request.ProxyHandler({}),Local(),*handlers)
    budget.urllib=types.SimpleNamespace(request=types.SimpleNamespace(Request=urllib.request.Request,build_opener=opener),error=urllib.error)
if __name__=='__main__':
    import sys,runpy
    setup()
    target=sys.argv.pop(1)
    if target=='native':runpy.run_module('roboescape.native',run_name='__main__')
    elif target=='harbor':runpy.run_path(str(Path(__file__).resolve().parents[1]/'env/harbor312/bin/harbor'),run_name='__main__')
    else:raise ValueError('unexpected side')
