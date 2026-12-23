import { BaseWidget } from "../base-widget.js";
import { ApiError } from "../../services/api-client.js";
import { NetworkService } from "../../services/network-service.js";

const POLL_INTERVAL_MS = 60000;
const STATUS_LABELS = {
  online: "Online",
  offline: "Offline",
  unknown: "Unknown",
  stale: "Stale",
};

class NetworkDevicesWidget extends BaseWidget {
  constructor() {
    super();
    this.service = new NetworkService();
  }

  _onConnected() {
    this.addEventListener("click", this._handleClick);
    this.refresh();
  }

  _onDisconnected() {
    this.removeEventListener("click", this._handleClick);
    super._onDisconnected();
  }

  _handleClick = (event) => {
    if (event.target.closest("[data-widget-retry]")) this.refresh();
  };

  async refresh() {
    if (!this._connected) return;
    this.cancelPendingRequest();
    this.loading = this.data === null;
    this.error = null;
    this._requestController = new AbortController();
    const generation = this._requestGeneration;
    this.render();

    try {
      const devices = await this.service.listDevices({
        signal: this._requestController.signal,
      });
      if (!this._connected || generation !== this._requestGeneration) return;
      this.data = devices;
      this.error = null;
      this.stale = false;
      this.loading = false;
      this.startPolling(() => this.refresh(), POLL_INTERVAL_MS);
      this.render();
    } catch (error) {
      if (!this._connected || generation !== this._requestGeneration) return;
      this.error = error instanceof ApiError
        ? error
        : new Error("Unable to load network devices");
      this.loading = false;
      this.stale = this.data !== null;
      if (!this._refreshTimer) {
        this.startPolling(() => this.refresh(), POLL_INTERVAL_MS);
      }
      this.render();
    } finally {
      if (this._connected && generation === this._requestGeneration) {
        this._requestController = null;
      }
    }
  }

  render() {
    if (this.loading && !this.data) {
      this.innerHTML = '<section class="widget widget-state" role="status">Loading network devices...</section>';
      return;
    }
    if (this.error && !this.data) {
      this.innerHTML = this._renderError(this.error);
      return;
    }

    const devices = Array.isArray(this.data) ? this.data : [];
    this.innerHTML = `
      <section class="widget" aria-labelledby="devices-widget-title">
        <div class="widget-heading">
          <h2 id="devices-widget-title">Network Devices</h2>
          ${this.stale
            ? '<span class="status-label status-label--stale">Stale data</span>'
            : ""}
        </div>
        ${this._renderErrorNotice()}
        ${devices.length
          ? `<ul class="network-device-widget-list">${devices.map((device) => this._renderDevice(device)).join("")}</ul>`
          : '<p class="empty-state">No network devices are configured.</p>'}
      </section>
    `;
  }

  _renderDevice(device) {
    const status = STATUS_LABELS[device.status] ? device.status : "unknown";
    const availability = this.stale
      ? `Last observed: ${STATUS_LABELS[status]}`
      : STATUS_LABELS[status];
    const address = device.address || "No address";
    const resolution = this._renderResolution(device);

    return `<li class="network-device-widget-item">
      <div class="network-device-widget-heading">
        <strong>${this.escapeHtml(device.name || "Unnamed device")}</strong>
        <span class="network-status network-status--${status}" role="status">
          <span aria-hidden="true">${this._statusSymbol(status)}</span>
          ${this.escapeHtml(availability)}
        </span>
      </div>
      <p>${this.escapeHtml(address)} · ${this.escapeHtml((device.method || "").toUpperCase())}</p>
      <dl class="network-details">
        <div><dt>Last checked</dt><dd>${this._formatTimestamp(device.checkedAt)}</dd></div>
        <div><dt>Last successful check</dt><dd>${this._formatTimestamp(device.lastSuccessAt)}</dd></div>
        ${device.latencyMs == null
          ? ""
          : `<div><dt>Latency</dt><dd>${this.escapeHtml(`${device.latencyMs} ms`)}</dd></div>`}
      </dl>
      ${resolution}
    </li>`;
  }

  _renderResolution(device) {
    if (!device.resolutionStatus) return "";
    if (!device.macAddress) {
      return `<p class="device-resolution">MAC address: not learned yet
        ${device.resolutionStatus === "unresolved" ? "(lookup pending or unavailable)" : ""}</p>`;
    }
    const stale = device.resolutionStatus === "stale";
    return `<p class="device-resolution${stale ? " device-resolution--stale" : ""}">
      MAC: ${this.escapeHtml(device.macAddress)} · last seen at
      ${this.escapeHtml(device.resolvedIp || device.address || "unknown IP")}
      ${stale ? "(may be out of date; MAC not in neighbour table)" : ""}
      ${device.lastResolvedAt
        ? `<span>Last confirmed ${this.escapeHtml(this._formatTimestamp(device.lastResolvedAt))}</span>`
        : ""}
    </p>`;
  }

  _renderError(error) {
    return `<section class="widget widget-state widget-state--error" role="alert">
      <strong>Unable to load network devices</strong>
      <span>${this.escapeHtml(error?.message || "Unknown error")}</span>
      <button type="button" data-widget-retry>Retry</button>
    </section>`;
  }

  _renderErrorNotice() {
    return this.error
      ? `<p class="inline-error" role="alert">Showing the last retrieved observations; the latest refresh failed: ${this.escapeHtml(this.error.message)}</p>`
      : "";
  }

  _statusSymbol(status) {
    return { online: "OK", offline: "!", stale: "~", unknown: "?" }[status];
  }

  _formatTimestamp(value) {
    if (!value) return "No observation yet";
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return "Unavailable";
    return date.toLocaleString();
  }
}

customElements.define("network-devices-widget", NetworkDevicesWidget);
