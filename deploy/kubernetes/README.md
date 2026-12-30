# JUST-OS on Kubernetes

`just-os.yaml` runs the public bot (the `web-prod` service of `compose.yaml`) on a cluster: two web pods with `PROD_MODE=true` (no chat log or feedback saved, no team pages), Redis for the chat memory (kept 1 hour after a chat's last message, at most 20 messages) and rate limits, and an Ingress for the forrt.org widget. Its production settings match `web-prod` in `compose.yaml` (`test/test_deploy_config.py` fails when they drift). No autoscaler: uniGPT takes 4 parallel requests per key, and 2 pods × `MAX_CONCURRENT_LLM_CALLS` 2 already use them (see Updating). Sizes and reasons: [docs/deployment-checklist.md](../../docs/deployment-checklist.md), task 3.

## 1. Build and push the image

```bash
docker build --target app -t <registry>/just-os/web:$(git rev-parse --short HEAD) .
docker push <registry>/just-os/web:$(git rev-parse --short HEAD)
```

Put that name in `just-os.yaml` instead of `IMAGE`, and the bot's host name instead of `HOST` (twice). If the cluster needs a storage class, add `storageClassName` to the two PersistentVolumeClaims.

## 2. Keys

```bash
kubectl create namespace just-os
kubectl -n just-os create secret generic just-os-keys \
  --from-literal=UNIGPT_API_KEY=<uniGPT project key> \
  --from-literal=OPENROUTER_API_KEY=<OpenRouter key, for the decision models Jev and Clef>
```

The keys never go into the image or Git. Confirm that the cluster enforces NetworkPolicy. The Redis policy admits only the web pods in this namespace.

## 3. Apply

```bash
kubectl -n just-os apply -f deploy/kubernetes/just-os.yaml
```

The web pods wait (startup probe on `/ready`) until step 4 has filled the two volumes; a pod whose load fails is restarted by Kubernetes when the startup probe runs out.

## 4. Copy the data and the model once

`data/` is not in the image. The data volume is mounted read-only at `/app/data` and needs:

| Path in the volume | From this repository | Size |
|---|---|---|
| `indexes/open_science_papers/` | `data/indexes/open_science_papers/` (the papers, `VECTOR_STORE`; git-ignored) | 1.2 GB |
| `indexes/forrt_content/` | `data/indexes/forrt_content/` (downloaded FORRT pages and glossary; git-ignored) | small |
| `indexes/forrt_pages/` | `data/indexes/forrt_pages/` (page links; in Git) | 1 MB |
| `lists/resources/pub_years.csv` | `data/lists/resources/pub_years.csv` | 36 KB |
| `lists/resources/forrt_sheet1_261028.csv` | `data/lists/resources/forrt_sheet1_261028.csv` | small |
| `lists/resources/forrt_article_list.csv` | `data/lists/resources/forrt_article_list.csv` (FORRT cluster of each resource, `CLUSTER_BOOST`; without it the search runs without the boost) | 4 MB |

The model volume is mounted at `/home/python/.cache/huggingface` and needs `hub/models--BAAI--bge-m3/` (about 2.3 GB): copy it from the `hf-cache` Docker volume of a machine that ran the bot, or let one pod download it once with `HF_HUB_OFFLINE` removed from the ConfigMap and the volume writable.

Prepare the [private release fingerprint](../../docs/runbook.md#freeze-and-verify-release-data) first. On failure, keep the helper pod for inspection and correct the failed transfer before retrying verification. Both claims are `ReadWriteMany`, so a helper pod can write them while the web pods (on any node) mount them read-only:

```bash
(
set -eu
kubectl -n just-os run copy --image=python:3.12-slim --restart=Never --overrides='{"spec":{"containers":[{"name":"copy","image":"python:3.12-slim","command":["sleep","3600"],"volumeMounts":[{"name":"data","mountPath":"/data"},{"name":"models","mountPath":"/models"}]}],"volumes":[{"name":"data","persistentVolumeClaim":{"claimName":"just-os-data"}},{"name":"models","persistentVolumeClaim":{"claimName":"just-os-models"}}]}}'
kubectl -n just-os wait --for=condition=Ready pod/copy --timeout=180s
kubectl -n just-os exec copy -- mkdir -p /data/indexes /data/lists/resources /models/hub
for name in open_science_papers forrt_content forrt_pages; do
  kubectl -n just-os cp "data/indexes/$name" copy:/data/indexes/ || exit 1
done
kubectl -n just-os cp data/lists/resources/pub_years.csv copy:/data/lists/resources/pub_years.csv
kubectl -n just-os cp data/lists/resources/forrt_sheet1_261028.csv copy:/data/lists/resources/forrt_sheet1_261028.csv
kubectl -n just-os cp data/lists/resources/forrt_article_list.csv copy:/data/lists/resources/forrt_article_list.csv
kubectl -n just-os cp "${HF_CACHE:?Set HF_CACHE to the local cache directory}/hub/models--BAAI--bge-m3" copy:/models/hub/
kubectl -n just-os cp scripts/release_data.py copy:/tmp/release_data.py
kubectl -n just-os cp release-data.json copy:/tmp/release-data.json
kubectl -n just-os exec copy -- python /tmp/release_data.py --data /data --check /tmp/release-data.json
kubectl -n just-os delete pod copy
kubectl -n just-os rollout restart deployment/just-os-web
)
```

**Upgrading from an earlier version of `just-os.yaml` whose claims were `ReadOnlyMany`:** the access mode of a bound PersistentVolumeClaim cannot be changed, so `kubectl apply` refuses the new manifest. Delete and recreate both claims, then copy the data again: scale the web pods down (`kubectl -n just-os scale deployment/just-os-web --replicas=0`), `kubectl -n just-os delete pvc just-os-data just-os-models` (with a `Delete` reclaim policy this deletes the data; keep a copy of the model cache or copy it from `hf-cache` again), `kubectl apply`, run the copy steps above, and scale back to 2. Leaving the old claims in place also works: they are only read by the web pods.

If the cluster's storage class has no `ReadWriteMany` (many block-storage classes only offer `ReadWriteOnce`), ask the cluster team to fill the volumes, or bake the index and model into the image (a second Dockerfile stage) instead.

## 5. Check

```bash
kubectl -n just-os get pods                      # 2 web + 1 redis Running, READY 1/1
kubectl -n just-os port-forward svc/just-os-web 8080:80
curl localhost:8080/up                            # ok (liveness: the process answers)
curl localhost:8080/ready                         # {"status": "ready", "rag": "ok", "redis": "ok"}; 503 while loading
curl -s localhost:8080/eval -o /dev/null -w "%{http_code}"   # 404: the team pages are off
```

Then ask one question on `http://localhost:8080/` and check the answer cites papers.

Probes: `startupProbe` and `readinessProbe` call `/ready` with a 5 s timeout (200 once the models and index are loaded; 503 with `rag: loading|failed` before), `livenessProbe` calls `/up` (200 while the process answers). Redis does not decide readiness: when it does not answer `PING` within `REDIS_TIMEOUT` (2 s, no retries), `/ready` gives 200 with `{"status": "degraded", "rag": "ok", "redis": "error"}` and the pods keep their traffic, because `/chat` still answers (without chat memory for follow-ups; each worker uses temporary local rate limits until Redis recovers). Each pod makes at most `MAX_CONCURRENT_LLM_CALLS` (2) uniGPT calls at once; further calls wait up to `LLM_TIMEOUT`, and a call that gets no slot ends with an error instead of waiting again.

## Updating

- **Code:** build and push a new image tag, set it in the Deployment, `kubectl apply`. If an earlier version installed the optional 4-replica HPA, delete it first (`kubectl -n just-os delete hpa just-os-web --ignore-not-found`) so `kubectl apply` does not leave it active. The rolling update replaces one pod at a time without a third pod (`maxSurge: 0`, `maxUnavailable: 1`, `terminationGracePeriodSeconds: 30`): the terminating pod drains before the replacement pod finishes loading models (~60 s) and passes `/ready`, keeping active pods within uniGPT's 4-call limit.
- **More pods:** only after uniGPT raises the 4 parallel requests per key, or with `MAX_CONCURRENT_LLM_CALLS: "1"` (up to 4 pods). Keep (replicas + `maxSurge`) × `MAX_CONCURRENT_LLM_CALLS` and an HPA's `maxReplicas` × `MAX_CONCURRENT_LLM_CALLS` within the limit; `test/test_deploy_config.py` checks both.
- **Index** (glossary, new papers): stage the complete data tree on a new claim, [verify the release fingerprint](../../docs/runbook.md#freeze-and-verify-release-data), then change the Deployment to reference that claim. Keep the previous claim for rollback.
- **Model or settings:** edit the ConfigMap, apply, restart the Deployment.
