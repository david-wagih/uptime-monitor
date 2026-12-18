# Part 7: GitOps with Argo CD — to-do

Deploy tag: `sha-3ba8d76` (multi-arch, CVE-clean, public on GHCR).

## Prep

- [x] Multi-arch image pushed, tag chosen, GHCR public, cluster `kind-uptime-monitor` up, `argocd` CLI installed, deploy key already generated (see step 2 for the command)
- [ ] Pick Argo CD version to pin: https://github.com/argoproj/argo-cd/releases
- [ ] Draft `values-staging.yaml`, `values-prod.yaml`, `deploy/argocd/**` to paste

## 1. Install Argo CD

```bash
kubectl create namespace argocd
kubectl apply -n argocd --server-side --force-conflicts \
  -f https://raw.githubusercontent.com/argoproj/argo-cd/<pinned-version>/manifests/install.yaml
kubectl -n argocd rollout status deploy/argocd-server
kubectl port-forward svc/argocd-server -n argocd 8080:443
```

```bash
argocd admin initial-password -n argocd
argocd login localhost:8080 --username admin --insecure
argocd account update-password
kubectl -n argocd delete secret argocd-initial-admin-secret
```

## 2. Connect the repo

- [ ] Generate the key (no passphrase, so Argo CD can use it):

```bash
ssh-keygen -t ed25519 -C "argocd-kind" -f ~/.ssh/argocd-uptime -N ""
cat ~/.ssh/argocd-uptime.pub     # public key only, never cat the private one
```

- [ ] GitHub → Settings → Deploy keys → add the public key, title `argocd-kind`, **write access off**

```bash
argocd repo add git@github.com:david-wagih/uptime-monitor.git \
  --ssh-private-key-path ~/.ssh/argocd-uptime
argocd repo list
```

## 3. Staging Application (manual sync)

`charts/uptime-monitor/values-staging.yaml`:

```yaml
image:
  tag: sha-3ba8d76
config:
  checkIntervalSeconds: 15
postgresql:
  password: staging-not-a-secret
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
git add charts/uptime-monitor/values-staging.yaml deploy/argocd
git commit -m "gitops: staging application" && git push
kubectl apply -f deploy/argocd/apps/uptime-staging.yaml
argocd app diff uptime-staging
argocd app sync uptime-staging
kubectl -n uptime-staging get all
```

## 4. Auto-sync + self-heal

Replace `syncPolicy` in the Application:

```yaml
  syncPolicy:
    automated:
      prune: true
      selfHeal: true
    syncOptions:
      - CreateNamespace=true
```

```bash
git commit -am "gitops: auto-sync staging" && git push
kubectl apply -f deploy/argocd/apps/uptime-staging.yaml
```

- [ ] Change by commit: `values-staging.yaml` → `api.replicas: 2`, `checkIntervalSeconds: 30`, push, `argocd app get uptime-staging --refresh`
- [ ] Drift test: `kubectl -n uptime-staging scale deploy uptime-monitor-api --replicas=5` → reverts to 2

## 5. Break it + rollback

- [ ] Set `image.tag: sha-doesnotexist` in `values-staging.yaml`, commit, push, refresh
- [ ] Roll back:

```bash
git revert HEAD --no-edit && git push
argocd app get uptime-staging --refresh
argocd app history uptime-staging
```

## 6. Prod + app of apps

`deploy/argocd/root.yaml`:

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

- [ ] Copy `uptime-staging.yaml` → `uptime-prod.yaml`; set `name: uptime-prod`, `namespace: uptime-prod`, `valueFiles: [values-prod.yaml]`

`charts/uptime-monitor/values-prod.yaml`:

```yaml
image:
  tag: sha-3ba8d76
api:
  replicas: 2
postgresql:
  password: prod-not-a-secret-either
```

```bash
git add deploy/argocd charts/uptime-monitor/values-prod.yaml
git commit -m "gitops: root app and prod" && git push
kubectl apply -f deploy/argocd/root.yaml
argocd app list
```

- [ ] Promotion: branch → change prod `image.tag` → PR → merge → refresh

## Later

- Sealed/External Secrets for DB passwords
- CI auto-bumps staging tag
- Argo CD notifications
