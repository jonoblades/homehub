# HomeHub Architecture

## Component boundaries

The backend exposes JSON APIs and serves the browser application. It is split into:

- `app/api/`: Flask blueprints for HTTP routes.
- `app/services/`: response construction and provider error isolation.
- `app/providers/`: Linux system data collection and the external provider contract.

The frontend is served without a build step. It uses ES modules and native custom elements:

- `core/`: application startup, routing and the widget registry.
- `components/`: application shell, views and base widget behavior.
- `components/widgets/`: presentation widgets.
- `services/`: shared HTTP access and domain services.
- `styles/`: global, layout and theme styles.

The visual theme uses warm paper and dark slate backgrounds with navy headings and teal accents. It follows the browser's color preference and uses locally available fonts; no external assets are needed for the theme.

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

The default dashboard contains Date and Time, Weather, System Status, Internet Status, Network Devices and News widgets. The network widgets use `NetworkService` and the shared API client to read cached backend observations; they never run checks or trigger MAC discovery. They poll independently every 60 seconds. Each widget cancels its request and timer when disconnected, so route changes do not leave background polling behind. A failed refresh is shown as an error, and previously retrieved observations are explicitly labelled as stale.

Dashboard cards keep their natural heights in responsive, balanced CSS columns. Widgets read top-to-bottom within each column, preserving their document and keyboard order. At 720px and below the dashboard uses a single stack; the standalone System view keeps its existing layout.

Widget detail rows move the value below its label when they cannot fit side by side. Settings fields wrap to new rows without overlapping, and field help stays below its control.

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

## Household information provider cache (0.3 Phase A)

An external provider supplies a stable `provider_id`, a `cache_key` identifying one resource/configuration, and a `RefreshPolicy`. Its `fetch(fetch_http)` method requests one resource using the supplied policy-bound transport; `normalise(response)` converts the body into a JSON object or array without making further requests. Providers report expected failures with `ProviderError` and a static machine-readable code, never a URL, response body or credential. Provider-specific validation, parsing, usage terms and attribution belong to each integration, not the Flask routes.

Migration 005 adds `provider_cache` to the existing SQLite database. It stores one row per `(provider_id, cache_key)`, with `payload_json`, `last_success_at`, `last_attempt_at`, `expires_at`, `last_error` and an internal consecutive `failure_count`. A completed attempt writes one atomic upsert. A failure only updates attempt and error metadata, leaving the last good payload and its expiry intact; success replaces the payload and resets backoff. No SQLite connection or transaction stays open during upstream I/O. There is no raw response history.

`ProviderCacheRepository.get_snapshot()` is the read-only JSON contract for future Flask GETs:

```json
{
  "providerId": "example",
  "cacheKey": "default",
  "state": "unavailable",
  "payload": null,
  "lastSuccessAt": null,
  "lastAttemptAt": null,
  "expiresAt": null,
  "lastError": null
}
```

- `fresh`: the last usable payload is still within its TTL. `stale`: a usable payload exists but the TTL has expired (including at the exact expiry timestamp). `unavailable`: no usable payload exists; a failed first attempt still exposes `lastAttemptAt` and `lastError`. An empty object or array can be a valid payload.
- All timestamps are UTC ISO 8601 strings ending in `Z`. `lastAttemptAt` records when the last completed attempt started. `lastSuccessAt` is its successful completion time and `expiresAt` is that time plus the TTL. Localise for display in the browser.
- `ProviderRefresher.refresh_if_due()` is a serial, one-shot operation for the independent monitor worker, not a scheduler. On success it waits until expiry; on failure it retries at twice the normal interval after the last attempt started, doubling again for each consecutive failure up to 24 hours. Persisted metadata prevents a restart from bypassing backoff. Expected failures are logged by provider ID and error code; unexpected code or database failures propagate to the caller.
- Weather and RSS default to 30 minutes and rugby to 6 hours. Provider intervals can be set from 5 minutes to 24 hours. The HTTP transport makes one GET without redirects, sets a 5-second default deadline (configurable from 1 to 10 seconds, including DNS and body reads) and bounds bodies to at most 256 KiB (configurable downwards). Normalised JSON is independently capped at 256 KiB. HTTP 429 maps to `rate_limited` and uses the same bounded backoff. The transport is for trusted provider URLs; provider-specific URL and destination checks are required before accepting configurable feed URLs.

Flask GETs read snapshots only; the worker registers refresh jobs separately. The isolated backend tests cover miss/hit/expiry, failure and recovery, restart backoff, provider/key isolation, migration reruns, and response size and timeout boundaries without live upstream requests.

## Weather provider verification (0.3 Phase C)

