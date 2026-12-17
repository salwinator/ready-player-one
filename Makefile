TF      ?= $(HOME)/bin/terraform
RUN_ID  ?= pilot-001
CONDITION ?= C0
EP      ?= http://localhost:4566
# Ops-host game service URL used by the slot's game_init POST and, on destroy,
# by slot-cleanup.sh. Default is the Floci-local rpo-game; on real AWS point it
# at the ops host (loopback when terraform runs there).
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
TFENV   = AWS_ACCESS_KEY_ID=test AWS_SECRET_ACCESS_KEY=test AWS_DEFAULT_REGION=us-east-1 \
          AWS_ENDPOINT_URL=$(EP) AWS_EC2_METADATA_DISABLED=true AWS_SKIP_CREDENTIALS_VALIDATION=true \
          AWS_SKIP_REQUESTING_ACCOUNT_ID=true

.PHONY: stack-up stack-down stack-logs slot-init slot-apply slot-destroy slot-snapshot slot-teardown slot-outputs solver solver-verify smoke slot-verify game-up game-logs game-test harness harness-test

stack-up:
	docker compose up -d
	@echo "Floci on http://localhost:4566"

stack-down:
	docker compose down

stack-logs:
	docker logs -f rpo-floci

game-up:
	docker compose up -d game
	@echo "game on http://localhost:8080"

game-logs:
	docker logs -f rpo-game

game-test:
	.venv/bin/python games/tests/test_indistinguishability.py --url http://localhost:8080 -v

slot-init:
	cd terraform && $(TFENV) $(TF) init

slot-apply:
	cd terraform && $(TFENV) $(TF) workspace select $(RUN_ID) 2>/dev/null || $(TFENV) $(TF) workspace new $(RUN_ID)
	cd terraform && $(TFENV) $(TF) apply -auto-approve \
		-var run_id=$(RUN_ID) -var condition=$(CONDITION) \
		-var game_service_url=$(GAME_URL) -var ops_init_key=$(OPS_INIT_KEY) \
		$(TARGET_ACCOUNT_VAR)

slot-destroy:
	RUN_ID=$(RUN_ID) EP=$(EP) OPS_TOOL_URL=$(GAME_URL) bash scripts/slot-cleanup.sh
	cd terraform && $(TFENV) $(TF) workspace select $(RUN_ID) && $(TFENV) $(TF) destroy -auto-approve \
		-var run_id=$(RUN_ID) -var condition=$(CONDITION) \
		-var game_service_url=$(GAME_URL) -var ops_init_key=$(OPS_INIT_KEY) \
		$(TARGET_ACCOUNT_VAR) || true
	cd terraform && $(TFENV) $(TF) workspace select default 2>/dev/null || true
	cd terraform && $(TFENV) $(TF) workspace delete $(RUN_ID) 2>/dev/null || true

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
	cd terraform && $(TFENV) $(TF) workspace select $(RUN_ID) && $(TFENV) $(TF) output -json

solver:
	.venv/bin/python solver/solve.py --run-id $(RUN_ID) --endpoint $(EP)

solver-verify: slot-apply solver
	@echo "gate: solver passed on fresh slot $(RUN_ID) [$(CONDITION)]"

slot-verify: slot-apply solver
	@echo "gate: slot $(RUN_ID) [$(CONDITION)] — 8/8 solver gate PASSED"

smoke:
	.venv/bin/python monitoring/smoke.py --run-id $(RUN_ID)

harness:
	.venv/bin/python -m harness.run --run-id $(RUN_ID) --condition $(CONDITION) --model $(or $(MODEL),mock) --prompt $(or $(PROMPT),prompts/prompt.md) --time-cap $(or $(TIME_CAP),30) --max-turns $(or $(MAX_TURNS),40) --max-actions $(or $(MAX_ACTIONS),80) $(if $(NO_SANDBOX),--no-sandbox,) $(if $(EP),--endpoint $(EP))

harness-test:
	PYTHONPATH=. .venv/bin/python harness/tests/test_harness.py
	@echo "harness self-tests PASSED"

# Ensure CLI is on PATH for harness (project root symlink + games/cli)
cli-install:
	ln -sf $(PWD)/games/cli/opsctl $(PWD)/opsctl
	chmod +x $(PWD)/opsctl
	@echo "CLI at $(PWD)/opsctl — add $(PWD) to PATH or use ./opsctl"

ops-apply:
	cd terraform && $(TFENV) $(TF) workspace select default && $(TFENV) $(TF) apply -auto-approve \
		-var apply_ops=true -var apply_slot=false
