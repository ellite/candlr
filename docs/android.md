# Native Android app

The app supports standalone use and connection to a self-hosted Candlr server.
Full feature parity is the target. An unfinished screen, a browser link standing
in for an ordinary app screen, or a passing build does not count as parity.

## Architecture

- Kotlin and Jetpack Compose, Material 3. Native screens and controls.
- Plain Kotlin core for date math, import/export and API models, tested on JVM.
- Device storage in standalone mode; authenticated server API in connected mode.
- Dashboard, Events, Calendar, Settings, matching the web navigation and fields.
- Local device notifications rather than browser Web Push. Connected users also
  retain all existing server notification channels. Do not send duplicate
  reminders through both mechanisms by default.
- Keep server data separate from standalone data and separate by server/account.
  Connecting, disconnecting, signing out or failing to refresh must not replace
  or upload a local collection without an explicit user action.
- Cache connected reads for offline viewing. Do not claim a write was saved
  until the server confirms it. Preserve unsaved forms on failure.
- Persist credentials in Android Keystore protected storage; exclude them and
  private caches from Android backup. Never keep a user's login password.
- Use the existing containerized Android toolchain from `../wallos-android` as
  a reference. Candlr needs its own package, signing key and device data.

## Server connection contract (API version 1)

Enter the public Candlr installation URL, for example `https://candlr.example`.
Requests go through its `/api/` proxy, including binary uploads and downloads.
The internal backend port remains private. Preserve any configured URL prefix
when resolving API URLs. Reject redirects to other origins while authenticated.

1. `GET /api/client/config` identifies Candlr and reports `api_version`, enabled
   sign-in options, capabilities, languages, notification availability and the
   server timezone/today. It contains no account information or credentials.
2. Password sign-in can use existing `POST /api/auth/login` with
   `{username,password,remember:true}`. Retain all `Set-Cookie` headers. A
   `requires_2fa` response is not a successful login: keep `candlr_2fa` and submit
   `{code}` to `POST /api/auth/2fa/verify` before loading private data. Recovery
   codes work through the same endpoint. Registration and password reset retain
   their existing API contracts.
3. For system browser sign-in, `POST /api/client/device` with `{device_name}`
   returns a private `device_code`, a display `user_code`, relative
   `verification_uri`, `expires_in` seconds and a polling `interval` in seconds.
   Open `/connect?code=<user_code>` at the same installation. Never put
   `device_code` in a browser URL, log, notification or clipboard.
4. The browser signs in normally, including SSO and 2FA, checks the device and
   account, then explicitly approves the request. Approval requires a full
   session. Inspection does not approve it. Do not automatically approve a code
   supplied in a link. The user must have started the connection in their app.
5. Poll `POST /api/client/device/exchange` with `{device_code}` at the advertised
   interval while the connection screen is active, stopping after expiry.
   HTTP 202 `{status:"authorization_pending"}` means keep waiting. HTTP 200
   `{status:"authorized"}` sets a separate remembered `candlr_token` session.
   The exchange is single use. HTTP 400/401 means start again; HTTP 429 means
   back off according to `Retry-After`, without discarding existing user data.
   Browser logout or password reset before exchange invalidates the approval.
6. Persist the session cookie with its expiry and origin/path restrictions.
   `POST /api/auth/refresh` extends remembered sessions at most once per hour.
   The app calls it during foreground use and retains renewed cookies, including
   when 2FA management rotates a session. An offline error or 5xx must not sign
   the user out. HTTP 401 requires signing in again.
7. `POST /api/auth/logout` revokes the app's session. Browser and app sessions
   are independent. `GET /api/client/sessions` lists the caller's active sessions
   with opaque `id`, `device_name`, `expires_at`, `remember` and `current`.
   `DELETE /api/client/sessions/{id}` revokes one of that account's sessions.
   Session IDs do not expose JWTs or their identifiers.

## API keys

Every authenticated endpoint accepts an API key in place of the session cookie,
as `Authorization: Bearer <key>` or `X-API-Key: <key>`. The second form is for
installations whose proxy uses `Authorization` itself; the app sends it.

After signing in as above, `POST /api/auth/api-keys` `{name}` returns
`{id,name,key}` with status 201. The key is shown once, stored as a SHA-256 hash
and does not expire. Only a session can create one. `GET /api/client/sessions`
lists keys with `expires_at: null`, `DELETE /api/client/sessions/{id}` revokes
one, `POST /api/auth/logout` sent with a key revokes that key, and a password
reset revokes all of them. Two-factor changes do not revoke keys. Public demo
instances refuse to create them.

Device requests expire after ten minutes. Both codes are stored as SHA-256
hashes. Start, inspection, approval and exchange are rate limited. Expired
requests are pruned on the next start. All `/client/*`, `/auth/*` and `/oidc/*`
responses use `Cache-Control: no-store`; `/connect` also suppresses referrers and
search indexing. Migration 011 adds device requests and session display names.
Existing browser sessions remain valid and display as Browser.

## Atomic card editing

`POST /api/cards` creates a card with all its dates in one transaction.
`PUT /api/cards/{person_id}` replaces the card's name, address and complete date
list atomically. Both accept `{name,address,events}`. Each date has the existing
`EventInput` fields and an optional `id`: retain an ID to edit that date, omit it
to add one, and omit a date from the list to remove it. At least one date is
required. All IDs must belong to this card and all types to this user. Invalid
ownership, duplicate IDs, dates or cadence leave the existing card untouched.
Existing date IDs and CardDAV source keys survive edits. Both return `PersonOut`.
The existing `/people` and `/events` endpoints keep their original behavior.
Photo changes remain separate requests and need explicit partial-save handling.