Verified on 2026-12-23 against the Open-Meteo [forecast API documentation](https://open-meteo.com/en/docs), [terms](https://open-meteo.com/en/terms), [pricing](https://open-meteo.com/en/pricing), and [licence](https://open-meteo.com/en/licence). A live documentation probe using public Tokyo coordinates confirmed the JSON response fields and units; automated tests do not depend on upstream access.

- Use `https://api.open-meteo.com/v1/forecast` for non-commercial household use, without a key. The free service lists limits of 600 calls/minute, 5,000/hour, 10,000/day, and 300,000/month, with no uptime guarantee. Commercial use requires a separate subscription and customer endpoint; it is not configured by HomeHub.
- Send one location and request three daily periods (today and the next two days). Request current `temperature_2m`, `weather_code`, `wind_speed_10m`, and `precipitation`; daily `temperature_2m_max`, `temperature_2m_min`, `weather_code`, and `precipitation_sum`. At the default 30-minute interval this is nominally 48 requests/day per installation, with backoff after failures.
- Provide the configured IANA time zone (required for daily data). Request `timeformat=unixtime` so current model data has an unambiguous UTC timestamp. Use the response's `utc_offset_seconds` to reconstruct the provider's daily calendar dates, since Open-Meteo uses the request-time offset for daily boundaries across the response, even across a daylight-saving transition.
- The weather data is CC BY 4.0. Wherever it is displayed, link to [Open-Meteo](https://open-meteo.com/) alongside the data, link to the [licence](https://creativecommons.org/licenses/by/4.0/), and identify HomeHub's changes (field selection, time formatting and code-to-description mapping). Current conditions are model data, not a local sensor reading. The service receives the configured coordinates, not the location label.

### Weather settings and cache contract

Migration 006 adds a singleton `weather_settings` row. Without an override, HomeHub uses Cumbernauld, Glasgow, UK (`55.9457`, `-3.9925`, `Europe/London`, Celsius). `isDefault` identifies the built-in coordinates; HomeHub does not geolocate the device. Partial updates to `displayName`, `latitude`, `longitude`, `timeZone`, and `temperatureUnit` are accepted by `PATCH /api/weather/settings`. Invalid settings return `400` with field errors. Like device management, this development-only write is restricted to loopback clients (`403` elsewhere) and is not a substitute for authentication or safe reverse-proxy configuration. The time zone must be in the host IANA time-zone database. The settings write does not fetch weather or modify cached data.

To run a due refresh, read `WeatherSettingsRepository.get_settings()`, construct an `OpenMeteoProvider` with that snapshot, and pass it to `ProviderRefresher.refresh_if_due()`. The provider uses the existing bounded HTTP transport and updates the single `open-meteo` / `forecast` cache row. Settings changes take effect on the next due refresh, without bypassing TTL/backoff or growing the cache. The successful payload includes the settings used for that fetch in `location`; readers must check it before presenting results for newly configured coordinates, time zone or units. A concurrent settings change does not relabel an in-flight result.

The payload contains `current` (`observedAt` in UTC, `temperature`, `weatherCode`, `description`, `windSpeed`, `precipitation`) and `forecast` (up to three dated entries with `date` as `YYYY-MM-DD`, `temperatureMax`, `temperatureMin`, `weatherCode`, `description`, `precipitation`). A missing field is `null`; without usable daily date metadata there are no forecast entries. `units` gives `celsius` or `fahrenheit`, `km/h`, and `mm`; `source` provides attribution, licence, and change information. An unusable response is recorded as a refresh failure, leaving any last successful payload intact. Current model time is separate from the cache's `lastSuccessAt` and `expiresAt`.

## Cached weather API and widget (0.3 Phase D)

- `GET /api/weather` returns `current` and `forecast` together from one cached payload so the widget needs only one request per poll. `GET /api/weather/current` and `GET /api/weather/forecast` return the same metadata with only the requested section. `GET /api/weather/settings` returns the configured location and units. The existing localhost-only `PATCH /api/weather/settings` is used by the Settings form.
- Weather reads return `200` with the configured `location`, `state`, `isStale`, `reason`, `units`, `source`, `fetchedAt`, `expiresAt`, `lastAttemptAt`, and `lastError`. Missing data is `unavailable`, with `current: null` and an empty `forecast` where applicable. `reason` distinguishes `not_fetched`, `refresh_failed`, and `settings_changed`; it is `null` for usable data. Cached data is stale at expiry, including after an upstream failure.
- If cached coordinates, time zone or temperature units differ from the current settings, the API reports `settings_changed` and hides the old data and its metadata. It leaves the SQLite row and its backoff intact. A display-name-only edit can be reflected immediately because it does not change the requested forecast.
- The Weather widget polls the HomeHub cache every 60 seconds through the shared API client, cancels requests and polling on disconnect, and retains last-retrieved data if the browser cannot reach Flask. Its retry action reads the cache only. Forecast dates are rendered as location calendar dates without shifting them into the browser's time zone.
- No request handler or widget triggers Open-Meteo. The worker fills the cache independently of the dashboard.

## Sunrise and sunset (0.3 Phase E)

The existing Open-Meteo forecast request includes `sunrise` and `sunset` as daily fields. Verified on 2026-12-23 with the [forecast API](https://open-meteo.com/en/docs#daily_parameter_definition) for Tokyo and Longyearbyen, and with recorded [historical API](https://open-meteo.com/en/docs/historical-weather-api) responses spanning London's spring DST change and Longyearbyen's midnight sun. The historical endpoint is used for verification only. The runtime still makes one request per due refresh.

Each forecast entry adds nullable `sunriseAt` and `sunsetAt` as UTC ISO 8601 instants. The provider's fixed offset is used only to recover its daily calendar date, not to adjust solar instants. A solar value must belong to that date in the configured IANA time zone. Missing or invalid values and Open-Meteo's daily-boundary placeholders for polar day/night become `null`. The widget formats each event in the configured time zone at that instant, so DST applies independently to each day. Older cached entries without the new fields display **Unavailable** until a successful refresh; no migration is needed.

## RSS and Atom headlines (0.3 Phase F)

`HOMEHUB_NEWS_FEEDS` is an operator-controlled JSON array with up to three feed objects. Each has a `name` and `url` and may include `attribution` and an HTTPS `licenseUrl`. No sources are configured by default. A feed requires a public DNS hostname and HTTP or HTTPS on its standard port, with no embedded credentials. Prefer HTTPS and do not enter private or token-bearing feed URLs. Invalid configuration prevents Flask startup; the worker logs the error and continues with network monitoring and weather but without news.

The [Environment Agency Atom feed](https://www.gov.uk/government/organisations/environment-agency.atom) is a verified opt-in example. The [GOV.UK terms](https://www.gov.uk/help/terms-conditions#using-govuk-content) permit syndicated use of applicable [Open Government Licence](https://www.nationalarchives.gov.uk/doc/open-government-licence/version/3/) content with attribution. Check publisher-specific terms, exceptions, and polling limits before adding feeds. HomeHub stores headlines, not article text, summaries, images or enclosures.

- Refreshes use the existing bounded subprocess transport (5 seconds, up to 256 KiB) and 30-minute RSS policy, with persisted failure backoff. For feeds, the subprocess refuses redirects and ignores proxy environment variables. It resolves the configured hostname once per connection, rejects responses containing any non-public address, and connects to the validated numeric socket address while retaining the original hostname for HTTPS certificate verification. Public-only connection policy is not a substitute for deployment-level network egress controls.
- The parser accepts RSS 2.0, RSS 1.0 and Atom. It rejects DTDs and malformed XML, stores up to eight distinct headlines per feed, and preserves only safe absolute HTTPS article links. An item without a suitable link remains plain text. Publication and update times are UTC or `null`; an Atom update time is not presented as a publication time. A well-formed, empty feed is a successful refresh; a malformed response never replaces last-good data.
- `load_news_feeds()` returns the configured feeds for both Flask and the worker. `RssProvider(feed)` uses a per-URL cache key under provider `rss`; a different URL starts with no cache. `GET /api/news` returns `feeds` in configured order, each with its `name`, `attribution`, `licenseUrl`, `state`, `items`, `fetchedAt`, `expiresAt`, `lastAttemptAt`, and `lastError`. Each item has `title`, `url`, `publishedAt`, and `updatedAt`. The widget uses text nodes for all untrusted headlines and polls the local endpoint every two minutes. It labels stale feeds and distinguishes unavailable and empty feeds.

## Household refresh scheduling (0.3 Phase H)

- The independent monitor runs its network checks first on each pass. It then checks household schedules at startup and roughly once a minute, attempting at most one upstream refresh before returning to network monitoring. A due provider can defer the next monitor pass by up to the transport deadline plus local processing, but several due feeds do not run back-to-back. No extra persistent process or Flask scheduler is needed.
- One weather job reads current settings from SQLite on each schedule scan. Each distinct configured feed adds one job. SQLite expiry and failure backoff still determine when a fetch is allowed; restarting scans immediately but does not bypass either. A failed refresh leaves the last successful data intact. Schedule checks normally read only; provider attempts each persist one cache update.
- The worker takes a nonblocking Linux advisory lock on a sidecar of the resolved SQLite path for its lifetime. Do not remove the lock file while running or use different hard-linked paths to the same database. Shutdown starts no further household fetches once signalled; a running fetch finishes or times out. `--initialize-defaults` only seeds diagnostics and exits.
- At the default 30-minute interval expect nominally 48 requests/day per provider key (at most four keys, 192/day with three feeds), independent of page views. Network diagnostics are separate. See the [release backlog](backlog/0.3-household-information.md#inf-008-scheduling-resilience-integration-and-documentation) for WSL measurements and verification limits.
