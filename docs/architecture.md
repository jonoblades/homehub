# HomeHub Architecture

## Component boundaries

The backend exposes JSON APIs and serves the browser application. It is split into:

- `app/api/`: Flask blueprints for HTTP routes.
- `app/services/`: response construction and provider error isolation.
- `app/providers/`: Linux system data collection.

The frontend is served without a build step. It uses ES modules and native custom elements:

- `core/`: application startup, routing and the widget registry.
- `components/`: application shell, views and base widget behavior.
- `components/widgets/`: presentation widgets.
- `services/`: shared HTTP access and domain services.
- `styles/`: global, layout and theme styles.

## System metrics data flow

Browser widgets call `SystemService`, which delegates HTTP access to `apiClient`. The Flask system blueprint passes the request to `SystemService`, which normalizes values and calls `SystemMetricsProvider`.

The provider reads `/proc/uptime`, `/proc/stat` and `/proc/meminfo`. CPU usage is calculated from two `/proc/stat` samples. Missing or malformed metrics are returned as `null` instead of invented values.

## API client

`api-client.js` uses native `fetch`, parses JSON, normalizes HTTP/network/timeout failures, and supports AbortSignal cancellation. Requests default to a 10-second timeout. Components should use `SystemService` rather than call `fetch` directly.

## Web Component lifecycle

`BaseWidget` owns connection state, pending request cancellation and polling cleanup. Concrete widgets implement loading, error, stale and successful rendering states.

When a widget disconnects, it must abort pending work and clear timers. Reconnection starts a single refresh and polling cycle. Refresh responses are protected by a request generation guard so stale responses cannot overwrite newer data.

## Widget registration

Widgets are registered once in `widget-registry.js`:

```js
widgetRegistry.register({
  type: "example",
  element: "example-widget",
  title: "Example",
  defaultSize: "medium",
});
```

The dashboard uses a static list of widget types. Unknown types are rendered as a recoverable error. The custom element must be loaded before it is used. A future widget should extend `BaseWidget`, use a service for data access and be registered independently.

The default dashboard contains System Status, Internet Status and Network Devices widgets. The network widgets use `NetworkService` and the shared API client to read cached backend observations; they never run checks or trigger MAC discovery. They poll independently every 60 seconds. Each widget cancels its request and timer when disconnected, so route changes do not leave background polling behind. A failed refresh is shown as an error, and previously retrieved observations are explicitly labelled as stale.

## Routing

The router uses the History API. Flask serves `index.html` for `/`, `/system` and `/settings`, while `/api/` routes remain JSON APIs. Unknown frontend paths render a not-found view. Browser back and forward navigation dispatch route changes without reloading.

## Network monitoring contracts

Phase A persistence uses SQLite and is intentionally separate from Flask request handling and browser polling. The Phase C worker is independently executable as `python -m app.monitor.worker`; it does not depend on a Flask app or browser.

### Tables

- `monitor_targets`: `id` is a stable string UUID; `name` is a non-empty label; `kind` is `internet` or `device`; `address` is the configured target; `method` is `http`, `icmp`, or `dns`; `interval_seconds` and `timeout_seconds` are positive integers; `enabled` is `0` or `1`; `availability_rule` is `any` or `all` (default `any`); timestamps are ISO 8601 UTC strings ending in `Z`. Phase E.1 adds nullable learned-MAC fields: `mac_address` (lowercase, colon-separated), `resolved_ip` (the IPv4 address the MAC was last seen at), `last_resolved_at` and `resolution_status` (`unresolved`, `resolved` or `stale`; NULL for hostname targets).
- `monitor_target_checks`: Phase E.2A check definitions with target FK, type, enabled state, stable order, timeout, type-specific JSON config and a `legacy` marker. Migration 004 creates one legacy definition per existing target without changing target values. New API definitions allow ICMP, TCP and HTTP checks, up to 8 per device, with timeouts from 1–60 seconds (2 seconds by default) and at most 4 KiB of config. TCP config is a port from 1–65535; HTTP config includes a credential-free HTTP(S) URL and expected status codes, and its host must match the device address host.
- `monitor_checks`: `id` is an integer primary key; `target_id` references a target; `checked_at` is UTC; `status` is `online`, `offline`, or `unknown`; `latency_ms` is milliseconds and nullable; `error_code` is a nullable machine-readable string. E.2A adds nullable `check_definition_id`; migration 004 links existing samples to their migrated legacy definition. Deleting/replacing a definition sets the link to NULL rather than deleting history.
- `monitor_events`: `id` is an integer primary key; `target_id` references a target; `occurred_at` is UTC; `from_status` and `to_status` describe a real status transition and are never identical. The worker will emit events only when state changes, not for every check sample.
- `schema_migrations`: records applied, named migration versions so reruns preserve existing data.

### Status and freshness semantics

`online` means the target's configured check succeeded. `offline` means the check completed with a defined network failure; `unknown` means no result is available or the result is not yet interpretable. `stale` is never stored in `monitor_checks`: it is derived by future read code when a latest observation is older than `interval_seconds + timeout_seconds + 30 seconds`. This preserves the distinction between stale data and a confirmed outage.

