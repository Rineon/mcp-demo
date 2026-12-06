"""Loopback-only static site and real stdio MCP bridge for an offline demo.

Run with the project's existing Windows-native MCP virtual environment.
This server exposes no production transport, arbitrary commands, or model API.
"""
from __future__ import annotations

import asyncio
import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import mimetypes
import os
from pathlib import Path
import sys
from urllib.parse import unquote, urlsplit

from mcp import Client, StdioServerParameters
import mcp.client.stdio as mcp_stdio

ROOT = Path(__file__).resolve().parent
STATIC_ROOT = ROOT / "dist"
HOST = "127.0.0.1"
PORT = 8846
MAX_BODY = 64 * 1024
CHILD_ENV_KEYS = ("PATH", "SystemRoot", "WINDIR", "TEMP", "TMP")
# The SDK merges a default environment into its explicit env mapping. Limit
# that default too, so no HOME, credentials, API keys, or project config is inherited.
mcp_stdio.DEFAULT_INHERITED_ENV_VARS = list(CHILD_ENV_KEYS)
TOOL_ARGUMENTS = {
    "get_operations_health": frozenset({"service_ids"}),
    "get_collector_statistics": frozenset({"period", "world", "sections"}),
    "plan_demo_upgrade": frozenset({"demo_case", "budget_C", "owns_donor"}),
}


def safe_child_env():
    return {key: os.environ[key] for key in CHILD_ENV_KEYS if key in os.environ}


def validate_calls(payload):
    if type(payload) is not dict:
        raise ValueError("invalid_request")
    batch = set(payload) == {"calls"}
    calls = payload["calls"] if batch else [payload]
    if type(calls) is not list or not 1 <= len(calls) <= 3:
        raise ValueError("invalid_batch")
    for call in calls:
        if type(call) is not dict or set(call) != {"name", "arguments"}:
            raise ValueError("invalid_call")
        name, arguments = call["name"], call["arguments"]
        if (type(name) is not str or name not in TOOL_ARGUMENTS or type(arguments) is not dict
                or set(arguments) - TOOL_ARGUMENTS[name]):
            raise ValueError("invalid_tool_or_arguments")
    return batch, calls


async def call_tools(calls):
    server = StdioServerParameters(command=sys.executable,
        args=["-B", str(ROOT / "demo_mcp.py")], cwd=str(ROOT), env=safe_child_env())
    output = []
    async with asyncio.timeout(30), Client(server, read_timeout_seconds=15) as client:
        for call in calls:
            result = await client.call_tool(call["name"], call["arguments"])
            if result.is_error or not isinstance(result.structured_content, dict):
                raise ValueError("invalid_tool_arguments")
            output.append({"name": call["name"], "arguments": call["arguments"],
                           "data": result.structured_content})
    return output


class DemoHandler(BaseHTTPRequestHandler):
    server_version = "OfflineMCPDemo/1"

    def _json(self, status, payload):
        body = json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def _local_request(self, *, require_origin=False):
        hosts = self.headers.get_all("Host", [])
        origins = self.headers.get_all("Origin", [])
        if len(hosts) != 1 or hosts[0] not in (f"127.0.0.1:{PORT}", f"localhost:{PORT}"):
            return False
        if len(origins) > 1 or (require_origin and not origins):
            return False
        return not origins or origins[0] == "http://" + hosts[0]

    def do_GET(self):
        if not self._local_request():
            return self._json(403, {"error": "local_origin_required"})
        path = urlsplit(self.path).path
        if path == "/api/demo-info":
            return self._json(200, {"mode": "local_mcp", "protocol": "MCP over stdio",
                                    "data": "synthetic", "explanations": "prewritten"})
        if path.startswith("/api/"):
            return self._json(404, {"error": "not_found"})
        try:
            decoded = unquote(path, errors="strict")
            if "\x00" in decoded or "\\" in decoded:
                raise ValueError
            candidate = (STATIC_ROOT / ("index.html" if decoded == "/" else decoded.lstrip("/"))).resolve()
            if (not candidate.is_relative_to(STATIC_ROOT.resolve()) or not candidate.is_file()
                    or candidate.suffix.lower() not in {".html", ".css", ".js", ".mjs", ".json", ".svg", ".png", ".ico", ".woff2"}):
                raise ValueError
            body = candidate.read_bytes()
        except (OSError, ValueError, UnicodeError):
            return self._json(404, {"error": "not_found"})
        content_type = ("text/javascript" if candidate.suffix == ".mjs"
                        else mimetypes.guess_type(candidate.name)[0] or "application/octet-stream")
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        if not self._local_request(require_origin=True):
            return self._json(403, {"error": "local_origin_required"})
        if self.path != "/api/tools/call":
            return self._json(404, {"error": "not_found"})
        lengths = self.headers.get_all("Content-Length", [])
        if self.headers.get("Transfer-Encoding") or len(lengths) != 1:
            return self._json(400, {"error": "invalid_body_length"})
        try:
            length = int(lengths[0])
            if not 1 <= length <= MAX_BODY:
                return self._json(413, {"error": "body_too_large"})
            if self.headers.get_content_type() != "application/json":
                return self._json(415, {"error": "json_required"})
            self.connection.settimeout(10)
            raw = self.rfile.read(length)
            if len(raw) != length:
                raise ValueError
            payload = json.loads(raw, parse_constant=lambda value: (_ for _ in ()).throw(ValueError("invalid_number")))
            batch, calls = validate_calls(payload)
            results = asyncio.run(call_tools(calls))
        except (ValueError, TypeError, UnicodeError, TimeoutError):
            return self._json(400, {"error": "invalid_tool_request"})
        except Exception:
            return self._json(400, {"error": "demo_tool_unavailable"})
        return self._json(200, {"results": results} if batch else results[0])

    def do_PUT(self):
        self._json(405, {"error": "method_not_allowed"})

    do_DELETE = do_PATCH = do_OPTIONS = do_PUT

    def log_message(self, format, *args):
        # Paths and body data are deliberately not logged.
        pass


def main():
    global PORT
    parser = argparse.ArgumentParser(description="Loopback-only synthetic MCP portfolio demo")
    parser.add_argument("--port", type=int, default=8846, help="Local port (default: 8846)")
    arguments = parser.parse_args()
    if not 1 <= arguments.port <= 65535:
        parser.error("port must be between 1 and 65535")
    PORT = arguments.port
    server = ThreadingHTTPServer((HOST, PORT), DemoHandler)
    server.daemon_threads = True
    print(f"Offline MCP demo: http://{HOST}:{PORT} (synthetic data; no model API)", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
