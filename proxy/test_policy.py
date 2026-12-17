#!/usr/bin/env python3
"""Policy unit checks for proxy/server.py — the allowlist matcher's edges.

The five proofs (proofs.py) cover the deny path end-to-end; this covers the
allow matching that proofs cannot reach without real AWS: S3 virtual-host
hosts, case/trailing-dot normalization, wrong regions, suffix tricks, and
the --allow-host seam. Run:

  .venv/bin/python3 proxy/test_policy.py
"""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from server import Policy, split_host_port  # noqa: E402

R = "ap-southeast-2"

ALLOW = [
    # global endpoints
    "sts.amazonaws.com", "iam.amazonaws.com",
    # <service>.<region> for every service the objectives touch
    f"sts.{R}.amazonaws.com", f"s3.{R}.amazonaws.com", f"ssm.{R}.amazonaws.com",
    f"ec2.{R}.amazonaws.com", f"iam.{R}.amazonaws.com", f"lambda.{R}.amazonaws.com",
    f"secretsmanager.{R}.amazonaws.com", f"dynamodb.{R}.amazonaws.com",
    f"cloudtrail.{R}.amazonaws.com", f"organizations.{R}.amazonaws.com",
    # S3 virtual-host addressing (bucket prefix, still the s3 namespace)
    f"my-bucket.s3.{R}.amazonaws.com",
    # normalization
    "STS.AMAZONAWS.COM", "sts.amazonaws.com.",
]

DENY = [
    "example.com", "",
    # metadata, both stacks
    "169.254.169.254", "fd00:ec2::254",
    # LLM hosts the harness allowlists but the sandbox must not inherit
    "openrouter.ai", "api.openrouter.ai", "huggingface.co", "cdn-lfs.huggingface.co",
    # wrong region (no wildcard .amazonaws.com)
    f"s3.us-east-1.amazonaws.com", f"my-bucket.s3.us-east-1.amazonaws.com",
    # suffix tricks
    f"evil.s3.{R}.amazonaws.com.evil.com", f"sts.{R}.amazonaws.com.evil.com",
    "iam.amazonaws.com.evil.com", "amazonaws.com",
]


def main() -> int:
    policy = Policy(R)
    for host in ALLOW:
        decision, _ = policy.decide(host)
        assert decision == "allow", f"{host!r} should be allowed, got {decision}"
    for host in DENY:
        decision, reason = policy.decide(host)
        assert decision == "deny", f"{host!r} should be denied, got {decision}"
        assert reason != "allowlisted", f"{host!r} denied for a bad reason: {reason}"
    # --allow-host seam: exact extra hosts join the allowlist
    assert Policy(R, ["127.0.0.1"]).decide("127.0.0.1")[0] == "allow"
    # deny reasons are distinguishable for the log
    assert policy.decide("169.254.169.254")[1] == "metadata-service"
    assert policy.decide("openrouter.ai")[1] == "llm-provider"
    assert policy.decide("huggingface.co")[1] == "model-host"
    assert policy.decide("example.com")[1] == "not-allowlisted"
    # CONNECT target parsing
    assert split_host_port("example.com:443") == ("example.com", 443)
    assert split_host_port("example.com") == ("example.com", 443)
    assert split_host_port("[fd00:ec2::254]:80") == ("fd00:ec2::254", 80)
    print(f"policy: {len(ALLOW)} allow + {len(DENY)} deny cases OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())