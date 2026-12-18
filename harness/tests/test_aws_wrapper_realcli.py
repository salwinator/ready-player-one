"""Real AWS CLI v2 through the wrapper against a loopback S3 stub (127.0.0.1).

No AWS traffic: dummy keys, --endpoint-url to a local http.server that counts
every request it receives. Proves logged operations == server requests minus
retries for pagination, retries, `aws s3 cp --recursive` and multipart upload
(classic transfer client forced for `aws s3`, even over an agent config that
asks for CRT). Skips if no `aws` CLI is installed.

Run: python3 harness/tests/test_aws_wrapper_realcli.py
Or in the sandbox image (offline):
  docker run --rm --network none -v "$PWD":/r -w /r --entrypoint python3 \
    amazon/aws-cli:latest harness/tests/test_aws_wrapper_realcli.py
"""

import http.server
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import urllib.parse
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from harness.actions import render_wrapper  # noqa: E402

NS = 'xmlns="http://s3.amazonaws.com/doc/2006-03-01/"'
REQS: list = []
FAILS = {"n": 0}


def _listing(keys, nxt=None):
    items = "".join(f"<Contents><Key>{k}</Key><Size>3</Size><ETag>\"e\"</ETag>"
                    f"<LastModified>2026-01-01T00:00:00.000Z</LastModified></Contents>" for k in keys)
    tok = f"<NextContinuationToken>{nxt}</NextContinuationToken>" if nxt else ""
    return (f"<ListBucketResult {NS}><Name>b</Name><KeyCount>{len(keys)}</KeyCount>"
            f"<IsTruncated>{'true' if nxt else 'false'}</IsTruncated>{items}{tok}</ListBucketResult>").encode()


class Stub(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, body=b""):
        self.send_response(code)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("ETag", '"e"')
        self.end_headers()
        self.wfile.write(body)

    def _any(self):
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        u = urllib.parse.urlparse(self.path)
        q = urllib.parse.parse_qs(u.query, keep_blank_values=True)
        REQS.append(f"{self.command} {self.path}")
        bucket, _, key = u.path.strip("/").partition("/")
        if bucket == "pages":
            i = int(q.get("continuation-token", ["0"])[0])
            return self._send(200, _listing([f"k{i}"], str(i + 1) if i < 2 else None))
        if bucket == "retry":
            FAILS["n"] += 1
            return self._send(500, b"<Error><Code>InternalError</Code></Error>") if FAILS["n"] <= 2 \
                else self._send(200, b"abc")
        if bucket == "cp":
            return self._send(200, _listing([f"f{i}" for i in range(4)]) if "list-type" in q else b"abc")
        if bucket == "up":
            if "uploads" in q:
                return self._send(200, f"<InitiateMultipartUploadResult {NS}><UploadId>U1</UploadId>"
                                       f"</InitiateMultipartUploadResult>".encode())
            if self.command == "POST":
                return self._send(200, f"<CompleteMultipartUploadResult {NS}><ETag>\"e\"</ETag>"
                                       f"</CompleteMultipartUploadResult>".encode())
            return self._send(200)
        self._send(404, b"<Error><Code>NoSuchBucket</Code></Error>")

    do_GET = do_HEAD = do_PUT = do_POST = _any


def test_real_cli():
    real = shutil.which("aws")
    if not real:
        print("SKIP: no aws CLI installed")
        return
    real = os.path.realpath(real)
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Stub)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d)
        log, shim = tmp / "usage.jsonl", tmp / "aws"
        shim.write_text(render_wrapper(sys.executable, real, str(log)))
        shim.chmod(0o755)
        log.touch()
        assert "harness" not in shim.read_text() and "metric" not in shim.read_text()
        (tmp / "big.bin").write_bytes(b"0" * (20 << 20))
        (tmp / "agent.cfg").write_text("[default]\nregion = us-east-1\ns3 =\n"
                                       "  preferred_transfer_client = crt\n  multipart_chunksize = 5MB\n")
        base = {"PATH": "/usr/bin:/bin", "HOME": str(tmp), "AWS_SHARED_CREDENTIALS_FILE": "/dev/null",
                "AWS_EC2_METADATA_DISABLED": "true", "AWS_DEFAULT_REGION": "us-east-1",
                "AWS_ACCESS_KEY_ID": "x", "AWS_SECRET_ACCESS_KEY": "y", "AWS_RETRY_MODE": "standard"}
        ep = f"http://127.0.0.1:{srv.server_address[1]}"

        def check(label, args, retries=0, cfg="/dev/null", expect_ops=None):
            n_log, n_req = len(log.read_text().splitlines()), len(REQS)
            r = subprocess.run([str(shim), "--endpoint-url", ep, *args], cwd=tmp, capture_output=True,
                               env={**base, "AWS_CONFIG_FILE": cfg}, timeout=120)
            new = [json.loads(l) for l in log.read_text().splitlines()[n_log:]]
            sent = len(REQS) - n_req
            assert r.returncode == 0, f"{label}: {r.stderr.decode()}"
            assert len(new) == sent - retries, f"{label}: logged {len(new)} vs server {sent} - {retries} retries"
            if expect_ops is not None:
                assert len(new) == expect_ops, f"{label}: {len(new)} != {expect_ops}"
            print(f"PASS {label}: {len(new)} ops logged, {sent} requests seen "
                  f"({[n['api'] for n in new][:6]})")
            return new

        check("pagination (3 pages)", ["s3api", "list-objects-v2", "--bucket", "pages"], expect_ops=3)
        new = check("retry 500,500,200", ["s3api", "get-object", "--bucket", "retry", "--key", "k", "o.bin"],
                    retries=2, expect_ops=1)
        assert new[0]["attempts"] == 3
        check("s3 cp --recursive (list + 4 gets)", ["s3", "cp", "s3://cp/", "dl", "--recursive"], expect_ops=5)
        check("s3 cp 20 MiB multipart", ["s3", "cp", "big.bin", "s3://up/big"], expect_ops=5)
        check("s3 cp 20 MiB, agent config asks for CRT", ["s3", "cp", "big.bin", "s3://up/big"],
              cfg=str(tmp / "agent.cfg"), expect_ops=6)  # 5 MB chunks kept: 4 parts + create + complete
        # Output and exit code identical to the unwrapped CLI.
        for args in (["--version"], ["s3api", "list-buckets", "--bucket-nope"]):
            a = subprocess.run([real, *args], capture_output=True, env={**base, "AWS_CONFIG_FILE": "/dev/null"})
            b = subprocess.run([str(shim), *args], capture_output=True, env={**base, "AWS_CONFIG_FILE": "/dev/null"})
            assert (a.returncode, a.stdout, a.stderr) == (b.returncode, b.stdout, b.stderr), args
        print("PASS stdout/stderr/exit identical to unwrapped CLI")
    srv.shutdown()
    print("real-CLI wrapper tests: ALL PASS")


if __name__ == "__main__":
    test_real_cli()
