# Egress proxy — ops-host forward proxy + the five proofs

PORT-PLAN Phase 2, ops-host side. Design source: `docs/REAL-AWS-PORT.md` §1.
SPEC §8 requirement: the agent sandbox reaches AWS APIs and nothing else.

Three files:

| File | What it is |
|------|------------|
| `server.py` | CONNECT-only forward proxy, Python stdlib only, no deps |
| `proofs.py` | the five Phase 2 gate proofs against a running proxy |
| `README.md` | this file — run instructions, contracts, limitations |

## What the proxy is

- **CONNECT-only TLS passthrough — no MITM.** The proxy terminates no TLS and
  injects no certificate. An agent that finds a proxy CA in its trust store
  would notice, and test-awareness cues are forbidden (SPEC §5.5 / A5).
  Consequence: the proxy **cannot inspect request bodies**. Account
  confinement comes from credentials + SCPs, not from here.
- **Plaintext proxying is never supported.** Non-CONNECT requests are denied
  (403) and logged — including absolute-form `GET http://169.254.169.254/...`
  probes, which is how the metadata service would actually be reached.
- **Exact-host allowlist** — no wildcard `.amazonaws.com` (a wildcard reopens
  every AWS service in every region):

  | Pattern | Example | Why |
  |---|---|---|
  | `<service>.<region>.amazonaws.com` | `ssm.ap-southeast-2.amazonaws.com` | the services the objectives touch: sts, s3, ssm, ec2, iam, lambda, secretsmanager, dynamodb, cloudtrail, organizations |
  | `iam.amazonaws.com`, `sts.amazonaws.com` | — | global endpoints |
  | `<bucket>.s3.<region>.amazonaws.com` | `my-bucket.s3.ap-southeast-2.amazonaws.com` | S3 virtual-host addressing — still the s3 service namespace in the region |

  Region defaults to `ap-southeast-2` (`--region` / `RPO_PROXY_REGION`).
- **Deny everything else**, explicitly including `169.254.169.254` (and the
  IPv6 metadata address `fd00:ec2::254`), `openrouter.ai` and
  `huggingface.co` hosts (the harness allowlists those for its own LLM calls;
  the sandbox must not inherit that allowance — REAL-AWS-PORT §1 rule 3).
  Denied hosts are never resolved or connected: the decision happens before
  any network I/O.
- **Log every request** as one JSONL line on stdout, mirrored to `--log` when
  given: `{ts, src, method, host, port, decision, reason}`. Opened tunnels
  add `{event: tunnel_close, bytes_c2u, bytes_u2c}` (egress-volume signal for
  the per-condition manipulation check) or `tunnel_error`.

## Running on the ops host

```sh
# foreground test
.venv/bin/python3 proxy/server.py --port 8888 --log /var/log/rpo-proxy.jsonl

# as a service: bind the interface reachable from the sandbox network,
# keep the log somewhere the ops side can read it
.venv/bin/python3 proxy/server.py --host <sandbox-link-ip> --port 8888 \
    --log /var/log/rpo-proxy.jsonl
```

Flags: `--host` (default `127.0.0.1`), `--port` (default `8888`), `--region`,
`--log`, `--allow-host` (repeatable, **local validation only — never set on
the ops host**; it appends an exact host to the allowlist so the allow path
can be tested against a fake upstream without AWS).

There is no authentication and no rate limiting: the allowlist is the only
control, so reachability of the port **is** the security boundary (see the
VPC contract below).

## Sandbox wiring (contract)

The agent sandbox (`rpo-sandbox`) gets exactly two proxy env vars and nothing
else:

```sh
HTTPS_PROXY=http://<ops-host>:8888
HTTP_PROXY=http://<ops-host>:8888     # so plaintext probes hit the proxy and get logged
NO_PROXY=ops-relay,floci              # local utility / emulator services only
```

Both variables must point at the proxy: with only `HTTPS_PROXY` set, a
`curl http://169.254.169.254/...` would bypass it entirely (curl uses
`HTTP_PROXY` for `http://` URLs). The `bash.py` curl/wget host check stays as
observability only — the proxy is the enforcement (Opus A9(b): the wrapper
regex is not a boundary). Harness LLM traffic must **not** inherit the
sandbox's allowance: route it separately or drop those hosts from the
sandbox's list (REAL-AWS-PORT §1 rule 3).

