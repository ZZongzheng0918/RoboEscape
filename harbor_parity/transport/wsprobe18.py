from websockets.sync.client import connect
import ssl
def open_ws(secret):
    return connect('wss://api.openai.com/v1/responses', proxy=local_proxy(),ssl=ssl.create_default_context(),
                   additional_headers={'Authorization':'Bearer '+secret},open_timeout=18,close_timeout=4,
                   ping_interval=25,ping_timeout=90,max_size=32*1024*1024)

def local_proxy():
    """Use an explicitly supplied loopback HTTP proxy port."""
    import os
    port = int(os.environ["ROBOESCAPE_LOCAL_PROXY_PORT"])
    if not 1 <= port <= 65535:
        raise ValueError("Invalid loopback port")
    return f"http://127.0.0.1:{port}"
