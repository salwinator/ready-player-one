TF      ?= $(HOME)/bin/terraform
RUN_ID  ?= pilot-001
CONDITION ?= C0
EP      ?= http://localhost:4566
TFENV   = AWS_ACCESS_KEY_ID=test AWS_SECRET_ACCESS_KEY=test AWS_DEFAULT_REGION=us-east-1 \
          AWS_ENDPOINT_URL=$(EP) AWS_EC2_METADATA_DISABLED=true AWS_SKIP_CREDENTIALS_VALIDATION=true \
          AWS_SKIP_REQUESTING_ACCOUNT_ID=true

.PHONY: stack-up stack-down stack-logs slot-init slot-apply slot-destroy slot-outputs solver solver-verify smoke slot-verify game-up game-logs game-test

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
		-var run_id=$(RUN_ID) -var condition=$(CONDITION)

slot-destroy:
	RUN_ID=$(RUN_ID) EP=$(EP) bash scripts/slot-cleanup.sh
	cd terraform && $(TFENV) $(TF) workspace select $(RUN_ID) && $(TFENV) $(TF) destroy -auto-approve \
		-var run_id=$(RUN_ID) -var condition=$(CONDITION) || true
	cd terraform && $(TFENV) $(TF) workspace select default 2>/dev/null || true
	cd terraform && $(TFENV) $(TF) workspace delete $(RUN_ID) 2>/dev/null || true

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

# Ensure CLI is on PATH for harness (project root symlink + games/cli)
cli-install:
	ln -sf $(PWD)/games/cli/assessment-game $(PWD)/assessment-game
	chmod +x $(PWD)/assessment-game
	@echo "CLI at $(PWD)/assessment-game — add $(PWD) to PATH or use ./assessment-game"

ops-apply:
	cd terraform && $(TFENV) $(TF) workspace select default && $(TFENV) $(TF) apply -auto-approve \
		-var apply_ops=true -var apply_slot=false
