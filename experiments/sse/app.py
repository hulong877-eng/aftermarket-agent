"""最小 SSE 服务：每 0.3s 发一个事件，共 10 个。仅用于验证 Nginx 缓冲行为。"""
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def do_GET(self):
        if not self.path.startswith("/stream"):
            self.send_response(404)
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self.end_headers()
        for i in range(10):
            payload = f"id: {i}\ndata: {{\"i\":{i},\"ts\":{time.time():.3f}}}\n\n"
            self.wfile.write(payload.encode())
            self.wfile.flush()
            time.sleep(0.3)
        self.wfile.write(b"event: done\ndata: {}\n\n")
        self.wfile.flush()
        self.close_connection = True

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", 8000), Handler).serve_forever()
