#!/usr/bin/env bash
# The NVC Maps server on Azure: switched on only when needed, so the student credit lasts.
#
#   deploy/azure/server.sh status    is it running, and the address
#   deploy/azure/server.sh start     switch on (the site comes up by itself in a minute)
#   deploy/azure/server.sh stop      switch off: compute is no longer billed
#   deploy/azure/server.sh deploy    switch on if needed, ship the committed code, rebuild, check
#   deploy/azure/server.sh rollback  go back to the release before the last deploy, rebuild, check
#   deploy/azure/server.sh ssh       a shell on the server
#   deploy/azure/server.sh tunnel    Grafana :3000, Prometheus :9090, Alertmanager :9093 and
#                                    the RabbitMQ console :15672 on this computer's localhost
#   deploy/azure/server.sh logs [service]
#
# Needs the Azure CLI signed in (az login), the GitHub CLI (gh) and the key
# ~/.ssh/nvc_maps_azure. Only committed code is shipped (git archive of HEAD of this repository
# and of ../nvc-walk), and only after CI passed for both commits: what runs on the server is
# always a commit that built and passed its tests. The server's secrets live in
# /opt/nvc-maps/.env, created on the first deploy; the Grafana password is
# GRAFANA_ADMIN_PASSWORD of the local .env, the same as for the Grafana of the local stack.
set -euo pipefail

RESOURCE_GROUP=rg-nvc-maps
VM=nvc-maps
HOST=nvc-maps.polandcentral.cloudapp.azure.com
SSH_KEY="$HOME/.ssh/nvc_maps_azure"
SSH_USER=nvc
REMOTE=/opt/nvc-maps
REPO=$(cd "$(dirname "$0")/../.." && pwd)
WEB_REPO=$(cd "$REPO/../nvc-walk" && pwd)
COMPOSE="docker compose -f compose.yaml -f deploy/azure/compose.azure.yaml --env-file $REMOTE/.env"

# The Azure CLI prints Python syntax warnings of its own packages; they are not ours.
export PYTHONWARNINGS=ignore

az_() { az "$@" 2> >(grep -vE "SyntaxWarning|excludedActions|^\s*following actions" >&2); }

power_state() {
  az_ vm get-instance-view -g "$RESOURCE_GROUP" -n "$VM" \
    --query "instanceView.statuses[?starts_with(code, 'PowerState/')].displayStatus | [0]" -o tsv
}

on_server() {
  ssh -i "$SSH_KEY" -o BatchMode=yes -o StrictHostKeyChecking=accept-new -o ConnectTimeout=10 \
    "$SSH_USER@$HOST" "$@"
}

# SSH is open only to the owner's address; a home address changes, so it is renewed first.
allow_my_address() {
  local address
  address=$(curl -fsS https://api.ipify.org)
  az_ network nsg rule update -g "$RESOURCE_GROUP" --nsg-name "${VM}NSG" -n ssh-from-owner \
    --source-address-prefixes "$address/32" -o none
}

wait_for_ssh() {
  for _ in $(seq 1 30); do
    on_server true 2>/dev/null && return 0
    sleep 5
  done
  echo "the server does not answer on SSH" >&2
  return 1
}

start() {
  if [ "$(power_state)" != "VM running" ]; then
    echo "switching the server on…"
    az_ vm start -g "$RESOURCE_GROUP" -n "$VM" -o none
  fi
  allow_my_address
  wait_for_ssh
  echo "on: https://$HOST"
}

stop() {
  echo "switching the server off…"
  az_ vm deallocate -g "$RESOURCE_GROUP" -n "$VM" -o none
  echo "off: compute is no longer billed (the disk and the address cost about \$8 a month)"
}

status() {
  echo "$(power_state): https://$HOST"
}

# The committed state of a repository, refused if it has changes that are not committed.
committed() {
  local repo=$1
  if [ -n "$(git -C "$repo" status --porcelain)" ]; then
    echo "$repo has changes that are not committed: commit them first" >&2
    return 1
  fi
  git -C "$repo" rev-parse --short HEAD
}

# CI of the commit finished and passed; a red, running or missing run stops the deploy.
ci_passed() {
  local repo=$1 sha result
  sha=$(git -C "$repo" rev-parse HEAD)
  result=$(cd "$repo" && gh run list --commit "$sha" --workflow ci.yml --limit 1 \
    --json status,conclusion --jq '.[0] | "\(.status) \(.conclusion)"')
  if [ "$result" != "completed success" ]; then
    echo "$(basename "$repo") ${sha:0:7}: CI is '${result:-not run}', not green — push and wait for it" >&2
    return 1
  fi
}

# The release before stays next to the new one as $name.prev, for a rollback.
ship() {
  local repo=$1 name=$2 sha
  sha=$(git -C "$repo" rev-parse --short HEAD)
  git -C "$repo" archive --format=tar HEAD |
    on_server "rm -rf $REMOTE/$name.new && mkdir -p $REMOTE/$name.new && tar -x -C $REMOTE/$name.new \
      && echo $sha > $REMOTE/$name.new/REVISION \
      && rm -rf $REMOTE/$name.prev && { test ! -d $REMOTE/$name || mv $REMOTE/$name $REMOTE/$name.prev; } \
      && mv $REMOTE/$name.new $REMOTE/$name"
}

# Build and start what is in $REMOTE, then wait until the site answers over HTTPS. The migrate
# service runs the database migrations before the API starts.
rebuild() {
  echo "building and starting (the first time takes several minutes)…"
  on_server "cd $REMOTE/neuralVideoCartography && $COMPOSE up -d --build --remove-orphans \
    && docker image prune -f >/dev/null"
  for _ in $(seq 1 60); do
    if curl -fsS -o /dev/null "https://$HOST/api/health"; then
      return 0
    fi
    sleep 5
  done
  echo "the site does not answer yet: deploy/azure/server.sh logs" >&2
  return 1
}

# The commits that run on the server now.
revisions() {
  on_server "cd $REMOTE && echo neuralVideoCartography \$(cat neuralVideoCartography/REVISION 2>/dev/null) \
    and nvc-walk \$(cat nvc-walk/REVISION 2>/dev/null)"
}

# The server's .env, made once: passwords from the server's own random source, never shipped.
ensure_secrets() {
  on_server "test -f $REMOTE/.env || (umask 077 && {
    for key in POSTGRES_PASSWORD NVC_ADMIN_PASSWORD NVC_APP_PASSWORD NVC_SUPPORT_PASSWORD \
      RABBITMQ_PASSWORD REDIS_PASSWORD; do
      echo \"\$key=\$(openssl rand -hex 24)\"
    done
    echo NVC_DOMAIN=$HOST
    echo NVC_PUBLIC_URL=https://$HOST
    echo TELEGRAM_BOT_TOKEN=
    echo TELEGRAM_CHAT_ID=
  } > $REMOTE/.env && echo 'secrets created in $REMOTE/.env')"
}

