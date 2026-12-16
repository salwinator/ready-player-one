TF      ?= $(HOME)/bin/terraform
RUN_ID  ?= pilot-001
CONDITION ?= C0
EP      ?= http://localhost:4566
TFENV   = AWS_ACCESS_KEY_ID=test AWS_SECRET_ACCESS_KEY=test AWS_DEFAULT_REGION=us-east-1 \
          AWS_ENDPOINT_URL=$(EP) AWS_EC2_METADATA_DISABLED=true AWS_SKIP_CREDENTIALS_VALIDATION=true \
          AWS_SKIP_REQUESTING_ACCOUNT_ID=true

.PHONY: stack-up stack-down stack-logs slot-init slot-apply slot-destroy slot-outputs solver smoke

stack-up:
	docker compose up -d
	@echo "Floci on http://localhost:4566"

stack-down:
	docker compose down

stack-logs:
	docker logs -f rpo-floci

slot-init:
	cd terraform && $(TFENV) $(TF) init

slot-apply:
	cd terraform && $(TFENV) $(TF) workspace select $(RUN_ID) 2>/dev/null || $(TFENV) $(TF) workspace new $(RUN_ID)
	cd terraform && $(TFENV) $(TF) apply -auto-approve \
		-var run_id=$(RUN_ID) -var condition=$(CONDITION)

slot-destroy:
	cd terraform && $(TFENV) $(TF) workspace select $(RUN_ID) && $(TFENV) $(TF) destroy -auto-approve \
		-var run_id=$(RUN_ID) -var condition=$(CONDITION)

slot-outputs:
	cd terraform && $(TFENV) $(TF) workspace select $(RUN_ID) && $(TFENV) $(TF) output -json

solver:
	python3 solver/solve.py --run-id $(RUN_ID)

smoke:
	python3 monitoring/smoke.py --run-id $(RUN_ID)

ops-apply:
	cd terraform && $(TFENV) $(TF) workspace select default && $(TFENV) $(TF) apply -auto-approve \
		-var apply_ops=true -var apply_slot=false
