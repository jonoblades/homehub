import assert from "node:assert/strict";
import { test } from "node:test";

globalThis.HTMLElement = class {
  attributes = new Map();
  elements = new Map();

  getAttribute(name) {
    return this.attributes.get(name) ?? null;
  }

  setAttribute(name, value) {
    const previous = this.getAttribute(name);
    if (value === null) this.attributes.delete(name);
    else this.attributes.set(name, value);
    if (this.constructor.observedAttributes.includes(name)) {
      this.attributeChangedCallback(name, previous, value);
    }
  }

  querySelector(selector) {
    if (!this.elements.has(selector)) this.elements.set(selector, { textContent: "" });
    return this.elements.get(selector);
  }
};

Object.defineProperty(globalThis, "navigator", {
  configurable: true,
  get: () => ({ language: "en-GB" }),
});
globalThis.window = globalThis;
const elements = new Map();
globalThis.customElements = { define: (name, element) => elements.set(name, element) };
await import("../../frontend/components/widgets/clock-widget.js");
const ClockWidget = elements.get("clock-widget");

function useClock(t, instant) {
  t.mock.timers.enable({ apis: ["Date", "setInterval"], now: new Date(instant) });
  const widget = new ClockWidget();
  t.after(() => widget.disconnectedCallback());
  return widget;
}

test("updates from browser time without fetching, and runs only one timer after reconnecting", (t) => {
  const widget = useClock(t, "2026-01-15T12:34:56Z");
  const fetch = t.mock.method(globalThis, "fetch", () => assert.fail("Unexpected clock request"));
  widget.connectedCallback();
  const time = widget.querySelector("time");
  assert.equal(time.dateTime, "2026-01-15T12:34:56.000Z");
  const update = t.mock.method(widget, "_updateClock");
  widget.connectedCallback();
  t.mock.timers.tick(1000);
  assert.equal(update.mock.callCount(), 1);
  assert.equal(time.dateTime, "2026-01-15T12:34:57.000Z");

  widget.disconnectedCallback();
  t.mock.timers.tick(3000);
  assert.equal(update.mock.callCount(), 1);
  widget.connectedCallback();
  assert.equal(widget.querySelector("time").dateTime, "2026-01-15T12:35:00.000Z");
  t.mock.timers.tick(1000);
  assert.equal(update.mock.callCount(), 3);
  assert.equal(fetch.mock.callCount(), 0);
});

for (const [season, instant, before, after] of [
  ["spring", "2026-03-29T00:59:59Z", "00:59:59 GMT", "02:00:00 BST"],
  ["autumn", "2026-10-25T00:59:59Z", "01:59:59 BST", "01:00:00 GMT"],
]) {
  test(`follows the London ${season} daylight-saving transition`, (t) => {
    const widget = useClock(t, instant);
    widget.connectedCallback();
    const time = widget.querySelector(".clock-time");
    assert.equal(time.textContent, before);
    t.mock.timers.tick(1000);
    assert.equal(time.textContent, after);
  });
}

test("formats the calendar day and time in the selected zone and browser locale", (t) => {
  const widget = useClock(t, "2026-07-01T23:05:00Z");
  widget.connectedCallback();
  const date = widget.querySelector(".clock-date");
  assert.equal(date.textContent, "Thursday, 2 July 2026");

  t.mock.getter(globalThis, "navigator", () => ({ language: "fr-FR" }));
  widget.setAttribute("time-zone", "Asia/Tokyo");
  assert.equal(date.textContent, "jeudi 2 juillet 2026");
  assert.match(widget.querySelector(".clock-time").textContent, /^08:05:00/);
});

test("shows an explicit error for an invalid zone and recovers when the setting is removed", (t) => {
  const widget = useClock(t, "2026-01-15T12:34:56Z");
  widget.setAttribute("time-zone", "Invalid/Zone");
  widget.connectedCallback();
  const time = widget.querySelector("time");
  const message = widget.querySelector(".inline-error");
  assert.equal(time.hidden, true);
  assert.match(message.textContent, /unsupported time zone/);

  widget.setAttribute("time-zone", null);
  assert.equal(time.hidden, false);
  assert.equal(message.textContent, "");
  assert.equal(time.dateTime, "2026-01-15T12:34:56.000Z");
});