Internet monitoring is component-based. DNS resolution and external HTTP reachability are separate targets/signals. Internet is not inferred from a successful ping. If DNS fails but external HTTP succeeds, the disagreement must be exposed as diagnostic evidence. If external HTTP fails, no internet availability claim is made even if DNS succeeds.

## Network check adapters

Phase B adapters are independent of persistence and return a `CheckResult` with `status`, `latency_ms`, `error_code` and a UTC `observed_at` timestamp. Configuration rejects unsupported methods, malformed addresses, non-positive intervals/timeouts and timeouts above 60 seconds before starting a check.

- HTTP uses the standard-library URL opener in a shell-free subprocess with a hard process timeout, including during DNS resolution, and does not follow redirects. Any HTTP response, including 4xx/5xx and 3xx, confirms HTTP reachability; it does not assert application health.
- ICMP uses a fixed-argument `ping` subprocess with shell execution disabled and a hard process timeout. A missing `ping` executable is reported as `icmp_unsupported`; a failed ping does not prove that the target is down because ICMP may be filtered.
- DNS resolution runs in a bounded Python subprocess so a stalled system resolver cannot block the caller indefinitely. It diagnoses name resolution only, not internet reachability.

Timeouts and defined connection failures return `offline` with a machine-readable error code. Unsupported ICMP and unexpected adapter failures return `unknown`. Invalid configuration raises `CheckConfigurationError`, allowing callers to distinguish it from a network observation. Checks do not run automatically and no scheduler is introduced in this phase.

Example target shape:

```json
{
  "id": "550e8400-e29b-41d4-a716-446655440000",
  "name": "External web",
  "kind": "internet",
  "address": "https://example.com/",
  "method": "http",
  "intervalSeconds": 60,
  "timeoutSeconds": 10,
  "enabled": true,
  "createdAt": "2026-12-23T12:00:00Z",
  "updatedAt": "2026-12-23T12:00:00Z"
}
```

Field names in database Python dictionaries remain snake_case. API JSON uses lower camelCase, following existing conventions.

Example future create-target request:

```json
{
  "name": "External web",
  "kind": "internet",
  "address": "https://example.com/",
  "method": "http",
  "intervalSeconds": 60,
  "timeoutSeconds": 10,
  "enabled": true
}
```

The checker result uses `status`, `latencyMs`, `errorCode` and UTC `observedAt`. Persisted observations are exposed by the API with `checkedAt`, for example:

```json
{
  "status": "online",
  "latencyMs": 23.4,
  "errorCode": null,
  "observedAt": "2026-12-23T12:00:00.000Z"
}
```

Target names and addresses must be non-empty. Methods are `http`, `icmp` or `dns`; intervals are positive integers and check timeouts must be greater than zero and at most 60 seconds. HTTP addresses must be HTTP(S) URLs without embedded credentials; DNS addresses must be hostnames; ICMP addresses must be hostnames or IP addresses. The latest successful observation is derived as the most recent check with status `online`, rather than stored separately.

### Read-only network API (Phase D)

The Flask network blueprint reads cached SQLite observations through `NetworkService` and `NetworkRepository`; request handlers never invoke DNS, HTTP or ICMP checkers. Flask and the worker use `backend/instance/homehub.sqlite3` by default, so worker observations are available to the API. The app factory applies migrations before registering the API.

- `GET /api/network/status` returns an overall status, component observations, `checkedAt`, `lastSuccessAt` and a `stale` boolean. `components` is an array that retains each configured internet target and its individual status, including DNS/HTTP disagreement.
- `GET /api/network/devices` returns `{"devices": [...]}`; `GET /api/network/devices/<id>` returns one device object or a JSON 404. Configured disabled devices remain listed; without an observation their status is `unknown`.
- Responses use lower camelCase and UTC ISO-8601 timestamps ending in `Z`. Check freshness expires after `interval_seconds + timeout_seconds + 30 seconds`; an expired observation is reported as `stale`, not as a confirmed outage. Missing observations are `unknown`.
- Internet aggregation is based on external HTTP evidence: it is `online` if any fresh HTTP component is online; `offline` only when all configured HTTP components are offline; `stale` when no fresh HTTP result exists but an HTTP result is expired; otherwise it is `unknown`. DNS is exposed as diagnostic evidence and does not override the HTTP-derived status. `checkedAt` is the newest observation across internet components; `lastSuccessAt` is the newest successful HTTP observation.

### Device management (Phase E)

