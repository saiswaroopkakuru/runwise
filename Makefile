# Runwise developer and demo tasks. `make` (or `make help`) lists them.

SHELL := /usr/bin/env bash
.SHELLFLAGS := -eu -o pipefail -c
.DEFAULT_GOAL := help

PYTHON        ?= python3
KUBECTL       ?= kubectl
HELM          ?= helm
KIND          ?= kind
CLUSTER       ?= runwise
RUNWISE_IMAGE ?= runwise:dev
FLAKY_IMAGE   ?= flaky-api:dev
DEMO_NS       ?= demo
RUNWISE_NS    ?= runwise
MONITORING_NS ?= monitoring
N             ?= 5

# Fields `make reports` prints for each triage report.
REPORT_JQ := .[] | {alert: .alert_name, status, severity, namespace, created_at, $\
	headline: .summary.headline, probable_cause: .summary.probable_cause, $\
	confidence: .summary.confidence, next_steps: .summary.next_steps, $\
	runbooks: [.runbooks[].id], provider, fallback_used, duration_ms}

# Run chaos.py inside every running flaky-api pod (each replica keeps its own chaos state).
#   $(call chaos,errors rate=0.3)
define chaos
	@pods="$$($(KUBECTL) -n $(DEMO_NS) get pods -l app=flaky-api \
		--field-selector=status.phase=Running -o name)"; \
	if [[ -z "$$pods" ]]; then echo "no running flaky-api pods; run 'make demo-up' first" >&2; exit 1; fi; \
	for pod in $$pods; do \
		printf '%s: ' "$$pod"; \
		$(KUBECTL) -n $(DEMO_NS) exec "$$pod" -c flaky-api -- python chaos.py $(1); \
	done
endef

.PHONY: help install lint test run docker-build \
	demo-up demo-images break-errors break-latency break-oom break-crash fix \
	reports grafana demo-down

##@ Development

help: ## Show this help
	@awk 'BEGIN {FS = ":.*## "; printf "Usage: make \033[36m<target>\033[0m\n"} \
		/^##@/ {printf "\n\033[1m%s\033[0m\n", substr($$0, 5)} \
		/^[a-zA-Z0-9_-]+:.*## / {printf "  \033[36m%-15s\033[0m %s\n", $$1, $$2}' $(MAKEFILE_LIST)

install: ## Install Runwise with dev dependencies (editable)
	$(PYTHON) -m pip install -e ".[dev]"

lint: ## Ruff lint + format check and mypy (strict)
	ruff check .
	ruff format --check .
	mypy

test: ## Run the test suite with coverage
	$(PYTHON) -m pytest --cov=src/runwise --cov-report=term-missing

run: ## Run Runwise locally on :8080 with canned cluster context (no cluster needed)
	RUNWISE_CONTEXT_PROVIDER=static \
	RUNWISE_STATIC_CONTEXT_FILE=examples/static-context.json \
	$(PYTHON) -m runwise

docker-build: ## Build the Runwise container image (runwise:dev)
	docker build -t $(RUNWISE_IMAGE) .

##@ Local demo (kind + kube-prometheus-stack)

demo-up: ## Create the kind cluster and deploy monitoring, Runwise and the flaky-api demo
	$(KIND) create cluster --config deploy/kind/kind-config.yaml --name $(CLUSTER)
	$(HELM) repo add prometheus-community https://prometheus-community.github.io/helm-charts \
		--force-update
	$(HELM) repo update prometheus-community
	$(HELM) upgrade --install kube-prometheus-stack prometheus-community/kube-prometheus-stack \
		-n $(MONITORING_NS) --create-namespace \
		-f deploy/kind/values-kube-prometheus-stack.yaml --wait --timeout 10m
	$(MAKE) demo-images
	$(KUBECTL) apply -f demo/k8s/
	$(KUBECTL) apply -f deploy/prometheus/demo-rules.yaml
	$(KUBECTL) -n $(MONITORING_NS) create configmap runwise-dashboard \
		--from-file=runwise-dashboard.json=deploy/grafana/runwise-dashboard.json \
		--dry-run=client -o yaml | $(KUBECTL) apply -f -
	$(KUBECTL) -n $(MONITORING_NS) label configmap runwise-dashboard grafana_dashboard=1 --overwrite
	$(HELM) upgrade --install runwise deploy/helm/runwise \
		-n $(RUNWISE_NS) --create-namespace \
		-f deploy/kind/values-runwise-demo.yaml --wait --timeout 5m
	$(KUBECTL) -n $(DEMO_NS) rollout status deploy/flaky-api --timeout=120s
	@echo
	@echo "Demo is up. Break something:  make break-errors | break-latency | break-oom | break-crash"
	@echo "Then watch:                   make reports   /   make grafana"

