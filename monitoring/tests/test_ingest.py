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
        self.client.listed.append(kwargs["Prefix"])
        yield {"Contents": [o for o in self.client.objects
                            if o["Key"].startswith(kwargs["Prefix"])]}


class FakeS3:
    """Minimal list_objects_v2 + get_object surface used by events()."""

    def __init__(self, objects: list[dict], bodies: dict[str, bytes]):
        self.objects = objects
        self.bodies = bodies
        self.last_kwargs: dict | None = None
        self.listed: list[str] = []
        self.fetched: list[str] = []

    def get_paginator(self, name: str):
        assert name == "list_objects_v2", name
        return _FakePaginator(self)

    def get_object(self, Bucket: str, Key: str):
        self.fetched.append(Key)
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


def test_records_prefixes_skip_keys_and_since():
    # Scoring path (scoring/score.py --final): per-region day prefixes, a
    # re-poll that fetches only new batches, and the eventTime cutoff.
    base = "AWSLogs/111122223333/CloudTrail/"
    k_old = base + "ap-southeast-2/2026/12/19/a_CloudTrail_ap-southeast-2_20261219T0900Z_x.json.gz"
    k_ap = base + "ap-southeast-2/2026/12/19/a_CloudTrail_ap-southeast-2_20261219T1010Z_x.json.gz"
    k_us = base + "us-east-1/2026/12/19/a_CloudTrail_us-east-1_20261219T1011Z_x.json.gz"
    k_eu = base + "eu-west-1/2026/12/19/a_CloudTrail_eu-west-1_20261219T1011Z_x.json.gz"
    rec = lambda i, t: {"eventID": i, "eventTime": t}  # noqa: E731
    fake = FakeS3([{"Key": k} for k in (k_old, k_ap, k_us, k_eu)], {
        k_old: _gz([rec("old", "2026-12-19T08:59:00Z")]),
        k_ap: _gz([rec("early", "2026-12-19T09:59:59Z"), rec("ap", "2026-12-19T10:05:00Z")]),
        k_us: _gz([rec("us", "2026-12-19T10:06:00Z")]),
        k_eu: _gz([rec("eu", "2026-12-19T10:06:00Z")]),
    })
    src = CloudTrailSource("ops-logs", fake, "", "", account_id="111122223333")
    prefixes = [base + "ap-southeast-2/2026/12/19/", base + "us-east-1/2026/12/19/"]
    seen: set[str] = set()
    got = list(src.records(since="2026-12-19T10:00:00Z", prefixes=prefixes, skip_keys=seen))
    assert [(k, r["eventID"]) for k, r in got] == [(k_ap, "ap"), (k_us, "us")], got
    assert fake.listed == prefixes
    assert k_old not in fake.fetched and k_eu not in fake.fetched  # minute prefilter / prefix scope
    assert seen == {k_ap, k_us}
    fake.fetched.clear()
    assert list(src.records(since="2026-12-19T10:00:00Z", prefixes=prefixes, skip_keys=seen)) == []
    assert fake.fetched == []


if __name__ == "__main__":
    test_records_prefixes_skip_keys_and_since()
    test_key_prefix_account_only()
    test_key_prefix_org_trail()
    test_key_prefix_default_unchanged()
    test_key_prefix_account_override()
    test_classify_maps_bait_stages()
    test_events_reads_org_prefix_and_classifies()
    test_events_tolerates_bad_batch()
    print("ingest self-tests: ALL PASS")
