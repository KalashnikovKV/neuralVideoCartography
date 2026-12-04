# Getting started

## What the API is

The job service of NVC Maps. A phone sends a capture of a place (video, camera poses, LiDAR
depth); the service queues it, a worker builds a map package from it (`map.glb`,
`collision.glb`, `manifest.json`, `bounds.json`, `report.json`), and the phone or a signed-in
browser reads the status and downloads the files.

- 19 operations over HTTP. The contract is [OpenAPI 3.1](../reference/openapi.json); every
  endpoint is in [reference/endpoints.md](../reference/endpoints.md), the two that are not JSON
  calls included: see [The health check and the reviewer link](#the-health-check-and-the-reviewer-link).
- There are no accounts. A phone registers once and gets a device key. A browser signs in with a
  QR code that the phone approves, with a one-time link of the team, or with the reviewer link.
- Errors are `{"detail": "text"}`; see [concepts/errors.md](../concepts/errors.md).

## Base URLs

From the `servers` list of [openapi.json](../reference/openapi.json):

| URL | What |
| --- | ---- |
| `http://localhost:8000` | The local stack (`docker compose up`) |
| `https://nvc-maps.polandcentral.cloudapp.azure.com` | Azure server, switched on for reviews only |

The examples use two shell variables:

```bash
BASE=http://localhost:8000
KEY=...   # the device key from step 1 below; never commit it
```

## Run the local stack

You need Docker. From the repository root:

```bash
cp .env.example .env          # then fill in the passwords once
docker compose up --build
```

The web client and the API answer on <http://localhost:8000>. nginx forwards `/api/` and `/t/`
to the API. The API itself is not published on another port. Check it:

```bash
curl -s $BASE/api/health
# {"status":"ok"}
```

Stop with `docker compose down`.

## The health check and the reviewer link

Two operations are not calls a client makes with JSON, but they are part of the contract and are
in [`endpoints.md`](../reference/endpoints.md) like the others.

| Route | What |
| --- | --- |
| `GET /api/health` | Liveness check, used by the container health check. Answers `{"status":"ok"}`. |
| `GET /t/{token}` | The reviewer link. A browser route, not JSON: it answers 303 and redirects to `/maps` with a session cookie, or to `/login?link=expired` when the link is unknown or expired. |

## Get a credential

### Option A: a device key (what the phone does)

```bash
curl -s -X POST $BASE/api/devices
# {"device_key":"q8VZ3n0bA1xW7cT5mR2kLp9sYd4fHj6uEgNo-_iQtKc"}
KEY=<the value of device_key>
```

The key is shown once. The service keeps only its hash, so a lost key cannot be recovered.
Limit: 10 registrations an hour per address ([concepts/rate-limits.md](../concepts/rate-limits.md)).
[`POST /api/devices`](../reference/endpoints.md#post-apidevices)

### Option B: a reviewer session (a browser workspace with sample captures)

The team issues the reviewer link:

```bash
docker compose exec api nvc-service test-link
# http://localhost:8000/t/<token>
```

Each new `test-link` ends the previous link and all open reviewer sessions. Take a session with
`curl`, keeping the cookie in a file:

```bash
curl -s -i -c jar.txt $BASE/t/<token>
# HTTP/1.1 303 See Other
# location: /maps
# set-cookie: nvc_session=...; HttpOnly; Max-Age=604800; Path=/; SameSite=lax
```

This is the local stack over plain HTTP. Over HTTPS the cookie is `__Host-nvc_session` and has
`Secure`.

Later calls send the cookie with `-b jar.txt`. Or open the link in a browser.

### Option C: a one-time link of the team

```bash
docker compose exec api nvc-service login-link
# device key: ...            (printed only when it makes a new device)
# http://localhost:8000/auth/<token>
```

The link works once, for 10 minutes. A browser trades it with
[`POST /api/auth/redeem`](../reference/endpoints.md#post-apiauthredeem); see
[browser-sign-in.md](browser-sign-in.md).

## First calls

With a device key:

```bash
# Who am I
curl -s -H "Authorization: Bearer $KEY" $BASE/api/session
# {"kind":"device","can_upload":true}

# My jobs (a new phone has none)
curl -s -H "Authorization: Bearer $KEY" $BASE/api/jobs
# []

# Only the jobs that failed
curl -s -H "Authorization: Bearer $KEY" "$BASE/api/jobs?status=fail"
```

An answer without credentials:

```bash
curl -s -i $BASE/api/jobs
# HTTP/1.1 401 Unauthorized
# {"detail":"You are not signed in. Open the sign-in page and scan its QR code with the NVC Maps app."}
```

With a reviewer session:

```bash
curl -s -b jar.txt $BASE/api/samples
curl -s -b jar.txt -X POST $BASE/api/samples/<id>/build   # an id from GET /api/samples
```

Send a capture and follow the build: [phone-integration.md](phone-integration.md) or the script
[examples/phone-flow.sh](../examples/phone-flow.sh). The reviewer path is scripted in
[examples/reviewer-flow.sh](../examples/reviewer-flow.sh).

## Swagger UI

Swagger UI is at `/api/docs` and the raw document at `/api/openapi.json` when the API runs with
`NVC_API_DOCS=1`. The code default is off; `compose.yaml` sets it for the `api` service, so the
local stack and the Azure server both serve them.

Without it, read [reference/endpoints.md](../reference/endpoints.md) or load
[reference/openapi.json](../reference/openapi.json) in any OpenAPI tool.

## Where to go next

| You want to | Read |
| ----------- | ---- |
| Build a phone-like client | [phone-integration.md](phone-integration.md) |
| Sign a browser in | [browser-sign-in.md](browser-sign-in.md) |
| Understand credentials | [../concepts/authentication.md](../concepts/authentication.md) |
| Handle failures | [../concepts/errors.md](../concepts/errors.md), [../concepts/rate-limits.md](../concepts/rate-limits.md) |
| See how it fits together | [../architecture.md](../architecture.md) |
