import { BaseWidget } from "../base-widget.js";

class ClockWidget extends BaseWidget {
  static observedAttributes = ["time-zone"];

  _onConnected() {
    this.innerHTML = `
      <section class="widget widget--clock">
        <div class="widget-heading"><h2>Date and Time</h2></div>
        <time hidden>
          <span class="clock-time"></span>
          <span class="clock-date"></span>
        </time>
        <p class="inline-error" role="alert"></p>
      </section>
    `;
    this._time = this.querySelector("time");
    this._timeText = this.querySelector(".clock-time");
    this._dateText = this.querySelector(".clock-date");
    this._message = this.querySelector(".inline-error");
    this._configureClock();
  }

  attributeChangedCallback(name, previous, current) {
    if (this._connected && previous !== current) this._configureClock();
  }

  _configureClock() {
    const timeZone = this.getAttribute("time-zone") ?? "Europe/London";
    const locale = navigator.language;
    try {
      this._timeFormat = new Intl.DateTimeFormat(locale, {
        timeZone, hour: "2-digit", minute: "2-digit", second: "2-digit", timeZoneName: "short",
      });
      this._dateFormat = new Intl.DateTimeFormat(locale, { timeZone, dateStyle: "full" });
    } catch (error) {
      if (!(error instanceof RangeError)) throw error;
      this.stopPolling();
      this._time.hidden = true;
      this._message.textContent = "Clock unavailable: unsupported time zone.";
      return;
    }

    this._message.textContent = "";
    this._updateClock();
    this._time.hidden = false;
    this.startPolling(() => this._updateClock(), 1000);
  }

  _updateClock() {
    const now = new Date();
    this._time.dateTime = now.toISOString();
    this._timeText.textContent = this._timeFormat.format(now);
    const date = this._dateFormat.format(now);
    if (this._dateText.textContent !== date) this._dateText.textContent = date;
  }
}

customElements.define("clock-widget", ClockWidget);
