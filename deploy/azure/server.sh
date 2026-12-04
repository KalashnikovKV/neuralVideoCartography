#!/usr/bin/env bash
# The NVC Maps server on Azure: switched on only when needed, so the student credit lasts.
#
#   deploy/azure/server.sh plan      what provision would change in Azure (what-if, changes nothing)
#   deploy/azure/server.sh provision create or update the Azure resources from main.bicep
#   deploy/azure/server.sh vault-init put the server's secrets into Key Vault (once per environment)
#   deploy/azure/server.sh status    is it running, and the address
#   deploy/azure/server.sh start     switch on (the site comes up by itself in a minute)
#   deploy/azure/server.sh stop      switch off: compute is no longer billed
#   deploy/azure/server.sh deploy    switch on if needed, ship the committed code, rebuild, check
#   deploy/azure/server.sh rollback  go back to the release before the last deploy, rebuild, check
#   deploy/azure/server.sh ssh       a shell on the server
#   deploy/azure/server.sh tunnel    Grafana :3000, Prometheus :9090, Alertmanager :9093 and
#                                    the RabbitMQ console :15672 on this computer's localhost
#   deploy/azure/server.sh backup    dump the database to Blob Storage (deploy does it too)
#   deploy/azure/server.sh restore-check  restore the newest backup into a scratch database
#   deploy/azure/server.sh logs [service]
#
# Needs the Azure CLI signed in (az login), the GitHub CLI (gh) and the key
# ~/.ssh/nvc_maps_azure. Only committed code is shipped (git archive of HEAD of this repository
# and of ../nvc-walk), and only after CI passed for both commits: what runs on the server is
# always a commit that built and passed its tests. The Azure resources are described in
# deploy/azure/main.bicep. The server's secrets live in Key Vault: at each deploy the VM reads
# them with its managed identity and writes /opt/nvc-maps/.env for compose; the Grafana password
# is GRAFANA_ADMIN_PASSWORD of the local .env, the same as for the Grafana of the local stack.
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
DEPLOYMENT=nvc-maps
# The compose secrets generated for a new environment; GRAFANA_ADMIN_PASSWORD comes from .env.
SECRETS="POSTGRES_PASSWORD NVC_ADMIN_PASSWORD NVC_APP_PASSWORD NVC_SUPPORT_PASSWORD RABBITMQ_PASSWORD REDIS_PASSWORD"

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

# The server's own settings that compose cannot set, each installed only when the file in the
# repository differs from the one on the server:
# - the journal with the container logs keeps 30 days;
# - SSH is key-only, without root login or X11 (sshd -t checks it first; a bad file is removed);
# - the containers cannot reach the instance metadata service, and so not the VM's identity.
host_setup() {
  local files=$REMOTE/neuralVideoCartography/deploy/azure
  local journal=/etc/systemd/journald.conf.d/90-nvc-retention.conf
  local sshd=/etc/ssh/sshd_config.d/10-nvc-hardening.conf
  local metadata=/etc/systemd/system/nvc-block-metadata.service
  on_server "set -e
    cmp -s $files/journald-retention.conf $journal || {
      sudo install -D -m 644 $files/journald-retention.conf $journal
      sudo systemctl restart systemd-journald
      echo 'journal: logs are kept 30 days, at most 1 GB'; }
    cmp -s $files/sshd-hardening.conf $sshd || {
      sudo install -D -m 644 $files/sshd-hardening.conf $sshd
      if sudo sshd -t; then
        if sudo systemctl reload ssh; then
          echo 'ssh: keys only, no root login, no X11'
        else
          echo 'ssh: settings installed; the daemon was not reloaded, they apply when it starts'
        fi
      else
        sudo rm -f $sshd
        echo 'ssh: the new settings did not pass sshd -t and were not applied' >&2
      fi; }
    # Also when the file is there but the unit is not running: a failed start is tried again.
    cmp -s $files/block-metadata.service $metadata \
      && systemctl is-enabled --quiet nvc-block-metadata.service \
      && systemctl is-active --quiet nvc-block-metadata.service || {
      sudo install -D -m 644 $files/block-metadata.service $metadata
      sudo systemctl daemon-reload
      sudo systemctl enable nvc-block-metadata.service 2>/dev/null
      sudo systemctl restart nvc-block-metadata.service
      echo 'containers: the instance metadata service is blocked'; }"
}

