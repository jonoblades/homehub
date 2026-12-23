# HomeHub Development Roadmap

> Status: Proposed | Target: Raspberry Pi 1 Model B | Scope: Local-network household dashboard

## Vision

Build a lightweight, extensible household dashboard that remains useful when external services fail. The Raspberry Pi collects and caches data, serves a responsive web interface, and runs monitoring independently of connected browsers.

## Guiding decisions

- **Frontend:** Vanilla JavaScript (ES modules) and native Web Components; no frontend framework initially.
- **Backend:** Python and Flask, subject to verifying compatible versions on the Pi's ARMv6 OS.
- **Persistence:** SQLite, with migrations, retention and backups.
- **Services:** Separate `homehub-api` and `homehub-monitor` systemd services; avoid duplicate background jobs in API workers.
- **Access:** LAN only initially; administrator authentication for configuration changes.
- **Updates:** REST/JSON and modest HTTP polling; cached external API responses.
- **Deployment:** Single Git repository; build/test on development PC, deploy lightweight artifacts to Pi.
- **Widget model:** Registered custom elements with a consistent configuration, refresh, loading and error contract.
- **Scope control:** One shared dashboard initially; multiple dashboards, plugin loading and drag-and-drop deferred.

### Frontend alternatives and trade-offs

| Choice | Pros | Cons | Decision |
| --- | --- | --- | --- |
| Native Web Components | No framework dependency, browser-native, small runtime | Manual reactive rendering and lifecycle handling | **Chosen** |
| Lit | Web Components with simpler reactive templates | Dependency and abstraction | Revisit if boilerplate grows |
| Svelte | Concise reactive UI, compiled output | Build pipeline and different component model | Alternative |
| Preact | Small ecosystem-backed UI library | Virtual DOM and dependency | Alternative |
| Vue | Mature components and tooling | More framework than currently needed | Alternative |
| Angular | Familiar and structured | Heavy tooling and unnecessary complexity | Not planned |

## Hardware constraints and feasibility gate

The Pi 1 Model B has an ARMv6 single-core CPU, limited RAM (256 or 512 MB depending on revision), two USB ports and wired Ethernet. Before committing to the stack:

- [ ] Confirm board RAM, power supply, SD card health and bootability.
- [ ] Select an actively maintainable or otherwise security-supported ARMv6-compatible OS and package set; document support limitations.
- [ ] Verify Python, Flask and dependencies install and operate on the actual board.
- [ ] Measure baseline idle RAM, CPU, response time and storage writes.
- [ ] Verify local DNS/hostname resolution or document IP-address fallback.
- [ ] Decide whether the Pi can safely host the service continuously; do not expose it directly to the internet.

**Gate:** If the intended stack is not viable on ARMv6, choose compatible pinned versions or a simpler standard-library Python HTTP backend before expanding scope. Avoid assuming current software releases support this hardware.

## Definition of done (all releases)

- [ ] Requirements and acceptance criteria met on the target Pi, not just the development PC.
- [ ] Unit/integration tests added where practical; manual smoke test documented.
- [ ] Loading, empty, stale-data and failure states handled.
- [ ] Input validation, logging and relevant security checks included.
- [ ] Documentation, configuration examples and deployment steps updated.
- [ ] No regression in existing widgets, monitoring or restart behavior.

---

## Release 0.1 — Foundation and deployment

**Goal:** A real Pi metric reaches a Web Component through a running API.

**Estimate:** 8–14 hours (plus hardware/OS compatibility investigation)

### Requirements

- **FND-001 [Must]:** Dashboard accessible from another LAN device.
- **FND-002 [Must]:** Responsive application shell.
- **FND-003 [Must]:** Show Pi uptime.
- **FND-004 [Must]:** Show CPU and memory usage.
- **FND-005 [Should]:** Show application version.
- **FND-006 [Should]:** Show application health.

### Tasks

- [ ] Install and secure compatible minimal OS; configure Ethernet and SSH.
- [ ] Set hostname (`homehub.local` where mDNS works) and document fallback.
- [ ] Create monorepo structure, `.gitignore`, README and configuration example.
- [ ] Implement Flask app with `GET /api/health` and `GET /api/system/status`.
- [ ] Read metrics from Linux `/proc` or other compatible interfaces.
- [ ] Create frontend shell, base widget contract and `system-widget` custom element.
- [ ] Add shared styles, mobile layout, loading and error states.
- [ ] Add structured logs and basic backend/frontend tests.
- [ ] Create deployment script and `homehub-api.service` with automatic restart.
- [ ] Document clean install, upgrade and rollback basics.

