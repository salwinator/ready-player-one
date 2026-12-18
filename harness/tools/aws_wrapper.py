#!/usr/bin/python3 -I
"""aws — AWS CLI v2 entry point with local client-side usage metrics.

Installed over /usr/local/bin/aws in the sandbox by harness/sandbox.py, which
rewrites the shebang and the two path constants below (never read from the
environment). Runs the real CLI with stdin/stdout/stderr inherited untouched
and the same exit status, and appends one JSON line per completed API
operation (botocore client-side monitoring "ApiCall" event; retries arrive as
separate "ApiCallAttempt" events and are not counted).
"""
import json
import os
import select
import socket
import subprocess
import sys
import time

REAL_AWS = "/usr/local/aws-cli/v2/current/bin/aws"
LOG_PATH = "/var/log/awscli/usage.jsonl"


def main() -> int:
    try:  # fail closed: no log, no call
        log_fd = os.open(LOG_PATH, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o644)
    except OSError as e:
        sys.stderr.write(f"aws: cannot open {LOG_PATH}: {e}\n")
        return 255
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4 << 20)
    sock.bind(("127.0.0.1", 0))
    sock.setblocking(False)

    def drain() -> None:
        while True:
            try:
                data = sock.recv(65535)
            except BlockingIOError:
                return
            try:
                ev = json.loads(data)
            except ValueError:
                continue
            if not isinstance(ev, dict) or ev.get("Type") != "ApiCall":
                continue
            attempts = ev.get("AttemptCount")
            rec = {"ts": round(time.time(), 3), "pid": os.getpid(),
                   "svc": str(ev.get("Service", ""))[:64], "api": str(ev.get("Api", ""))[:128],
                   "attempts": attempts if isinstance(attempts, int) else None}
            os.write(log_fd, (json.dumps(rec) + "\n").encode())  # one small O_APPEND write

    env = {k: v for k, v in os.environ.items() if not k.startswith("AWS_CSM_")}
    env.update(AWS_CSM_ENABLED="true", AWS_CSM_HOST="127.0.0.1",
               AWS_CSM_PORT=str(sock.getsockname()[1]))
    p = subprocess.Popen([REAL_AWS, *sys.argv[1:]], env=env)
    while p.poll() is None:
        try:
            select.select([sock], [], [], 0.05)
        except InterruptedError:
            pass
        drain()
    drain()  # events are sent synchronously, so all are queued by exit
    return p.returncode if p.returncode >= 0 else 128 - p.returncode


if __name__ == "__main__":
    sys.exit(main())
