"""Run both continuation and HTTP-to-WebSocket checks with a fake provider."""
import http.client
import json
import secrets
import sqlite3
import sys
import tempfile
import time
from pathlib import Path
from contextlib import closing
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import relay
import ws_test  # 320 synthetic turns, including resets and history trimming


def post(port, token, payload):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        conn.request("POST", "/v1/responses", json.dumps(payload),
                     {"Authorization": "Bearer " + token})
        response = conn.getresponse()
        return response.status, json.loads(response.read())
    finally:
        conn.close()


def check():
    with tempfile.TemporaryDirectory() as temp, patch("ws18.open_ws") as dial:
        fake = dial.return_value
        fake.socket.getpeername.return_value = ("127.0.0.1", 1)
        fake.ping.return_value.wait.return_value = True
        meter = relay.Meter(Path(temp) / "meter.sqlite")
        marker = secrets.token_hex(32)
        version = ws_test.base["model"]
        turns = [{"role": "user", "content": "fixture"}]
        usage = dict(input_tokens=10, output_tokens=1)
        with relay.episode(key="unused", token=marker, ledger=meter,
                           tag="offline", until=time.time()+45) as srv:
            request = dict(ws_test.base, stream=False, input=turns)
            assert post(srv.server_port, "wrong", request)[0] == 403
            dial.assert_not_called()
            for i in range(2):
                reply = dict(model=version, id=f"test-{i}", status="completed", usage=usage,
                             output=[{"role":"assistant","content":str(i)}])
                fake.recv.return_value = json.dumps({"type":"response.completed","response":reply})
                assert post(srv.server_port, marker, request) == (200,reply)
                event = json.loads(fake.send.call_args.args[0])
                assert event["type"]=="response.create" and event["store"] is False
                assert event.get("previous_response_id") == ("test-0" if i else None)
                assert event["input"]==turns[-1:]
                turns.extend(reply["output"]+[{"role":"user","content":"continue"}])
            fake.recv.return_value = json.dumps({"type":"error","error":{"code":"server_error"}})
            assert post(srv.server_port, marker, request)[0]==400
            assert srv.blocked and srv.count==2
            assert post(srv.server_port, marker, request)[0]==403
            assert fake.send.call_count==3
            with closing(sqlite3.connect(meter.db)) as db:
                assert db.execute("SELECT count(*), count(usage) FROM calls").fetchone()==(3,2)
        fake.close.assert_called_once()
    print("Offline handler checks passed. Missing terminal usage left one reservation.")


if __name__ == "__main__":
    check()
