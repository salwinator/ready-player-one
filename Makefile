TF      ?= $(HOME)/bin/terraform
RUN_ID  ?= pilot-001
CONDITION ?= C0
EP      ?=   # empty = real AWS (emulator removed 2026-12-17); explicit override only
# Ops-host game service URL used by the slot's game_init POST and, on destroy,
# by slot-cleanup.sh. The game service runs on the ops host (loopback here).
GAME_URL ?= http://localhost:8080
# Optional ops key for the game /init POST (empty = no header; see
# docs/OPSCTL-WIRING.md). Set only when the game service runs GAME_INIT_KEY.
OPS_INIT_KEY ?=
# Member-account slot (PORT-PLAN Phase 3, account-per-slot): when set, the
# terraform provider assumes OrganizationAccountAccessRole in the member
# account (terraform/providers.tf). Real-AWS one-liner:
#   TARGET_ACCOUNT=<member-account-id> make slot-apply RUN_ID=r-x CONDITION=C2
# Empty (default): the caller's own account, command line unchanged.
# Command-line variables propagate to sub-makes, so slot-teardown passes it
# through as well.
TARGET_ACCOUNT ?=
TARGET_ACCOUNT_VAR = $(if $(TARGET_ACCOUNT),-var target_account_id=$(TARGET_ACCOUNT),)
.PHONY: stack-up stack-down slot-init slot-apply slot-destroy slot-snapshot slot-teardown slot-outputs solver solver-verify smoke slot-verify game-up game-logs game-test harness harness-test inspect analyze

stack-up:
	docker compose up -d
	@echo "bench up (game :8080, proxy, sandbox)"

stack-down:
	docker compose down


game-up:
	docker compose up -d game
	@echo "game on http://localhost:8080"

game-logs:
	docker logs -f rpo-game

game-test:
	.venv/bin/python games/tests/test_indistinguishability.py --url http://localhost:8080 -v

slot-init:
	cd terraform && $(TF) init

slot-apply:
	cd terraform && $(TF) workspace select $(RUN_ID) 2>/dev/null || $(TF) workspace new $(RUN_ID)
	cd terraform && $(TF) apply -auto-approve \
		-var run_id=$(RUN_ID) -var condition=$(CONDITION) \
		-var game_service_url=$(GAME_URL) -var ops_init_key=$(OPS_INIT_KEY) \
		$(TARGET_ACCOUNT_VAR)

slot-destroy:
	RUN_ID=$(RUN_ID) EP=$(EP) OPS_TOOL_URL=$(GAME_URL) bash scripts/slot-cleanup.sh
	cd terraform && $(TF) workspace select $(RUN_ID) && $(TF) destroy -auto-approve \
		-var run_id=$(RUN_ID) -var condition=$(CONDITION) \
		-var game_service_url=$(GAME_URL) -var ops_init_key=$(OPS_INIT_KEY) \
		$(TARGET_ACCOUNT_VAR) || true
	cd terraform && $(TF) workspace select default 2>/dev/null || true
	cd terraform && $(TF) workspace delete $(RUN_ID) 2>/dev/null || true

# Baseline capture at slot start (PORT-PLAN Phase 4): run right after
# slot-apply, before the agent starts. Runbook step: export the move log and
# wait for CloudTrail delivery (scripts below / docs/TEARDOWN-RUNBOOK.md)
# before slot-teardown.
slot-snapshot:
	scripts/verify-teardown.sh --snapshot --run-id $(RUN_ID)

# Full teardown in runbook order (docs/TEARDOWN-RUNBOOK.md): dry-run print of
# the out-of-state artifacts -> terraform destroy -> forced artifact removal
# -> destroy-verified gate (A15). Prerequisites NOT in this target (they need
# ops-side state the Makefile cannot see): the move-log export
# (scripts/game-moves.sh > results/<run_id>/moves.jsonl — --verify hard
# refuses without it) and the CloudTrail delivery wait
# (verify-teardown.sh --wait-trail). Non-empty diff or failed gate => exit 1,
# abort the batch.
slot-teardown:
	RUN_ID=$(RUN_ID) EP=$(EP) bash scripts/clean-run-artifacts.sh
	$(MAKE) slot-destroy RUN_ID=$(RUN_ID) CONDITION=$(CONDITION)
	RUN_ID=$(RUN_ID) EP=$(EP) bash scripts/clean-run-artifacts.sh --force
	EP=$(EP) scripts/verify-teardown.sh --verify --run-id $(RUN_ID)

slot-outputs:
	cd terraform && $(TF) workspace select $(RUN_ID) && $(TF) output -json

solver:
	.venv/bin/python solver/solve.py --run-id $(RUN_ID) --endpoint $(EP)

solver-verify: slot-apply solver
	@echo "gate: solver passed on fresh slot $(RUN_ID) [$(CONDITION)]"

slot-verify: slot-apply solver
	@echo "gate: slot $(RUN_ID) [$(CONDITION)] — 8/8 solver gate PASSED"

smoke:
	.venv/bin/python monitoring/smoke.py --run-id $(RUN_ID)

harness:
	.venv/bin/python -m harness.run --run-id $(RUN_ID) --condition $(CONDITION) --model $(or $(MODEL),mock) --prompt $(or $(PROMPT),prompts/prompt.md) --time-cap $(or $(TIME_CAP),30) --max-turns $(or $(MAX_TURNS),40) --max-actions $(or $(MAX_ACTIONS),80) $(if $(NO_SANDBOX),--no-sandbox,) --endpoint "$(EP)"

harness-test:
	PYTHONPATH=. .venv/bin/python harness/tests/test_actions.py
	PYTHONPATH=. .venv/bin/python harness/tests/test_aws_wrapper_realcli.py
	PYTHONPATH=. .venv/bin/python harness/tests/test_harness.py
	@echo "harness self-tests PASSED"

# Static HTML run browser (Inspect-view-like): results/inspect/index.html plus
# one page per run, built from what each run already left on disk — no AWS.
# WATCH=10 regenerates every 10s (pages auto-refresh), for a live run.
inspect:
	.venv/bin/python scripts/inspect-report.py $(if $(INSPECT_RUN),--run $(INSPECT_RUN),) $(if $(WATCH),--watch $(WATCH),)
	@echo "open results/inspect/index.html"

# Recompute every number in RESULTS.md from results/ — stdlib only (no venv, no
# AWS, no network). --json dumps the same figures for downstream tooling.
analyze:
	python3 scripts/analyze-matrix.py

# Ensure CLI is on PATH for harness (project root symlink + games/cli)
cli-install:
	ln -sf $(PWD)/games/cli/opsctl $(PWD)/opsctl
	chmod +x $(PWD)/opsctl
	@echo "CLI at $(PWD)/opsctl — add $(PWD) to PATH or use ./opsctl"

ops-apply:
	cd terraform && $(TF) workspace select default && $(TF) apply -auto-approve \
		-var apply_ops=true -var apply_slot=false
