# Monitoring

Prometheus, Alertmanager and Grafana for the NVC Maps job service (api, worker, RabbitMQ).

## Files

| File | Purpose |
| --- | --- |
| `prometheus/prometheus.yml` | Scrape config (15 s): api, worker, rabbitmq (`/metrics/per-object`), prometheus, alertmanager. |
| `prometheus/alerts.yml` | Alert rules, group `nvc-maps` (critical and warning). |
| `prometheus/alerts.test.yml` | `promtool` unit tests for every rule. |
| `alertmanager/alertmanager.yml.template` | Alertmanager config with an optional Telegram receiver. |
| `alertmanager/start.sh` | Container entrypoint: renders the template into `/tmp/alertmanager.yml` and starts Alertmanager. |
| `grafana/provisioning/datasources/prometheus.yml` | Datasource `Prometheus` (uid `prometheus`). |
| `grafana/provisioning/dashboards/dashboards.yml` | Loads dashboards from `/var/lib/grafana/dashboards` into the folder `NVC Maps`. |
| `grafana/dashboards/nvc-maps.json` | Dashboard `NVC Maps service` (uid `nvc-maps`). |

## Ports (published on localhost only)

| Service | URL |
| --- | --- |
| Grafana | http://127.0.0.1:3000 |
| Prometheus | http://127.0.0.1:9090 |
| Alertmanager | http://127.0.0.1:9093 |
| RabbitMQ management | http://127.0.0.1:15672 |

## Telegram notifications

1. In Telegram, talk to @BotFather, send `/newbot` and copy the bot token.
2. Send any message to your new bot (or add it to a group), then open
   `https://api.telegram.org/bot<TOKEN>/getUpdates` and copy the numeric `chat.id`
   (group ids are negative).
3. Put both values in `.env`:

   ```
   TELEGRAM_BOT_TOKEN=123456:ABC...
   TELEGRAM_CHAT_ID=123456789
   ```
4. Recreate the alertmanager container. If either value is empty, notifications are
   off and alerts are visible only in the Alertmanager UI and in Grafana; the
   container log says so in one line.

## Seeing a test alert

Stop the worker (`docker compose stop worker`): after about 2 minutes `NvcWorkerDown`
fires (and `NvcNoBuildConsumer` after the same time). Watch it in Prometheus
(Alerts page), Alertmanager (port 9093) and Telegram. Start the worker again to see the
resolved message. To send a message without waiting:

```
docker compose exec alertmanager amtool alert add TestAlert severity=warning \
  --annotation=summary="Test alert" --annotation=description="Manual test" \
  --alertmanager.url=http://localhost:9093
```

## Validation

Run from this folder (`deploy/monitoring`).

```
# Prometheus config and rules
docker run --rm -v "$PWD/prometheus:/etc/prometheus:ro" --entrypoint /bin/promtool prom/prometheus:v3.16.0 check config /etc/prometheus/prometheus.yml
docker run --rm -v "$PWD/prometheus:/etc/prometheus:ro" --entrypoint /bin/promtool prom/prometheus:v3.16.0 check rules /etc/prometheus/alerts.yml

# Rule unit tests
docker run --rm -v "$PWD/prometheus:/etc/prometheus:ro" -w /etc/prometheus --entrypoint /bin/promtool prom/prometheus:v3.16.0 test rules alerts.test.yml

# Alertmanager config, both renderings (without and with Telegram)
docker run --rm -v "$PWD/alertmanager:/etc/alertmanager:ro" --entrypoint /bin/sh prom/alertmanager:v0.35.0 -c 'sh -c "$(sed "s#^exec .*#true#" /etc/alertmanager/start.sh)" && /bin/amtool check-config /tmp/alertmanager.yml'
docker run --rm -e TELEGRAM_BOT_TOKEN=123456:test -e TELEGRAM_CHAT_ID=-100123 -v "$PWD/alertmanager:/etc/alertmanager:ro" --entrypoint /bin/sh prom/alertmanager:v0.35.0 -c 'sh -c "$(sed "s#^exec .*#true#" /etc/alertmanager/start.sh)" && /bin/amtool check-config /tmp/alertmanager.yml'
```
