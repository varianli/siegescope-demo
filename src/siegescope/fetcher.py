from __future__ import annotations

import html
import json
import re
import time
from datetime import UTC, datetime
from typing import ClassVar
from urllib.parse import parse_qs, urlparse

import httpx
from bs4 import BeautifulSoup

from siegescope.models import SourceDocument, SourceRole


class FetchError(RuntimeError):
    """Raised when an official source cannot be fetched safely."""


class OfficialSourceFetcher:
    ALLOWED_SOURCE_PATHS: ClassVar[dict[str, tuple[str, ...]]] = {
        "www.ubisoft.com": (
            "/en-us/game/rainbow-six/siege/news-updates",
            "/en-gb/game/rainbow-six/siege/news-updates",
            "/ar-ae/game/rainbow-six/siege/news-updates",
        ),
        "pubg.com": ("/en/news/",),
        "www.pubg.com": ("/en/news/",),
        "steamcommunity.com": (
            "/ogg/1144200/announcements/detail/",
            "/app/1144200/announcements/",
        ),
        "www.counter-strike.net": ("/news/updates", "/newsentry/"),
        "www.ea.com": ("/games/apex-legends/apex-legends/news/",),
        "playvalorant.com": ("/en-us/news/game-updates/",),
        "deltaforce.garena.com": ("/en/news/announcement/",),
        "api.steampowered.com": ("/ISteamNews/GetNewsForApp/v2/",),
    }

    def __init__(
        self,
        client: httpx.Client | None = None,
        *,
        timeout_seconds: float = 20.0,
        max_bytes: int = 2_000_000,
        max_content_chars: int = 120_000,
        max_attempts: int = 3,
        retry_delay_seconds: float = 0.5,
    ) -> None:
        self._client = client or httpx.Client(
            timeout=httpx.Timeout(timeout_seconds),
            follow_redirects=False,
            headers={"User-Agent": "SiegeScope-Agent/0.1 (+official-source intelligence)"},
        )
        self.max_bytes = max_bytes
        self.max_content_chars = max_content_chars
        self.max_attempts = max(1, min(max_attempts, 3))
        self.retry_delay_seconds = max(0.0, retry_delay_seconds)

    def fetch(
        self,
        *,
        source_id: str,
        role: SourceRole,
        url: str,
        retrieved_at: datetime | None = None,
        update_limit: int = 5,
    ) -> SourceDocument:
        self._validate_url(url)
        raw_html, content_type = self._download(url)

        if "application/json" in content_type:
            title, content = self._extract_steam_news(
                raw_html,
                update_limit=update_limit,
            )
        else:
            title, content = self._extract_article(raw_html)
        return SourceDocument(
            source_id=source_id,
            role=role,
            url=url,
            title=title,
            retrieved_at=retrieved_at or datetime.now(UTC),
            content=content[: self.max_content_chars],
        )

    def _download(self, url: str) -> tuple[bytes, str]:
        last_error: httpx.HTTPError | None = None
        for attempt in range(1, self.max_attempts + 1):
            try:
                with self._client.stream("GET", url) as response:
                    response.raise_for_status()
                    content_type = response.headers.get("content-type", "")
                    declared_size = int(response.headers.get("content-length", "0"))
                    if declared_size > self.max_bytes:
                        raise FetchError("官方页面超过允许的体积上限")
                    chunks: list[bytes] = []
                    received = 0
                    for chunk in response.iter_bytes():
                        received += len(chunk)
                        if received > self.max_bytes:
                            raise FetchError("官方页面超过允许的体积上限")
                        chunks.append(chunk)
                    return b"".join(chunks), content_type
            except FetchError:
                raise
            except ValueError as exc:
                raise FetchError("官方页面响应头格式无效") from exc
            except httpx.HTTPError as exc:
                last_error = exc
                if not self._is_retryable(exc) or attempt >= self.max_attempts:
                    break
                time.sleep(self.retry_delay_seconds * attempt)
        raise FetchError("官方页面抓取失败，请检查网络后重试") from last_error

    @staticmethod
    def _is_retryable(error: httpx.HTTPError) -> bool:
        if isinstance(error, httpx.HTTPStatusError):
            return error.response.status_code == 429 or error.response.status_code >= 500
        return isinstance(error, httpx.TransportError)

    def _validate_url(self, url: str) -> None:
        parsed = urlparse(url)
        allowed_paths = self.ALLOWED_SOURCE_PATHS.get(parsed.hostname or "", ())
        if (
            parsed.scheme != "https"
            or not allowed_paths
            or not any(
                parsed.path == prefix.rstrip("/")
                or parsed.path.startswith(f"{prefix.rstrip('/')}/")
                for prefix in allowed_paths
            )
            or parsed.username
            or parsed.password
            or parsed.port not in (None, 443)
        ):
            raise FetchError("该地址不在白名单中，仅支持已配置的官方更新页")
        if parsed.hostname == "api.steampowered.com":
            query = parse_qs(parsed.query, keep_blank_values=True)
            allowed_query = {"appid", "count", "maxlength", "format"}
            try:
                app_id = int(query.get("appid", [""])[0])
                count = int(query.get("count", [""])[0])
            except ValueError as exc:
                raise FetchError("该地址不在白名单中，仅支持已配置的官方更新页") from exc
            if (
                set(query) - allowed_query
                or app_id not in {730, 1144200}
                or not 5 <= count <= 50
                or query.get("format", [""])[0] != "json"
            ):
                raise FetchError("该地址不在白名单中，仅支持已配置的官方更新页")

    @staticmethod
    def _extract_article(raw_html: bytes) -> tuple[str, str]:
        soup = BeautifulSoup(raw_html, "html.parser")
        for unwanted in soup.select(
            "nav, header, footer, aside, script, style, noscript, svg, form"
        ):
            unwanted.decompose()
        articles = soup.find_all("article")
        article = max(
            articles,
            key=lambda item: len(item.get_text(" ", strip=True)),
            default=None,
        )
        article = (
            article
            or soup.find("main")
            or soup.select_one(".updatesDetail__article")
            or soup.select_one(".news-info__content")
        )
        if article is None:
            raise FetchError("官方页面中未找到正文")
        title_node = article.find("h1") or soup.find("title")
        title = title_node.get_text(" ", strip=True) if title_node else "Official Update"
        lines = [
            " ".join(line.split())
            for line in article.get_text("\n", strip=True).splitlines()
            if line.strip()
        ]
        content = "\n".join(lines)
        if len(content) < 40:
            raise FetchError("官方页面正文为空或过短")
        return title[:300], content

    @staticmethod
    def _extract_steam_news(
        raw_json: bytes,
        *,
        update_limit: int = 5,
    ) -> tuple[str, str]:
        try:
            payload = json.loads(raw_json)
            app_news = payload["appnews"]
            app_id = int(app_news["appid"])
            items = app_news["newsitems"]
        except (json.JSONDecodeError, KeyError, TypeError, ValueError) as exc:
            raise FetchError("官方更新接口返回格式无效") from exc
        if app_id == 730:
            relevant = [item for item in items if item.get("title") == "Counter-Strike 2 Update"]
            title = f"Counter-Strike 2 · Recent {update_limit} Official Updates"
        elif app_id == 1144200:
            relevant = [
                item
                for item in items
                if re.search(
                    r"changelog|patch|hotfix",
                    str(item.get("title", "")),
                    re.IGNORECASE,
                )
            ]
            title = f"Ready or Not · Recent {update_limit} Official Updates"
        else:
            raise FetchError("官方更新接口中的游戏不在白名单")
        sections: list[str] = []
        for item in relevant[:update_limit]:
            body = BeautifulSoup(
                html.unescape(str(item.get("contents", ""))),
                "html.parser",
            ).get_text(" ", strip=True)
            body = re.sub(r"\[/?[^\]]+\]", " ", body)
            body = " ".join(body.split())
            published = datetime.fromtimestamp(int(item["date"]), UTC).date().isoformat()
            sections.append(f"## {published} · {item['title']}\n{body}")
        content = "\n\n".join(sections)
        if len(sections) != update_limit or len(content) < 40 * update_limit:
            raise FetchError(
                f"官方更新接口只找到 {len(sections)} 次有效更新，"
                f"不足请求的 {update_limit} 次"
            )
        return title, content
