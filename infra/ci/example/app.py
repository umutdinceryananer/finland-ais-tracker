"""The example service from ci/README.md. It answers /example and /healthz. Not project code.

APP_ENV comes from deploy/staging or deploy/production. With BROKEN=1, /healthz answers 500, so
the new pods never become ready: that is how the README shows a failing rollout.
"""

import http.server
import os
import socket


class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/healthz":
            if os.environ.get("BROKEN") == "1":
                self.send_error(500)
                return
            body = b"ok\n"
        elif self.path.startswith("/example"):
            body = f"Hello from the example service in {os.environ.get('APP_ENV', '?')}, pod {socket.gethostname()}\n".encode()
        else:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


http.server.ThreadingHTTPServer(("", 8080), Handler).serve_forever()
