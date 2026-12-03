"""ページ取得部分。解析は parser.py に任せ、ここでは HTML を持ってくるだけ。

- PlaywrightFetcher (既定): Chromium でページを開き、描画後の HTML を返す。
  Cookie を持たない最初のアクセスはサイト側で /session/destroy に飛ばされ、
  そこから JavaScript で元のページに戻る仕組みなので、ブラウザを使うのが確実。
- HttpFetcher (--engine http): requests で取得する。上記のセッション初期化を
  JavaScript なしで通過できるかは未確認。通過できなければその旨を出して止まる。
- OfflineFetcher (--offline-fixtures): tests/fixtures の HTML を返す(動作確認用)。

回避目的の処理(UA のローテーション、プロキシ、CAPTCHA 突破)は入れていない。
"""
from __future__ import annotations

import os
import json
import time
from dataclasses import dataclass
from pathlib import Path

import parser as P

HONEST_UA = "rikunabi-next-collector/1.0 (personal research script; python-requests)"
STOP_STATUSES = (403, 429)


class StopCrawl(Exception):
    """これ以上続けるべきでない状態(403/429/検知画面など)。"""


class TransientError(Exception):
    """再試行してよい失敗(タイムアウト、5xx など)。"""


class NotFound(Exception):
    pass


@dataclass
class FetchResult:
    url: str          # 最終URL
    status: int
    html: str


class BaseFetcher:
    name = "base"

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def close(self):
        pass

    def fetch(self, url: str) -> FetchResult:
        raise NotImplementedError

    @staticmethod
    def _check_status(url: str, status: int, html: str = ""):
        if status >= 500 and "メンテナンス中" in (html or ""):
            raise StopCrawl(
                f"HTTP {status}: サイトが「メンテナンス中」の画面を返しました: {url} "
                "(本当のメンテナンスのほか、海外のサーバーやクラウドからのアクセスでもこの画面になることがあります)"
            )
        if status in STOP_STATUSES:
            raise StopCrawl(f"HTTP {status} を受け取りました: {url}")
        if status == 404 or status == 410:
            raise NotFound(f"HTTP {status}: {url}")
        if status >= 500:
            raise TransientError(f"HTTP {status}: {url}")


class PlaywrightFetcher(BaseFetcher):
    name = "playwright"

    def __init__(self, headed: bool = False, timeout_ms: int = 60000):
        from playwright.sync_api import sync_playwright  # 遅延 import

        self._pw = sync_playwright().start()
        # 環境変数 CHROMIUM_PATH があれば、そのブラウザ本体を使う(Playwright 本体とブラウザの版が合わない環境向け)
        exe = os.environ.get("CHROMIUM_PATH") or None
        self._browser = self._pw.chromium.launch(headless=not headed, executable_path=exe)
        # UA は Playwright 既定のまま(偽装しない)
        self._ctx = self._browser.new_context(locale="ja-JP")
        # 画像・フォント・動画は読まない(負荷を下げるため)
        self._ctx.route(
            "**/*",
            lambda route: route.abort()
            if route.request.resource_type in ("image", "media", "font")
            else route.continue_(),
        )
        self._page = self._ctx.new_page()
        self._timeout = timeout_ms

    def close(self):
        for obj in (getattr(self, "_ctx", None), getattr(self, "_browser", None)):
            try:
                obj and obj.close()
            except Exception:
                pass
        try:
            self._pw.stop()
        except Exception:
            pass

    def fetch(self, url: str) -> FetchResult:
        from playwright.sync_api import Error as PwError, TimeoutError as PwTimeout

        try:
            resp = self._page.goto(url, wait_until="domcontentloaded", timeout=self._timeout)
            status = resp.status if resp else 0
            self._check_status(url, status, self._page.content() if status >= 500 else "")
            if "/session/" in self._page.url:
                # セッション初期化ページ。サイトの JS が元ページへ戻すのを待つ。
                try:
                    self._page.wait_for_url(lambda u: "/session/" not in u, timeout=30000)
                except PwTimeout:
                    pass
                time.sleep(1.0)
                resp = self._page.goto(url, wait_until="domcontentloaded", timeout=self._timeout)
                status = resp.status if resp else 0
                self._check_status(url, status, self._page.content() if status >= 500 else "")
            html = self._page.content()
            return FetchResult(url=self._page.url, status=status, html=html)
        except PwTimeout as e:
            raise TransientError(f"タイムアウト: {url}: {e}") from e
        except PwError as e:
            raise TransientError(f"ブラウザエラー: {url}: {e}") from e


class HttpFetcher(BaseFetcher):
    name = "http"

    def __init__(self, timeout: float = 30.0):
        import requests

        self._requests = requests
        self._s = requests.Session()
        self._s.headers.update({"User-Agent": HONEST_UA, "Accept-Language": "ja"})
        self._timeout = timeout

    def close(self):
        self._s.close()

    def _get(self, url: str):
        try:
            r = self._s.get(url, timeout=self._timeout, allow_redirects=True)
        except self._requests.RequestException as e:
            raise TransientError(f"通信エラー: {url}: {e}") from e
        r.encoding = r.encoding or "utf-8"
        self._check_status(url, r.status_code, r.text if r.status_code >= 500 else "")
        r.encoding = r.encoding or "utf-8"
        return r

    def fetch(self, url: str) -> FetchResult:
        r = self._get(url)
        nd = P.extract_next_data(r.text)
        if nd and nd.get("page") in P.SESSION_PAGES:
            # Cookie が付いた可能性があるので一度だけ取り直す
            time.sleep(2.0)
            r = self._get(url)
            nd = P.extract_next_data(r.text)
            if nd and nd.get("page") in P.SESSION_PAGES:
                raise StopCrawl(
                    "HTTP エンジンではセッション初期化ページ(/session/destroy)を通過できませんでした。"
                    "--engine playwright で実行してください。")
        return FetchResult(url=r.url, status=r.status_code, html=r.text)


class OfflineFetcher(BaseFetcher):
    """tests/fixtures/manifest.json に従って保存済み HTML を返す。"""
    name = "offline"

    def __init__(self, fixtures_dir: str | Path):
        self.dir = Path(fixtures_dir)
        self.manifest = json.loads((self.dir / "manifest.json").read_text(encoding="utf-8"))

    def _read(self, name: str, url: str) -> FetchResult:
        return FetchResult(url=url, status=200, html=(self.dir / name).read_text(encoding="utf-8"))

    def fetch(self, url: str) -> FetchResult:
        jid = P.job_id_from_url(url)
        if jid:
            name = self.manifest.get("details", {}).get(jid)
            if not name:
                raise NotFound(f"フィクスチャなし: {url}")
            return self._read(name, url)
        cur = P.cursor_of(url)
        if cur:
            name = self.manifest.get("search_cursor_pages", {}).get(cur)
            if not name:
                raise NotFound(f"フィクスチャなし: {url}")
            return self._read(name, url)
        return self._read(self.manifest["search_first_page"], url)


def make_fetcher(engine: str, headed: bool = False, offline_dir: str | None = None) -> BaseFetcher:
    if offline_dir:
        return OfflineFetcher(offline_dir)
    if engine == "http":
        return HttpFetcher()
    return PlaywrightFetcher(headed=headed)
