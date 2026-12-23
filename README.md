# HomeHub

A lightweight, self-hosted household dashboard for a **Raspberry Pi 1 Model B**. HomeHub brings together system health, network monitoring and useful household information in a responsive web interface.

> **Status: Release 0.1 implementation substantially complete locally; 0.2 network monitoring and localhost-only device management are implemented in WSL.** Raspberry Pi hardware compatibility and deployment remain deferred.

## What HomeHub will do

- Display Raspberry Pi uptime, CPU and memory information.
- Monitor internet connectivity and the availability of selected devices, learning each device's MAC address from its IP so monitoring follows DHCP address changes.
- Show cached household information such as weather, RSS news and potentially rugby fixtures.
- Offer configurable widgets, historical monitoring and alerts in later releases.
- Continue collecting data when no browser is open and remain useful during external service outages.

## Design principles

- **Lightweight first:** The Pi 1's ARMv6 processor and 256/512 MB RAM constrain software choices.
- **Browser-native frontend:** Vanilla JavaScript, ES modules and native Web Components, with responsive CSS.
- **Simple backend:** Python and Flask if compatible versions can be supported; SQLite for persistence.
- **Independent monitoring:** Background checks run in a separate service from the web API.
- **Local by default:** Intended for a trusted home LAN, not direct public internet exposure.
- **Incremental delivery:** Every release should leave a useful, testable application.

## Planned architecture

```text
Browser (Web Components)
       |
       | HTTP / JSON
       v
HomeHub API (Python / Flask) ---- SQLite
                                      ^
                                      |
                           HomeHub monitor service
                           (scheduled checks/providers)
```

The frontend will be served as static assets. The API will return current or cached data. The monitor service will collect data independently of page views. Build and test tooling can run on a development PC, with only runtime requirements deployed to the Pi.

## Roadmap

The full plan, requirements, acceptance criteria and release estimates are in [ROADMAP.md](ROADMAP.md).

| Release | Planned outcome |
| --- | --- |
| 0.1 | Working dashboard showing real Pi system information |
| 0.2 | Internet and device monitoring |
| 0.3 | Weather, clock and other household information |
| 0.4 | Configurable widget layout |
| 0.5 | Historical trends and outage reports |
| 0.6 | Alerts and notifications |
| 0.7 | Administration, backup and reliability |
| 1.0 | Tested, documented stable release |

The actionable [0.1 backlog](docs/backlog/0.1-foundation.md) breaks the first release into ordered implementation tasks.

## Hardware and prerequisites

Target hardware:

- Raspberry Pi 1 Model B, ARMv6 single-core CPU
- 256 MB or 512 MB RAM (revision dependent)
- Full-size SD card, wired Ethernet and suitable micro-USB power supply
- Another computer for development and a browser for viewing the dashboard

**Before installing:** Confirm the Pi boots, determine its RAM and OS version, check SD card health, and verify that a security-maintainable ARMv6-compatible OS plus Python/Flask dependencies are available. Do not assume the latest Raspberry Pi OS or Python packages support this board.

## Getting started

Create and activate a virtual environment, install the development dependencies, and start the local application:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r backend/requirements-dev.txt
```

Start Flask in one terminal:

```bash
cd backend
python run.py
```

In a second terminal, activate the same virtual environment and start the independent monitor worker:

```bash
source .venv/bin/activate
cd backend
python -m app.monitor.worker --initialize-defaults
python -m app.monitor.worker
```

Open `http://127.0.0.1:5000/`. The dashboard reads cached observations from Flask; closing the browser or stopping Flask does not stop the worker. The health, system and network endpoints are available at `/api/health`, `/api/system/status`, `/api/network/status` and `/api/network/devices`.

Run backend tests:

```bash
cd backend
../.venv/bin/python -m pytest -q
```

The frontend uses vanilla JavaScript, ES modules and native Web Components. It requires no Node.js build or package dependencies.

