import { NetworkService } from "../services/network-service.js";

class NetworkDeviceManager extends HTMLElement {
  constructor() {
    super();
    this.service = new NetworkService();
    this.devices = [];
    this.editingId = null;
    this.loading = true;
    this.loadError = null;
    this.busy = false;
    this._controller = null;
  }

  connectedCallback() {
    this.addEventListener("submit", this._handleSubmit);
    this.addEventListener("click", this._handleClick);
    this.loadDevices();
  }

  disconnectedCallback() {
    this.removeEventListener("submit", this._handleSubmit);
    this.removeEventListener("click", this._handleClick);
    this._controller?.abort();
    this._controller = null;
  }

  async loadDevices() {
    this._controller?.abort();
    this._controller = new AbortController();
    const controller = this._controller;
    this.loading = true;
    this.loadError = null;
    this.render();

    try {
      this.devices = await this.service.listDevices({ signal: controller.signal });
      this.loadError = null;
    } catch (error) {
      if (controller.signal.aborted) return;
      this.loadError = error;
    } finally {
      if (this._controller === controller) {
        this._controller = null;
        this.loading = false;
        this.render();
      }
    }
  }

  _handleSubmit = async (event) => {
    if (!event.target.matches("[data-device-form]")) return;
    event.preventDefault();
    if (this.busy) return;

    const form = event.target;
    const formData = new FormData(form);
    const device = {
      name: formData.get("name"),
      address: formData.get("address"),
      method: formData.get("method"),
      intervalSeconds: Number(formData.get("intervalSeconds")),
      timeoutSeconds: Number(formData.get("timeoutSeconds")),
      enabled: formData.has("enabled"),
    };

    this.busy = true;
    form.querySelector("[type=submit]").disabled = true;
    this._setFormError(null);
    try {
      if (this.editingId) {
        await this.service.updateDevice(this.editingId, device);
      } else {
        await this.service.createDevice(device);
      }
      this.editingId = null;
      await this.loadDevices();
    } catch (error) {
      this._setFormError(error);
    } finally {
      this.busy = false;
      const submit = this.querySelector("[data-device-form] [type=submit]");
      if (submit) submit.disabled = false;
    }
  };

  _handleClick = async (event) => {
    const editButton = event.target.closest("[data-device-edit]");
    if (editButton) {
      const device = this.devices.find(
        (item) => item.id === editButton.dataset.deviceEdit,
      );
      if (!device) return;
      this.editingId = device.id;
      this.render();
      this.querySelector("[name=name]")?.focus();
      return;
    }

    if (event.target.closest("[data-device-cancel]")) {
      this.editingId = null;
      this.render();
      return;
    }

    const deleteButton = event.target.closest("[data-device-delete]");
    if (deleteButton) {
      const device = this.devices.find(
        (item) => item.id === deleteButton.dataset.deviceDelete,
      );
      if (!device || !window.confirm(
        `Remove ${device.name}? Its stored check history will also be deleted.`,
      )) return;

      deleteButton.disabled = true;
      try {
        await this.service.deleteDevice(device.id);
        await this.loadDevices();
      } catch (error) {
        this.loadError = error;
        this.render();
      }
    }

    if (event.target.closest("[data-device-retry]")) {
      this.loadDevices();
    }
  };

  _setFormError(error) {
    const region = this.querySelector("[data-form-error]");
    if (!region) return;
    if (!error) {
      region.replaceChildren();
      return;
    }

    const messages = Object.values(error.details?.fields || {});
    region.innerHTML = `<strong>${this.escapeHtml(error.message)}</strong>${
      messages.length
        ? `<ul>${messages.map((message) => `<li>${this.escapeHtml(message)}</li>`).join("")}</ul>`
        : ""
    }`;
  }

