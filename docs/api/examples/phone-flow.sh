#!/usr/bin/env bash
# What the phone app does, with curl: register, send a capture, wait for the map, download it.
#
#   docs/api/examples/phone-flow.sh <capture.zip> [base URL]
#
# The base URL defaults to the local stack (docker compose up): http://localhost:8000.
# Needs curl and jq. The answers are saved to ./nvc-example/phone/ (OUT=... to change it).
set -euo pipefail

BUNDLE=${1:?usage: phone-flow.sh <capture.zip> [base URL]}
BASE=${2:-http://localhost:8000}
OUT=${OUT:-./nvc-example/phone}
mkdir -p "$OUT"

# Fail on an error answer, but show what the service said.
call() {
  local file=$1 status
  shift
  status=$(curl -sS -o "$file" -w '%{http_code}' "$@")
  case $status in
    2??) echo "$status" ;;
    *) echo "HTTP $status: $(cat "$file")" >&2; return 1 ;;
  esac
}

# 1. Register the phone. The device key is shown once; it is the only key to this phone's maps,
#    so keep it secret (the app keeps it in the Keychain).
call "$OUT/device.json" -X POST "$BASE/api/devices" >/dev/null
KEY=$(jq -r .device_key "$OUT/device.json")
AUTH=(-H "Authorization: Bearer $KEY")
echo "registered a device"

# 2. Who am I: a device that may send captures.
call "$OUT/session.json" "${AUTH[@]}" "$BASE/api/session" >/dev/null
echo "session: $(jq -c . "$OUT/session.json")"

# 3. Send the capture. 201: a new job; 200: this phone sent the same zip before.
status=$(call "$OUT/job-created.json" "${AUTH[@]}" -F "bundle=@$BUNDLE;type=application/zip" \
  "$BASE/api/jobs")
JOB=$(jq -r .id "$OUT/job-created.json")
echo "HTTP $status: job $JOB is $(jq -r .status "$OUT/job-created.json")"

# 4. Wait for the build: queued → running → success or fail. The app asks every 5 seconds.
while :; do
  call "$OUT/job.json" "${AUTH[@]}" "$BASE/api/jobs/$JOB" >/dev/null
  state=$(jq -r .status "$OUT/job.json")
  echo "  $state"
  case $state in success | fail) break ;; esac
  sleep 5
done

# 5. A failed build says why and what to do; a successful one has its package.
if [ "$state" = fail ]; then
  echo "the build failed: $(jq -r .reason "$OUT/job.json")"
  exit 0
fi
for name in map.glb collision.glb manifest.json bounds.json report.json; do
  call "$OUT/$name" "${AUTH[@]}" "$BASE/api/jobs/$JOB/files/$name" >/dev/null
done
echo "package saved to $OUT: $(cd "$OUT" && ls map.glb collision.glb manifest.json bounds.json report.json | tr '\n' ' ')"

# 6. All jobs of this phone, newest first.
call "$OUT/jobs.json" "${AUTH[@]}" "$BASE/api/jobs" >/dev/null
echo "this phone has $(jq length "$OUT/jobs.json") job(s)"
