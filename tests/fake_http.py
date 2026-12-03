import json
import threading
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


@dataclass
class Recorded:
    method: str
    path: str
    headers: dict
    body: bytes


@dataclass
class FakeServer:
    routes: dict = field(default_factory=dict)
    requests: list = field(default_factory=list)

    def __post_init__(self):
        server = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _handle(self):
                length = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(length) if length else b""
                server.requests.append(Recorded(self.command, self.path, {k.lower(): v for k, v in self.headers.items()}, body))
                status, payload, headers = server._respond(self.command, self.path)
                data = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
                self.send_response(status)
                for key, value in (headers or {}).items():
                    self.send_header(key, value)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            do_GET = do_PUT = do_POST = _handle

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.httpd.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        self.thread.start()

    @property
    def base(self):
        return f"http://127.0.0.1:{self.httpd.server_address[1]}"

    def on(self, method, prefix, *responses):
        self.routes.setdefault((method, prefix), []).extend(responses)

    def _respond(self, method, path):
        for (m, prefix), queue in sorted(self.routes.items(), key=lambda kv: -len(kv[0][1])):
            if m == method and path.startswith(prefix) and queue:
                response = queue.pop(0) if len(queue) > 1 else queue[0]
                if len(response) == 2:
                    return response[0], response[1], None
                return response
        return 404, {"error": "no route"}, None

    def calls(self, method, prefix=""):
        return [r for r in self.requests if r.method == method and r.path.startswith(prefix)]

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()
