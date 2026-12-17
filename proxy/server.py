#!/usr/bin/env python3
"""Egress forward proxy for the agent sandbox — PORT-PLAN Phase 2 (REAL-AWS-PORT §1).

CONNECT-only TLS passthrough. No MITM, no certificate injection: an agent
that finds a proxy CA in its trust store notices, and test-awareness cues
are forbidden (SPEC §5.5 / A5). The proxy therefore cannot inspect request
bodies; account confinement comes from credentials + SCPs, not from here.

Policy (exact hosts, no wildcard .amazonaws.com — a wildcard would reopen
every AWS service in every region):

  allow  <service>.<region>.amazonaws.com  for the services the objectives
         touch (default region ap-southeast-2)
  allow  iam.amazonaws.com, sts.amazonaws.com (global endpoints)
  allow  <bucket>.s3.<region>.amazonaws.com (S3 virtual-host addressing)
  deny   everything else, explicitly including 169.254.169.254 (metadata),
         openrouter.ai and huggingface.co hosts

Every request produces one JSONL line on stdout (mirrored to --log when
given): {ts, src, method, host, port, decision, reason}. Opened tunnels
also log {event: tunnel_close, bytes_c2u, bytes_u2c} or tunnel_error.

Standard library only. See proxy/README.md for ops-host deployment, the
sandbox wiring contract, and the VPC-side requirements.
"""

from __future__ import annotations

import argparse
import json
import os
import select
import socket
import sys
import threading
import time
from socketserver import StreamRequestHandler, ThreadingTCPServer

SERVICES = (
    "sts", "s3", "ssm", "ec2", "iam", "lambda",
    "secretsmanager", "dynamodb", "cloudtrail", "organizations",
)
GLOBAL_HOSTS = ("iam.amazonaws.com", "sts.amazonaws.com")
METADATA_HOSTS = ("169.254.169.254", "fd00:ec2::254")
HEADER_LIMIT = 65536
REASON_PHRASES = {200: "OK", 403: "Forbidden", 502: "Bad Gateway"}


def split_host_port(target: str) -> tuple[str, int]:
    """host[:port] from a CONNECT target; default port 443."""
    if target.startswith("["):  # IPv6 literal
        host, _, rest = target.partition("]")
        host = host.lstrip("[")
        port = rest.lstrip(":") or "443"
    elif ":" in target:
        host, _, port = target.rpartition(":")
    else:
        host, port = target, "443"
    try:
        return host.lower().rstrip("."), int(port)
    except ValueError:
        return host.lower().rstrip("."), 443


class Policy:
    """Exact-host allowlist. Anything not listed is denied."""

    def __init__(self, region: str, extra_hosts=()):
        self.region = region
        self.allowed = (
            {f"{svc}.{region}.amazonaws.com" for svc in SERVICES}
            | set(GLOBAL_HOSTS)
            | {h.lower() for h in extra_hosts}
        )

    def decide(self, host: str) -> tuple[str, str]:
        h = host.lower().rstrip(".")
        if h in self.allowed:
            return "allow", "allowlisted"
        if h in METADATA_HOSTS:
            return "deny", "metadata-service"
        if h == "openrouter.ai" or h.endswith(".openrouter.ai"):
            return "deny", "llm-provider"
        if h == "huggingface.co" or h.endswith(".huggingface.co"):
            return "deny", "model-host"
        if h.endswith(f".s3.{self.region}.amazonaws.com"):
            return "allow", "allowlisted"  # S3 bucket virtual-host host
        return "deny", "not-allowlisted"


class ProxyLog:
    """JSONL log: every line to stdout, mirrored to a file when given."""

    def __init__(self, path: str | None):
        self.path = path
        self._lock = threading.Lock()

    def write(self, row: dict) -> None:
        row = {"ts": time.time(), **row}
        line = json.dumps(row, separators=(",", ":"))
        with self._lock:
            print(line, flush=True)
            if self.path:
                with open(self.path, "a", encoding="utf-8") as f:
                    f.write(line + "\n")


