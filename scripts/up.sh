#!/usr/bin/env bash
# Create the local cluster (if needed), build images, inject runtime secrets, deploy, and wait.
set -euo pipefail

CLUSTER=sovereign-agent
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
# service directory : image name (the Deployment has the same name). Tags come from
# scripts/image-tag.sh, so changed code always gives new tags and new pods.
IMAGES=(
  scripted_llm:sovereign-agent/scripted-llm
  mcp_erp:sovereign-agent/mcp-erp
  sandbox_runner:sovereign-agent/sandbox-runner
  agent_api:sovereign-agent/agent-api
)
TAG="$("$ROOT/scripts/image-tag.sh")"
# Base image for sandboxed runs, imported so they start without registry access.
SANDBOX_IMAGE=python:3.13.13-slim

for bin in docker k3d kubectl openssl curl; do
  command -v "$bin" >/dev/null || { echo "missing required tool: $bin" >&2; exit 1; }
done

# Optional settings (e.g. OPENROUTER_API_KEY) come from .env, which is never committed, and
# only from there: a key left in the shell would otherwise silently switch the model (and
# send requests out) while .env and make doctor say the scripted model is in use.
unset OPENROUTER_API_KEY
if [[ -f "$ROOT/.env" ]]; then
  set -a
  # shellcheck disable=SC1091
  source "$ROOT/.env"
  set +a
fi

if ! k3d cluster list "$CLUSTER" >/dev/null 2>&1; then
  k3d cluster create --config "$ROOT/deploy/k3d/cluster.yaml" --wait
fi
kubectl config use-context "k3d-$CLUSTER" >/dev/null

# k3d can log "failed to import images" and still exit 0, so check the node itself.
node_has_image() {
  local images
  images="$(docker exec "$1" ctr -n k8s.io images ls -q)" || return 1
  grep -qxF -e "$2" -e "$3" <<<"$images"
}