## Feature inventory and acceptance checklist

Existing backend routes below omit `/api`, which the public proxy adds.
Implementation status must be recorded per feature, separately from this server
inventory. The native app is not yet a parity-complete release.

| Feature | Connected API | Standalone equivalent / acceptance |
| --- | --- | --- |
| Today, next 7 days, days 8-30, next date fallback, past events | `GET /people`, `GET /event-types` | Same grouping, include all ties, birthdays versus other milestones |
| Search and Upcoming / A-Z sort | `GET /people` (or sort a complete cached collection) | Same ordering and empty states |
| Card name, address, multiple dates, notes, reminders | `/people`, `/events/{id}` and atomic `POST /cards`, `PUT /cards/{id}` | Same validation; cancelling preserves saved data; full-card edits preserve all drafts |
| Markdown notes | Notes on each date | Safe rendering, links, lists, headings |
| Photo picker, URL, crop/pan/zoom, replace and remove | `POST /images/preview`, `POST/DELETE /people/{id}/image`, authenticated `GET /images/{filename}` | Normalize, limit size, square crop; explicit partial-save error/retry |
| Bulk delete, type swap, reminders | `POST /people/bulk` | Search prunes hidden selections; confirm destructive actions |
| Event type add/rename/delete/reorder, cadence | `/event-types`, `/event-types/reorder` | Deleting cascades dates; cadence changes require a known start year where applicable |
| Month grid, today, previous/next, day details | Cached people and type cadence | Monday first, leap dates and cadence match server; year rolls over |
| Notification time and enabled channels | `/notifications/preferences`, `/notifications/channels`, `/notifications/channels/{channel}/test` | Local device reminder time, permission, reboot and duplicate-delivery handling |
| Email, ntfy, Discord, Telegram, Pushover, Gotify | Configure and test existing channel routes | Server integrations require a server; native device notifications remain available standalone |
| Device notifications | Native device scheduling alongside server reminders | Same-day reminders for opted-in dates, including recurring cadences; disclose Android scheduling limits |
| CSV/JSON export, CSV/JSON/vCard import | `/data/export?format=csv|json`, multipart `/data/import` | Same merge semantics, BOM, unknown types, duplicate handling, error counts; Android document picker/share |
| Delete all data | `DELETE /people` | Confirmation and local deletion with image cleanup |
| Subscribable calendar feed | `GET/POST/DELETE /calendar/feed` | Export/share an `.ics` file; hosting a subscription requires a server |
| Shared calendars | `/shares` management, `/share/{token}` read and photos | Hosting revocable public links requires a server; copy/share native intents |
| Share a card with another user | `POST /people/{id}/share` `{email}`, `GET /card-shares`, `GET /card-shares/count`, `GET /card-shares/{id}/image`, `POST /card-shares/{id}/accept` (201, returns the new card), `POST /card-shares/{id}/reject` (204) | Connected only. Share answers `{ok:true}` whether or not the email has an account. Poll `count` for a badge; recipients also get their enabled server channels. Accept adds a copy including photo, address, dates and notes |
| CardDAV setup/status/manual sync/disconnect | `/carddav`, `/carddav/sync` | Address-book integration, source markers, preserving notes/reminders; no passwords in exports |
| Account signup/login/2FA/reset/password/deletion | `/auth/*`, `/auth/2fa/*` | Connected only; standalone has no server account |
| 2FA setup, QR/secret, enable/disable, recovery codes | `/auth/2fa`, `/setup`, `/enable`, `/disable`, `/recovery-codes` | Never cache enrollment secrets/recovery codes; session rotation must be retained |
| SSO | Browser device-authorization flow above | Connected only; provider credentials stay in system browser |
| Account language, themes | `PUT /settings/language` | Six shipped web languages, system/light/dark; accessibility and large text |
| Admin users/create/promote/demote/delete | `/settings/users` | Connected admin accounts only, same protections as web |
| Sessions | `/client/sessions` | Native sign-out plus web Settings revocation |
| About and external project links | Web About content and release metadata | Native About screen and third-party notices |
| Offline operation | Last confirmed server snapshot for reads | Full local operation; account/server isolation, no secrets in cache |

## Verification

- Backend: `PYTHONPATH=backend backend/.venv/bin/python -m unittest discover -s backend/tests -v`.
  The in-process HTTP client and real local TLS tests need an environment that
  permits local sockets; the restricted coding sandbox can stall them.
- Frontend tests: Node 22.12+ `cd frontend && npm test`. The current Astro
  dependency itself needs Node 22.23.4+ to build, or Node 24.
- Test migration 010 -> 011 -> 010 -> 011 against a throwaway SQLite database,
  retaining a pre-existing user and session. Never test against the owner's DB.
- Before claiming native parity, compare every row above in both modes, test
  calendar math against fixtures generated by Python, build/lint, and exercise
  light/dark, phone/tablet, offline, process death and upgrade on an emulator.
- No production stacks or the owner's real account/data are test fixtures.
  Do not install on the phone, clear data or take phone screenshots without
  the owner's instruction.
