#!/usr/bin/env bash
# Upgrade OpenHands stack 1.36.0 -> 1.59.0 (deploy phase).
# Prereq: `docker build` of openhands-agent-server-collosus:1.59.0 complete.
#
# This script:
#   1. verifies the new image exists
#   2. REFUSES to proceed if an agent-server sandbox is actively running
#      (unless FORCE=1) — do not yank the app out from under a live conversation
#   3. recreates openhands-app with the platform :latest image (now 1.59.x)
#      + AGENT_SERVER_IMAGE_TAG=1.59.0, carrying over ALL other env verbatim
#   4. runs ops/api_probe.py drift guard and reports the new version
#
# The dry-run sandbox (1.36.0) is unaffected by the app restart; it finishes
# on its own and its committed work lives in git.
set -euo pipefail
cd "$(dirname "$0")/.."

TAG="${TAG:-1.59.0}"
REPO="${REPO:-openhands-agent-server-collosus}"
NEW_IMAGE="$REPO:$TAG"

echo "== 1. image check =="
docker image inspect "$NEW_IMAGE" >/dev/null
echo "ok: $NEW_IMAGE present ($(docker image inspect --format '{{.Size}}' "$NEW_IMAGE" | awk '{printf "%.1fGB", $1/1e9}'))"

echo "== 2. live-sandbox guard =="
live=$(docker ps --filter name=oh-agent-server --format '{{.Names}} {{.Status}}' | grep -v Paused || true)
if [ -n "$live" ] && [ "${FORCE:-0}" != "1" ]; then
  echo "REFUSING: live sandboxes found (FORCE=1 to override):"
  echo "$live"
  exit 1
fi
[ -n "$live" ] && echo "FORCE=1 set, proceeding past: $live" || echo "no live sandboxes"

echo "== 3. capture current app config =="
CUR=openhands-app
envs=$(docker inspect "$CUR" --format '{{range .Config.Env}}{{println .}}{{end}}')
# rebuild -e list, overriding the tag
ENV_ARGS=""
while IFS= read -r e; do
  case "$e" in
    AGENT_SERVER_IMAGE_TAG=*) ENV_ARGS="$ENV_ARGS -e AGENT_SERVER_IMAGE_TAG=$TAG" ;;
    AGENT_SERVER_IMAGE_REPOSITORY=*) : ;;   # replaced below
    *) [ -n "$e" ] && ENV_ARGS="$ENV_ARGS -e \"$e\"" ;;
  esac
done <<< "$envs"
ENV_ARGS="$ENV_ARGS -e AGENT_SERVER_IMAGE_REPOSITORY=$REPO -e AGENT_SERVER_IMAGE_TAG=$TAG"

docker stop "$CUR"
docker rm "$CUR"
docker run -d --name "$CUR" \
  --add-host host.docker.internal:host-gateway \
  -p 3000:3000 \
  -v /home/rmholston/.openhands:/.openhands \
  -v /home/rmholston/.openhands/skills:/root/.openhands/skills \
  -v /var/run/docker.sock:/var/run/docker.sock \
  $ENV_ARGS \
  docker.openhands.dev/openhands/openhands:latest

echo "app recreated; waiting for health..."
for i in $(seq 1 30); do
  sleep 5
  if curl -sf http://127.0.0.1:3000/api/health >/dev/null 2>&1; then
    echo "healthy after ~$((i*5))s"
    break
  fi
  [ "$i" = 30 ] && { echo "FAIL: app not healthy after 150s"; exit 1; }
done

echo "== 4. drift probe =="
.venv/bin/python ops/api_probe.py || echo "PROBE ISSUES — review before next milestone launch"

echo "== DONE =="
echo "New stack: platform :latest + $NEW_IMAGE"
echo "Next: small smoke milestone (<=50 LOC) via ops/launch_milestone.py, then host-side gate."
