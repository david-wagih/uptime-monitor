# Part 7: GitOps with Argo CD — live checklist

Goal for viewers: "git push = deploy" for uptime-monitor on the local kind cluster,
drift gets fixed automatically, rollback is `git revert`.

## Opening theory (before touching the keyboard, ~5-10 min)

- **Recap where we are**: FastAPI api + worker + migrate job, Postgres, containers,
  compose, CI (ruff, pytest, Trivy scan), images to GHCR, raw K8s manifests → fixed
  probes/limits/plaintext passwords (18 Nov) → Helm chart also pushed to GHCR (25 Nov).
- **Today's shift**: Git becomes the *only* way anything reaches the cluster.
- **Push vs pull model** (draw it):
  - Push = CI → `kubectl`/`helm` → cluster (what we did in Part 6).
  - Pull = CI → image to GHCR + commit to Git ← agent *inside* the cluster pulls and applies.
- **Four OpenGitOps principles**, each tied to this project:
  - Declarative — the Helm chart + a values file describes the whole system.
  - Versioned & immutable — lives in Git, `git log` is the audit trail, images are
    `sha-xxxxxxx`, never `latest`.
  - Pulled automatically — an agent in the cluster fetches from Git; CI no longer
    needs cluster credentials.
  - Continuously reconciled — the agent keeps comparing desired (Git) vs live
    (cluster) and fixes differences.
- **Analogy**: a Deployment controller keeps N pods alive. Argo CD is the same
  reconcile loop, one level up — it keeps the whole cluster equal to Git.
- **CI vs CD split from now on**: CI builds/tests/scans/pushes the image. CD is just
  "change a line in Git".