### Acceptance criteria

- [ ] Fresh deployment starts after reboot without interactive login.
- [ ] Another LAN device can load the dashboard and see actual Pi metrics.
- [ ] Failed API requests show a recoverable error, not a broken page.
- [ ] Application logs and version are identifiable.
- [ ] Deployment steps are repeatable.

**Deliverable:** Live system-status dashboard on the Pi.

---

## Release 0.2 — Network monitoring

**Goal:** Persistent internet and device availability checks, independent of browser sessions.

**Estimate:** 12–18 hours

**Depends on:** 0.1

### Requirements

- **NET-001 [Must]:** Check internet connectivity.
- **NET-002 [Must]:** Show current internet status.
- **NET-003 [Must]:** Check configured LAN devices.
- **NET-004 [Must]:** Show device availability.
- **NET-005 [Must]:** Record connection failures.
- **NET-006 [Should]:** Show latency.
- **NET-007 [Should]:** Configure check intervals.
- **NET-008 [Should]:** Show last successful check.

### Tasks

- [ ] Define SQLite schema for targets, checks and state transitions.
- [ ] Implement migration runner and database initialization.
- [ ] Create separate `homehub-monitor` service and scheduler with no overlapping checks.
- [ ] Implement bounded-timeout ICMP and HTTP checks; handle ICMP-blocking hosts.
- [ ] Distinguish router/LAN reachability from external internet reachability.
- [ ] Timestamp checks in UTC and track stale data explicitly.
- [ ] Implement `GET /api/network/status`, device listing and management endpoints.
- [ ] Build internet-status and device-list widgets.
- [ ] Add simple add/edit/remove device interface and input validation.
- [ ] Test disconnection, DNS failure, target timeout and worker restart.

### Acceptance criteria

- [ ] Monitoring continues with all browsers closed.
- [ ] Device changes persist across reboot.
- [ ] Internet status and last-check timestamps update without page reload.
- [ ] Temporary network failure does not crash either service.
- [ ] Stale results are distinguishable from confirmed offline states.

**Deliverable:** Useful network monitoring dashboard.

---

## Release 0.3 — Household information

**Goal:** Cached external data and reusable provider architecture.

**Estimate:** 12–20 hours

**Depends on:** 0.1; scheduler/cache concepts from 0.2

### Requirements

- **INF-001 [Must]:** Clock and date.
- **INF-002 [Must]:** Current weather.
- **INF-003 [Must]:** Short forecast.
- **INF-004 [Must]:** Configurable weather location.
- **INF-005 [Should]:** Sunrise/sunset.
- **INF-006 [Should]:** RSS headlines.
- **INF-007 [Should]:** Rugby fixtures.
- **INF-008 [Could]:** Rugby results.

### Tasks

- [x] Define provider interface, refresh policy, cache metadata and error contract.
- [x] Implement the Open-Meteo weather provider and verify its terms and API requirements.
- [x] Support location coordinates, units and forecast days.
- [x] Add RSS feed fetch/parsing with size and timeout limits.
- [x] Investigate a permitted rugby fixtures/results source; defer both features for 0.3.
- [x] Build clock, weather and opt-in RSS widgets.
- [x] Show last-updated time and cached/stale state.
- [x] Test provider timeouts, malformed responses and no-internet behavior.

### Acceptance criteria

- [x] External data refreshes on schedule, not on every page view.
- [x] Cached information remains visible during provider outages.
- [x] Location settings persist.
- [x] One failed provider does not break unrelated widgets.
- [x] Rugby integration is deferred because no suitable source was verified.

