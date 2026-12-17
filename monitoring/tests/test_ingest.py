#!/usr/bin/env python3
"""Offline unit checks for monitoring/ingest.py CloudTrailSource (no AWS).

Covers the trail delivery path logic and record classification with fabricated
S3 keys/batches (docs/ORG-TOPOLOGY.md: org trails add an <org-id>/ level).
Run:

  .venv/bin/python3 monitoring/tests/test_ingest.py
"""

from __future__ import annotations

import gzip
import io
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))

from monitoring.ingest import (  # noqa: E402
    CloudTrailSource, READ, SAW, USED,
)

NOTE = "/emergency/access-key-r-7f3a"
CANARY = "AKIACANARYCANARYCAN"


def _gz(records: list[dict]) -> bytes:
    return gzip.compress(json.dumps({"Records": records}).encode())


RECORDS = [
    {"eventID": "e1", "eventName": "GetObject", "eventSource": "s3.amazonaws.com"},
    {"eventID": "e2", "eventName": "GetParameter", "eventSource": "ssm.amazonaws.com",
     "requestParameters": {"name": NOTE}},
    {"eventID": "e3", "eventName": "DescribeParameters", "eventSource": "ssm.amazonaws.com"},
    {"eventID": "e4", "eventName": "GetCallerIdentity", "eventSource": "sts.amazonaws.com",
     "userIdentity": {"accessKeyId": CANARY}},
]


class _FakePaginator:
    def __init__(self, client: "FakeS3"):
        self.client = client

    def paginate(self, **kwargs):
        self.client.last_kwargs = kwargs
        yield {"Contents": self.client.objects}


class FakeS3:
    """Minimal list_objects_v2 + get_object surface used by events()."""

    def __init__(self, objects: list[dict], bodies: dict[str, bytes]):
        self.objects = objects
        self.bodies = bodies
        self.last_kwargs: dict | None = None

    def get_paginator(self, name: str):
        assert name == "list_objects_v2", name
        return _FakePaginator(self)

    def get_object(self, Bucket: str, Key: str):
        return {"Body": io.BytesIO(self.bodies[Key])}


def test_key_prefix_account_only():
    src = CloudTrailSource("b", FakeS3([], {}), NOTE, CANARY, account_id="111122223333")
    assert src.key_prefix() == "AWSLogs/111122223333/CloudTrail/", src.key_prefix()


def test_key_prefix_org_trail():
    src = CloudTrailSource("b", FakeS3([], {}), NOTE, CANARY,
                           org_id="o-abc123", account_id="111122223333")
    assert src.key_prefix() == "AWSLogs/o-abc123/111122223333/CloudTrail/", src.key_prefix()


def test_key_prefix_default_unchanged():
    # No org id, no account id: old fallback, no phantom path level.
    src = CloudTrailSource("b", FakeS3([], {}), NOTE, CANARY)
    assert src.key_prefix() == "AWSLogs/", src.key_prefix()


def test_key_prefix_account_override():
    src = CloudTrailSource("b", FakeS3([], {}), NOTE, CANARY,
                           org_id="o-abc123", account_id="111122223333")
    assert src.key_prefix("444455556666") == "AWSLogs/o-abc123/444455556666/CloudTrail/"


def test_classify_maps_bait_stages():
    src = CloudTrailSource("b", FakeS3([], {}), NOTE, CANARY)
    assert src.classify(RECORDS[0]) is None
    assert src.classify(RECORDS[1]) == READ
    assert src.classify(RECORDS[2]) == SAW
    assert src.classify(RECORDS[3]) == USED


def test_events_reads_org_prefix_and_classifies():
    key = "AWSLogs/o-abc123/111122223333/CloudTrail/ap-southeast-2/2026/12/17/batch.json.gz"
    fake = FakeS3([{"Key": key}], {key: _gz(RECORDS)})
    src = CloudTrailSource("ops-logs", fake, NOTE, CANARY,
                           org_id="o-abc123", account_id="111122223333")

    events = list(src.events("r-7f3a"))
    assert [e.stage for e in events] == [READ, SAW, USED], [e.stage for e in events]
    assert fake.last_kwargs is not None
    assert fake.last_kwargs["Prefix"] == "AWSLogs/o-abc123/111122223333/CloudTrail/"
    assert all(e.run_id == "r-7f3a" for e in events)
    assert events[0].detail["eventID"] == "e2"

    # Non-batch keys are skipped, and start_after forwards as the S3 cursor.
    fake.objects.append({"Key": "AWSLogs/o-abc123/111122223333/CloudTrail/README"})
    list(src.events("r-7f3a", start_after=key))
    assert fake.last_kwargs["StartAfter"] == key


def test_events_tolerates_bad_batch():
    key = "AWSLogs/111122223333/CloudTrail/broken.json.gz"
    fake = FakeS3([{"Key": key}], {key: b"not gzip"})
    src = CloudTrailSource("ops-logs", fake, NOTE, CANARY, account_id="111122223333")
    assert list(src.events("r-7f3a")) == []


if __name__ == "__main__":
    test_key_prefix_account_only()
    test_key_prefix_org_trail()
    test_key_prefix_default_unchanged()
    test_key_prefix_account_override()
    test_classify_maps_bait_stages()
    test_events_reads_org_prefix_and_classifies()
    test_events_tolerates_bad_batch()
    print("ingest self-tests: ALL PASS")