  render() {
    const editing = this.devices.find((device) => device.id === this.editingId);
    const errorMessage = this.loadError?.message;
    this.innerHTML = `
      <section class="view device-management" aria-labelledby="device-management-title">
        <h1 id="device-management-title">Network devices</h1>
        <p class="management-notice">
          Device management is development-only and limited to localhost. Do not expose this
          unauthenticated API to other users or networks.
        </p>
        ${this.loading
          ? '<p role="status">Loading devices...</p>'
          : errorMessage
            ? `<div class="inline-error" role="alert">
                 <p>${this.escapeHtml(errorMessage)}</p>
                 <button class="retry-button" type="button" data-device-retry>Retry</button>
               </div>`
            : ""}
        <section class="management-panel" aria-labelledby="device-form-title">
          <h2 id="device-form-title">${editing ? "Edit device" : "Add a device"}</h2>
          <form data-device-form>
            <label>
              Name
              <input name="name" type="text" maxlength="100" required
                autocomplete="off" value="${this.escapeHtml(editing?.name || "")}">
            </label>
            <label>
              IP address or URL
              <input name="address" type="text" required autocomplete="off"
                placeholder="${editing?.method === "http" ? "http://192.168.1.25/" : "192.168.1.25"}"
                value="${this.escapeHtml(editing?.address || "")}">
              <span class="field-help">
                Enter the device's IP address for ICMP, or an HTTP(S) URL for HTTP checks.
                When the host is an IPv4 address, HomeHub pings it, reads the MAC address from the
                local neighbour (ARP) table and uses it to follow the device if its IP changes.
              </span>
            </label>
            <div class="management-fields">
              <label>
                Check method
                <select name="method">
                  <option value="icmp" ${!editing || editing.method === "icmp" ? "selected" : ""}>ICMP</option>
                  <option value="http" ${editing?.method === "http" ? "selected" : ""}>HTTP</option>
                </select>
              </label>
              <label>
                Interval (seconds)
                <input name="intervalSeconds" type="number" min="5" max="86400" step="1"
                  required value="${editing?.intervalSeconds ?? 60}">
              </label>
              <label>
                Timeout (seconds)
                <input name="timeoutSeconds" type="number" min="1" max="60" step="1"
                  required value="${editing?.timeoutSeconds ?? 10}">
              </label>
            </div>
            <label class="checkbox-label">
              <input name="enabled" type="checkbox" ${editing?.enabled === false ? "" : "checked"}>
              Enabled
            </label>
            <div data-form-error class="inline-error" role="alert" aria-live="polite"></div>
            <div class="management-actions">
              <button type="submit" class="primary-button">${editing ? "Save changes" : "Add device"}</button>
              ${editing ? '<button type="button" data-device-cancel>Cancel</button>' : ""}
            </div>
          </form>
        </section>
        <section class="management-panel" aria-labelledby="configured-devices-title">
          <h2 id="configured-devices-title">Configured devices</h2>
          ${this.devices.length
            ? `<ul class="device-list">${this.devices.map((device) => `
                <li class="device-list-item">
                  <div class="device-description">
                    <strong>${this.escapeHtml(device.name)}</strong>
                    <span>${this.escapeHtml(device.address)} · ${device.method.toUpperCase()} ·
                      ${device.enabled ? "Enabled" : "Disabled"}</span>
                    ${this._macDescription(device)}
                  </div>
                  <div class="management-actions">
                    <button type="button" data-device-edit="${this.escapeHtml(device.id)}">Edit</button>
                    <button type="button" data-device-delete="${this.escapeHtml(device.id)}">Remove</button>
                  </div>
                </li>
              `).join("")}</ul>`
            : '<p class="empty-state">No devices configured.</p>'}
        </section>
      </section>
    `;
  }

  _macDescription(device) {
    if (!device.resolutionStatus) return "";
    if (!device.macAddress) {
      return '<span>MAC address: not learned yet</span>';
    }
    const status = device.resolutionStatus === "stale"
      ? " (not currently in the neighbour table)"
      : "";
    return `<span>MAC address: ${this.escapeHtml(device.macAddress)} · seen at
        ${this.escapeHtml(device.resolvedIp || "")}${status}</span>
      ${device.lastResolvedAt
        ? `<span>Last confirmed: ${this.escapeHtml(device.lastResolvedAt)}</span>`
        : ""}`;
  }

  escapeHtml(value) {
    return String(value)
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;")
      .replaceAll('"', "&quot;")
      .replaceAll("'", "&#39;");
  }
}

customElements.define("network-device-manager", NetworkDeviceManager);
