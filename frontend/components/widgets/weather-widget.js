import { BaseWidget } from "../base-widget.js";
import { WeatherService } from "../../services/weather-service.js";

const POLL_INTERVAL_MS = 60000;
const unavailableMessages = {
  not_fetched: "Waiting for the first weather update.",
  settings_changed: "Waiting for weather for the updated settings.",
  refresh_failed: "The weather provider is unavailable and no cached weather is available yet.",
};
const numberFormat = new Intl.NumberFormat(undefined, { maximumFractionDigits: 1 });
const forecastDateFormat = new Intl.DateTimeFormat(undefined, {
  timeZone: "UTC", weekday: "short", month: "short", day: "numeric",
});
const daylightTimeOptions = { hour: "numeric", minute: "2-digit" };

class WeatherWidget extends BaseWidget {
  constructor() {
    super();
    this.service = new WeatherService();
  }

  _onConnected() {
    this.addEventListener("click", this._handleClick);
    this.startPolling(() => this.refresh(), POLL_INTERVAL_MS);
    this.refresh();
  }

  _onDisconnected() {
    this.removeEventListener("click", this._handleClick);
    super._onDisconnected();
  }

  _handleClick = (event) => {
    if (event.target.closest("[data-widget-retry]")) this.refresh();
  };

  refresh() {
    return this.refreshCachedData((signal) => this.service.getWeather({ signal }));
  }

  render() {
    const { data, error, loading } = this;
    const hasWeather = data && data.state !== "unavailable";
    const status = data?.isStale ? "Stale" : error && hasWeather ? "Last retrieved" : "";
    const connectionMessage = !error ? "" : navigator.onLine === false
      ? "Browser is offline."
      : `Unable to load cached weather: ${error.message}`;

    this.innerHTML = `
      <section class="widget weather-widget" aria-labelledby="weather-widget-title">
        <div class="widget-heading">
          <h2 id="weather-widget-title">Weather</h2>
          ${status ? `<span class="status-label status-label--stale">${status}</span>` : ""}
        </div>
        ${connectionMessage ? `<p class="inline-error" role="alert">${this.escapeHtml(connectionMessage)}${
          hasWeather ? " Showing the last retrieved weather." : ""
        }</p>` : ""}
        ${data ? `<p class="weather-location">${this.escapeHtml(data.location.displayName)}${
          data.location.isDefault ? " (default location)" : ""
        }</p>` : ""}
        ${loading ? '<p role="status">Loading weather...</p>' : ""}
        ${hasWeather ? this._renderWeather(data) : data ? `<p role="status">${
          this.escapeHtml(unavailableMessages[data.reason] ?? "Weather is unavailable.")
        }</p>` : ""}
        ${error ? '<button type="button" class="retry-button" data-widget-retry>Retry</button>' : ""}
      </section>
    `;
  }

  _renderWeather({ current, forecast, units, fetchedAt, lastError, source, location }) {
    const temperatureUnit = units.temperature === "fahrenheit" ? "\u00b0F" : "\u00b0C";
    return `
      ${lastError ? '<p class="widget-updated">The weather provider could not refresh this data.</p>' : ""}
      <p class="weather-current">
        <strong>${this._measurement(current.temperature, temperatureUnit)}</strong>
        <span>${this.escapeHtml(current.description ?? "Conditions unavailable")}</span>
      </p>
      <dl class="network-details weather-details">
        <div><dt>Wind</dt><dd>${this._measurement(current.windSpeed, units.windSpeed)}</dd></div>
        <div><dt>Precipitation</dt><dd>${this._measurement(current.precipitation, units.precipitation)}</dd></div>
      </dl>
      <h3>Three-day forecast</h3>
      ${forecast.length ? `<ul class="weather-forecast">${forecast.map((day) => `
        <li>
          <time datetime="${this.escapeHtml(day.date)}">${
            this.escapeHtml(forecastDateFormat.format(new Date(`${day.date}T00:00:00Z`)))
          }</time>
          <span>${this.escapeHtml(day.description ?? "Conditions unavailable")}</span>
          <span>High: ${this._measurement(day.temperatureMax, temperatureUnit)}<br>
                Low: ${this._measurement(day.temperatureMin, temperatureUnit)}</span>
          <span class="weather-daylight">
            <span>Sunrise: ${this._formatTime(day.sunriseAt, location.timeZone, daylightTimeOptions)}</span>
            <span>Sunset: ${this._formatTime(day.sunsetAt, location.timeZone, daylightTimeOptions)}</span>
          </span>
        </li>`).join("")}</ul>` : '<p>No forecast available.</p>'}
      <p class="widget-updated">Last updated: ${this._formatTime(fetchedAt, location.timeZone)}</p>
      <p class="widget-updated">Weather data by ${this._sourceLink(source.url, source.name)}
        (${this._sourceLink(source.licenseUrl, source.license)}).
        ${this.escapeHtml(source.changes)}</p>
    `;
  }

  _measurement(value, unit) {
    return Number.isFinite(value)
      ? this.escapeHtml(`${numberFormat.format(value)} ${unit}`)
      : "Unavailable";
  }

  _formatTime(value, timeZone, options = {}) {
    if (typeof value !== "string" || !value) return "Unavailable";
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return "Unavailable";
    let text;
    try {
      text = date.toLocaleString(undefined, { ...options, timeZone, timeZoneName: "short" });
    } catch (error) {
      if (!(error instanceof RangeError)) throw error;
      text = date.toLocaleString(undefined, { ...options, timeZone: "UTC", timeZoneName: "short" });
    }
    return `<time datetime="${this.escapeHtml(value)}">${this.escapeHtml(text)}</time>`;
  }

  _sourceLink(url, label) {
    return url.startsWith("https://")
      ? `<a href="${this.escapeHtml(url)}">${this.escapeHtml(label)}</a>`
      : this.escapeHtml(label);
  }
}

customElements.define("weather-widget", WeatherWidget);
