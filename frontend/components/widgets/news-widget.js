import { BaseWidget } from "../base-widget.js";
import { NewsService } from "../../services/news-service.js";

const POLL_INTERVAL_MS = 120000;

function element(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
}

function linkOrText(label, url) {
  if (typeof url === "string") {
    try {
      const link = new URL(url);
      if (link.protocol === "https:" && !link.username && !link.password) {
        const anchor = element("a", label);
        anchor.href = link.href;
        anchor.rel = "noreferrer";
        return anchor;
      }
    } catch (error) {
      if (!(error instanceof TypeError)) throw error;
    }
  }
  return element("span", label);
}

function timestamp(value) {
  const date = new Date(value);
  const time = element("time", date.toLocaleString());
  time.dateTime = value;
  return time;
}

class NewsWidget extends BaseWidget {
  constructor() {
    super();
    this.service = new NewsService();
  }

  _onConnected() {
    this.startPolling(() => this.refresh(), POLL_INTERVAL_MS);
    this.refresh();
  }

  refresh() {
    return this.refreshCachedData((signal) => this.service.getNews({ signal }));
  }

  render() {
    const section = element("section", undefined, "widget news-widget");
    const heading = element("div", undefined, "widget-heading");
    const title = element("h2", "News");
    title.id = "news-widget-title";
    section.setAttribute("aria-labelledby", title.id);
    heading.append(title);
    section.append(heading);

    if (this.loading) {
      const status = element("p", "Loading headlines...");
      status.setAttribute("role", "status");
      section.append(status);
    }
    if (this.error) {
      const hasItems = this.data?.feeds.some((feed) => feed.items.length > 0);
      const error = element("p", `Unable to load cached news: ${this.error.message}${
        hasItems ? " Showing the last retrieved headlines." : ""
      }`, "inline-error");
      error.setAttribute("role", "alert");
      const retry = element("button", "Retry", "retry-button");
      retry.type = "button";
      retry.addEventListener("click", () => this.refresh());
      section.append(error, retry);
    }
    if (this.data) {
      if (this.data.feeds.length === 0) section.append(element("p", "No news feeds configured."));
      for (const feed of this.data.feeds) section.append(this._renderFeed(feed));
    }
    this.replaceChildren(section);
  }

  _renderFeed(feed) {
    const section = element("section", undefined, "news-feed");
    const heading = element("div", undefined, "widget-heading");
    heading.append(element("h3", feed.name));
    if (feed.state === "stale") {
      heading.append(element("span", "Stale", "status-label status-label--stale"));
    }
    section.append(heading);
    if (feed.state === "unavailable") {
      section.append(element("p", feed.lastError
        ? "The latest feed refresh failed; no cached headlines are available."
        : "Waiting for the first news update."));
    } else if (feed.items.length === 0) {
      section.append(element("p", "No headlines in the cached feed."));
    } else {
      const list = element("ul", undefined, "news-headlines");
      for (const item of feed.items) {
        const row = element("li");
        row.append(linkOrText(item.title, item.url));
        if (item.publishedAt || item.updatedAt) {
          const date = element("span", item.publishedAt ? "Published: " : "Updated: ", "widget-updated");
          date.append(timestamp(item.publishedAt ?? item.updatedAt));
          row.append(date);
        }
        list.append(row);
      }
      section.append(list);
    }
    if (feed.fetchedAt) {
      const updated = element("p", "Last refreshed: ", "widget-updated");
      updated.append(timestamp(feed.fetchedAt));
      section.append(updated);
    }
    if (feed.attribution || feed.licenseUrl) {
      const credit = element("p", feed.attribution ?? "", "widget-updated");
      if (feed.licenseUrl) {
        if (feed.attribution) credit.append(" ");
        credit.append(linkOrText("Licence", feed.licenseUrl));
      }
      section.append(credit);
    }
    return section;
  }
}

customElements.define("news-widget", NewsWidget);
