#!/usr/bin/python3
"""Small phpIPAM API fixture for the Kea integration scenario."""

import json
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import urlsplit


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        path = urlsplit(self.path).path
        status = 200
        if path == "/api/kea/subnets/7/":
            payload = {"success": True, "data": {"id": 7}}
        elif path == "/api/kea/subnets/7/addresses/":
            # Deliberately use different MAC/hostname casing: the sync must
            # normalise both before comparing and writing the reservation.
            payload = {
                "success": True,
                "data": [{
                    "mac": "AA-BB-CC-DD-EE-01",
                    "ip": "192.0.2.101",
                    "hostname": "New01",
                }],
            }
        else:
            status = 404
            payload = {"success": False, "message": "not found"}
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmt, *args):
        pass


if __name__ == "__main__":
    HTTPServer(("127.0.0.1", 18080), Handler).serve_forever()