demo-images: ## Build the runwise and flaky-api images and load them into kind
	docker build -t $(RUNWISE_IMAGE) .
	docker build -t $(FLAKY_IMAGE) demo/flaky-api
	$(KIND) load docker-image $(RUNWISE_IMAGE) $(FLAKY_IMAGE) --name $(CLUSTER)

break-errors: ## Make 30% of flaky-api requests fail (HTTPErrorRateHigh, ErrorBudgetBurn)
	$(call chaos,errors rate=0.3)
	@echo "HTTPErrorRateHigh should fire in about 3 minutes."

break-latency: ## Add 800ms to every flaky-api request (HTTPLatencyHigh)
	$(call chaos,latency ms=800)
	@echo "HTTPLatencyHigh should fire in about 6 minutes."

break-oom: ## Leak memory in flaky-api until it is OOMKilled (ContainerOOMKilled)
	$(call chaos,leak mb=16 interval=5)
	@echo "Each pod leaks 16 MiB every 5s and hits its 128Mi limit within a minute."

break-crash: ## Roll out a bad config so new pods crash on start (KubePodCrashLooping)
	$(KUBECTL) -n $(DEMO_NS) annotate deploy/flaky-api --overwrite \
		kubernetes.io/change-cause="release 0.2.0: reads PAYMENTS_API_URL at startup"
	$(KUBECTL) -n $(DEMO_NS) set env deploy/flaky-api FLAKY_CRASH_ON_START=1
	@echo "The new ReplicaSet crash-loops while the old pods keep serving (maxUnavailable: 0)."
	@echo "KubePodCrashLooping fires in a few minutes; 'make fix' rolls back."

fix: ## Undo every break: roll back a bad rollout and reset chaos in all pods
	@if $(KUBECTL) -n $(DEMO_NS) get deploy flaky-api \
		-o jsonpath='{.spec.template.spec.containers[0].env[*].name}' \
		| grep -q FLAKY_CRASH_ON_START; then \
		echo "rolling back the bad rollout"; \
		$(KUBECTL) -n $(DEMO_NS) rollout undo deploy/flaky-api; \
	fi
	$(KUBECTL) -n $(DEMO_NS) rollout status deploy/flaky-api --timeout=180s
	$(call chaos,reset)

reports: ## Print the latest N (default 5) triage reports from Runwise in the cluster
	@$(KUBECTL) -n $(RUNWISE_NS) port-forward svc/runwise 18080:8080 >/dev/null 2>&1 & \
	pf=$$!; trap 'kill $$pf 2>/dev/null' EXIT; \
	for _ in $$(seq 1 20); do \
		curl -fsS -o /dev/null localhost:18080/healthz 2>/dev/null && break; sleep 0.5; \
	done; \
	curl -fsS "localhost:18080/api/reports?limit=$(N)" | jq '$(REPORT_JQ)'

grafana: ## Port-forward Grafana to http://localhost:3000 (admin / runwise-demo)
	@echo "Grafana: http://localhost:3000  (admin / runwise-demo). Ctrl-C to stop."
	$(KUBECTL) -n $(MONITORING_NS) port-forward svc/kube-prometheus-stack-grafana 3000:80

demo-down: ## Delete the kind cluster
	$(KIND) delete cluster --name $(CLUSTER)