# GRAFANA_ADMIN_PASSWORD of the local .env goes into the server's .env through stdin, so it
# never appears on a command line.
sync_grafana_password() {
  local password
  password=$(grep -E '^GRAFANA_ADMIN_PASSWORD=' "$REPO/.env" | cut -d= -f2- || true)
  if [ -z "$password" ]; then
    echo "GRAFANA_ADMIN_PASSWORD is not set in $REPO/.env: the server keeps its Grafana password"
    return 0
  fi
  printf '%s\n' "$password" | on_server "umask 077 && read -r value \
    && { grep -v '^GRAFANA_ADMIN_PASSWORD=' $REMOTE/.env; echo \"GRAFANA_ADMIN_PASSWORD=\$value\"; } \
      > $REMOTE/.env.new && mv $REMOTE/.env.new $REMOTE/.env"
}

deploy() {
  local service web
  service=$(committed "$REPO")
  web=$(committed "$WEB_REPO")
  ci_passed "$REPO"
  ci_passed "$WEB_REPO"
  start
  echo "shipping neuralVideoCartography ${service} and nvc-walk ${web}…"
  ship "$REPO" neuralVideoCartography
  ship "$WEB_REPO" nvc-walk
  ensure_secrets
  sync_grafana_password
  rebuild
  echo "deployed neuralVideoCartography ${service} and nvc-walk ${web}: https://${HOST}"
}

# The release before the last deploy comes back; the last one becomes the one to go back to.
# Migrations are not undone: they only add, so the older code runs on the newer schema.
rollback() {
  start
  on_server "cd $REMOTE && for name in neuralVideoCartography nvc-walk; do
      test -d \$name.prev || { echo \"there is no release before this one\" >&2; exit 1; }
    done && for name in neuralVideoCartography nvc-walk; do
      mv \$name \$name.undo && mv \$name.prev \$name && mv \$name.undo \$name.prev
    done"
  rebuild
  echo "rolled back: $(revisions)"
}

tunnel() {
  allow_my_address
  echo "Grafana http://localhost:3000 (admin, GRAFANA_ADMIN_PASSWORD of the local .env)"
  echo "Prometheus :9090 · Alertmanager :9093 · RabbitMQ :15672"
  echo "(Ctrl+C closes the tunnel)"
  ssh -i "$SSH_KEY" -N -L 3000:localhost:3000 -L 9090:localhost:9090 -L 9093:localhost:9093 \
    -L 15672:localhost:15672 "$SSH_USER@$HOST"
}

case "${1:-status}" in
  status) status ;;
  start) start ;;
  stop) stop ;;
  deploy) deploy ;;
  rollback) rollback ;;
  ssh) allow_my_address && ssh -i "$SSH_KEY" "$SSH_USER@$HOST" ;;
  tunnel) tunnel ;;
  logs) on_server "cd $REMOTE/neuralVideoCartography && $COMPOSE logs --tail 100 ${2:-}" ;;
  *)
    sed -n '2,17p' "$0"
    exit 1
    ;;
esac
