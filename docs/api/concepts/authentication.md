# Authentication and authorization

There are no accounts, names or passwords. Access rests on three credentials. Which operation
takes which is in the `security` of every operation in
[openapi.json](../reference/openapi.json) and the "Access" line of each endpoint in
[reference/endpoints.md](../reference/endpoints.md).

## The three schemes

| Scheme | Type | Where | Created by | Lives |
| ------ | ---- | ----- | ---------- | ----- |
| `deviceKey` | HTTP bearer | `Authorization: Bearer <device key>` | `POST /api/devices` | No expiry |
| `browserSession` | API key in a cookie | Cookie `nvc_session` (over HTTPS `__Host-nvc_session`) | QR sign-in (`POST /api/pairings/claim`), team link (`POST /api/auth/redeem`), reviewer link (`GET /t/{token}`) | 7 days (`session_ttl_sec`), or until sign-out or disconnect |
| `pairingCookie` | API key in a cookie | Cookie `nvc_pairing` (over HTTPS `__Host-nvc_pairing`) | `POST /api/pairings` | 7 minutes: 2 minutes of the pairing and 5 minutes to take the session after approval; removed when the session is taken |

Operations that take no credentials ("open"): `POST /api/devices`, `POST /api/pairings`,
`POST /api/auth/redeem`. `POST /api/pairings/claim` takes only the pairing cookie.

## How each credential is made

All secrets are 32 random bytes, URL-safe (`secrets.token_urlsafe(32)`): 43 characters.

- **Device key.** `POST /api/devices` makes a key and an owner. The key is returned once. The
  owner is the phone's identity: its jobs belong to it.
- **Pairing.** `POST /api/pairings` makes three secrets: the browser secret (the cookie), the
  scan secret (in the QR text `nvcmaps://pair?s=...`) and an 8 character code. The phone approves
  with the QR text or the code; then the pairing belongs to the phone's owner. The browser's next
  `claim` turns it into a session and deletes the pairing.
- **Team link.** `nvc-service login-link` makes a one-time link for 10 minutes (`login_link_ttl_sec`).
  Redeeming it spends it.
- **Reviewer link.** `nvc-service test-link` makes a reusable link. Each open creates a new
  guest workspace and session. A new `test-link` revokes the old link and ends the sessions
  opened from it.

## How the service stores them

Every secret is kept only as a SHA-256 hash (`src/nvc/service/db.py`: `token_hash`;
`domain/access.py`). The database holds no key, session token, link token or pairing secret in
the clear, so a database leak does not give anyone a working credential, and a lost device key
cannot be shown again.

| Secret | Stored as |
| ------ | --------- |
| Device key | SHA-256 on the owner row |
| Session token | SHA-256 on the session row, with its end time and the hash of the link that opened it |
| Link token (team, reviewer) | SHA-256 on the link row |
| Pairing: browser secret, scan secret, code | Three SHA-256 hashes on the pairing row; the pairing is deleted when it is taken, expired pairings are cleared |

Device key lookups are cached in Redis for one hour as hash to owner (never the key); unknown
keys are not cached. Sessions are always read from the database, so a sign-out or a disconnect
takes effect at once. Sessions past their end, spent links and old pairings are deleted by the
worker's daily purge.

## Cookie flags

Over HTTPS (`NVC_PUBLIC_URL` starts with `https://`) the cookies carry the `__Host-` prefix, so
another site under the same parent domain cannot set them. Over plain HTTP (the local stack) they
have the plain names.

| Cookie | `HttpOnly` | `SameSite` | `Secure` | `Path` | `Max-Age` |
| ------ | ---------- | ---------- | -------- | ------ | --------- |
| `__Host-nvc_session` (HTTPS) | yes | `Lax` | yes | `/` | 604800 (7 days) |
| `__Host-nvc_pairing` (HTTPS) | yes | `Strict` | yes | `/` | 420 (7 minutes) |
| `nvc_session` (plain HTTP) | yes | `Lax` | no | `/` | 604800 (7 days) |
| `nvc_pairing` (plain HTTP) | yes | `Strict` | no | `/api/pairings` | 420 (7 minutes) |