# The commits that run on the server now.
revisions() {
  on_server "cd $REMOTE && echo neuralVideoCartography \$(cat neuralVideoCartography/REVISION 2>/dev/null) \
    and nvc-walk \$(cat nvc-walk/REVISION 2>/dev/null)"
}

# --- Azure resources (deploy/azure/main.bicep) ---------------------------------------------

bicep_parameters() {
  local disk
  # An existing VM keeps the name Azure gave its disk; a new one gets <name>-osdisk.
  disk=$(az_ vm show -g "$RESOURCE_GROUP" -n "$VM" --query storageProfile.osDisk.name -o tsv \
    2>/dev/null || echo "$VM-osdisk")
  echo "sshPublicKey=$(cat "$SSH_KEY.pub")"
  echo "sshSourceAddress=$(curl -fsS https://api.ipify.org)"
  echo "ownerObjectId=$(az_ ad signed-in-user show --query id -o tsv)"
  echo "osDiskName=$disk"
}

plan() {
  local parameters=()
  while IFS= read -r line; do parameters+=("$line"); done < <(bicep_parameters)
  az_ deployment group what-if -g "$RESOURCE_GROUP" -n "$DEPLOYMENT" \
    -f "$REPO/deploy/azure/main.bicep" -p "${parameters[@]}"
}

provision() {
  local parameters=()
  az_ group create -n "$RESOURCE_GROUP" -l polandcentral --tags project=nvc-maps -o none
  while IFS= read -r line; do parameters+=("$line"); done < <(bicep_parameters)
  az_ deployment group create -g "$RESOURCE_GROUP" -n "$DEPLOYMENT" \
    -f "$REPO/deploy/azure/main.bicep" -p "${parameters[@]}" \
    --query properties.outputs -o jsonc
  harden_disk
}

# The OS disk is made by the VM, not by the template, so its export settings are set here: no
# download link (SAS) can be issued for it, from any network.
harden_disk() {
  local disk
  disk=$(az_ vm show -g "$RESOURCE_GROUP" -n "$VM" --query storageProfile.osDisk.name -o tsv)
  az_ disk update -g "$RESOURCE_GROUP" -n "$disk" --network-access-policy DenyAll \
    --public-network-access Disabled -o none
  echo "disk $disk: export denied"
}

# Names of the vault and the storage account, as the deployment made them.
output() {
  az_ deployment group show -g "$RESOURCE_GROUP" -n "$DEPLOYMENT" \
    --query "properties.outputs.$1.value" -o tsv
}

# --- Secrets: Key Vault is the only place they are kept ------------------------------------

secret_name() { echo "$1" | tr 'A-Z_' 'a-z-'; }

# Store one value from a file (never from a command line) and remove the file.
store_secret() {
  local vault=$1 name=$2 file=$3
  az_ keyvault secret set --vault-name "$vault" -n "$name" --file "$file" -o none
  rm -f "$file"
}

# Each secret that the vault lacks: taken from the server's old .env if there is one (moving
# an existing server), else a new random one. Values pass through files of mode 600 only.
vault_init() {
  local vault key name file
  vault=$(output vaultName)
  start
  for key in $SECRETS; do
    name=$(secret_name "$key")
    if az_ keyvault secret show --vault-name "$vault" -n "$name" --query id -o tsv >/dev/null 2>&1; then
      echo "$name: already in $vault"
      continue
    fi
    file=$(mktemp)
    on_server "test -f $REMOTE/.env && grep -E '^$key=' $REMOTE/.env | cut -d= -f2- | tr -d '\n' || true" > "$file"
    if [ -s "$file" ]; then
      store_secret "$vault" "$name" "$file" && echo "$name: moved from the server's .env"
    else
      openssl rand -hex 24 | tr -d '\n' > "$file"
      store_secret "$vault" "$name" "$file" && echo "$name: new"
    fi
  done
}

