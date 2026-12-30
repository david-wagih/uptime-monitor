.DEFAULT_GOAL := help
COMPOSE ?= docker compose

.PHONY: help install fmt lint test check up down logs ps clean helm-lint helm-install helm-uninstall

help: ## Show this help
	@grep -E '^[a-z0-9-]+:.*## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*## "}; {printf "  \033[36m%-14s\033[0m %s\n", $$1, $$2}'

install: ## Install dependencies into .venv
	uv sync

fmt: ## Auto-format code
	uv run ruff format .
	uv run ruff check --fix .

lint: ## Lint, format check, security scan
	uv run ruff check .
	uv run ruff format --check .
	uv run bandit -q -r src

test: ## Run tests
	uv run pytest -q

check: lint test ## Everything CI runs on code

# Compose targets below work once compose.yaml exists (we write it live).
up: ## Start the full stack (db, migrate, api, worker)
	$(COMPOSE) up --build -d

down: ## Stop the stack (keeps data)
	$(COMPOSE) down

down-volume: ## Stop the stack and remove volumes
	$(COMPOSE) down -v 

logs: ## Follow api + worker logs
	$(COMPOSE) logs -f api worker

ps: ## Show running services and memory usage
	$(COMPOSE) ps
	docker stats --no-stream

clean: ## Stop the stack and delete data
	$(COMPOSE) down -v

# Helm targets (chart lives in charts/uptime-monitor)
RELEASE   ?= uptime
NAMESPACE ?= uptime-monitor
CHART     ?= charts/uptime-monitor

helm-lint: ## Lint and render the Helm chart
	helm lint $(CHART)
	helm template $(RELEASE) $(CHART) -n $(NAMESPACE) > /dev/null

helm-install: ## Install/upgrade the stack via Helm (override: ARGS="--set postgresql.password=...")
	helm upgrade --install $(RELEASE) $(CHART) -n $(NAMESPACE) --create-namespace --wait $(ARGS)

helm-uninstall: ## Remove the Helm release (PVC is kept)
	helm uninstall $(RELEASE) -n $(NAMESPACE)

# Local cluster + observability stack (deploy/observability)
CLUSTER   ?= uptime-monitor
KCTX      ?= kind-$(CLUSTER)
OBS_NS    ?= observability
OBS       := deploy/observability
HELM_OBS  := helm --kube-context $(KCTX) upgrade --install -n $(OBS_NS) --create-namespace --wait --timeout 10m
KUBECTL   := kubectl --context $(KCTX)
APP       := uptime-monitor

.PHONY: argocd-up argocd-ui obs-sync alerts cluster-up cluster-down obs-up obs-down app-up grafana app

cluster-up: ## Create the local kind cluster
	kind create cluster --config k8s/cluster.yaml --wait 120s

cluster-down: ## Delete the local kind cluster
	kind delete cluster --name $(CLUSTER)

obs-up: ## Install Prometheus, Loki, Tempo, Grafana and the OTel Collector
	helm repo add prometheus-community https://prometheus-community.github.io/helm-charts --force-update
	helm repo add grafana-community https://grafana-community.github.io/helm-charts --force-update
	helm repo add open-telemetry https://open-telemetry.github.io/opentelemetry-helm-charts --force-update
	$(HELM_OBS) prometheus prometheus-community/prometheus --version 31.3.1 -f $(OBS)/prometheus.yaml
	$(HELM_OBS) loki grafana-community/loki --version 22.6.0 -f $(OBS)/loki.yaml
	$(HELM_OBS) tempo grafana-community/tempo --version 3.2.2 -f $(OBS)/tempo.yaml
	$(HELM_OBS) otel-collector open-telemetry/opentelemetry-collector --version 0.185.0 -f $(OBS)/otel-collector.yaml
	$(KUBECTL) -n $(OBS_NS) apply -k $(OBS)/dashboards
	$(HELM_OBS) grafana grafana-community/grafana --version 15.5.2 -f $(OBS)/grafana.yaml

obs-down: ## Remove the observability stack
	helm --kube-context $(KCTX) uninstall -n $(OBS_NS) grafana otel-collector tempo loki prometheus

app-up: ## Build the instrumented image, load it into kind, deploy the app
	docker build -t uptime-monitor:otel .
	kind load docker-image uptime-monitor:otel --name $(CLUSTER)
	helm --kube-context $(KCTX) upgrade --install $(APP) $(CHART) -n $(NAMESPACE) --create-namespace --wait --timeout 5m -f $(OBS)/app-values.yaml
	$(KUBECTL) -n $(NAMESPACE) rollout restart deployment  # same tag, so force new pods
	$(KUBECTL) -n $(NAMESPACE) rollout status deployment/$(APP)-api --timeout=3m
	$(KUBECTL) -n $(NAMESPACE) rollout status deployment/$(APP)-worker --timeout=3m

grafana: ## Port-forward Grafana to http://localhost:3000 (admin / admin)
	$(KUBECTL) -n $(OBS_NS) port-forward svc/grafana 3000:80

app: ## Port-forward the app to http://localhost:8000
	$(KUBECTL) -n $(NAMESPACE) port-forward svc/$(APP)-api 8000:8000

ARGOCD_VERSION ?= v3.6.7
OBS_APPS       := prometheus loki tempo otel-collector grafana

argocd-up: ## Install Argo CD (pinned)
	$(KUBECTL) create namespace argocd --dry-run=client -o yaml | $(KUBECTL) apply -f -
	$(KUBECTL) apply -n argocd --server-side --force-conflicts -f https://raw.githubusercontent.com/argoproj/argo-cd/$(ARGOCD_VERSION)/manifests/install.yaml
	$(KUBECTL) -n argocd rollout status deployment/argocd-server --timeout=5m

argocd-ui: ## Port-forward Argo CD to https://localhost:8080 and print the admin password
	@$(KUBECTL) -n argocd get secret argocd-initial-admin-secret -o jsonpath='{.data.password}' | base64 -d; echo
	$(KUBECTL) -n argocd port-forward svc/argocd-server 8080:443

obs-sync: ## Ask Argo CD to sync the observability applications
	for app in $(OBS_APPS); do $(KUBECTL) -n argocd patch application obs-$$app --type merge -p '{"operation":{"sync":{}}}'; done

alerts: ## Port-forward Alertmanager to http://localhost:9093
	$(KUBECTL) -n $(OBS_NS) port-forward svc/prometheus-alertmanager 9093:9093

.PHONY: teardown

teardown: ## Delete everything local: kind cluster, Compose stack and data, built images
	kind delete cluster --name $(CLUSTER)
	$(COMPOSE) down -v --remove-orphans
	-docker image rm uptime-monitor:otel localhost/uptime-monitor-app:hardened
