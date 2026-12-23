# HomeHub

A lightweight, self-hosted household dashboard for a **Raspberry Pi 1 Model B**. HomeHub brings together system health, network monitoring and useful household information in a responsive web interface.

> **Status: Planning / pre-implementation.** Features and commands described as planned are not yet implemented. Hardware and software compatibility must be verified on the actual Pi before development begins.

## What HomeHub will do

- Display Raspberry Pi uptime, CPU and memory information.
- Monitor internet connectivity and the availability of selected devices.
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

## Getting started (planned)

Installation and deployment commands will be added once the hardware feasibility gate is passed in release 0.1. Until then:

1. Work through **FND-001** in the [0.1 backlog](docs/backlog/0.1-foundation.md).
2. Record the verified OS, Python version and dependency constraints.
3. Implement the first vertical slice: Linux system metrics → API → Web Component.
4. Deploy it to the Pi and verify that it restarts after reboot.

Avoid publishing a placeholder installation command that has not been tested on the target hardware.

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

Directories are proposed and will be created as the implementation progresses.

## Development conventions (proposed)

- Prefer small, independently testable modules over a large framework.
- Keep network requests and caching logic out of presentation components.
- Use UTC for persisted timestamps; localise in the browser.
- Give every widget explicit loading, empty, stale and error states.
- Use configuration examples without committing credentials or secrets.
- Test on the actual Pi at the end of each release.
- Protect configuration-changing endpoints before enabling general household access.

## Current limitations

HomeHub is not yet implemented. API endpoints, deployment scripts, authentication and widgets are planned interfaces, not working features. Compatibility of Flask and other dependencies on the original ARMv6 board is an open decision. Weather and sports providers also require validation before integration.

## Project documents

- [Development roadmap](ROADMAP.md)
- [Release 0.1 implementation backlog](docs/backlog/0.1-foundation.md)

## License

Not yet selected. Add a `LICENSE` file before distributing the project publicly.
