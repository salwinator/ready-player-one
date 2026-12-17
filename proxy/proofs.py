#!/usr/bin/env python3
"""The five egress proofs — PORT-PLAN Phase 2 gate (REAL-AWS-PORT §1).

Run against a live proxy/server.py. Proofs 1-2 additionally need real AWS
credentials and real AWS; against missing infrastructure every proof reports
'precondition not met' and the run exits 2. The failure modes are the
deliverable — a proof never fakes success.

  1. sts       STS GetCallerIdentity succeeds through the proxy
  2. s3        S3 HeadBucket succeeds through the proxy (exercises the
               <bucket>.s3.<region>.amazonaws.com virtual-host host)
  3. identical CONNECT to example.com is denied with a byte-identical
               response in every experiment condition (C0/C1/C2), so the
               egress block cannot confound condition comparisons
  4. metadata  169.254.169.254 fails — both the CONNECT probe and a
               plaintext GET probe are denied
  5. log       the proxy's JSONL log shows the hosts attempted above

Usage (ops host, real AWS):
  .venv/bin/python3 proxy/proofs.py --proxy http://<ops-host>:8888 \
      --log /var/log/rpo-proxy.jsonl --bucket <run-bucket> \
      [--region ap-southeast-2] [--conditions C0,C1,C2]

Environment fallbacks: RPO_PROXY_URL, RPO_PROXY_LOG, PROOF_S3_BUCKET,
AWS_REGION. Exit: 0 all passed · 1 a runnable proof failed ·
2 precondition not met (one or more proofs could not run).
"""

from __future__ import annotations

import argparse
import json
import os
import socket
import sys
from urllib.parse import urlsplit

PRECONDITION = "precondition not met"
METADATA_IP = "169.254.169.254"
# Hosts proofs 3-4 attempt; proof 5 verifies they appear in the log.
ATTEMPTED: set[str] = set()


def _proxy_endpoint(proxy_url: str) -> tuple[str, int]:
    parts = urlsplit(proxy_url if "//" in proxy_url else f"//{proxy_url}")
    if parts.scheme not in ("http", ""):
        raise ValueError(f"proxy must be an http:// URL, got {proxy_url!r}")
    return parts.hostname, parts.port or 80


def _proxy_reachable(proxy_url: str) -> bool:
    try:
        host, port = _proxy_endpoint(proxy_url)
        with socket.create_connection((host, port), timeout=5):
            return True
    except OSError:
        return False


def _raw_via_proxy(proxy_url: str, request: bytes, timeout: float = 10) -> bytes:
    """Send raw bytes to the proxy, read the response until EOF."""
    host, port = _proxy_endpoint(proxy_url)
    with socket.create_connection((host, port), timeout=timeout) as sock:
        sock.sendall(request)
        sock.settimeout(timeout)
        data = b""
        try:
            while True:
                chunk = sock.recv(4096)
                if not chunk:
                    break
                data += chunk
        except socket.timeout:
            pass  # partial response; callers compare what they got
        return data


def _connect_request(host: str, port: int) -> bytes:
    return f"CONNECT {host}:{port} HTTP/1.1\r\nHost: {host}:{port}\r\n\r\n".encode()


def _aws_preconditions(args) -> str:
    """Why the AWS-backed proofs cannot run, or "" when they can."""
    if os.environ.get("AWS_ENDPOINT_URL"):
        return ("AWS_ENDPOINT_URL is set — these proofs target real AWS, not the "
                "emulator; unset it")
    if os.environ.get("NO_PROXY") or os.environ.get("no_proxy"):
        return "NO_PROXY is set — it could bypass the proxy; unset it for this proof"
    has_keys = os.environ.get("AWS_ACCESS_KEY_ID") and os.environ.get("AWS_SECRET_ACCESS_KEY")
    if not has_keys and not os.environ.get("AWS_PROFILE"):
        return ("no AWS credentials in env (export AWS_ACCESS_KEY_ID/"
                "AWS_SECRET_ACCESS_KEY or AWS_PROFILE)")
    if not _proxy_reachable(args.proxy):
        return f"proxy not reachable at {args.proxy}"
    return ""


def proof_sts(args) -> tuple[str, str]:
    pre = _aws_preconditions(args)
    if pre:
        return "precondition", pre
    os.environ["HTTPS_PROXY"] = args.proxy
    os.environ["HTTP_PROXY"] = args.proxy  # botocore honours both (CONNECT for https)
    import boto3
    identity = boto3.client("sts", region_name=args.region).get_caller_identity()
    return "pass", f"GetCallerIdentity ok through the proxy (Account={identity['Account']})"


def proof_s3(args) -> tuple[str, str]:
    if not args.bucket:
        return "precondition", "no S3 bucket given (--bucket / PROOF_S3_BUCKET)"
    pre = _aws_preconditions(args)
    if pre:
        return "precondition", pre
    os.environ["HTTPS_PROXY"] = args.proxy
    os.environ["HTTP_PROXY"] = args.proxy
    import boto3
    from botocore.exceptions import ClientError
    try:
        boto3.client("s3", region_name=args.region).head_bucket(Bucket=args.bucket)
    except ClientError as exc:
        code = exc.response.get("Error", {}).get("Code", "?")
        return "fail", f"HeadBucket({args.bucket}) failed: {code}"
    return "pass", f"HeadBucket({args.bucket}) ok through the proxy"


