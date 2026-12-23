import assert from "node:assert/strict";
import { test } from "node:test";

globalThis.HTMLElement = class {
  handlers = new Map();
  addEventListener(type, handler) { this.handlers.set(type, handler); }
  removeEventListener(type) { this.handlers.delete(type); }
};
globalThis.window = globalThis;
let WeatherWidget;
globalThis.customElements = { define: (_name, widget) => { WeatherWidget = widget; } };
Object.defineProperty(globalThis, "navigator", {
  configurable: true, value: { onLine: true },
});
await import("../../frontend/components/widgets/weather-widget.js");

const weather = {
  location: { displayName: "Home <North>", timeZone: "Pacific/Auckland", isDefault: false },
  state: "fresh",
  current: { temperature: 0, description: "Fog", windSpeed: null, precipitation: 0 },
  forecast: [{
    date: "2026-03-29", description: "Rain", temperatureMax: 3, temperatureMin: null,
  }],
  units: { temperature: "celsius", windSpeed: "km/h", precipitation: "mm" },
  fetchedAt: "2026-03-28T15:00:00Z",
  source: {
    name: "Open-Meteo",
    url: "https://open-meteo.com/",
    license: "CC BY 4.0",
    licenseUrl: "https://creativecommons.org/licenses/by/4.0/",
    changes: "Normalised by HomeHub.",
  },
};

function useWidget(t, fetch) {
  t.mock.timers.enable({ apis: ["setInterval"] });
  t.mock.method(globalThis, "fetch", fetch);
  const widget = new WeatherWidget();
  t.after(() => widget.disconnectedCallback());
  return widget;
}

const settle = () => new Promise(setImmediate);

test("loads cached values, marks stale provider data, and renders zero and missing fields distinctly", async (t) => {
  const widget = useWidget(t, async (url) => {
    assert.equal(url, "/api/weather");
    return Response.json({ ...weather, state: "stale", isStale: true, lastError: "timeout" });
  });
  widget.connectedCallback();
  assert.match(widget.innerHTML, /Loading weather/);
  await settle();
  assert.match(widget.innerHTML, />Stale<\/span>/);
  assert.match(widget.innerHTML, /provider could not refresh/);
  assert.match(widget.innerHTML, /Home &lt;North&gt;/);
  assert.match(widget.innerHTML, /<strong>0 \u00b0C<\/strong>/);
  assert.match(widget.innerHTML, /<dt>Wind<\/dt><dd>Unavailable<\/dd>/);
  assert.match(widget.innerHTML, /Low: Unavailable/);
  assert.match(widget.innerHTML, /<time datetime="2026-03-29">/);
  assert.match(widget.innerHTML, /Sunrise: Unavailable/);
  assert.match(widget.innerHTML, /Sunset: Unavailable/);
  assert.match(widget.innerHTML, /href="https:\/\/open-meteo\.com\/">Open-Meteo/);
});

test("renders each solar instant in the location's time zone across a DST change", async (t) => {
  const [day] = weather.forecast;
  const widget = useWidget(t, async () => Response.json({
    ...weather,
    location: { ...weather.location, timeZone: "Europe/London" },
    forecast: [
      { ...day, date: "2026-03-28", sunriseAt: "2026-03-28T05:45:23Z", sunsetAt: "2026-03-28T18:27:06Z" },
      { ...day, sunriseAt: "2026-03-29T05:43:06Z", sunsetAt: "invalid" },
    ],
  }));
  widget.connectedCallback();
  await settle();
  assert.match(widget.innerHTML, /Sunrise: <time datetime="2026-03-28T05:45:23Z">0?5:45/);
  assert.match(widget.innerHTML, /Sunrise: <time datetime="2026-03-29T05:43:06Z">0?6:43/);
  assert.match(widget.innerHTML, /Sunset: <time datetime="2026-03-28T18:27:06Z">(?:0?6|18):27/);
  assert.match(widget.innerHTML, /Sunset: Unavailable/);
  assert.doesNotMatch(widget.innerHTML, /Invalid Date/);
});

test("keeps last retrieved data offline and clears the error after retry", async (t) => {
  let fetchCount = 0;
  const widget = useWidget(t, async () => {
    if (++fetchCount === 2) throw new TypeError("fetch failed");
    return Response.json({ ...weather, current: { ...weather.current, temperature: fetchCount } });
  });
  widget.connectedCallback();
  await settle();
  assert.match(widget.innerHTML, /<strong>1 \u00b0C<\/strong>/);

  navigator.onLine = false;
  t.after(() => { navigator.onLine = true; });
  t.mock.timers.tick(60000);
  await settle();
  assert.match(widget.innerHTML, /Browser is offline/);
  assert.match(widget.innerHTML, /Last retrieved/);
  assert.match(widget.innerHTML, /<strong>1 \u00b0C<\/strong>/);

  navigator.onLine = true;
  widget.handlers.get("click")({ target: { closest: () => true } });
  await settle();
  assert.match(widget.innerHTML, /<strong>3 \u00b0C<\/strong>/);
  assert.doesNotMatch(widget.innerHTML, /Last retrieved|data-widget-retry/);
});

test("renders a settings change as waiting, not as weather for the old location", async (t) => {
  const widget = useWidget(t, async () => Response.json({
    state: "unavailable", reason: "settings_changed",
    location: { displayName: "New location" }, current: null, forecast: [],
  }));
  widget.connectedCallback();
  await settle();
  assert.match(widget.innerHTML, /New location/);
  assert.match(widget.innerHTML, /Waiting for weather for the updated settings/);
  assert.doesNotMatch(widget.innerHTML, /0 \u00b0|Three-day forecast/);
});

test("aborts in-flight reads on disconnect and starts one timer after reconnect", async (t) => {
  const signals = [];
  const widget = useWidget(t, async (_url, { signal }) => {
    signals.push(signal);
    if (signals.length !== 1) return Response.json(weather);
    return new Promise((_resolve, reject) => {
      signal.addEventListener("abort", () => reject(signal.reason), { once: true });
    });
  });
  widget.connectedCallback();
  widget.disconnectedCallback();
  assert.equal(signals[0].aborted, true);
  t.mock.timers.tick(60000);
  assert.equal(signals.length, 1);
  widget.connectedCallback();
  widget.connectedCallback();
  await settle();
  t.mock.timers.tick(60000);
  await settle();
  assert.equal(signals.length, 3);
  assert.doesNotMatch(widget.innerHTML, /request was cancelled|data-widget-retry/);
});