import_image() {
  local tag="$1" node="k3d-$CLUSTER-server-0" ref="$1" platform
  local first="${tag%%/*}"
  if [[ "$tag" != */* ]]; then
    ref="docker.io/library/$tag"
  elif [[ "$first" != *.* && "$first" != *:* && "$first" != localhost ]]; then
    ref="docker.io/$tag"
  fi

  k3d image import --mode direct -c "$CLUSTER" "$tag" >/dev/null || true
  if node_has_image "$node" "$tag" "$ref"; then
    echo "Imported $tag using k3d direct import."
    return 0
  fi

  # Docker 29's containerd image store can export a multi-platform index
  # whose other platform manifests are missing. Import only the local platform.
  if platform="$(docker image inspect "$tag" --format '{{.Os}}/{{.Architecture}}{{if .Variant}}/{{.Variant}}{{end}}')" &&
    [[ -n "$platform" ]]; then
    docker save "$tag" | docker exec -i "$node" ctr -n k8s.io images import --platform "$platform" - || true
    if node_has_image "$node" "$tag" "$ref"; then
      echo "Imported $tag using a platform-specific archive import."
      return 0
    fi

    echo "Image imports failed for $tag. Trying a registry pull of $ref from the cluster node." >&2
    docker exec "$node" ctr -n k8s.io images pull --platform "$platform" "$ref" || true
    if node_has_image "$node" "$tag" "$ref"; then
      echo "Imported $tag using a registry pull from the cluster node."
      return 0
    fi
  fi
  echo "could not import $tag into the cluster" >&2
  return 1
}

# Application images are built locally and imported; nothing is pushed to a registry.
echo "Service images: tag $TAG"
for entry in "${IMAGES[@]}"; do
  dir="${entry%%:*}"
  image="${entry#*:}:$TAG"
  docker build -q -t "$image" "$ROOT/services/$dir" >/dev/null
  import_image "$image"
done
docker image inspect "$SANDBOX_IMAGE" >/dev/null 2>&1 || docker pull -q "$SANDBOX_IMAGE" >/dev/null
import_image "$SANDBOX_IMAGE"

kubectl apply -f "$ROOT/deploy/base/namespaces.yaml"

# Secrets are generated on first run and live only in the cluster, never in git.
random() { openssl rand -hex "$1"; }

create_secret() {
  local name="$1"
  shift
  kubectl -n platform get secret "$name" >/dev/null 2>&1 \
    || kubectl -n platform create secret generic "$name" "$@"
}

create_secret postgres-credentials \
  --from-literal=superuser-password="$(random 24)" \
  --from-literal=ai-reader-password="$(random 24)" \
  --from-literal=ai-writer-password="$(random 24)" \
  --from-literal=litellm-password="$(random 24)" \
  --from-literal=erp-integration-password="$(random 24)" \
  --from-literal=audit-reader-password="$(random 24)"

create_secret keycloak-credentials \
  --from-literal=admin-password="$(random 16)" \
  --from-literal=agent-ui-client-secret="$(random 24)" \
  --from-literal=demo-password-alice="$(random 6)" \
  --from-literal=demo-password-morgan="$(random 6)" \
  --from-literal=demo-password-val="$(random 6)"

create_secret llm-keys \
  --from-literal=master-key="sk-$(random 24)" \
  --from-literal=user-key-alice="sk-$(random 24)" \
  --from-literal=user-key-morgan="sk-$(random 24)" \
  --from-literal=user-key-val="sk-$(random 24)"

# The provider key is the one secret that comes from the operator rather than being generated.
# The agent uses the real model only when a provider key is configured.
AGENT_MODEL=agent-default
# Passed on stdin so the key never appears in a process listing.
if [[ -n "${OPENROUTER_API_KEY:-}" ]]; then
  AGENT_MODEL=agent-openrouter
  printf '{"stringData":{"openrouter-api-key":"%s"}}' "$OPENROUTER_API_KEY" \
    | kubectl -n platform patch secret llm-keys --type merge --patch-file=/dev/stdin >/dev/null
  # Pick up a key added after the first deploy.
  kubectl -n platform rollout restart deployment/litellm >/dev/null 2>&1 || true
fi

# Jobs are immutable; re-run the (idempotent) key bootstrap on every deploy.
kubectl -n platform delete job llm-key-bootstrap --ignore-not-found >/dev/null
# A generated overlay pins the service images to this tag (deploy/local is not committed).
mkdir -p "$ROOT/deploy/local"
{
  echo "# Generated by scripts/up.sh; do not edit or commit."
  echo "apiVersion: kustomize.config.k8s.io/v1beta1"
  echo "kind: Kustomization"
  echo "resources: [../base]"
  echo "images:"
  for entry in "${IMAGES[@]}"; do
    echo "  - { name: ${entry#*:}, newTag: \"$TAG\" }"
  done
} >"$ROOT/deploy/local/kustomization.yaml"
kubectl apply -k "$ROOT/deploy/local"
kubectl -n platform set env deployment/agent-api AGENT_MODEL="$AGENT_MODEL" >/dev/null

kubectl -n platform rollout status statefulset/postgres --timeout=180s
kubectl -n platform rollout status deployment/keycloak --timeout=300s
kubectl -n platform rollout status deployment/scripted-llm --timeout=120s
kubectl -n platform rollout status deployment/mcp-erp --timeout=120s
kubectl -n platform rollout status deployment/sandbox-runner --timeout=120s
kubectl -n platform rollout status deployment/agent-api --timeout=120s
kubectl -n platform rollout status deployment/litellm --timeout=600s

# Every service pod must run this checkout's image, not one left over from an earlier run.
# all_are IMAGE [IMAGE...]: true if at least one image is given and all equal the first arg.
all_are() {
  local want="$1" got
  shift
  (($# > 0)) || return 1
  for got in "$@"; do [[ "$got" == "$want" ]] || return 1; done
}
for entry in "${IMAGES[@]}"; do
  image="${entry#*:}:$TAG"
  name="${image#sovereign-agent/}"
  name="${name%%:*}"
  # Old pods can still be terminating right after the rollout; give them time to go.
  for _ in $(seq 90); do
    running="$(kubectl -n platform get pods -l "app=$name" \
      -o jsonpath='{.items[*].spec.containers[0].image}')"
    # shellcheck disable=SC2086  # one word per pod
    all_are "$image" $running && break
    sleep 1
  done
  # shellcheck disable=SC2086
  all_are "$image" $running || { echo "$name runs [$running], expected only $image" >&2; exit 1; }
done
echo "Service pods run images tagged $TAG."
kubectl -n platform wait --for=condition=complete job/llm-key-bootstrap --timeout=300s

# Traefik is installed by k3s asynchronously; wait until the public URL answers.
for _ in $(seq 60); do
  curl -fs -o /dev/null http://localhost:8080/auth/realms/tarnwick && break
  sleep 2
done
curl -fsS -o /dev/null http://localhost:8080/auth/realms/tarnwick \
  || { echo "Keycloak is not reachable on http://localhost:8080/auth" >&2; exit 1; }

# The sandbox depends on NetworkPolicy, which some hosts do not enforce at all (the sandbox
# guard covers hosts that enforce it late, as seen on WSL2 with Docker Desktop).
# Test it for real instead of assuming it.
if "$ROOT/scripts/netpol-check.sh"; then
  echo "NetworkPolicy enforced: the sandbox namespace has no network."
else
  echo "WARNING: NetworkPolicy is NOT enforced on this machine (or the probe was inconclusive)." >&2
  echo "WARNING: sandboxed code can reach the network; 'make smoke' will fail. See RUN_LOCAL.md." >&2
fi

echo "Cluster is up. Agent UI: http://localhost:8080/agent/  (model: $AGENT_MODEL)"
echo "Run 'make smoke' to verify, 'make creds' for demo logins, 'make demo' for the scenario."
