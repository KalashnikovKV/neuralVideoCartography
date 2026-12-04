# Tutorial: signing a browser in

A browser has no device key. It gets a session cookie in one of three ways (`__Host-nvc_session` over HTTPS, `nvc_session` over plain HTTP, see below):

| Way | For | Where it starts |
| --- | --- | --------------- |
| QR code approved on the phone | Users | `POST /api/pairings` |
| One-time team link | The service team | `POST /api/auth/redeem` |
| Reviewer link | Reviewers | `GET /t/{token}` |

The flow of the first way as a diagram is in [../architecture.md](../architecture.md). The
browser client (`nvc-walk`) implements it in `src/data/pairing.ts`.

## Before you start: the Origin check

The service refuses a cross-site write. For `POST`, `PUT`, `PATCH` and `DELETE`, if the request
has an `Origin` header, it must equal the origin of the service's public URL (`NVC_PUBLIC_URL`;
`http://localhost:8000` in the local stack). Otherwise the answer is `403`:

```json
{"detail": "A request from another site was rejected."}
```

- Browsers always send `Origin` on a `POST`, so a page of another site cannot call these
  endpoints with your cookies.
- A request without an `Origin` header passes. That is how the phone app and `curl` work.
- `GET` requests are not checked. That is why `GET /t/{token}` creates only an empty workspace
  and does not sign anyone out.
- In the local stack open the client at `http://localhost:8000`, not `http://127.0.0.1:8000`: the
  origins differ and the writes are refused.

## 1. QR sign-in

### Start a pairing

```bash
curl -s -i -c jar.txt -X POST $BASE/api/pairings
```

[`POST /api/pairings`](../reference/endpoints.md#post-apipairings) answers `201`:

```json
{
  "code": "KQ7P-4XHM",
  "expires_at": "2026-11-19T10:02:00Z",
  "qr": "nvcmaps://pair?s=Xk3vL9pQ2mN7rT1wY5zA8bC4dE6fG0hJ"
}
```

and sets the pairing cookie: `HttpOnly`, `SameSite=Strict`. Over HTTPS it is `__Host-nvc_pairing`
with `Secure` and `Path=/` (a `__Host-` cookie needs both and has no `Domain`); over plain HTTP it
is `nvc_pairing` with `Path=/api/pairings`. It is valid for 7 minutes (the 2 minutes of the pairing plus a 5 minute window to
take the session after approval). The page cannot read it. It is the secret that takes the
session; the QR code and the code only tell the phone which computer asks.

The service reads the `User-Agent` and shows the phone a short name such as "Chrome on macOS".
The call is limited to 40 an hour per address.

### Show the code

Draw `qr` as a QR code and show `code` under it, so the user can type it if scanning fails. The
code has 8 letters and digits without `0`, `O`, `1` and `I`, shown as `KQ7P-4XHM`. Both live 2
minutes (`expires_at`).

### Poll `claim` every 2 seconds

```bash
curl -s -b jar.txt -c jar.txt -X POST $BASE/api/pairings/claim
```

[`POST /api/pairings/claim`](../reference/endpoints.md#post-apipairingsclaim) answers `200`
with a [`PairingStatus`](../reference/endpoints.md#pairingstatus):

| `status` | Meaning | Browser does |
| -------- | ------- | ------------ |
| `pending` | The phone has not approved yet | Ask again in 2 seconds |
| `connected` | Approved; `Set-Cookie: nvc_session` is in this answer | Stop polling; go on |
| `expired` | The pairing ran out, was already taken, or the browser sent no `nvc_pairing` cookie | Start a new pairing (`nvc-walk` does it without telling the user) |

The session goes only to the browser that holds the `nvc_pairing` cookie, and only once: the
pairing is deleted when it is taken, and the pairing cookie is removed. Seeing the QR code is
not enough to sign in.

While this waits, the phone does `inspect` and `approve`
([phone-integration.md](phone-integration.md#5-approve-a-browser-sign-in)).

### The session

The session cookie: `HttpOnly`, `SameSite=Lax`, `Path=/`, `Max-Age` 7 days. Over HTTPS it is
`__Host-nvc_session` with `Secure` and no `Domain`; over plain HTTP, `nvc_session`. Over HTTPS the
service still accepts a plain `nvc_session` for a session opened before 2026-12-05, and
sign-out clears both names. A cookie jar of a client handles the names by itself. Check it:

```bash
curl -s -b jar.txt $BASE/api/session
# {"kind":"device","can_upload":true}
```

[`GET /api/session`](../reference/endpoints.md#get-apisession) answers `401` with
`"You are not signed in. Open the sign-in page and scan its QR code with the NVC Maps app."`
when the cookie is missing, expired or ended. The `kind` is `device` (the phone's maps),
`reference` (the team's reference workspace) or `guest` (a reviewer workspace); `can_upload` is
true for `device` only.

A computer signed in this way sees and can add the phone's maps, but it cannot approve other
computers, list them or delete maps: those operations need the device key and answer `403` to a
session.

### Sign out

```bash
curl -s -i -b jar.txt -X DELETE $BASE/api/session
# HTTP/1.1 204 No Content   (and the cookie is cleared)
```

[`DELETE /api/session`](../reference/endpoints.md#delete-apisession) ends this browser's
session. Doing it twice is not an error. The phone can also end it from its side
([`DELETE /api/computers/{id}`](../reference/endpoints.md#delete-apicomputerscomputer_id)); the
next call of the browser then answers `401`.

## 2. One-time team link

The team issues it on the server: `nvc-service login-link`, which prints
`<public url>/auth/<token>`. The link works once and for 10 minutes. The client page at
`/auth/<token>` takes the token and calls:

```bash
curl -s -i -c jar.txt -X POST -H "Content-Type: application/json" \
  -d '{"token":"Zr4m8QxN1vB6tY3kP0wL7cS9dF2gH5jA-_eUoIiRnTs"}' $BASE/api/auth/redeem
# HTTP/1.1 204 No Content   Set-Cookie: nvc_session=...
```

[`POST /api/auth/redeem`](../reference/endpoints.md#post-apiauthredeem). A used or expired link
answers `410`:

```json
{"detail": "This sign-in link has already been used or has expired."}
```

The client should send the user to the sign-in page. The call is limited to 30 per 10 minutes
per address.

## 3. The reviewer link

`nvc-service test-link` prints `<public url>/t/<token>`. It can be opened many times; each new
`test-link` replaces the previous one and ends the open reviewer sessions.

`GET /t/{token}` is not part of the OpenAPI document (it answers with a redirect, not JSON):

| Situation | Answer |
| --------- | ------ |
| The browser already has a live session | `303` to `/maps`; the session is kept |
| The link is live | A new reviewer workspace and session; `303` to `/maps` with `Set-Cookie: nvc_session` |
| The link is replaced or unknown | `303` to `/login?link=expired` |

Keeping a live session means a link on another site cannot sign the user out of the phone's maps,
and opening the link again keeps the reviewer's own builds. A reviewer workspace has the sample
captures and only its own builds; it is removed after 7 days. The reviewer then calls
[`GET /api/samples`](../reference/endpoints.md#get-apisamples) and
[`POST /api/samples/{sample_id}/build`](../reference/endpoints.md#post-apisamplessample_idbuild),
polls `GET /api/jobs/{job_id}` every 3 seconds and downloads the files. See
[examples/reviewer-flow.sh](../examples/reviewer-flow.sh). A reviewer session cannot upload: it
answers `403` with `"Captures are added from the NVC Maps app on a phone."`.

The link token is a credential. Do not paste it into chats or tickets; the service writes the
path to its log as `/t/***`.
