import json
from datetime import datetime, timedelta, timezone

import pytest

from app import create_app
from app.monitor.provider_refresh import ProviderRefresher
from app.providers.external import ProviderError
from app.providers.rss import FeedConfigError, RssProvider, load_news_feeds
from app.storage.database import Database
from app.storage.provider_cache_repository import ProviderCacheRepository


_FEEDS = [
    {"name": "Local notices", "url": "https://news.example.org/feed",
     "attribution": "Example public information", "licenseUrl": "https://news.example.org/licence"},
    {"name": "Other notices", "url": "http://other.example.org/rss"},
]
_RSS = b"""<rss version="2.0"><channel>
    <item><title>Winter  travel</title><link>https://news.example.org/travel#top</link>
          <pubDate>Wed, 23 Dec 2026 16:00:00 +0100</pubDate></item>
    <item><title>Winter travel</title><link>https://news.example.org/duplicate</link></item>
    <item><title>Road notice</title><link>https://news.example.org/travel#other</link></item>
    <item><title><![CDATA[<img src=x> Road update]]></title><link>javascript:void(0)</link>
          <pubDate>unknown</pubDate></item>
    <item><title>No secure link</title><link>http://news.example.org/event</link></item>
</channel></rss>"""


@pytest.fixture
def provider():
    return RssProvider(load_news_feeds(json.dumps(_FEEDS))[0])


def test_rss_normalises_dates_and_deduplicates_titles_and_article_urls(provider):
    items = provider.normalise(_RSS)["items"]
    assert items == [
        {"title": "Winter travel", "url": "https://news.example.org/travel",
         "publishedAt": "2026-12-23T15:00:00Z", "updatedAt": None},
        {"title": "<img src=x> Road update", "url": None, "publishedAt": None, "updatedAt": None},
        {"title": "No secure link", "url": None, "publishedAt": None, "updatedAt": None},
    ]


def test_atom_supports_alternate_relative_links_and_does_not_invent_publication_dates(provider):
    items = provider.normalise(b"""
        <feed xmlns="http://www.w3.org/2005/Atom" xml:base="/notices/">
          <entry xml:base="2026/">
            <title>New notice</title><link rel="self" href="entry.atom" />
            <link rel="alternate" href="entry" />
            <updated>2026-12-23T15:00:00Z</updated>
          </entry>
          <entry><title>Earlier notice</title><link href="//news.example.org/earlier" />
            <published>2026-12-22T13:00:00-03:00</published>
          </entry>
        </feed>""")["items"]
    assert items == [
        {"title": "New notice", "url": "https://news.example.org/notices/2026/entry",
         "publishedAt": None, "updatedAt": "2026-12-23T15:00:00Z"},
        {"title": "Earlier notice", "url": "https://news.example.org/earlier",
         "publishedAt": "2026-12-22T16:00:00Z", "updatedAt": None},
    ]


def test_rss1_accepts_dublin_core_publication_dates(provider):
    item, = provider.normalise(b"""
        <rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"
                 xmlns="http://purl.org/rss/1.0/" xmlns:dc="http://purl.org/dc/elements/1.1/">
          <channel/><item><title>Notice</title><dc:date>2026-12-23T15:00:00Z</dc:date></item>
        </rdf:RDF>""")["items"]
    assert item["publishedAt"] == "2026-12-23T15:00:00Z"


@pytest.mark.parametrize(("body", "error"), [
    (b"<rss><channel>", "invalid_xml"),
    (b"<html/>", "invalid_feed"),
    (b"<rss><channel><item/></channel></rss>", "invalid_feed"),
    ('<?xml version="1.0"?><!DOCTYPE rss><rss><channel/></rss>'.encode("utf-16"), "unsafe_xml"),
])
def test_broken_or_unsupported_xml_is_a_provider_failure(provider, body, error):
    with pytest.raises(ProviderError, match=f"^{error}$"):
        provider.normalise(body)


def test_empty_feed_and_bounded_headlines(provider):
    assert provider.normalise(b"<rss><channel/></rss>") == {"items": []}
    entries = "".join(f"<item><title>Headline {index}</title></item>" for index in range(12))
    result = provider.normalise(f"<rss><channel>{entries}</channel></rss>".encode())
    assert [item["title"] for item in result["items"]] == [f"Headline {index}" for index in range(8)]


@pytest.mark.parametrize("config", [
    [{"name": "Feed", "url": "https://name:password@news.example.org/rss"}],
    [{"name": "Feed", "url": "http://127.0.0.1/rss"}],
    [{"name": "Feed", "url": "https://router.local/rss"}],
    [{"name": "Feed", "url": "https://news.example.org:8443/rss"}],
    [_FEEDS[0], {**_FEEDS[0], "url": "https://NEWS.example.org:443/feed#feed"}],
    _FEEDS * 2,
])
def test_feed_config_rejects_bad_destinations_duplicates_and_excess_feeds(config):
    with pytest.raises(FeedConfigError, match="HOMEHUB_NEWS_FEEDS"):
        load_news_feeds(json.dumps(config))


def test_news_endpoint_reads_independent_snapshots_and_preserves_last_good_feed(
    tmp_path, monkeypatch, provider
):
    monkeypatch.setenv("HOMEHUB_NEWS_FEEDS", json.dumps(_FEEDS))
    database = Database(tmp_path / "homehub.sqlite3")
    client = create_app(database=database).test_client()
    repository = ProviderCacheRepository(database)
    now = datetime.now(timezone.utc) - timedelta(minutes=31)
    refresher = ProviderRefresher(repository, clock=lambda: now)
    calls = []

    def upstream(url, *, policy):
        assert policy.public_only
        calls.append(url)
        if len(calls) > 1:
            return b"<rss broken"
        return _RSS

    monkeypatch.setattr("app.monitor.provider_refresh.fetch_http", upstream)
    first = client.get("/api/news").get_json()["feeds"]
    assert [feed["state"] for feed in first] == ["unavailable", "unavailable"]
    assert not calls
    assert refresher.refresh_if_due(provider)

    now += timedelta(minutes=31)
    assert refresher.refresh_if_due(provider)
    response = client.get("/api/news")
    assert response.status_code == 200
    feed, waiting = response.get_json()["feeds"]
    assert (feed["state"], feed["lastError"]) == ("stale", "invalid_xml")
    assert feed["items"] == provider.normalise(_RSS)["items"]
    assert feed["fetchedAt"] < feed["lastAttemptAt"]
    assert feed["name"] == _FEEDS[0]["name"]
    assert feed["licenseUrl"] == _FEEDS[0]["licenseUrl"]
    assert waiting["state"] == "unavailable" and waiting["items"] == []
    assert calls == [provider.feed.url, provider.feed.url]


def test_news_endpoint_returns_empty_list_when_unconfigured(tmp_path, monkeypatch):
    monkeypatch.delenv("HOMEHUB_NEWS_FEEDS", raising=False)
    client = create_app(database=Database(tmp_path / "homehub.sqlite3")).test_client()
    assert client.get("/api/news").get_json() == {"feeds": []}
