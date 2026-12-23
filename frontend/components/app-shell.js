import { getRoute, initRouter, navigate } from "../core/router.js";

class AppShell extends HTMLElement {
  constructor() {
    super();
    this._cleanupRouter = null;
  }

  connectedCallback() {
    this.render();
    this._cleanupRouter = initRouter((route) => this.renderRoute(route));
    this.addEventListener("click", this._handleClick);
  }

  disconnectedCallback() {
    if (this._cleanupRouter) this._cleanupRouter();
    this.removeEventListener("click", this._handleClick);
  }

  _handleClick = (event) => {
    const routeLink = event.target.closest("[data-route]");
    if (routeLink) {
      event.preventDefault();
      navigate(routeLink.getAttribute("data-route"));
      this._closeNavigation();
      return;
    }

    if (event.target.closest("[data-nav-toggle]")) {
      this._toggleNavigation();
    }
  };

  _toggleNavigation() {
    const nav = this.querySelector("[data-navigation]");
    const toggle = this.querySelector("[data-nav-toggle]");
    const open = toggle.getAttribute("aria-expanded") !== "true";
    toggle.setAttribute("aria-expanded", String(open));
    nav.hidden = !open;
  }

  _closeNavigation() {
    const nav = this.querySelector("[data-navigation]");
    const toggle = this.querySelector("[data-nav-toggle]");
    if (toggle) toggle.setAttribute("aria-expanded", "false");
    if (nav) nav.hidden = window.matchMedia("(max-width: 720px)").matches;
  }

  render() {
    this.innerHTML = `
      <header class="app-header">
        <button class="nav-toggle" type="button" data-nav-toggle aria-expanded="false" aria-controls="primary-navigation">
          <span class="sr-only">Toggle navigation</span>
          <span aria-hidden="true">Menu</span>
        </button>
        <a class="brand" href="/" data-route="/">HomeHub</a>
        <div class="header-title" data-page-title>Dashboard</div>
      </header>
      <aside class="app-sidebar" data-navigation>
        <nav id="primary-navigation" aria-label="Primary navigation">
          <a href="/" data-route="/">Dashboard</a>
          <a href="/system" data-route="/system">System</a>
          <a href="/settings" data-route="/settings">Settings</a>
        </nav>
      </aside>
      <main class="app-main" id="main-content" tabindex="-1" data-main-content></main>
      <footer class="app-footer">HomeHub <span>v0.1.0</span></footer>
    `;
    const nav = this.querySelector("[data-navigation]");
    nav.hidden = window.matchMedia("(max-width: 720px)").matches;
  }

  renderRoute(route) {
    this.querySelector("[data-page-title]").textContent = route.title;
    document.title = `${route.title} | HomeHub`;
    const main = this.querySelector("[data-main-content]");
    main.innerHTML = `<${route.view}></${route.view}>`;
    this._updateNavigation();
  }

  _updateNavigation() {
    const path = window.location.pathname;
    this.querySelectorAll("nav [data-route]").forEach((link) => {
      const active = link.getAttribute("data-route") === path;
      link.classList.toggle("is-active", active);
      if (active) link.setAttribute("aria-current", "page");
      else link.removeAttribute("aria-current");
    });
  }
}

customElements.define("app-shell", AppShell);
