import { BaseWidget } from "../base-widget.js";
import { ApiError } from "../../services/api-client.js";
import { SystemService } from "../../services/system-service.js";

class SystemWidget extends BaseWidget {
  constructor() {
    super();
    this.service = new SystemService();
    this.lastSuccessfulAt = null;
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
    if (event.target.closest("[data-widget-retry]")) {
      this.refresh();
    }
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
      const data = await this.service.getStatus({
        signal: this._requestController.signal,
      });
      if (!this._connected || generation !== this._requestGeneration) return;
      this.data = data;
      this.error = null;
      this.stale = false;
      this.loading = false;
      this.lastSuccessfulAt = new Date();
      this.startPolling(() => this.refresh(), 60000);
      this.render();
    } catch (error) {
      if (!this._connected || generation !== this._requestGeneration) return;
      this.error = error instanceof ApiError ? error : new Error("Unable to load system status");
      this.loading = false;
      this.stale = this.data !== null;
      if (!this._refreshTimer) {
        this.startPolling(() => this.refresh(), 60000);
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
      this.innerHTML = this.renderLoading();
      return;
    }
    if (this.error && !this.data) {
      this.innerHTML = this.renderError(this.error);
      return;
    }

    const data = this.data;
    const cpu = data?.cpu?.usagePercent;
    const memory = data?.memory || {};
    const uptime = data?.uptimeSeconds;
    const usedBytes = memory.totalBytes != null && memory.availableBytes != null
      ? memory.totalBytes - memory.availableBytes
      : null;

    this.innerHTML = `
      <section class="widget widget--system" aria-labelledby="system-widget-title">
        <div class="widget-heading">
          <h2 id="system-widget-title">System Status</h2>
          ${this.stale ? '<span class="status-label status-label--stale">Stale</span>' : ""}
        </div>
        ${this.error ? `<p class="inline-error" role="alert">${this.escapeHtml(this.error.message)}</p>` : ""}
        <dl class="metric-list">
          <div class="metric">
            <dt>Uptime</dt>
            <dd>${uptime == null ? "Unavailable" : this.formatUptime(uptime)}</dd>
          </div>
          <div class="metric metric--bar">
            <div class="metric-label">
              <dt>CPU</dt>
              <dd>${cpu == null ? "Unavailable" : `${cpu.toFixed(1)}%`}</dd>
            </div>
            ${this.renderProgress(cpu)}
          </div>
          <div class="metric metric--bar">
            <div class="metric-label">
              <dt>Memory</dt>
              <dd>${memory.usagePercent == null ? "Unavailable" : `${memory.usagePercent.toFixed(1)}%`}</dd>
            </div>
            ${this.renderProgress(memory.usagePercent)}
            <p class="memory-detail">${this.formatBytes(usedBytes)} used of ${this.formatBytes(memory.totalBytes)}</p>
          </div>
        </dl>
        <p class="widget-updated">
          ${this.lastSuccessfulAt
            ? `Updated ${this.lastSuccessfulAt.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" })}`
            : "Waiting for data"}
        </p>
        ${this.error ? '<button type="button" class="retry-button" data-widget-retry>Retry</button>' : ""}
      </section>
    `;
  }

  renderProgress(value) {
    if (value == null) return '<div class="progress" aria-label="Unavailable"><span style="width: 0%"></span></div>';
    const bounded = Math.max(0, Math.min(100, value));
    return `<div class="progress" role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${bounded.toFixed(1)}">
      <span style="width: ${bounded}%"></span>
    </div>`;
  }

  formatUptime(seconds) {
    const total = Math.max(0, Math.floor(seconds));
    const days = Math.floor(total / 86400);
    const hours = Math.floor((total % 86400) / 3600);
    const minutes = Math.floor((total % 3600) / 60);
    if (days > 0) return `${days}d ${hours}h`;
    if (hours > 0) return `${hours}h ${minutes}m`;
    return `${minutes}m`;
  }

  formatBytes(bytes) {
    if (bytes == null) return "Unavailable";
    const units = ["B", "KB", "MB", "GB", "TB"];
    let value = bytes;
    let unit = 0;
    while (value >= 1024 && unit < units.length - 1) {
      value /= 1024;
      unit += 1;
    }
    return `${value >= 10 ? value.toFixed(0) : value.toFixed(1)} ${units[unit]}`;
  }
}

customElements.define("system-widget", SystemWidget);
