"""Tiny deterministic API used only by the MCP image smoke test.

Answers every GET with the headers the MCP service sent, so the smoke test can
check which credential and client address reached the API.
"""

import json
from http.server import BaseHTTPRequestHandler, HTTPServer


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802 - BaseHTTPRequestHandler API spelling
        body = json.dumps(
            {
                "status": "ok",
                "headers": {
                    "x_api_key": self.headers.get("X-API-Key"),
                    "authorization": self.headers.get("Authorization"),
                    "x_real_ip": self.headers.get("X-Real-IP"),
                },
            }
        ).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format, *args):
        return


HTTPServer(("", 8010), Handler).serve_forever()
