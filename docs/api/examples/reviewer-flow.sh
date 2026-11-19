#!/usr/bin/env bash
# What a reviewer does in the browser, with curl: open the reviewer link, build a sample
# capture, wait for the map, download the package.
#
#   docs/api/examples/reviewer-flow.sh <reviewer link>
#
# The reviewer link is what `nvc-service test-link` printed, e.g. http://localhost:8000/t/<token>.
# Needs curl and jq. The answers are saved to ./nvc-example/reviewer/ (OUT=... to change it).
set -euo pipefail

LINK=${1:?usage: reviewer-flow.sh <reviewer link>}
BASE=${LINK%%/t/*}
OUT=${OUT:-./nvc-example/reviewer}
mkdir -p "$OUT"
JAR="$OUT/cookies.txt"

call() {
  local file=$1 status
  shift
  status=$(curl -sS -b "$JAR" -c "$JAR" -o "$file" -w '%{http_code}' "$@")
  case $status in
    2??) echo "$status" ;;
    *) echo "HTTP $status: $(cat "$file")" >&2; return 1 ;;
  esac
}

# 1. Open the link: 303 to /maps with the session cookie of a new reviewer workspace, kept for
#    7 days. A browser that is signed in already keeps its session.
curl -sS -c "$JAR" -o /dev/null -w 'the link answered %{http_code} → %{redirect_url}\n' "$LINK"

# 2. A reviewer workspace may not send captures, only build the samples.
call "$OUT/session.json" "$BASE/api/session" >/dev/null
echo "session: $(jq -c . "$OUT/session.json")"

# 3. The sample captures recorded with the phone app.
call "$OUT/samples.json" "$BASE/api/samples" >/dev/null
jq -r '.[] | "  sample \(.id): \(.label)"' "$OUT/samples.json"
SAMPLE=$(jq -r '.[0].id' "$OUT/samples.json")

# 4. Build the first one. Browsers send Origin on POST; the service accepts only its own.
status=$(call "$OUT/job-created.json" -X POST -H "Origin: $BASE" \
  "$BASE/api/samples/$SAMPLE/build")
JOB=$(jq -r .id "$OUT/job-created.json")
echo "HTTP $status: job $JOB is $(jq -r .status "$OUT/job-created.json")"

# 5. Wait for it: the browser asks every 3 seconds.
while :; do
  call "$OUT/job.json" "$BASE/api/jobs/$JOB" >/dev/null
  state=$(jq -r .status "$OUT/job.json")
  echo "  $state"
  case $state in success | fail) break ;; esac
  sleep 3
done
if [ "$state" = fail ]; then
  echo "the build failed: $(jq -r .reason "$OUT/job.json")"
  exit 0
fi

# 6. The whole package in one zip, named after the job.
call "$OUT/$JOB.zip" "$BASE/api/jobs/$JOB/files/package.zip" >/dev/null
echo "package saved to $OUT/$JOB.zip ($(wc -c < "$OUT/$JOB.zip" | tr -d ' ') bytes)"

# 7. Sign out; the cookie stops working at once. Signing out twice is not an error.
call /dev/null -X DELETE -H "Origin: $BASE" "$BASE/api/session" >/dev/null
echo "signed out"
