"""Serve only a generated, non-private PDF for browser upload regression checks."""
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

fixture = Path(__file__).resolve().parents[1] / ".data" / "parser-evaluation" / "table.pdf"


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path != "/table.pdf":
            self.send_error(404)
            return
        content = fixture.read_bytes()
        self.send_response(200)
        self.send_header("Access-Control-Allow-Origin", "http://localhost:3000")
        self.send_header("Content-Type", "application/pdf")
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)


if __name__ == "__main__":
    HTTPServer(("127.0.0.1", 8011), Handler).serve_forever()