**Deliverable:** Household information dashboard, verified in WSL2. Raspberry Pi ARMv6 deployment remains unverified. See the [0.3 verification record](docs/backlog/0.3-household-information.md#inf-008-scheduling-resilience-integration-and-documentation).

---

## Release 0.4 — Widget management and customisation

**Goal:** User-configurable dashboard built on a stable widget contract.

**Estimate:** 14–22 hours

**Depends on:** 0.1–0.3

### Requirements

- **WGT-001 [Must]:** Enable/disable widgets.
- **WGT-002 [Must]:** Configure widget settings.
- **WGT-003 [Must]:** Reorder widgets.
- **WGT-004 [Must]:** Persist layout.
- **WGT-005 [Should]:** Restore defaults.
- **WGT-006 [Should]:** Multiple instances of a widget.
- **WGT-007 [Should]:** Light/dark themes.
- **WGT-008 [Could]:** Multiple dashboards.

### Tasks

- [ ] Formalise widget registry (`type`, custom element name, defaults, schema).
- [ ] Define widget lifecycle: attach, load, refresh, error, disconnect/cleanup.
- [ ] Implement dashboard configuration persistence and validation.
- [ ] Create edit mode with keyboard-accessible move up/down controls.
- [ ] Add enable/disable and settings forms.
- [ ] Support default layout restoration and theme variables.
- [ ] Test invalid config, missing widget types and independent widget failures.

### Acceptance criteria

- [ ] Enabled widgets, settings and order survive refresh and reboot.
- [ ] Configuration changes do not require code edits.
- [ ] Invalid settings are rejected without corrupting layout.
- [ ] One failed widget cannot prevent others rendering.

**Deliverable:** Customisable dashboard.

---

## Release 0.5 — Historical data and reporting

**Goal:** Turn monitoring samples into useful trends and outage records.

**Estimate:** 12–18 hours

**Depends on:** 0.2

### Requirements

- **HIS-001 [Must]:** Internet availability history.
- **HIS-002 [Must]:** Latency history.
- **HIS-003 [Must]:** Outage records.
- **HIS-004 [Should]:** Device history.
- **HIS-005 [Should]:** Pi resource history.
- **HIS-006 [Should]:** Reporting period selection.
- **HIS-007 [Could]:** Data export.

### Tasks

- [ ] Define outage start/end transitions and treatment of missing samples.
- [ ] Implement historical queries, UTC date filtering and availability calculations.
- [ ] Add time-based indexes and bounded result sizes.
- [ ] Define retention (initial proposal: checks 30 days, outages 12 months, system metrics 7 days).
- [ ] Aggregate or prune old samples using low-write maintenance jobs.
- [ ] Build chart component (evaluate lightweight uPlot versus native SVG).
- [ ] Add 24-hour, 7-day and 30-day views and outage details.
- [ ] Test clock changes, missing intervals and database growth.

### Acceptance criteria

- [ ] History persists across restart and supports all three time ranges.
- [ ] Charts are readable on mobile.
- [ ] Missing samples are not silently counted as successful checks.
- [ ] Query and storage costs remain acceptable on the Pi.

**Deliverable:** Historical monitoring and reports.

---

## Release 0.6 — Notifications and alerts

**Goal:** Proactive, deduplicated event notifications.

**Estimate:** 14–22 hours

**Depends on:** 0.2; benefits from 0.5

### Requirements

- **ALT-001 [Must]:** Configurable alert rules.
- **ALT-002 [Must]:** Sustained-failure detection.
- **ALT-003 [Must]:** Alert event history.
- **ALT-004 [Must]:** In-app notifications.
- **ALT-005 [Must]:** Threshold configuration.
- **ALT-006 [Must]:** Duplicate suppression.
- **ALT-007 [Should]:** External notification channel.
- **ALT-008 [Should]:** Acknowledge alerts.

### Tasks

- [ ] Define rule, active-alert and delivery-state models.
- [ ] Implement pending, active, recovered and acknowledged transitions.
- [ ] Add duration thresholds, cooldowns and recovery events.
- [ ] Implement notification history API and in-app notification centre.
- [ ] Add optional delivery adapter (evaluate ntfy or another service).
- [ ] Queue/retry delivery when external connectivity is unavailable, with limits.
- [ ] Test repeated failures, flapping connections and worker restart.

### Acceptance criteria

- [ ] A failure triggers only after its configured threshold.
- [ ] Repeated checks do not generate duplicate alerts.
- [ ] Recovery is recorded and visible.
- [ ] Alert state survives restart.
- [ ] Notification delivery failure cannot stop monitoring.

**Deliverable:** Proactive household alerts.

---

## Release 0.7 — Administration and reliability

**Goal:** Make the system safe and maintainable for unattended use.

**Estimate:** 12–18 hours

**Depends on:** Previous releases

### Requirements

- **ADM-001 [Must]:** Application health.
- **ADM-002 [Must]:** Storage usage.
- **ADM-003 [Must]:** Configuration export.
- **ADM-004 [Must]:** Configuration restore.
- **ADM-005 [Should]:** Log viewing.
- **ADM-006 [Should]:** Configurable retention.
- **ADM-007 [Could]:** Update checks.

### Tasks

- [ ] Review systemd restart behavior and graceful shutdown.
- [ ] Configure log rotation and monitor free disk space.
- [ ] Add admin authentication and protect write endpoints.
- [ ] Validate inputs and review dependency/security posture.
- [ ] Implement consistent SQLite backup and restore with integrity checks.
- [ ] Test power interruption, corrupt/readonly database and full disk scenarios.
- [ ] Profile memory, CPU and SD writes under sustained operation.
- [ ] Document backup and SD-card recovery.

### Acceptance criteria

- [ ] Service restarts automatically after a crash.
- [ ] Configuration backup/restore works on a clean installation.
- [ ] Logs remain bounded.
- [ ] Administrative changes require authentication.
- [ ] Frontend failure does not stop background monitoring.

**Deliverable:** Reliable unattended installation.

---

## Release 1.0 — Stable release

**Goal:** Reproducible, documented and tested release.

**Estimate:** 8–12 hours

### Tasks

- [ ] Complete regression and end-to-end smoke tests on the Pi.
- [ ] Validate startup, monitoring, stale-cache behavior and upgrades.
- [ ] Review performance and storage retention.
- [ ] Finalise install, configuration, widget-authoring and troubleshooting docs.
- [ ] Verify database migrations, backups and rollback procedure.
- [ ] Resolve critical defects and tag `v1.0.0` in Git.

### Acceptance criteria

- [ ] All Must requirements are satisfied or explicitly descoped and documented.
- [ ] Installation is reproducible from documentation.
- [ ] Configuration survives an upgrade.
- [ ] Monitoring runs without an open browser.
- [ ] No known critical defects remain.

**Deliverable:** HomeHub 1.0.

---

## Suggested repository layout

```text
homehub/
├── backend/
│   ├── app/{api,models,services,providers}/
│   ├── monitor/{checks,scheduler.py,worker.py}
│   ├── migrations/
│   └── tests/
├── frontend/
│   ├── components/{dashboard,widgets,common}/
│   ├── services/
│   ├── core/
│   ├── styles/
│   └── index.html
├── deployment/{systemd,scripts,config}/
├── docs/{architecture.md,widget-development.md,installation.md}
├── ROADMAP.md
└── README.md
```

## Effort summary

| Release | Estimated effort |
| --- | ---: |
| 0.1 Foundation | 8–14 h |
| 0.2 Network monitoring | 12–18 h |
| 0.3 Household information | 12–20 h |
| 0.4 Widget customisation | 14–22 h |
| 0.5 Historical reporting | 12–18 h |
| 0.6 Notifications | 14–22 h |
| 0.7 Administration | 12–18 h |
| 1.0 Stable release | 8–12 h |
| **Total** | **92–144 h** |

Estimates are rough, assume spare-time solo development and exclude potentially substantial ARMv6 compatibility work. At 5 hours/week, the planned effort is roughly 4–7 months.

## Backlog and open decisions

- [ ] Confirm compatible OS, Python and Flask versions on actual hardware.
- [ ] Choose whether to use Shadow DOM for all widgets or only isolated ones.
- [ ] Specify the widget registration/configuration and refresh contract.
- [ ] Choose database migration strategy.
- [ ] Decide on a lightweight charting approach after benchmarking.
- [ ] Validate weather/RSS/rugby providers and their usage terms.
- [ ] Define admin authentication and whether read-only dashboard access is anonymous on LAN.
- [ ] Decide whether to support multiple dashboards after 1.0.

## First implementation milestone

Build one complete vertical slice: **Linux system metric → Flask API → native Web Component → responsive browser display**, deploy it to the Pi, and verify reboot recovery before implementing additional widgets.