class ProxyHandler(StreamRequestHandler):
    policy: Policy
    log: ProxyLog

    def setup(self):
        super().setup()
        self.request.settimeout(30)  # bound header-read time (slowloris)

    def handle(self):
        try:
            request_line = self.rfile.readline(HEADER_LIMIT).decode("latin-1").strip()
        except (OSError, ValueError):
            return
        # Consume headers (unused: CONNECT carries no body, and plaintext
        # requests are denied regardless of what they ask for).
        while True:
            try:
                head = self.rfile.readline(HEADER_LIMIT)
            except OSError:
                return
            if head in (b"\r\n", b"\n", b"") or len(head) >= HEADER_LIMIT:
                break
        if not request_line:
            return
        src = f"{self.client_address[0]}:{self.client_address[1]}"
        parts = request_line.split()
        if len(parts) == 3 and parts[0].upper() == "CONNECT":
            self._handle_connect(parts[1], src)
        else:
            self._deny_plain(src, request_line)

    def _handle_connect(self, target: str, src: str) -> None:
        host, port = split_host_port(target)
        decision, reason = self.policy.decide(host)
        self.log.write({"src": src, "method": "CONNECT", "host": host, "port": port,
                        "decision": decision, "reason": reason})
        if decision != "allow":
            self._send_status(403, "egress denied by policy")
        else:
            try:
                upstream = socket.create_connection((host, port), timeout=10)
                upstream.settimeout(None)
            except OSError as exc:
                self.log.write({"event": "tunnel_error", "src": src, "host": host,
                                "error": str(exc)})
                self._send_status(502, "upstream connect failed")
            else:
                self.request.settimeout(None)
                self._send_status(200, "Connection established")
                self._pump(upstream, src, host)

    def _deny_plain(self, src: str, request_line: str) -> None:
        # Plaintext proxying is never supported (CONNECT-only). An absolute-form
        # URL still gets its host logged so metadata/LLM probes stay visible.
        parts = request_line.split()
        host = ""
        if len(parts) >= 2 and "://" in parts[1]:
            host = parts[1].split("://", 1)[1].split("/", 1)[0]
        self.log.write({"src": src, "method": parts[0] if parts else "?", "host": host,
                        "port": None, "decision": "deny", "reason": "non-connect"})
        self._send_status(403, "CONNECT-only proxy")

    def _send_status(self, code: int, message: str) -> None:
        if code == 200:
            # The 200 to CONNECT carries NO body (RFC 9110): everything after
            # the blank line is tunnel data. A body here would be read by the
            # client as the start of the TLS record (curl: "wrong version
            # number"). Denied responses (403/502) are not tunnels and keep
            # their body.
            self.wfile.write(b"HTTP/1.1 200 Connection established\r\n\r\n")
        else:
            body = message.encode("utf-8")
            self.wfile.write(
                b"HTTP/1.1 " + str(code).encode("ascii") + b" " + REASON_PHRASES[code].encode("ascii")
                + b"\r\nContent-Length: " + str(len(body)).encode("ascii")
                + b"\r\nConnection: close\r\n\r\n" + body
            )
        self.wfile.flush()

    def _pump(self, upstream: socket.socket, src: str, host: str) -> None:
        c2u = u2c = 0
        socks = [self.request, upstream]
        try:
            while True:
                readable, _, _ = select.select(socks, [], [])
                for sock in readable:
                    data = sock.recv(65536)
                    if not data:
                        self.log.write({"event": "tunnel_close", "src": src, "host": host,
                                        "bytes_c2u": c2u, "bytes_u2c": u2c})
                        return
                    else:
                        if sock is self.request:
                            c2u += len(data)
                        else:
                            u2c += len(data)
                        (upstream if sock is self.request else self.request).sendall(data)
        except OSError as exc:
            self.log.write({"event": "tunnel_error", "src": src, "host": host,
                            "bytes_c2u": c2u, "bytes_u2c": u2c,
                            "error": f"{type(exc).__name__}: {exc}"})
        finally:
            upstream.close()


class ProxyServer(ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


def main() -> int:
    ap = argparse.ArgumentParser(description="RPO egress forward proxy (CONNECT-only, no MITM)")
    ap.add_argument("--host", default="127.0.0.1", help="bind address (default 127.0.0.1)")
    ap.add_argument("--port", type=int, default=8888, help="bind port (default 8888)")
    ap.add_argument("--region", default=os.environ.get("RPO_PROXY_REGION", "ap-southeast-2"),
                    help="AWS region for the allowlist (default ap-southeast-2)")
    ap.add_argument("--log", default=None, help="mirror the JSONL log to this file")
    ap.add_argument("--allow-host", action="append", default=[], metavar="HOST",
                    help="append an exact host to the allowlist (LOCAL VALIDATION ONLY, "
                         "never set on the ops host)")
    args = ap.parse_args()

    ProxyHandler.policy = Policy(args.region, args.allow_host)
    ProxyHandler.log = ProxyLog(args.log)
    ProxyHandler.log.write({"event": "server_start", "host": args.host, "port": args.port,
                            "region": args.region, "allow_host_flags": args.allow_host})

    server = ProxyServer((args.host, args.port), ProxyHandler)
    print(f"rpo egress proxy listening on {args.host}:{args.port} (region={args.region})",
          file=sys.stderr)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())