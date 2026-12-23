export class BaseWidget extends HTMLElement {
  constructor() {
    super();
    this.data = null;
    this.error = null;
    this.loading = true;
    this.stale = false;
    this._connected = false;
    this._requestController = null;
    this._refreshTimer = null;
    this._requestGeneration = 0;
  }

  connectedCallback() {
    if (this._connected) return;
    this._connected = true;
    this._onConnected();
  }

  disconnectedCallback() {
    if (!this._connected) return;
    this._connected = false;
    this._onDisconnected();
  }

  _onConnected() {}

  _onDisconnected() {
    this.stopPolling();
    this.cancelPendingRequest();
  }

  cancelPendingRequest() {
    this._requestGeneration += 1;
    if (this._requestController) {
      this._requestController.abort();
      this._requestController = null;
    }
  }

  startPolling(callback, interval = 60000) {
    this.stopPolling();
    if (!this._connected) return;
    this._refreshTimer = window.setInterval(() => {
      if (this._connected) callback();
    }, interval);
  }

  stopPolling() {
    if (this._refreshTimer !== null) {
      window.clearInterval(this._refreshTimer);
      this._refreshTimer = null;
    }
  }

  async refresh() {}

  renderLoading() {
    return '<div class="widget-state" role="status">Loading system status...</div>';
  }

  renderError(error) {
    return `<div class="widget-state widget-state--error" role="alert">
      <strong>Unable to load system status</strong>
      <span>${this.escapeHtml(error?.message || "Unknown error")}</span>
      <button type="button" data-widget-retry>Retry</button>
    </div>`;
  }

  escapeHtml(value) {
    return String(value)
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;")
      .replaceAll('"', "&quot;");
  }
}
