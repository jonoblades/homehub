import { widgetRegistry } from "../core/widget-registry.js";

class DashboardView extends HTMLElement {
  connectedCallback() {
    const definitions = [
      { type: "clock" },
      { type: "weather" },
      { type: "system" },
      { type: "internet-status" },
      { type: "network-devices" },
      { type: "news" },
    ];
    if (definitions.length === 0) {
      this.innerHTML = '<section class="empty-state"><h1>Dashboard</h1><p>No widgets are configured.</p></section>';
      return;
    }

    const widgets = definitions.map((item) => {
      const definition = widgetRegistry.get(item.type);
      if (!definition) return '<p class="widget-state widget-state--error">Unknown widget type.</p>';
      return `<article class="widget-card"><${definition.element}></${definition.element}></article>`;
    }).join("");

    this.innerHTML = `<section class="view">
      <h1>Dashboard</h1>
      <div class="widget-grid widget-grid--masonry">${widgets}</div>
    </section>`;
  }
}

class SystemView extends HTMLElement {
  connectedCallback() {
    this.innerHTML = `<section class="view">
      <h1>System</h1>
      <div class="widget-grid widget-grid--single">
        <article class="widget-card"><system-widget></system-widget></article>
      </div>
    </section>`;
  }
}

class SettingsView extends HTMLElement {
  connectedCallback() {
    this.innerHTML = `
      <network-device-manager></network-device-manager>
      <weather-settings-form></weather-settings-form>
    `;
  }
}

class NotFoundView extends HTMLElement {
  connectedCallback() {
    this.innerHTML = '<section class="view"><h1>Page not found</h1><p>The requested page does not exist.</p></section>';
  }
}

customElements.define("dashboard-view", DashboardView);
customElements.define("system-view", SystemView);
customElements.define("settings-view", SettingsView);
customElements.define("not-found-view", NotFoundView);
