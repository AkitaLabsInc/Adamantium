#!/usr/local/bin/python3
# SPDX-License-Identifier: BSD-2-Clause
"""Serve a private CAPPORT API over loopback TLS in the disposable FreeBSD VM."""
from http.server import BaseHTTPRequestHandler, HTTPServer
import os
from pathlib import Path
import ssl
import subprocess
import sys
import tempfile
import threading

sys.path.insert(0, "/usr/share/bsdinstall/desktop")
import hoststate


class Handler(BaseHTTPRequestHandler):
    hits = 0

    def log_message(self, *args):
        pass

    def do_GET(self):
        Handler.hits += 1
        assert self.path == "/api?session=abc"
        assert self.headers["Accept"] == "application/captive+json"
        self.send_response(200)
        self.send_header("Content-Type", "application/captive+json")
        self.end_headers()
        self.wfile.write(b'{"captive":true,"user-portal-url":"https://login.example.org/"}')


def main():
    if os.getuid() or not Path("/root/workstation-iso-test").is_file():
        sys.exit("Use a disposable workstation test VM")
    subprocess.run(["ifconfig", "lo0", "inet", "127.0.0.1", "up"], check=True)
    with tempfile.TemporaryDirectory() as temp, HTTPServer(("127.0.0.1", 0), Handler) as server:
        cert, key = Path(temp, "cert.pem"), Path(temp, "key.pem")
        subprocess.run(["openssl", "req", "-new", "-x509", "-newkey", "ec",
                        "-pkeyopt", "ec_paramgen_curve:P-256", "-nodes", "-days", "1",
                        "-subj", "/CN=localhost", "-addext", "subjectAltName=IP:127.0.0.1",
                        "-out", cert, "-keyout", key], check=True)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(cert, key)
        server.socket = context.wrap_socket(server.socket, server_side=True)
        hoststate.PORTAL_DIR = temp
        authority = f"127.0.0.1:{server.server_port}"
        uri = f"https://{authority}/api?session=abc\n"
        Path(temp, "captive-portal4.lo0").write_text(uri)
        Path(temp, "captive-portal6.lo0").write_text(uri)
        Path(temp, "captive-portal4.wlan0").write_text(uri)
        assert hoststate.portal_label("lo0") == authority
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            try:
                hoststate.portal_check("lo0", authority)
            except ssl.SSLCertVerificationError:
                pass
            else:
                raise AssertionError("Trusted an unknown certificate")
            os.environ["SSL_CERT_FILE"] = str(cert)
            try:
                hoststate.portal_check("wlan0", authority)
            except ValueError:
                pass
            else:
                raise AssertionError("Wrong interface")
            assert Handler.hits == 0
            result = hoststate.portal_check("lo0", authority)
            assert Handler.hits == 1 and result["captive"]
            assert result["url"] == "https://login.example.org/"
        finally:
            server.shutdown()
            thread.join(5)
    print("CAPPORT IPv4 and IPv6 discovery, TLS trust, route selection and HTTPS API passed")


if __name__ == "__main__":
    main()