A `__Host-` cookie has `Secure`, `Path=/` and no `Domain`. Over HTTPS a plain `nvc_session` is
still accepted for a session opened before 2026-12-05, so a browser signed in before the rename is
not signed out. Sign-out clears both names.

On HTTPS the service also sends `Strict-Transport-Security: max-age=31536000`. For `POST`,
`PUT`, `PATCH` and `DELETE` an `Origin` header must equal the service's own origin; see
[../guides/browser-sign-in.md](../guides/browser-sign-in.md).

## Who may do what

| Operation | Device key | Browser session | Notes |
| --------- | :--------: | :-------------: | ----- |
| `register_device` | open | open | 10 an hour per address |
| `start_pairing` | open | open | |
| `claim_pairing` | | | Needs the pairing cookie (`nvc_pairing`, over HTTPS `__Host-nvc_pairing`) |
| `inspect_pairing`, `approve_pairing` | yes | `403` | Phone only |
| `list_computers`, `disconnect_computer` | yes | `403` | Phone only |
| `redeem_login_link` | open | open | |
| `session_info` | yes | yes | |
| `sign_out` | | yes | Without a cookie it still answers `204` |
| `create_job` | yes | `device` sessions only | A `reference` or `guest` session answers `403` |
| `list_jobs`, `get_job`, `job_file` | yes | yes | Only the caller's own jobs |
| `delete_job` | yes | `403` | Phone only; only the phone's own jobs |
| `list_samples`, `build_sample` | `403` | `guest` sessions only | Reviewers only |

The phone-only check exists so that a signed-in computer cannot connect further computers or
list them, and cannot delete the phone's maps: a computer left signed in deletes nothing. A session of a computer paired with a phone has the same owner as the phone and so
sees and can add the same maps.

**Ownership.** A job of another owner answers `404`, exactly like one that does not exist: the
two cases are never told apart. The same holds for a computer id of another phone.

**Order of checks.** The phone-only operations check the credential before they read the body: a
missing credential is `401` and a browser session `403`, not a validation error. A `401` has one
text for every route: `"You are not signed in. Open the sign-in page and scan its QR code with
the NVC Maps app."`

The upload `POST /api/jobs` is admitted by the request guard before the body is read. The guard
checks, in this order, and the first failure answers:

1. `Origin` that is not the service's own: `403`.
2. Neither a Bearer header nor a session cookie: `401` `"Sign in to add a capture."`
3. A declared `Content-Length` over the limit: `413`.
4. 8 uploads already being received: `503`.
5. Admission: the caller is looked up (`401` when the key or session is not valid), must be a
   phone with a device key or a `device` session (`403`), and must be under the uploads rate
   limit of 20 an hour (`429`).

The route runs only after that. The cap of 3 active builds is checked once the capture is known,
so the same capture sent again returns its job (`200`) even at the cap. The refusals of the guard
carry the same security headers as every other answer.

## Token handling advice

- Keep the device key in a platform secret store (iOS Keychain, Android Keystore). Do not put it
  in logs, crash reports, URLs, screenshots or source control.
- Send it only over HTTPS. The service sends HSTS on HTTPS; the phone app refuses plain HTTP in a
  release build.
- Treat a link token like a password until it is used: team links are single use and expire in
  10 minutes; the reviewer link is reusable until replaced, so share it only with reviewers.
- The pairing QR code and code are not credentials by themselves. Even so, show them only on the
  sign-in page and approve on the phone only a computer you recognise: the phone shows the browser
  and system name from the `User-Agent` before you approve.
- Do not copy a session cookie to another machine. Sign out from the browser, or disconnect the
  computer on the phone, when it is not yours any more.
- A lost key cannot be recovered or revoked by the user: a phone that lost it registers again and
  has no maps of the old identity.
- There are no scopes and no per-key revocation for device keys in this API; a device key gives
  full access to its owner's maps.

## Security warnings

- A device key in a request log or a screenshot is a leaked account: its maps can be read by
  anyone who has it.
- Do not call the API from a page of another site: the Origin check rejects cross-site writes
  with `403`.
- The service writes request paths to its log with link tokens replaced by `***`; do not add
  tokens as query parameters to your own calls.
