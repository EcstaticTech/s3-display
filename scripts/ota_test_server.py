import hashlib
import json
import os
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer

BUILD_DIR = os.path.join(".pio", "build", "portable")
FW_PATH = os.path.join(BUILD_DIR, "firmware.bin")
FS_PATH = os.path.join(BUILD_DIR, "littlefs.bin")
HOST_IP = sys.argv[1] if len(sys.argv) > 1 else "127.0.0.1"
PORT = 8080
ADVERTISED_FW_VERSION = sys.argv[2] if len(sys.argv) > 2 else "0.2.2"
ADVERTISED_FS_VERSION = sys.argv[3] if len(sys.argv) > 3 else ADVERTISED_FW_VERSION


def sha256_file(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


class OtaHandler(BaseHTTPRequestHandler):
    def _send_file(self, path: str, content_type: str) -> None:
        if not os.path.exists(path):
            self.send_error(404, f"{os.path.basename(path)} not built yet")
            return
        with open(path, "rb") as f:
            data = f.read()
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path in ("/manifest.json", "/ota-manifest.json"):
            if not os.path.exists(FW_PATH):
                self.send_error(404, "firmware.bin not built yet")
                return
            fw_sha = sha256_file(FW_PATH)
            fw_url = f"http://{HOST_IP}:{PORT}/firmware.bin"
            manifest = {
                "schema": 1,
                "profile": "portable",
                "version": ADVERTISED_FW_VERSION,
                "url": fw_url,
                "sha256": fw_sha,
                "fw_version": ADVERTISED_FW_VERSION,
                "fw_url": fw_url,
                "fw_sha256": fw_sha,
            }
            if os.path.exists(FS_PATH):
                manifest.update(
                    {
                        "fs_version": ADVERTISED_FS_VERSION,
                        "fs_url": f"http://{HOST_IP}:{PORT}/littlefs.bin",
                        "fs_sha256": sha256_file(FS_PATH),
                    }
                )
            body = json.dumps(manifest, indent=2).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif self.path == "/firmware.bin":
            self._send_file(FW_PATH, "application/octet-stream")
        elif self.path == "/littlefs.bin":
            self._send_file(FS_PATH, "application/octet-stream")
        else:
            self.send_error(404)


if __name__ == "__main__":
    print(
        f"Serving dual-image OTA manifest at http://{HOST_IP}:{PORT}/ota-manifest.json "
        f"(fw={ADVERTISED_FW_VERSION}, fs={ADVERTISED_FS_VERSION})"
    )
    HTTPServer(("0.0.0.0", PORT), OtaHandler).serve_forever()
