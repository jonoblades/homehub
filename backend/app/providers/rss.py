import ipaddress
import json
import os
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import datetime
from email.utils import parsedate_to_datetime
from hashlib import sha256
from urllib.parse import urljoin, urlsplit, urlunsplit

from app.providers.external import RSS_REFRESH_POLICY, ProviderError
from app.storage.database import utc_timestamp


_ATOM = "{http://www.w3.org/2005/Atom}"
_RSS1 = "{http://purl.org/rss/1.0/}"
_RDF = "{http://www.w3.org/1999/02/22-rdf-syntax-ns#}RDF"
_DC_DATE = "{http://purl.org/dc/elements/1.1/}date"
_XML_BASE = "{http://www.w3.org/XML/1998/namespace}base"
_DNS_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
_MAX_FEEDS = 3
_MAX_ITEMS = 8
_MAX_TITLE = 200


class FeedConfigError(ValueError):
    pass


@dataclass(frozen=True)
class NewsFeed:
    name: str
    url: str
    attribution: str | None = None
    license_url: str | None = None

    @property
    def cache_key(self):
        return sha256(self.url.encode("ascii")).hexdigest()


def load_news_feeds(raw=None):
    if raw is None:
        raw = os.environ.get("HOMEHUB_NEWS_FEEDS", "[]")
    if len(raw) > 8192:
        raise FeedConfigError("HOMEHUB_NEWS_FEEDS must not exceed 8192 characters")
    try:
        entries = json.loads(raw)
    except (ValueError, RecursionError) as error:
        raise FeedConfigError("HOMEHUB_NEWS_FEEDS must be valid JSON") from error
    if not isinstance(entries, list) or len(entries) > _MAX_FEEDS:
        raise FeedConfigError(f"HOMEHUB_NEWS_FEEDS must be a JSON array of at most {_MAX_FEEDS} feeds")

    feeds = []
    seen = set()
    for index, entry in enumerate(entries, start=1):
        prefix = f"HOMEHUB_NEWS_FEEDS entry {index}"
        if not isinstance(entry, dict) or entry.keys() - {"name", "url", "attribution", "licenseUrl"}:
            raise FeedConfigError(f"{prefix} has invalid fields")
        name = _config_text(entry.get("name"), 100)
        url = _web_url(entry.get("url"), schemes=("http", "https"))
        if name is None or url is None:
            raise FeedConfigError(f"{prefix} requires a name and a public HTTP(S) feed URL")
        if url in seen:
            raise FeedConfigError(f"{prefix} duplicates a feed URL")

        attribution = _config_text(entry.get("attribution"), 300)
        license_url = _web_url(entry.get("licenseUrl"))
        if ("attribution" in entry and attribution is None) or ("licenseUrl" in entry and license_url is None):
            raise FeedConfigError(f"{prefix} has invalid attribution or HTTPS licence URL")
        feeds.append(NewsFeed(name, url, attribution, license_url))
        seen.add(url)
    return tuple(feeds)


def _config_text(value, limit):
    if not isinstance(value, str):
        return None
    value = value.strip()
    return value if value and len(value) <= limit and value.isprintable() else None


def _web_url(value, *, schemes=("https",), base=None):
    if (
        not isinstance(value, str) or not value or len(value) > 2048 or not value.isascii()
        or "\\" in value or any(char.isspace() or not char.isprintable() for char in value)
    ):
        return None
    try:
        if base:
            value = urljoin(base, value)
        parsed = urlsplit(value)
        host, port = parsed.hostname, parsed.port
    except ValueError:
        return None
    if (
        parsed.scheme not in schemes or not host or parsed.username is not None
        or port not in (None, 443 if parsed.scheme == "https" else 80)
        or len(host) > 253 or "." not in host or host.endswith((".localhost", ".local", ".internal"))
        or not all(_DNS_LABEL.fullmatch(label) for label in host.split("."))
    ):
        return None
    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        return None
    result = urlunsplit((parsed.scheme, host, parsed.path or "/", parsed.query, ""))
    return result if len(result) <= 2048 else None


class _NoDoctype(ET.TreeBuilder):
    def doctype(self, name, pubid, system):
        raise ProviderError("unsafe_xml")


class RssProvider:
    provider_id = "rss"
    policy = RSS_REFRESH_POLICY

    def __init__(self, feed: NewsFeed):
        self.feed = feed
        self.cache_key = feed.cache_key

    def fetch(self, fetch_http):
        return fetch_http(self.feed.url)

    def normalise(self, response: bytes) -> dict:
        try:
            root = ET.fromstring(response, parser=ET.XMLParser(target=_NoDoctype()))
        except (ET.ParseError, LookupError, ValueError) as error:
            raise ProviderError("invalid_xml") from error
        if root.tag == f"{_ATOM}feed":
            entries, namespace = root.iterfind(f"{_ATOM}entry"), _ATOM
        elif root.tag == "rss" and root.find("channel") is not None:
            entries, namespace = root.iterfind("channel/item"), ""
        elif root.tag == _RDF and root.find(f"{_RSS1}channel") is not None:
            entries, namespace = root.iterfind(f"{_RSS1}item"), _RSS1
        else:
            raise ProviderError("invalid_feed")

        base = _web_url(root.get(_XML_BASE), schemes=("http", "https"), base=self.feed.url) or self.feed.url
        items = []
        seen_links, seen_titles = set(), set()
        had_entries = False
        for entry in entries:
            had_entries = True
            title_node = entry.find(f"{namespace}title")
            title = " ".join("".join(title_node.itertext()).split())[:_MAX_TITLE] if title_node is not None else ""
            if not title or title.casefold() in seen_titles:
                continue
            entry_base = _web_url(entry.get(_XML_BASE), schemes=("http", "https"), base=base) or base
            if namespace == _ATOM:
                url = _atom_link(entry, entry_base)
                published = _date(entry.findtext(f"{_ATOM}published"))
                updated = _date(entry.findtext(f"{_ATOM}updated"))
            else:
                url = _web_url(entry.findtext(f"{namespace}link", "").strip(), base=entry_base)
                published = _date(entry.findtext("pubDate") or entry.findtext(_DC_DATE))
                updated = None
            if url is not None and url in seen_links:
                continue
            seen_titles.add(title.casefold())
            if url is not None:
                seen_links.add(url)
            items.append({"title": title, "url": url, "publishedAt": published, "updatedAt": updated})
            if len(items) == _MAX_ITEMS:
                break
        if had_entries and not items:
            raise ProviderError("invalid_feed")
        return {"items": items}


def _atom_link(entry, base):
    for link in entry.iterfind(f"{_ATOM}link"):
        if link.get("rel", "alternate") != "alternate":
            continue
        link_base = _web_url(link.get(_XML_BASE), schemes=("http", "https"), base=base) or base
        url = _web_url(link.get("href"), base=link_base)
        if url is not None:
            return url
    return None


def _date(value):
    if not value:
        return None
    value = value.strip()
    try:
        try:
            instant = datetime.fromisoformat(f"{value[:-1]}+00:00" if value.endswith("Z") else value)
        except ValueError:
            instant = parsedate_to_datetime(value)
        return utc_timestamp(instant)
    except (TypeError, ValueError, OverflowError):
        return None
