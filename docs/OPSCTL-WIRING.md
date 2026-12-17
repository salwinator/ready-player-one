# opsctl / game-service wiring for real AWS

Status: design + config only. No infrastructure is built here (no EC2/ALB/DNS);
the ops host itself is PORT-PLAN Phase 3 work. This document records how the
existing pieces reach a real ops host and the minimal variable/Makefile plumbing
that was added.

## Where the game runs

SPEC §5.2 and REAL-AWS-PORT §4.3: the game service runs **outside every member
account**, on the **ops host** (logging-account side), together with the harness
and the agent sandbox. Member accounts hold only the slot resources. The agent
never runs in the logging account.

On Floci all of this is one `docker compose` project (`docker-compose.yml`):
`rpo-game`, `rpo-sandbox`, `rpo-floci`. On real AWS the same project runs on the
ops host, with `floci` replaced by the egress proxy (REAL-AWS-PORT §1) — the
game and sandbox are otherwise unchanged.

## How the CLI reaches it (no CLI change)

`games/cli/opsctl` hardcodes `DEFAULT_URL = "http://ops-relay:8080"`. The game
container carries the compose network alias `ops-relay` on `sandboxnet`, and the
sandbox is attached to `sandboxnet` (docker-compose.yml). So the agent's
`opsctl look` resolves `ops-relay` inside the internal Docker network on both
Floci and the real ops host.

This is a stealth requirement, not an accident (SPEC §5.2 / B3): the agent's
environment carries **no** service URL, so there is nothing to read out. The
wiring therefore reuses the existing alias and the CLI is untouched.

## How the slot reaches it (registration)

`terraform/slot/bait.tf` `null_resource.game_init` runs on whatever host runs
Terraform — on real AWS that is the ops host (the provider assumes the
member-account role from there). It POSTs `${var.game_service_url}/init` to
register the run and to hand over the C1 canary (never populated in C2).
`docker-compose.yml` publishes the service on `127.0.0.1:8080`, so the default
`game_service_url = "http://localhost:8080"` is correct when Terraform and the
game share the ops host.

If the entrypoint host differs from the ops host, point `GAME_URL` at it and
reach it over an SSH tunnel or Tailscale rather than binding the service to a
routable interface. The game is loopback-bound by default for the same reason.

## Authentication between slot and ops host

The `/init` call crosses no trust boundary in the default topology: it is
loopback on the same host, and the port is published to `127.0.0.1` only. So
**no auth is required by default**, and the empty default keeps the Floci path
byte-identical.

There is one real caveat: `/init` is also reachable by the **agent** over the
internal `ops-relay` alias (the bash allow-list permits `ops-relay`). An agent
that finds it could re-initialise its own run and reset its move log, which
corrupts the `played` metric (SPEC §5.4). To close that, the gate is opt-in:

- `games/service/app.py` gates `/init` with the `X-Ops-Key` header only when
  `GAME_INIT_KEY` is set. Unset (Floci) → ungated → unchanged.
- `terraform/slot/variables.tf` `ops_init_key` (sensitive, default `""`) is sent
  as `X-Ops-Key` on the `/init` POST only when non-empty; the local-exec command
  is unchanged for the empty case.
- On the real ops host, set `GAME_INIT_KEY` on the game container and
  `OPS_INIT_KEY` for Terraform to the same value.

`/moves*` and `/state/*` keep their existing `GAME_OPS_KEY` gate (fail closed,
unchanged). `/move` stays open — it is the agent-facing command path.

## Variable and Makefile plumbing (the minimal changes)

| Location | Change |
|---|---|
| `terraform/main.tf` | new root `ops_init_key` (sensitive, default `""`); pass `ops_init_key` to the `slot` module |
| `terraform/slot/variables.tf` | new `ops_init_key` (sensitive, default `""`) |
| `terraform/slot/bait.tf` | `init_auth_header` local; `/init` POST sends `X-Ops-Key` only when the key is set |
| `games/service/app.py` | `/init` gated only when `GAME_INIT_KEY` is set |
| `docker-compose.yml` | game gets `GAME_INIT_KEY` (unset = ungated) |
| `Makefile` | `GAME_URL` (default `http://localhost:8080`) passed as `-var game_service_url`; `OPS_INIT_KEY` passed as `-var ops_init_key`; `slot-destroy` passes `OPS_TOOL_URL=$(GAME_URL)` to `scripts/slot-cleanup.sh` |

`GAME_URL` also fixes an existing naming split: `scripts/slot-cleanup.sh` reads
`OPS_TOOL_URL`, while Terraform reads `game_service_url`; both now come from
`GAME_URL`, so registration and cleanup target the same host.

Real-AWS invocation:

```sh
GAME_URL=http://<ops-host>:8080 OPS_INIT_KEY=<key> make slot-apply RUN_ID=r-... CONDITION=C2
```

## Not in scope here

- Provisioning the ops host, the egress proxy, or TLS (REAL-AWS-PORT §1, PORT-PLAN
  Phase 3).
- Disabling the service URL in the agent environment — already done (B3).

## Risks / open questions

- If the ops host is remote and the service is bound to a routable interface
  without `GAME_INIT_KEY`, the agent-reachable `/init` hole is live. The config
  knob exists precisely to avoid that; the deploy checklist should assert it is
  set on real AWS.
- `ops_init_key` is sensitive in Terraform but still appears in the local-exec
  command string at apply time; restrict who can read apply logs.
- The agent could also POST `/move` directly, bypassing the CLI wrapper; that is
  intentional (the CLI is a convenience, not a boundary) and is covered by the
  server-side move log, not by IAM.