The dashboard's **Date and Time** widget uses the browser clock and locale. It defaults to `Europe/London` (including daylight-saving changes), and keeps running if the network drops after the page loads. To configure a standalone instance, set its `time-zone` attribute, for example `<clock-widget time-zone="Asia/Tokyo"></clock-widget>`. There is no clock settings screen or server-side configuration.

The **Weather** widget displays the last cached Open-Meteo data with a stale label when it expires. Start the independent worker to populate an empty cache; starting Flask alone will leave the widget waiting. The worker refreshes weather about every 30 minutes while online and backs off on errors. Change the location, time zone, or Celsius/Fahrenheit under **Settings → Weather settings** from localhost. Saving does not fetch weather; changes take effect after the next successful refresh.

The **News** widget is opt-in. Set the same `HOMEHUB_NEWS_FEEDS` in the Flask and worker environments before starting or restarting both processes. Configure up to three public RSS or Atom feeds; none are enabled by default. For example:

```bash
export HOMEHUB_NEWS_FEEDS='[{"name":"Environment Agency (GOV.UK)","url":"https://www.gov.uk/government/organisations/environment-agency.atom","attribution":"Contains public sector information licensed under the Open Government Licence v3.0.","licenseUrl":"https://www.nationalarchives.gov.uk/doc/open-government-licence/version/3/"}]'
```

Use feeds whose terms permit displaying and caching headlines, and include any required attribution. The worker refreshes each feed about every 30 minutes while online; the widget only reads the local cache.

Run one worker per SQLite database. A second worker for the same database exits rather than duplicating upstream requests. Leave the adjacent `.worker.lock` file in place while the worker is running; the operating system releases the lock on exit.

Glasgow Warriors fixtures and recent results are deferred for 0.3. See the [provider feasibility findings](docs/backlog/0.3-household-information.md#inf-007-rugby-fixture-provider-feasibility-and-widget).

Run the frontend tests from the repository root with Node.js 22 (development only):

```bash
node --test tests/frontend/*.test.mjs
```

Phase 0.2 was smoke-tested in WSL using separate Flask and worker processes, an isolated SQLite database and a local HTTP target. Simulated target stop/restart produced persisted offline/recovery transitions; this does not verify upstream internet outages, physical-LAN MAC discovery, Raspberry Pi compatibility or systemd deployment.

## Proposed repository structure

```text
homehub/
├── backend/
│   ├── app/               # API, services and models
│   ├── monitor/           # Independent data collection
│   ├── migrations/
│   └── tests/
├── frontend/
│   ├── components/        # Native custom elements
│   ├── core/              # Widget registry and lifecycle
│   ├── services/          # API client
│   └── styles/
├── deployment/            # systemd units and scripts
├── docs/
│   └── backlog/
│       └── 0.1-foundation.md
├── ROADMAP.md
└── README.md
```

The frontend and backend directories contain the initial implementation. Deployment and production packaging remain deferred until the target hardware is available.

## Development conventions (proposed)

- Prefer small, independently testable modules over a large framework.
- Keep network requests and caching logic out of presentation components.
- Use UTC for persisted timestamps; localise in the browser.
- Give every widget explicit loading, empty, stale and error states.
- Use configuration examples without committing credentials or secrets.
- Test on the actual Pi at the end of each release.
- Protect configuration-changing endpoints before enabling general household access.

## Current limitations

Device-management mutations are unauthenticated and restricted to localhost for development; do not expose them to untrusted users or networks. Device MAC learning reads the local neighbour table passively and has only been verified with mocked data in WSL. Raspberry Pi compatibility and deployment, historical charts, notifications and weather/sports providers remain unverified or unimplemented.

## Project documents

- [Development roadmap](ROADMAP.md)
- [Release 0.1 implementation backlog](docs/backlog/0.1-foundation.md)

## License

Not yet selected. Add a `LICENSE` file before distributing the project publicly.