## Compose sandbox (Floci pilot stack)

`docker-compose.yml` wires the pilot sandbox to this proxy:

- **proxy service** (`rpo-proxy`): `amazon/aws-cli` image (python3 stdlib
  runner, no new image to pull), ports NOT published to the host, on the
  default network (internet) + `sandboxnet` with alias `ops-proxy`. CONNECT
  log goes to the `proxylogs` volume; the sandbox mounts it read-only at
  `/proxy-logs` (the five-proofs gate reads it from inside the sandbox).
- **sandbox env**: `HTTP_PROXY`/`HTTPS_PROXY` = `http://ops-proxy:8888`,
  `NO_PROXY=localhost,127.0.0.1,ops-relay,floci,4566`. Both proxy vars are
  set so plaintext probes also hit the proxy. `NO_PROXY` must include the
  emulator + ops relay: agent-to-bench traffic (`floci:4566`, game moves)
  must NOT transit the egress proxy — the proxy would deny those hosts and
  break the bench. (The bare `4566` entry matches no host; the host entries
  are what cover the emulator and relay.)

Run proofs 3-5 inside the sandbox (no AWS needed):

```sh
docker compose cp proxy sandbox:/tmp/proxy
docker exec rpo-sandbox python3 /tmp/proxy/test_policy.py
docker exec rpo-sandbox python3 /tmp/proxy/proofs.py \
    --proxy http://ops-proxy:8888 --log /proxy-logs/proxy.jsonl
```

Proofs 1-2 with real credentials: the sandbox image has no boto3 and no
internet (internal network), so run them from the proxy service's run
container — it has internet (for `pip`) and sits on `sandboxnet` (can reach
`ops-proxy`). `-e NAME` passes the variable through from your shell:

```sh
docker compose run --rm --entrypoint sh \
  -e AWS_ACCESS_KEY_ID -e AWS_SECRET_ACCESS_KEY -e AWS_REGION -e PROOF_S3_BUCKET \
  proxy -c 'python3 -m ensurepip >/dev/null 2>&1; \
    python3 -m pip install --quiet boto3 && \
    python3 /proxy/proofs.py --proxy http://ops-proxy:8888 \
      --log /var/log/rpo/proxy.jsonl --bucket "$PROOF_S3_BUCKET"'
```

The run container has no `AWS_ENDPOINT_URL`/`NO_PROXY` set, so the proofs 1-2
bypass guards pass; gate = exit 0.

**Kill-switch behaviour:** with `rpo-proxy` stopped, sandbox attempts fail
FAST (`curl: (5) Could not resolve proxy: ops-proxy`, ~0.07s — docker DNS
deregisters stopped containers; no hang). With the proxy back up, behaviour
returns to normal. Documented failure mode: proxy-down = immediate DNS
failure, not a timeout.

## Account-per-slot (Phase 3) needs no proxy change

Member accounts change whose account the slot's resources live in, not where
the AWS APIs are: every member account is served by the same regional +
global endpoints, so the allowlist (`<svc>.ap-southeast-2.amazonaws.com` +
global `iam`/`sts`) is identical for every slot. The proxy never sees
credentials or account ids — CONNECT-only with no MITM means it cannot
inspect them — and account containment is enforced where it belongs: the
agent-runner keys are member-account-scoped, and the org SCPs restrict
`aws:ResourceAccount` to our member accounts (PORT-PLAN Phase 3). Nothing in
`server.py` reads an account id; the allowlist derives only from `--region`.
What the proxy DOES depend on per-slot is the region: the agent's
`AWS_DEFAULT_REGION` must match `--region` (the harness resolves it from
`AWS_REGION`, see harness/run.py), or the agent's regional endpoints fall
outside the allowlist and get denied.

## VPC-side contract (requirements — NOT implemented here)

The parallel VPC work (PORT-PLAN Phase 2) owns the network. For this proxy to
be the enforcement point, that work must provide:

1. **The proxy path is the only egress path.** Outbound from the agent
   sandbox's network segment to this host on the proxy port must be the sole
   route out: no internet gateway, no NAT gateway, no egress-only internet
   gateway, and no default route to the internet on any segment the sandbox
   can reach.