- `POST /api/network/devices`, `PATCH /api/network/devices/<id>` and `DELETE /api/network/devices/<id>` manage device targets only; built-in internet diagnostics cannot be changed through these routes.
- Devices may use HTTP or ICMP. Inputs are validated before persistence against the check adapter's address rules and worker schedule limits (5 seconds to 24 hours; timeout 1 to 60 seconds). Validation failures return `400` JSON with an `error` and field-specific `fields`; missing device IDs return `404`.
- E.2A adds `checks` and `availabilityRule` to device reads/writes. Omitting `checks` preserves the legacy single-check API: create makes one legacy definition, and legacy method/address/timeout updates sync that definition. Explicit definitions accept `icmp`, `tcp` (port), or `http` (URL and expected status codes); the default availability rule is `any`. Existing `monitor_checks` and target-level events remain the aggregate history. The worker still executes only the legacy target-level method until E.2B/E.2C.
- The Settings page provides add/edit/remove controls. Removal requires confirmation and also deletes the device's stored checks and state-change events through the existing SQLite cascade.
- This is a development-only management interface, not an authenticated user-management system. The Flask development runner binds to `127.0.0.1` and mutation routes independently reject non-loopback clients. Do not expose it through a LAN-facing server or reverse proxy. Localhost restriction is not a substitute for authorization against untrusted local users; harden and authenticate management before allowing untrusted configuration or remote access.
- HTTP targets allow syntactically valid HTTP(S) URLs without embedded credentials and intentionally may address LAN devices. An E.2A per-device HTTP check must use the device address host, but local users can still configure arbitrary target addresses; this is not an SSRF boundary against untrusted local users. Add destination/egress controls before accepting untrusted target configuration.

### Dashboard network widgets (Phase F)

- `<internet-status-widget>` reads `GET /api/network/status`; `<network-devices-widget>` reads `GET /api/network/devices`. Both render backend observations, check time, last successful check and latency when available.
- Availability labels are textual as well as styled. Empty configurations, unknown observations, offline results, stale results and API failures have distinct UI states. If refresh fails after data was received, the widget labels that data as last retrieved rather than current.
- Device rows show the current address and learned MAC details independently of availability. A stale MAC lookup retains and labels the last known IP.
- Each widget polls every 60 seconds through `NetworkService` and `apiClient`. Disconnecting a widget aborts its request and clears its timer. The independent worker, not a browser widget, performs monitoring and address discovery.

### MAC learning and IP change tracking (Phase E.1)

- Users add devices by IP address (ICMP) or URL (HTTP); there is no manual MAC entry. When the address host is an IPv4 literal, the worker pings it once, reads the Linux neighbour table with `ip -4 neigh show` (bounded subprocess, `shell=False`, no root) and stores the MAC with the IP. The table is read even if the ping fails, because a device may ignore ICMP but still answer ARP. Unlearned MACs are retried every 60 seconds.
- Once a MAC is learned, the worker looks it up every 300 seconds and after 3 consecutive failed checks. If the MAC appears at a new IP, the worker replaces the IP in the device address (keeping an HTTP URL's scheme, port and path) and checks it immediately. If the MAC is missing, the last IP is kept and the status becomes `stale`. Defaults are configurable with `--discovery-interval`, `--discovery-retry`, `--discovery-failure-threshold` and `--discovery-timeout`.
- Availability is always checked against the stored address; MAC learning status is reported separately and never implies `offline`. Ambiguous neighbour entries are never guessed. Learned fields are read-only in the API, and worker writes are conditional on the address and MAC it read, so concurrent user edits win. Changing a device to a different IP clears its learned MAC.
- Discovery is passive: HomeHub does not scan the network. MACs can only be learned on HomeHub's own LAN segment, and a new IP is found only if it is already in the neighbour table. Under WSL 2 the table may describe a virtual network; real behaviour must be verified on the Raspberry Pi.

### Independent monitor worker (Phase C)

Run commands from the `backend/` directory. The worker defaults to `backend/instance/homehub.sqlite3`; Flask and the worker can therefore be launched in separate terminals against the same local database path. Initialize diagnostic targets explicitly, then start the worker:

```bash
# Terminal 1: Flask application
python run.py

# Terminal 2: seed diagnostics once (safe to repeat), then start collection
python -m app.monitor.worker --initialize-defaults
python -m app.monitor.worker
```

The frontend is available at `http://127.0.0.1:5000/`. The dashboard polls cached API data; closing the browser or stopping Flask does not stop the separate worker. For an isolated end-to-end smoke test, use a temporary SQLite database and a local HTTP target, then inspect `/api/network/status`, `/api/network/devices` and the stored check/event rows. Do not interpret a loopback smoke test as proof of internet connectivity or physical-LAN MAC visibility.

Default initialization creates separate external HTTP and DNS diagnostic targets for `example.com`; it does not guess a router address or seed a LAN device. Existing targets are not overwritten. The worker scans once per second, executes due checks sequentially, and accepts target intervals from 5 seconds to 24 hours and check timeouts from 1 to 60 seconds. Observations are stored as UTC timestamps. A first observation transitions from `unknown`; later events are recorded only when the latest status changes. Historical samples remain available, including the latest successful observation after a failure.

SIGINT and SIGTERM request a clean stop after any in-flight bounded check completes. A database lock or individual check failure is logged and does not terminate the worker. If persistence fails, that sample is not saved; the next scheduled cycle performs a new check and attempts to persist it. These are WSL observations when run under WSL, not measurements of the Pi or router. No Pi service configuration is included.

### SQLite operation rules

The database uses SQLite foreign keys, a 5-second busy timeout and the `DELETE` journal mode. DELETE journaling avoids WAL side files on the target filesystem and uses short transactions; migrations and repository writes use bounded, explicit transactions. The database file is a runtime artifact and is not committed.
