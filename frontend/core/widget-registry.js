class WidgetRegistry {
  constructor() {
    this._widgets = new Map();
  }

  register(definition) {
    if (!definition || !definition.type || !definition.element) {
      throw new TypeError("Widget definitions require type and element");
    }
    if (this._widgets.has(definition.type)) {
      throw new Error(`Widget type "${definition.type}" is already registered`);
    }
    this._widgets.set(definition.type, Object.freeze({ ...definition }));
  }

  get(type) {
    return this._widgets.get(type) || null;
  }

  list() {
    return Array.from(this._widgets.values());
  }
}

export const widgetRegistry = new WidgetRegistry();

widgetRegistry.register({
  type: "clock",
  element: "clock-widget",
  title: "Date and Time",
  defaultSize: "medium",
});

widgetRegistry.register({
  type: "weather",
  element: "weather-widget",
  title: "Weather",
  defaultSize: "medium",
});

widgetRegistry.register({
  type: "system",
  element: "system-widget",
  title: "System Status",
  defaultSize: "medium",
});

widgetRegistry.register({
  type: "internet-status",
  element: "internet-status-widget",
  title: "Internet Status",
  defaultSize: "medium",
});

widgetRegistry.register({
  type: "network-devices",
  element: "network-devices-widget",
  title: "Network Devices",
  defaultSize: "large",
});

widgetRegistry.register({
  type: "news",
  element: "news-widget",
  title: "News",
  defaultSize: "medium",
});