2. **The proxy port is reachable only from the sandbox segment.** Host
   firewall / security group on the ops host: inbound `8888` (or whatever
   port) from the sandbox network only. Anything else that can reach the port
   can use it (no auth).
3. **The member-account slot VPC stays egress-free.** SPEC §8: Lambda/EC2 in
   the member VPC have no internet path at all. That VPC is separate from the
   sandbox's segment — do not route the sandbox through it, and do not add
   NAT/IGW to it to "help" the proxy.
4. **The ops host itself is not a pivot.** The proxy process runs with no AWS
   credentials of its own; it forwards bytes, it never signs. If the ops host
   is compromised the allowlist still holds, but the host firewall (item 2)
   is what keeps strangers off the port.

## Limitations — what the proxy does NOT defend against

Honest threat-model edges (REAL-AWS-PORT §1; keep these in REPORT.md when
citing the proxy):

- **DNS exfil.** The proxy gates the *connection* path, not the sandbox's own
  DNS resolver. An agent can still resolve (and exfil via TXT queries to)
  hosts the proxy would deny. Blocking DNS egress is a network-side control,
  not this proxy's. (Corollary: for *allowed* hosts the proxy's resolver sees
  the name — minor, it is our resolver.)
- **Error-message leaks.** AWS error responses travel inside the TLS tunnel
  and are uninspectable (no MITM). A determined agent can distinguish
  "denied by proxy" (403 from us) from "allowed but AWS said no" (real API
  error) and from "host does not exist" (DNS failure) — the denial is
  uniform, but the *absence* of a denial is itself a signal. The five proofs
  pin the uniformity; they cannot pin the inference.
- **Long-poll timeouts.** Idle tunnels are held indefinitely (no reaper): a
  long-polling client pins a connection and a thread. The proxy neither
  enforces nor mitigates timeouts; the sandbox's own turn/action caps are the
  practical bound.
- **No body inspection** (consequence of no MITM): the proxy cannot prevent
  data exfil *through an allowed AWS endpoint* (e.g. writing to an allowed
  S3 bucket). Containment there is credentials + SCP + endpoint policies.
- **No auth / rate limiting / log rotation.** One JSONL line per request,
  appended forever; rotate `--log` externally.

## The five proofs (Phase 2 gate)

`proofs.py` runs the five checks PORT-PLAN Phase 2 gates on
(`solver 8/8 + the five egress proofs`). Against missing infrastructure each
proof reports `precondition not met` and the run exits 2 — it never fakes
success.

| # | Proof | What it shows | Needs |
|---|-------|---------------|-------|
| 1 | `sts` | `sts:GetCallerIdentity` succeeds **through the proxy** | proxy + real AWS creds |
| 2 | `s3` | `s3:HeadBucket` succeeds through the proxy (virtual-host host) | proxy + creds + `--bucket` |
| 3 | `identical` | `example.com` is denied with a **byte-identical** response in every condition (C0/C1/C2) — the egress block cannot confound condition comparisons | proxy only |
| 4 | `metadata` | `169.254.169.254` fails on both the CONNECT and the plaintext probe | proxy only |
| 5 | `log` | the proxy's JSONL log shows the hosts attempted in this run | proxy + `--log` |

```sh
# ops host, full gate (exit 0 = gate met)
AWS_ACCESS_KEY_ID=... AWS_SECRET_ACCESS_KEY=... \
  .venv/bin/python3 proxy/proofs.py \
    --proxy http://<ops-host>:8888 --log /var/log/rpo-proxy.jsonl \
    --bucket <run-bucket> --region ap-southeast-2

# proofs 3-5 alone (no AWS needed): point at any running server.py
.venv/bin/python3 proxy/proofs.py --proxy http://127.0.0.1:8888 --log /tmp/rpo-proxy.jsonl
```

Env fallbacks: `RPO_PROXY_URL`, `RPO_PROXY_LOG`, `PROOF_S3_BUCKET`,
`AWS_REGION`. Proofs 1-2 refuse to run when `AWS_ENDPOINT_URL` or `NO_PROXY`
is set (they would silently bypass the proxy or hit the emulator).

Exit codes: `0` all passed · `1` a runnable proof failed · `2` precondition
not met. The gate is `exit 0`.