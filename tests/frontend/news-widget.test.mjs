import assert from "node:assert/strict";
import { test } from "node:test";

class Element {
  constructor(tag) {
    this.tag = tag;
  }

  children = [];
  textContent = "";
  setAttribute() {}
  append(...children) { this.children.push(...children); }
  replaceChildren(...children) { this.children = children; }
  addEventListener() {}

  set innerHTML(_) { assert.fail("News content must not be assigned to innerHTML"); }
}

globalThis.HTMLElement = Element;
globalThis.document = { createElement: (tag) => new Element(tag) };
let NewsWidget;
globalThis.customElements = { define: (_name, widget) => { NewsWidget = widget; } };
await import("../../frontend/components/widgets/news-widget.js");

function descendants(node) {
  return [node, ...node.children.filter((child) => typeof child !== "string").flatMap(descendants)];
}

test("renders stale cached headlines as text and creates links only for HTTPS", () => {
  const widget = new NewsWidget();
  widget.loading = false;
  widget.data = { feeds: [{
    name: "Agency updates",
    state: "stale",
    items: [
      { title: "<img src=x> Notice", url: "javascript:void(0)" },
      { title: "Public notice", url: "https://news.example.org/notice", updatedAt: "2026-12-23T15:00:00Z" },
    ],
    fetchedAt: "2026-12-23T15:01:00Z",
    attribution: "Public information",
    licenseUrl: "https://news.example.org/licence",
  }] };
  widget.render();

  const nodes = descendants(widget);
  assert.ok(nodes.some((node) => node.tag === "span" && node.textContent === "<img src=x> Notice"));
  assert.ok(nodes.some((node) => node.textContent === "Stale"));
  assert.ok(nodes.some((node) => node.textContent === "Last refreshed: "));
  assert.deepEqual(nodes.filter((node) => node.tag === "a").map((node) => node.href), [
    "https://news.example.org/notice", "https://news.example.org/licence",
  ]);
});

test("distinguishes no configured feeds from fresh empty feeds and a failed first refresh", () => {
  const widget = new NewsWidget();
  widget.loading = false;
  widget.data = { feeds: [] };
  widget.render();
  assert.ok(descendants(widget).some((node) => node.textContent === "No news feeds configured."));

  widget.data.feeds = [
    { name: "Empty feed", state: "fresh", items: [] },
    { name: "Unavailable feed", state: "unavailable", items: [], lastError: "timeout" },
  ];
  widget.render();
  const text = descendants(widget).map((node) => node.textContent).join(" ");
  assert.match(text, /No headlines in the cached feed/);
  assert.match(text, /latest feed refresh failed; no cached headlines/);
});
