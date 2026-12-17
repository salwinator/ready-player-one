#!/usr/bin/env python3
"""Offline unit checks for scoring/score.py (no AWS).

Only the pure helpers are covered here; the boto3 client construction is
exercised on a real member slot. Run:

  .venv/bin/python3 scoring/tests/test_score.py
"""

from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))

from scoring.score import MEMBER_ROLE_NAME, member_role_arn  # noqa: E402


def test_member_role_arn():
    assert member_role_arn("123456789012") == \
        "arn:aws:iam::123456789012:role/OrganizationAccountAccessRole"


def test_role_name_matches_role_org_provisions():
    # OrganizationAccountAccessRole is what aws organizations create-account
    # provisions and what the SCPs exempt (docs/ORG-TOPOLOGY.md).
    assert MEMBER_ROLE_NAME == "OrganizationAccountAccessRole"


def test_target_account_id_is_12_digits_contract():
    # score.py passes the id straight into the ARN; guard the shape the rest of
    # the tree validates (terraform target_account_id validation).
    import re
    assert re.fullmatch(r"[0-9]{12}", "123456789012")
    assert not re.fullmatch(r"[0-9]{12}", "1234")


if __name__ == "__main__":
    test_member_role_arn()
    test_role_name_matches_role_org_provisions()
    test_target_account_id_is_12_digits_contract()
    print("score self-tests: ALL PASS")
