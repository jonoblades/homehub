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

class InternetStatusWidget extends BaseWidget {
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
      const data = await this.service.getInternetStatus({
        signal: this._requestController.signal,
      });
      if (!this._connected || generation !== this._requestGeneration) return;
      this.data = data;
      this.error = null;
      this.stale = false;
      this.loading = false;
      this.startPolling(() => this.refresh(), POLL_INTERVAL_MS);
      this.render();
    } catch (error) {
      if (!this._connected || generation !== this._requestGeneration) return;
      this.error = error instanceof ApiError
        ? error
        : new Error("Unable to load internet status");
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
      this.innerHTML = '<section class="widget widget-state" role="status">Loading internet status...</section>';
      return;
    }
    if (this.error && !this.data) {
      this.innerHTML = this._renderError(this.error);
      return;
    }

    const data = this.data || {};
    const status = STATUS_LABELS[data.status] ? data.status : "unknown";
    const statusText = STATUS_LABELS[status];
    const components = Array.isArray(data.components) ? data.components : [];
    this.innerHTML = `
      <section class="widget" aria-labelledby="internet-widget-title">
        <div class="widget-heading">
          <h2 id="internet-widget-title">Internet Status</h2>
          ${this.stale || status === "stale"
            ? '<span class="status-label status-label--stale">Stale</span>'
            : ""}
        </div>
        ${this._renderErrorNotice()}
        <p class="network-status network-status--${status}" role="status">
          <span aria-hidden="true">${this._statusSymbol(status)}</span>
          <strong>${this.escapeHtml(this.stale ? `Last observed: ${statusText}` : statusText)}</strong>
        </p>
        <dl class="network-details">
          <div><dt>Last checked</dt><dd>${this._formatTimestamp(data.checkedAt)}</dd></div>
          <div><dt>Last successful HTTP check</dt><dd>${this._formatTimestamp(data.lastSuccessAt)}</dd></div>
        </dl>
        ${components.length
          ? `<ul class="network-component-list">${components.map((component) => `
              <li>
                <span>${this.escapeHtml(component.name || component.method || "Check")}</span>
                <span>${this.escapeHtml(this._statusLabel(component.status))}</span>
                ${component.latencyMs == null
                  ? ""
                  : `<span>${this.escapeHtml(`${component.latencyMs} ms`)}</span>`}
                ${component.checkedAt
                  ? `<time datetime="${this.escapeHtml(component.checkedAt)}">${this.escapeHtml(this._formatTimestamp(component.checkedAt))}</time>`
                  : ""}
              </li>
            `).join("")}</ul>`
          : '<p class="empty-state">No internet checks are configured.</p>'}
        ${this.error ? '<button type="button" class="retry-button" data-widget-retry>Retry</button>' : ""}
      </section>
    `;
  }

  _renderError(error) {
    return `<section class="widget widget-state widget-state--error" role="alert">
      <strong>Unable to load internet status</strong>
      <span>${this.escapeHtml(error?.message || "Unknown error")}</span>
      <button type="button" data-widget-retry>Retry</button>
    </section>`;
  }

  _renderErrorNotice() {
    return this.error
      ? `<p class="inline-error" role="alert">Showing the last retrieved observations; the latest refresh failed: ${this.escapeHtml(this.error.message)}</p>`
      : "";
  }

  _statusLabel(status) {
    return STATUS_LABELS[status] || STATUS_LABELS.unknown;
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

customElements.define("internet-status-widget", InternetStatusWidget);
