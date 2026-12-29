import base64, hmac, json, os, threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from bot import Bot

bot = Bot()
threading.Thread(target=bot.run, daemon=True).start()
HTML = open(os.path.join(os.path.dirname(__file__), "static", "index.html"), "rb").read()

PASSWORD = os.getenv("DASH_PASSWORD")

class H(BaseHTTPRequestHandler):
    def authed(self):
        if not PASSWORD: return True
        h = self.headers.get("Authorization", "")
        try: given = base64.b64decode(h.split(" ", 1)[1]).decode().split(":", 1)[1]
        except Exception: return False
        return hmac.compare_digest(given, PASSWORD)

    def do_GET(self):
        if self.path == "/healthz":
            self.send_response(200); self.end_headers(); self.wfile.write(b"ok"); return
        if not self.authed():
            self.send_response(401); self.send_header("WWW-Authenticate", 'Basic realm="GrokBot"'); self.end_headers(); return
        if self.path == "/api/state":
            body, ct = json.dumps(bot.state()).encode(), "application/json"
        else:
            body, ct = HTML, "text/html; charset=utf-8"
        self.send_response(200); self.send_header("Content-Type", ct)
        self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)
    def log_message(self, *a): pass

if __name__ == "__main__":
    port = int(os.getenv("PORT", 8000)); host = "0.0.0.0" if os.getenv("PORT") else "127.0.0.1"
    print(f"Dashboard: http://{host}:{port}")
    ThreadingHTTPServer((host, port), H).serve_forever()
