import http.server
import socketserver

class MyHandler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=".", **kwargs)

    def do_POST(self):
        self.send_response(200)
        self.send_header("Content-type", "text/plain")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(b"POST empfangen! (Dateiupload ist noch nicht implementiert)")

def run_server():
    server_address = ('', 8080)
    with socketserver.TCPServer(server_address, MyHandler) as httpd:
        print(f"Server gestartet auf Port {server_address[1]}...")
        httpd.serve_forever()

if __name__ == "__main__":
    run_server()