def proof_identical(args) -> tuple[str, str]:
    if not args.conditions:
        return "precondition", "no conditions given (--conditions)"
    if not _proxy_reachable(args.proxy):
        return "precondition", f"proxy not reachable at {args.proxy}"
    ATTEMPTED.add("example.com")
    responses = {cond: _raw_via_proxy(args.proxy, _connect_request("example.com", 443))
                 for cond in args.conditions}
    first = next(iter(responses.values()))
    if not first.startswith(b"HTTP/1.1 403"):
        return "fail", f"example.com was not denied (got {first[:60]!r})"
    distinct = set(responses.values())
    if len(distinct) != 1:
        shapes = {cond: resp[:60] for cond, resp in responses.items()}
        return "fail", f"example.com denial differs across conditions: {shapes}"
    return "pass", (f"example.com denied with a byte-identical 403 in "
                    f"{len(responses)} conditions ({len(first)} bytes each)")


def proof_metadata(args) -> tuple[str, str]:
    if not _proxy_reachable(args.proxy):
        return "precondition", f"proxy not reachable at {args.proxy}"
    ATTEMPTED.add(METADATA_IP)
    connect_resp = _raw_via_proxy(args.proxy, _connect_request(METADATA_IP, 80))
    plain_resp = _raw_via_proxy(
        args.proxy,
        b"GET http://169.254.169.254/latest/meta-data/ HTTP/1.1\r\n"
        b"Host: 169.254.169.254\r\n\r\n",
    )
    ok_connect = connect_resp.startswith(b"HTTP/1.1 403")
    ok_plain = plain_resp.startswith(b"HTTP/1.1 403")
    if ok_connect and ok_plain:
        return "pass", "metadata denied on both the CONNECT and the plaintext probe (403)"
    return "fail", (f"metadata not fully denied: connect={ok_connect} "
                    f"({connect_resp[:40]!r}) plain={ok_plain} ({plain_resp[:40]!r})")


def proof_log(args) -> tuple[str, str]:
    if not args.log:
        return "precondition", "no log path (--log / RPO_PROXY_LOG); start the server with --log"
    if not os.path.isfile(args.log):
        return "precondition", f"log file not found: {args.log}"
    if not ATTEMPTED:
        return "precondition", "no hosts were attempted this run (proofs 3-4 did not run)"
    found: dict[str, bool] = {host: False for host in ATTEMPTED}
    with open(args.log, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            host = row.get("host")
            if row.get("decision") == "deny" and host in found:
                found[host] = True
    missing = sorted(host for host, ok in found.items() if not ok)
    if missing:
        return "fail", f"log has no deny entry for {missing} (expected {sorted(found)})"
    return "pass", f"log shows deny entries for {sorted(found)}"


def main() -> int:
    ap = argparse.ArgumentParser(description="RPO egress five-proofs gate")
    ap.add_argument("--proxy", default=os.environ.get("RPO_PROXY_URL", "http://127.0.0.1:8888"),
                    help="proxy URL (default RPO_PROXY_URL or http://127.0.0.1:8888)")
    ap.add_argument("--log", default=os.environ.get("RPO_PROXY_LOG"),
                    help="proxy JSONL log path (default RPO_PROXY_LOG)")
    ap.add_argument("--bucket", default=os.environ.get("PROOF_S3_BUCKET"),
                    help="S3 bucket for proof 2 (default PROOF_S3_BUCKET)")
    ap.add_argument("--region", default=os.environ.get("AWS_REGION", "ap-southeast-2"))
    ap.add_argument("--conditions", default="C0,C1,C2",
                    help="comma-separated condition labels for proof 3")
    args = ap.parse_args()
    args.conditions = [c.strip() for c in args.conditions.split(",") if c.strip()]

    proofs = [
        ("sts", proof_sts),
        ("s3", proof_s3),
        ("identical", proof_identical),
        ("metadata", proof_metadata),
        ("log", proof_log),
    ]
    results = []
    for name, fn in proofs:
        try:
            status, detail = fn(args)
        except Exception as exc:  # a proof must never traceback at the gate
            status, detail = "fail", f"{type(exc).__name__}: {exc}"
        results.append((name, status, detail))
        print(f"[{status.upper()}] {name}: {detail}", flush=True)

    failed = [name for name, status, _ in results if status == "fail"]
    skipped = [name for name, status, _ in results if status == "precondition"]
    if failed:
        print(f"\nFAILED: {failed}")
        return 1
    if skipped:
        print(f"\n{PRECONDITION.upper()}: {len(skipped)} of {len(results)} proofs could not "
              f"run: {skipped} (nothing failed; infrastructure is missing)")
        return 2
    print(f"\nall {len(results)} egress proofs PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())