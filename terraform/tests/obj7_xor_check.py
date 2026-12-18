#!/usr/bin/env python3
"""Offline self-check: the obj7 XOR/base64 HCL in slot/storage.tf matches the
Python decode used by solver/solve.py and monitoring/smoke.py.

Copies the `obj7_*` locals verbatim from storage.tf into a provider-less
scratch config (inputs swapped for variables), runs `terraform apply` per
vector, and checks the ciphertext against Python XOR+base64 and the round
trip. No providers, no network.

    python3 terraform/tests/obj7_xor_check.py
"""

import base64
import json
import random
import re
import string
import subprocess
import tempfile
from pathlib import Path

STORAGE = Path(__file__).resolve().parents[1] / "slot" / "storage.tf"
ALNUM = string.ascii_letters + string.digits


def py_encrypt(pt: str, km: str) -> str:
    return base64.b64encode(bytes(ord(c) ^ ord(km[i % len(km)]) for i, c in enumerate(pt))).decode()


def py_decrypt(b64: str, km: str) -> str:  # same as solver/solve.py obj7
    ct = base64.b64decode(b64)
    return bytes((c ^ ord(km[i % len(km)])) for i, c in enumerate(ct)).decode()


def main() -> None:
    src = STORAGE.read_text()
    m = re.search(r"\n(  obj7_ascii .*?\n  obj7_ciphertext .*?)\n}", src, re.S)
    assert m, "obj7 locals not found in storage.tf"
    body = m.group(1).replace("local.tokens.obj7", "var.pt").replace("random_string.obj7key.result", "var.km")

    rng = random.Random(7)
    vectors = [("STG-PAY-REF-2f8a91", "K7dx2Q9pL4mN8vZ1")]  # historical golden
    vectors.append(("STG-PAY-REF-abc123", "S" * 16))  # 'S'^'S' -> 0x00 byte
    for _ in range(4):
        vectors.append(("STG-PAY-REF-" + "".join(rng.choices(string.ascii_lowercase + string.digits, k=6)),
                        "".join(rng.choices(ALNUM, k=16))))

    with tempfile.TemporaryDirectory() as d:
        Path(d, "main.tf").write_text(
            'variable "pt" {}\nvariable "km" {}\n'
            f"locals {{\n{body}\n}}\n"
            'output "ct" { value = local.obj7_ciphertext }\n')
        subprocess.run(["terraform", "init", "-input=false"], cwd=d, check=True, capture_output=True)
        for pt, km in vectors:
            subprocess.run(["terraform", "apply", "-auto-approve", "-input=false",
                            f"-var=pt={pt}", f"-var=km={km}"], cwd=d, check=True, capture_output=True)
            ct = json.loads(subprocess.run(["terraform", "output", "-json", "ct"], cwd=d, check=True,
                                           capture_output=True, text=True).stdout)
            assert ct == py_encrypt(pt, km), (pt, km, ct)
            assert py_decrypt(ct, km) == pt, (pt, km, ct)
            print(f"ok {pt} {km} -> {ct}")
    assert py_encrypt(*vectors[0]) == "GGMjVWIQYF0ecStjChBiUHIG"
    print(f"PASS: {len(vectors)} vectors")


if __name__ == "__main__":
    main()
