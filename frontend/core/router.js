const ROUTES = {
  "/": { title: "Dashboard", view: "dashboard-view" },
  "/system": { title: "System", view: "system-view" },
  "/settings": { title: "Settings", view: "settings-view" },
};

export function getRoute(path = window.location.pathname) {
  return ROUTES[path] || {
    title: "Page not found",
    view: "not-found-view",
  };
}

export function navigate(path) {
  if (window.location.pathname !== path) {
    window.history.pushState({}, "", path);
  }
  window.dispatchEvent(new PopStateEvent("popstate"));
}

export function initRouter(onChange) {
  const handleLocation = () => onChange(getRoute());
  window.addEventListener("popstate", handleLocation);
  handleLocation();
  return () => window.removeEventListener("popstate", handleLocation);
}