# GRAFANA_ADMIN_PASSWORD of the local .env goes to the vault when it differs from what is there.
sync_grafana_password() {
  local vault password current file
  vault=$(output vaultName)
  password=$(grep -E '^GRAFANA_ADMIN_PASSWORD=' "$REPO/.env" | cut -d= -f2- || true)
  if [ -z "$password" ]; then
    echo "GRAFANA_ADMIN_PASSWORD is not set in $REPO/.env: the vault keeps its Grafana password"
    return 0
  fi
  current=$(az_ keyvault secret show --vault-name "$vault" -n grafana-admin-password \
    --query value -o tsv 2>/dev/null || true)
  if [ "$current" != "$password" ]; then
    file=$(mktemp)
    printf '%s' "$password" > "$file"
    store_secret "$vault" grafana-admin-password "$file" && echo "grafana-admin-password: updated"
  fi
}

# The VM writes the compose .env from the vault with its own identity.
env_from_vault() {
  on_server "python3 $REMOTE/neuralVideoCartography/deploy/azure/azure_rest.py env $(output vaultName) \
    $REMOTE/.env NVC_DOMAIN=$HOST NVC_PUBLIC_URL=https://$HOST TELEGRAM_BOT_TOKEN= TELEGRAM_CHAT_ID="
}

# --- Backups: pg_dump of the running database to the db-backups container -----------------

backup() {
  local account
  account=$(output storageName)
  on_server "cd $REMOTE/neuralVideoCartography && if [ -z \"\$($COMPOSE ps --status running -q db </dev/null)\" ]; then
      echo 'no database running: nothing to back up'
    else
      file=\$(mktemp) && $COMPOSE exec -T db pg_dump -U postgres -Fc nvc </dev/null > \$file \
        && python3 deploy/azure/azure_rest.py put $account db-backups \
          nvc-\$(date -u +%Y%m%dT%H%M%SZ)-\$(cat REVISION 2>/dev/null || echo unknown).dump \$file
      status=\$?; rm -f \$file; exit \$status
    fi"
}

# The newest backup restored into a scratch database: the backups can really be read back.
restore_check() {
  local account
  account=$(output storageName)
  start
  on_server "cd $REMOTE/neuralVideoCartography && file=\$(mktemp) \
    && python3 deploy/azure/azure_rest.py get-latest $account db-backups nvc- \$file \
    && $COMPOSE exec -T db sh -c 'dropdb -U postgres --if-exists nvc_restore_check && createdb -U postgres nvc_restore_check' </dev/null \
    && $COMPOSE exec -T db pg_restore -U postgres --no-owner -d nvc_restore_check < \$file \
    && $COMPOSE exec -T db psql -U postgres -d nvc_restore_check -At \
      -c \"select 'restored: ' || (select count(*) from jobs) || ' jobs, ' || (select count(*) from owners) || ' owners'\" </dev/null
    status=\$?
    $COMPOSE exec -T db dropdb -U postgres --if-exists nvc_restore_check </dev/null; rm -f \$file; exit \$status"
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
  host_setup
  sync_grafana_password
  env_from_vault
  # The database as it was before this release's migrations run.
  backup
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
  plan) plan ;;
  provision) provision ;;
  vault-init) vault_init ;;
  backup) start && backup ;;
  restore-check) restore_check ;;
  start) start ;;
  stop) stop ;;
  deploy) deploy ;;
  rollback) rollback ;;
  ssh) allow_my_address && ssh -i "$SSH_KEY" "$SSH_USER@$HOST" ;;
  tunnel) tunnel ;;
  logs) on_server "cd $REMOTE/neuralVideoCartography && $COMPOSE logs --tail 100 ${2:-}" ;;
  *)
    sed -n '2,25p' "$0"
    exit 1
    ;;
esac