- **Honest trade-offs to admit out loud**: secrets still plaintext in values files
  (`change-me` — Sealed Secrets is a future fix); short delay before Argo notices a
  commit (~3 min poll, no webhook since the cluster isn't reachable from GitHub).
- **Argo CD components**: API server + UI, repo-server (clones Git, runs
  `helm template`), application-controller (compares + syncs), Redis cache. Skipping
  ApplicationSet/notifications/Dex today.
- **Key point for Helm users**: Argo CD renders with `helm template` and applies the
  YAML itself — there is no Helm release, `helm ls` will be empty. Our migrate Job's
  `post-install,post-upgrade` hook becomes a `PostSync` hook.
- **Concepts**: Application (source = repo+path+revision, destination = cluster+ns),
  Project (`default` today), **Sync status** (Synced/OutOfSync = does cluster match
  Git?) vs **Health status** (Healthy/Progressing/Degraded = is it working?) — two
  different questions.
- **Sync policy vocab**: manual vs automated, `prune` (delete what left Git),
  `selfHeal` (undo manual changes).
- One-liner: Flux does the same job; using Argo CD today for the UI.
- Say out loud: series plan said Terraform would install Argo CD — today we install
  by hand to learn the pieces; Argo CD can later manage itself.

## Pre-live checklist (do ~1 hour before, in order)

Status as of the last run-through (2026-12-18) — re-verify closer to go-live, this
goes stale fast (tags, CI runs, cluster state).

- [x] **Image architecture**: WAS a real blocker — Mac is `arm64`, kind nodes are
      `aarch64`, but the original `sha-949f2fb` image was amd64-only. Fixed by
      adding QEMU + Buildx and `platforms: linux/amd64,linux/arm64` to
      `.github/workflows/ci.yaml` (commit `bbcc084`). That run then failed on an
      unrelated Trivy gate — 3 new HIGH CVEs (glibc, OpenSSL) in the pinned
      distroless digest — fixed properly (not ignored) by bumping
      `gcr.io/distroless/cc-debian13` to the current digest in the Dockerfile
      (commit `3ba8d76`), verified locally with `trivy image` (0 HIGH/CRITICAL)
      before pushing. CI is now green and
      `crane manifest ghcr.io/david-wagih/uptime-monitor:sha-3ba8d76` confirms
      both `linux/amd64` and `linux/arm64` manifests. **Done — nothing left here.**
- [x] **Pick the tag to deploy**: use **`sha-3ba8d76`** — the first tag that's
      both arm64-safe and CVE-clean. Chart `0.1.0-sha-3ba8d76` is pushed to GHCR
      too. `Chart.yaml` in Git still says the older `appVersion: "sha-8896dbf"`;
      ignore it, Git is never bumped there by CI — put `sha-3ba8d76` directly in
      `values-staging.yaml` / `values-prod.yaml` during the live.
- [x] **GHCR package visibility**: confirmed public — anonymous `crane ls
      ghcr.io/david-wagih/uptime-monitor` and `crane ls
      ghcr.io/david-wagih/charts/uptime-monitor` both worked with no auth. No
      `ghcr-pull` secret needed.
- [x] **Clean slate**: already clean — no `uptime-monitor` namespace, no Helm
      releases (`helm ls -A` empty), compose stack already at 0 services. Nothing
      to tear down.
- [x] **Cluster up**: `kind-uptime-monitor` already up — `uptime-monitor-control-plane`,
      `-worker`, `-worker2` all `Ready` (confirmed via `kubectl get nodes`).
- [x] **Memory check**: only the 3 kind-node containers running, no other stacks
      (obs-stack / helm-microservices) up right now.
- [x] **Tools**: `argocd` CLI already installed, v3.5.1 (darwin/arm64). Still worth
      glancing at the [releases page](https://github.com/argoproj/argo-cd/releases)
      to decide which `install.yaml` version to pin for the cluster-side install.
- [x] **Deploy key, off screen**: generated —
      `~/.ssh/argocd-uptime` (private, `600`) / `~/.ssh/argocd-uptime.pub` (`644`).
      Public key is ready to paste into GitHub → Settings → Deploy keys during
      segment 5. Never `cat` the private key on stream.
- [ ] **Scratch file ready** with `values-staging.yaml`, `values-prod.yaml`,
      `deploy/argocd/*.yaml` drafted so you can paste instead of type.
- [ ] **Tabs open**: GitHub repo (Settings → Deploy keys), GHCR packages page,
      Argo CD "getting started" docs, second terminal for `kubectl get pods -w`.
- [ ] Terminal font ≥ 18pt; `HISTCONTROL=ignorespace` so no secrets land in shell history.

## Run of show (during the live — ~2 hours)

| # | Segment | ⏱ |
|---|---|---|
| 0 | Intro / recap | 5 min |
| 1 | The problem: how we deploy today (live drift demo) | 10 min |
| 2 | GitOps: push vs pull, the four principles | 12 min |
| 3 | Argo CD: components and core concepts | 10 min |
| 4 | Install Argo CD on kind | 12 min |
| 5 | Connect the private repo with a read-only deploy key | 8 min |
| 6 | First Application: uptime-monitor to staging, manual sync | 20 min |
| 7 | Auto-sync, self-heal, change by commit | 15 min |
| 8 | Break it: bad image tag, roll back with `git revert` | 10 min |
| 9 | Staging + prod: app of apps, promotion by PR | 15 min |
| 10 | Wrap-up, what's next, Q&A | 8 min |

If running late: cut segment 9 to a talk-through over the YAML — the core story is 1–8.

### 1. Show today's deploy flow + drift demo

```bash
$ make helm-install ARGS="--set postgresql.password=..."
$ helm ls -A
$ kubectl -n uptime-monitor scale deploy uptime-uptime-monitor-api --replicas=3
$ kubectl -n uptime-monitor get deploy
```

Points to make: who ran that, from where, with which `--set` values? None of it is
in Git. Cluster says 3 replicas, `values.yaml` says 1 — that's drift. CI has push
access to the cluster today (kubeconfig/cloud creds in GitHub secrets) — big blast
radius.

Clean up: `make helm-uninstall && kubectl delete ns uptime-monitor`.

### 4. Install Argo CD

Second terminal: `kubectl get pods -n argocd -w`

```bash
$ kubectl create namespace argocd
$ kubectl apply -n argocd --server-side --force-conflicts \
    -f https://raw.githubusercontent.com/argoproj/argo-cd/<pinned-version>/manifests/install.yaml
$ kubectl -n argocd get pods
$ kubectl -n argocd rollout status deploy/argocd-server
$ kubectl port-forward svc/argocd-server -n argocd 8080:443
```

```bash
$ argocd admin initial-password -n argocd
$ argocd login localhost:8080 --username admin --insecure
$ argocd account update-password
$ kubectl -n argocd delete secret argocd-initial-admin-secret
```

Open https://localhost:8080 (accept self-signed cert), log in.

Say: `--server-side` needed because some CRDs are too big for client-side
`last-applied`; pin a version instead of `stable`; `kubectl get crd | grep argoproj`
shows Application/AppProject are just K8s objects.

### 5. Connect the repo

GitHub → Settings → Deploy keys → Add → paste `~/.ssh/argocd-uptime.pub`,
title `argocd-kind`, leave **Allow write access** unticked.

```bash
$ argocd repo add git@github.com:david-wagih/uptime-monitor.git \
    --ssh-private-key-path ~/.ssh/argocd-uptime
$ argocd repo list
```

Say: least-privilege read-only key; stored as a Secret labeled
`argocd.argoproj.io/secret-type: repository`; show "Successful" in
Settings → Repositories.

### 6. First Application — staging, manual sync

`charts/uptime-monitor/values-staging.yaml`:

```yaml
image:
  tag: sha-xxxxxxx        # the tag CI pushed; promotion = changing this line
config:
  checkIntervalSeconds: 15
postgresql:
  password: staging-not-a-secret   # TODO: Sealed Secrets, said out loud
```

`deploy/argocd/apps/uptime-staging.yaml`:

```yaml
apiVersion: argoproj.io/v1alpha1
kind: Application
metadata:
  name: uptime-staging
  namespace: argocd
  finalizers:
    - resources-finalizer.argocd.argoproj.io
spec:
  project: default
  source:
    repoURL: git@github.com:david-wagih/uptime-monitor.git
    targetRevision: main
    path: charts/uptime-monitor
    helm:
      releaseName: uptime-monitor
      valueFiles:
        - values-staging.yaml
  destination:
    server: https://kubernetes.default.svc
    namespace: uptime-staging
  syncPolicy:
    syncOptions:
      - CreateNamespace=true
```

```bash
$ git add charts/uptime-monitor/values-staging.yaml deploy/argocd
$ git commit -m "gitops: staging application" && git push
$ kubectl apply -f deploy/argocd/apps/uptime-staging.yaml
$ argocd app get uptime-staging          # OutOfSync / Missing
$ argocd app diff uptime-staging
$ argocd app sync uptime-staging          # or the Sync button in the UI
```

In the UI: narrate the app tree order — Secret/Services → `uptime-monitor-db`
StatefulSet → api/worker Deployments → `uptime-monitor-migrate` Job as a PostSync
hook, then it disappears (`hook-succeeded`).

```bash
$ helm ls -A                       # empty: no Helm release, Argo used helm template
$ kubectl -n uptime-staging get all
$ kubectl -n uptime-staging port-forward svc/uptime-monitor-api 8000:8000
$ curl -X POST localhost:8000/api/monitors -H 'content-type: application/json' \
    -d '{"name": "DevOps with David", "url": "https://devopswithdavid.web.app"}'
```

Open http://localhost:8000 and watch it turn green.

Say: `releaseName: uptime-monitor` avoids `uptime-staging-uptime-monitor-*` naming;
pointing at the chart in Git (not the OCI chart) makes Git the single source of
truth; finalizer means deleting the Application deletes everything it created;
first sync is manual on purpose — look at the diff before a robot applies it;
status page may 500 briefly before the migrate hook finishes (api is "ready" once
DB is reachable, before tables exist — ask chat how they'd fix that).

### 7. Auto-sync, self-heal, change by commit

Add to the Application, commit, push, re-apply once:

```yaml
  syncPolicy:
    automated:
      prune: true
      selfHeal: true
    syncOptions:
      - CreateNamespace=true
```

```bash
$ git commit -am "gitops: auto-sync staging" && git push
$ kubectl apply -f deploy/argocd/apps/uptime-staging.yaml
```

**Demo A — change by commit**: edit `values-staging.yaml` → `api.replicas: 2`,
`checkIntervalSeconds: 30`. Commit, push, click Refresh (or
`argocd app get uptime-staging --refresh`).

- Watch a second api pod appear, worker rolls (env changed).
- `kubectl -n uptime-staging logs deploy/uptime-monitor-worker | head` → `interval=30s`.

**Demo B — drift is undone**:

```bash
$ kubectl -n uptime-staging scale deploy uptime-monitor-api --replicas=5
$ kubectl -n uptime-staging get deploy -w      # back to 2 within seconds
$ kubectl -n uptime-staging delete deploy uptime-monitor-worker
$ kubectl -n uptime-staging get deploy -w      # recreated
```

Say: Argo polls Git ~every 3 min by default, Refresh skips the wait, no webhook
since our cluster isn't reachable from GitHub; `selfHeal` reacts to cluster changes
in seconds (it watches the cluster, not Git); `prune: true` only deletes things
Argo created (tracking label) — a hand-made ConfigMap is left alone; "how do I
hotfix in an emergency?" → you commit, or you turn off auto-sync for that app.

### 8. Break it, roll back with Git

```yaml
image:
  tag: sha-doesnotexist
```

Commit, push, Refresh.

- New api pod → `ErrImagePull`/`ImagePullBackOff`. Old pod keeps serving (readiness
  never passes on the new one — the probes from 18 Nov paying off).
- Argo shows **Synced** but not **Healthy** (Progressing).

```bash
$ git log --oneline -3
$ git revert HEAD --no-edit && git push
$ argocd app get uptime-staging --refresh
$ argocd app history uptime-staging
```

Say: rollback is a commit — reviewed, logged, same path as any other change;
`argocd app rollback` is blocked while auto-sync is on (Git would win again a
minute later); stays Progressing (not Degraded) until
`progressDeadlineSeconds` (10 min) — don't wait for red on stream.

### 9. Staging + prod: app of apps, promotion by PR

Problem to name: the Application itself was applied with `kubectl`, outside the
loop. Fix with one root app watching `deploy/argocd/apps/`.

`deploy/argocd/root.yaml` (applied once by hand — the last manual `kubectl apply`):

```yaml
apiVersion: argoproj.io/v1alpha1
kind: Application
metadata:
  name: root
  namespace: argocd
spec:
  project: default
  source:
    repoURL: git@github.com:david-wagih/uptime-monitor.git
    targetRevision: main
    path: deploy/argocd/apps
  destination:
    server: https://kubernetes.default.svc
    namespace: argocd
  syncPolicy:
    automated:
      prune: true
      selfHeal: true
```

Add prod: copy `uptime-staging.yaml` → `uptime-prod.yaml`, change
`name: uptime-prod`, `namespace: uptime-prod`, `valueFiles: [values-prod.yaml]`.

`charts/uptime-monitor/values-prod.yaml`:

```yaml
image:
  tag: sha-xxxxxxx        # one step behind staging
api:
  replicas: 2
postgresql:
  password: prod-not-a-secret-either
```

```bash
$ git add deploy/argocd charts/uptime-monitor/values-prod.yaml
$ git commit -m "gitops: root app and prod" && git push
$ kubectl apply -f deploy/argocd/root.yaml
$ argocd app list          # root, uptime-staging, uptime-prod
```

**Promotion live**: on a branch, set prod's `image.tag` to staging's tag, open a
PR, show the one-line diff, merge, Refresh, watch prod roll.

Say: promotion = a PR that changes one line, review/approvals/history free from
GitHub; same chart, different values per env, no copy-pasted manifests; pruning at
the root is powerful and dangerous — mention, don't demo unless intentional;
what's next — CI bumping the staging tag automatically (commit from workflow, or
Argo CD Image Updater), ApplicationSets for many environments.

### 10. Wrap-up

- Recap in one line each: Git is the source of truth, Argo pulls (CI has no
  cluster credentials), drift gets undone, rollback is `git revert`, promotion is a PR.
- Still open on purpose: plaintext DB passwords in values files (Sealed/External
  Secrets), CI auto-bumping staging tag, Argo CD notifications to Slack/Discord.
- Homework for viewers: fork the repo, add `values-dev.yaml` + a third
  Application, break and heal it.
- Next live: monitoring and observability — Prometheus scrapes the uptime monitor,
  so the monitor gets monitored.
- After stream: `kind delete cluster --name uptime-monitor` if you need the
  memory, or keep it for Part 8 (Argo can install the monitoring stack too).

## Likely failure points

| Symptom | Likely cause | Fix on stream |
|---|---|---|
| `CrashLoopBackOff`, `exec format error`, `no matching manifest for linux/arm64` | Image built amd64-only, kind on Apple Silicon is arm64 | Fix before the live. Fallback: `docker build -t uptime-monitor:local .`, `kind load docker-image uptime-monitor:local --name uptime-monitor`, set `image.repository: uptime-monitor`, `image.tag: local` |
| `ImagePullBackOff`, `401 Unauthorized` from ghcr.io | Private GHCR package | `kubectl create ns uptime-staging`, then `kubectl -n uptime-staging create secret docker-registry ghcr-pull --docker-server=ghcr.io --docker-username=david-wagih --docker-password=<PAT with read:packages>` (off screen), and `imagePullSecrets: [{name: ghcr-pull}]` in the values file |
| Repo shows "Failed" / `permission denied (publickey)` | Wrong key, or repoURL is HTTPS while credential is SSH | Use the same `git@github.com:...` URL in `argocd repo add` and every Application |
| App stays OutOfSync after a push | Argo hasn't polled yet (~3 min) | Click Refresh, or `argocd app get <app> --refresh` |
| Everything named `uptime-staging-uptime-monitor-*` | `releaseName` missing | Add `helm.releaseName: uptime-monitor` |
| Resources "owned" by two tools, odd diffs | Part 6 Helm release still in the cluster | `make helm-uninstall`, delete the old namespace |
| DB auth fails after changing `postgresql.password` | Postgres sets the password only on first init; PVC keeps the old one | Change it back, or delete the PVC (wipes data) — good lead-in to why secrets need a real process |
| Status page 500 right after first sync | Migrate PostSync hook hasn't finished yet | Wait for the Job, or `kubectl -n uptime-staging logs job/uptime-monitor-migrate` |
| `argocd` CLI can't connect | Port-forward died | Re-run the port-forward, or add `--port-forward --port-forward-namespace argocd` |
| Pods `Pending`, nodes under memory pressure | 8 GiB VM is full | Close other stacks; scale prod to 1 replica; skip prod |
| `kubectl apply` of install.yaml errors on CRD annotation size | Missing `--server-side` | Re-run with `--server-side --force-conflicts` |

## Sources

- [Argo CD getting started](https://argo-cd.readthedocs.io/en/stable/getting_started/)
- [Argo CD releases](https://github.com/argoproj/argo-cd/releases) (pick the version to pin)
- [OpenGitOps principles](https://opengitops.dev/)
