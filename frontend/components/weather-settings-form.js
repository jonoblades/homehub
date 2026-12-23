import { BaseWidget } from "./base-widget.js";
import { WeatherService } from "../services/weather-service.js";

class WeatherSettingsForm extends BaseWidget {
  constructor() {
    super();
    this.service = new WeatherService();
  }

  _onConnected() {
    this.addEventListener("submit", this._handleSubmit);
    this.addEventListener("click", this._handleClick);
    this._load();
  }

  _onDisconnected() {
    this.removeEventListener("submit", this._handleSubmit);
    this.removeEventListener("click", this._handleClick);
    super._onDisconnected();
  }

  _handleClick = (event) => {
    if (event.target.closest("[data-retry-weather-settings]")) this._load();
  };

  async _load() {
    this.cancelPendingRequest();
    const controller = new AbortController();
    this._requestController = controller;
    this.loading = true;
    this.error = null;
    this.render();

    try {
      const settings = await this.service.getSettings({ signal: controller.signal });
      if (!controller.signal.aborted) this.data = settings;
    } catch (error) {
      if (!controller.signal.aborted) this.error = error;
    } finally {
      if (this._requestController === controller) {
        this._requestController = null;
        this.loading = false;
        this.render();
      }
    }
  }

  _handleSubmit = async (event) => {
    event.preventDefault();
    if (this._requestController) return;
    const form = event.target;
    const fields = form.elements;
    const changes = {
      displayName: fields.displayName.value,
      latitude: fields.latitude.valueAsNumber,
      longitude: fields.longitude.valueAsNumber,
      timeZone: fields.timeZone.value,
      temperatureUnit: fields.temperatureUnit.value,
    };
    const controls = form.querySelectorAll("input, select, button");
    const errorRegion = form.querySelector("[data-weather-error]");
    const statusRegion = form.querySelector("[data-weather-status]");
    controls.forEach((element) => { element.disabled = true; });
    errorRegion.textContent = "";
    statusRegion.textContent = "Saving...";
    const controller = new AbortController();
    this._requestController = controller;

    try {
      const settings = await this.service.updateSettings(changes, { signal: controller.signal });
      if (controller.signal.aborted) return;
      this.data = settings;
      for (const key of Object.keys(changes)) fields[key].value = settings[key];
      this.querySelector("[data-default-weather-location]").hidden = !settings.isDefault;
      statusRegion.textContent = "Saved. The next weather refresh will use these settings.";
    } catch (error) {
      if (controller.signal.aborted) return;
      statusRegion.textContent = "";
      const messages = Object.values(error.details?.fields ?? {});
      errorRegion.textContent = [error.message, ...messages].join(" ");
    } finally {
      if (this._requestController === controller) {
        this._requestController = null;
        controls.forEach((element) => { element.disabled = false; });
      }
    }
  };

  render() {
    const { loading, error, data } = this;
    this.innerHTML = `
      <section class="view" aria-labelledby="weather-settings-title">
        <div class="management-panel">
          <h2 id="weather-settings-title">Weather settings</h2>
          <p>Weather settings can only be changed from localhost. The weather provider receives
            the configured coordinates, not the location name.</p>
          ${loading ? '<p role="status">Loading weather settings...</p>' : error
            ? `<p class="inline-error" role="alert">${this.escapeHtml(error.message)}</p>
               <button type="button" class="retry-button" data-retry-weather-settings>Retry</button>`
            : this._renderForm(data)}
        </div>
      </section>
    `;
  }

  _renderForm(settings) {
    return `
      <p data-default-weather-location${settings.isDefault ? "" : " hidden"}>
        Using the default location coordinates.</p>
      <form>
        <div class="management-fields">
          <label class="weather-location-field">Location name
            <input name="displayName" required maxlength="100" value="${this.escapeHtml(settings.displayName)}">
          </label>
          <label>Latitude
            <input name="latitude" type="number" step="any" min="-90" max="90" required
              value="${this.escapeHtml(settings.latitude)}">
          </label>
          <label>Longitude
            <input name="longitude" type="number" step="any" min="-180" max="180" required
              value="${this.escapeHtml(settings.longitude)}">
          </label>
          <label>Time zone
            <input name="timeZone" required maxlength="100" aria-describedby="weather-zone-help"
              value="${this.escapeHtml(settings.timeZone)}">
            <span class="field-help" id="weather-zone-help">For example, Europe/London.</span>
          </label>
          <label>Temperature unit
            <select name="temperatureUnit">
              <option value="celsius"${settings.temperatureUnit === "celsius" ? " selected" : ""}>Celsius</option>
              <option value="fahrenheit"${settings.temperatureUnit === "fahrenheit" ? " selected" : ""}>Fahrenheit</option>
            </select>
          </label>
        </div>
        <div class="management-actions"><button type="submit">Save weather settings</button></div>
        <p class="inline-error" data-weather-error role="alert"></p>
        <p class="widget-updated" data-weather-status role="status"></p>
      </form>
    `;
  }
}

customElements.define("weather-settings-form", WeatherSettingsForm);
