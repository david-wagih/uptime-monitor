# Part 8: Monitoring and observability

## The concept (explain before showing any code)

- **Monitoring** answers questions you knew to ask: is it up? how slow is it?
- **Observability** lets you answer new ones: *why* was that request slow?

Three signals, one question each:

| Signal | Question | Stored in |
|---|---|---|
| Metrics | Is something wrong? (numbers over time, cheap) | Prometheus |
| Traces | Where is it wrong? (one request, step by step) | Tempo |
| Logs | What exactly happened? | Loki |

```
 namespace: uptime-monitor            namespace: observability
┌─────────────────────┐            ┌────────────────┐  metrics  ┌────────────┐
│ api     (OTel SDK)  │── OTLP ───▶│ OTel Collector │──────────▶│ Prometheus │──┐
│ worker  (OTel SDK)  │── OTLP ───▶│                │  traces   ┌────────────┐  │  ┌─────────┐
└─────────────────────┘            │  adds k8s      │──────────▶│ Tempo      │──┼─▶│ Grafana │
                                   │  metadata      │  logs     ┌────────────┐  │  └─────────┘
                                   └────────────────┘──────────▶│ Loki       │──┘
                                                                └────────────┘
```

**Why a collector?** The app knows one address and one protocol. Changing or adding a backend
is a collector config change, not a code change.

## What changed in the repo

| Where | What |
|---|---|
| `src/uptime/telemetry.py` | All SDK setup. Off unless `OTEL_EXPORTER_OTLP_ENDPOINT` is set |
| `src/uptime/api.py` | Calls it; FastAPI traces requests itself; probes are excluded |
| `src/uptime/worker.py` | Three custom metrics and one span per check cycle |
| `charts/uptime-monitor` | `otel.enabled` (default off) adds the `OTEL_*` env vars |
| `deploy/observability/` | Helm values per component, plus the dashboard |
| `deploy/argocd/apps/obs-*.yaml` | One Argo CD Application per component |
| `Makefile` | `cluster-up`, `obs-up`, `app-up`, `grafana`, `app`, `argocd-up`, `obs-sync`, `alerts` |

## Run it

```bash
make cluster-up   # kind cluster from k8s/cluster.yaml
make obs-up       # Prometheus, Loki, Tempo, Collector, Grafana
make app-up       # build the instrumented image, load into kind, deploy
make app          # terminal 2: http://localhost:8000
make grafana      # terminal 3: http://localhost:3000  (admin / admin)
```

Add monitors, including a broken one so there is something to see:

```bash
for m in "GitHub|https://github.com" "Example|https://example.com" "Broken|https://httpbin.org/status/500"; do
  curl -s -X POST localhost:8000/api/monitors -H 'content-type: application/json' \
    -d "{\"name\":\"${m%|*}\",\"url\":\"${m#*|}\"}"; echo
done
```

## Demo script

1. **Dashboard** (Dashboards → Uptime Monitor): up/down, check latency, API rate, pod memory, logs.
2. **Metrics** (Explore → Prometheus): `sum by (result) (rate(uptime_checks_total[2m])) * 60`
3. **Logs** (Explore → Loki): `{service_name="uptime-worker"} |= "DOWN"`
4. **Log → trace**: open a log line, click **Open trace**. One check cycle: SQL and HTTP calls.
5. **Trace → logs**: in the trace, open the root span, click **Logs for this span**.
6. **Break it**:

```bash
kubectl -n uptime-monitor scale statefulset uptime-monitor-db --replicas=0
```

Within a minute: the api pod goes `0/1` (readiness), the worker logs `check cycle failed`, and
Tempo shows error traces (Explore → Tempo → TraceQL `{status=error}`). Then recover:

```bash
kubectl -n uptime-monitor scale statefulset uptime-monitor-db --replicas=1
```

## SLOs and alerts

| SLO | Target | Error budget |
|---|---|---|
| Check cycles succeed (the monitor is doing its job) | 99% | 1% |
| API requests are not 5xx | 99.5% | 0.5% |

**Burn rate** = how many times faster than allowed the budget is being spent. An alert needs a
long window (ignores blips) and a short one (resolves soon after recovery) to both be over.

| Alert | Fires when | Severity |
|---|---|---|
| `CheckCyclesFastBurn`, `ApiRequestsFastBurn` | 14.4x burn over 5m and 1h | critical |
| `CheckCyclesSlowBurn`, `ApiRequestsSlowBurn` | 6x burn over 30m and 6h | warning |
| `MonitorDown` | a monitored URL fails for 2m | warning |
| `WorkerUnavailable`, `ApiUnavailable` | no ready pod for 2m | critical |
| `PodRestarting` | more than 2 restarts in 10m | warning |

Where to watch: the dashboard's **Alerts** panel, Grafana → Alerting, or `make alerts`
(Alertmanager on http://localhost:9093). No receiver is configured, so nothing is sent anywhere.

The database outage in step 6 fires them. In rehearsal all of `ApiUnavailable`,
`CheckCycles*` and `ApiRequests*` fired within about 5 minutes. That cluster had little history:
after hours of normal running the 1h window takes longer (about 9 minutes for check cycles).
The API alerts need traffic during the outage, so keep `make app` running and, in another terminal:

```bash
while true; do curl -s -o /dev/null localhost:8000/api/monitors; sleep 2; done
```

Start `make app` **before** stopping the database: a port-forward cannot attach to an unready pod.

## GitOps: hand the stack to Argo CD

Argo CD reads the repo with a read-only deploy key. If `~/.ssh/argocd-uptime` does not exist,
create it and add the **public** half under GitHub → Settings → Deploy keys (write access off).
Do this before the stream.

```bash
ssh-keygen -t ed25519 -C "argocd-kind" -f ~/.ssh/argocd-uptime -N ""
cat ~/.ssh/argocd-uptime.pub     # public key only, never show the private one on stream
```

```bash
make argocd-up
kubectl -n argocd create secret generic repo-uptime \
  --from-literal=type=git \
  --from-literal=url=git@github.com:david-wagih/uptime-monitor.git \
  --from-file=sshPrivateKey=$HOME/.ssh/argocd-uptime
kubectl -n argocd label secret repo-uptime argocd.argoproj.io/secret-type=repository

kubectl apply -f deploy/argocd/root.yaml   # creates every Application
make obs-sync                              # sync the five observability apps
kubectl -n argocd get applications
make argocd-ui                             # https://localhost:8080, user admin
```

Argo CD takes over the resources `make obs-up` created; nothing has to be uninstalled first.
From then on change the stack by commit and sync, not with `make obs-up`.

Staging runs the image CI built, with telemetry on:

```bash
kubectl -n argocd patch application uptime-staging --type merge -p '{"operation":{"sync":{}}}'
kubectl -n uptime-staging port-forward svc/uptime-monitor-api 8001:8000
```

Add a monitor on port 8001, then pick `uptime-staging` in the dashboard's **Namespace** menu.

## Lab shortcuts (say these out loud)

- Prometheus, Loki and Tempo have no durable storage: restarting a pod loses its data.
- Loki has no auth, and Grafana uses `admin` / `admin`.
- Alerts are not delivered to anyone: there is no Alertmanager receiver.

## Next steps (future streams)

- Send alerts somewhere (Slack or email receiver), with the webhook kept out of Git
- Chaos experiments and a blameless postmortem
- Promote the instrumented image to prod
