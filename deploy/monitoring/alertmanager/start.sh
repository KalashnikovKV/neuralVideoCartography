#!/bin/sh
# Entrypoint of the alertmanager container (busybox sh).
# Renders alertmanager.yml.template into /tmp/alertmanager.yml and starts
# Alertmanager. Telegram is enabled only when TELEGRAM_BOT_TOKEN and
# TELEGRAM_CHAT_ID are both non-empty. The token is never printed.
set -eu

TEMPLATE="${ALERTMANAGER_TEMPLATE:-/etc/alertmanager/alertmanager.yml.template}"
OUT=/tmp/alertmanager.yml

# Drop whitespace and carriage returns that sneak in from .env files.
TOKEN=$(printf '%s' "${TELEGRAM_BOT_TOKEN:-}" | tr -d ' \t\r\n')
CHAT=$(printf '%s' "${TELEGRAM_CHAT_ID:-}" | tr -d ' \t\r\n')

if [ -n "$TOKEN" ] && [ -n "$CHAT" ]; then
  # Reject unexpected characters so nothing can break the YAML or the sed call.
  case "$TOKEN" in
    *[!A-Za-z0-9:_-]*) echo "alertmanager: TELEGRAM_BOT_TOKEN has unexpected characters" >&2; exit 1 ;;
  esac
  case "$CHAT" in
    ''|*[!0-9-]*|*?-*|-) echo "alertmanager: TELEGRAM_CHAT_ID must be a number" >&2; exit 1 ;;
  esac
  sed -e 's/^#TG#//' \
      -e "s|__TELEGRAM_BOT_TOKEN__|$TOKEN|" \
      -e "s|__TELEGRAM_CHAT_ID__|$CHAT|" \
      "$TEMPLATE" > "$OUT"
  echo "alertmanager: Telegram notifications enabled"
else
  sed -e '/^#TG#/d' "$TEMPLATE" > "$OUT"
  echo "alertmanager: TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID is empty, notifications are off (alerts are visible only in the Alertmanager UI and Grafana)"
fi

exec /bin/alertmanager --config.file="$OUT" --storage.path=/alertmanager
