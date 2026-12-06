import urllib.robotparser
from urllib.parse import urlparse

import requests
from bs4 import BeautifulSoup

from rules import HEADERS, USER_AGENT

# ドメインごとの robots.txt パーサーキャッシュ
_ROBOT_PARSERS = {}


def is_allowed_by_robots(url, timeout=5):
    """アクセス前に robots.txt を確認し、クロールが許可されているか判定する"""
    parsed = urlparse(url)
    if not parsed.scheme or not parsed.netloc:
        return False

    base_origin = f"{parsed.scheme}://{parsed.netloc}"
    if base_origin not in _ROBOT_PARSERS:
        robots_url = f"{base_origin}/robots.txt"
        rp = urllib.robotparser.RobotFileParser()
        rp.set_url(robots_url)
        try:
            res = requests.get(robots_url, headers=HEADERS, timeout=timeout)
            if res.status_code in (401, 403):
                rp.disallow_all = True
            elif res.status_code >= 400:
                rp.allow_all = True
            else:
                rp.parse(res.text.splitlines())
        except Exception:
            # robots.txt が存在しない・応答しない場合は標準仕様に準じて許可扱い
            rp.allow_all = True
        _ROBOT_PARSERS[base_origin] = rp

    rp = _ROBOT_PARSERS[base_origin]
    # "*" または設定した USER_AGENT のいずれかで禁止されていれば False
    return rp.can_fetch("*", url) and rp.can_fetch(USER_AGENT, url)


def fetch_soup_requests(url, timeout=10):
    """【第1段階】高速な requests でHTMLを取得する"""
    try:
        res = requests.get(url, headers=HEADERS, timeout=timeout)
        res.raise_for_status()
        res.encoding = res.apparent_encoding
        return BeautifulSoup(res.text, "html.parser")
    except Exception:
        return None


def fetch_soup_playwright(browser, url, timeout=15000):
    """【第2段階】requests で抜けないJSサイト用（Playwrightでブラウザ描画・15秒タイムアウト）"""
    context = browser.new_context(user_agent=USER_AGENT, locale="ja-JP")
    page = context.new_page()
    page.set_default_timeout(timeout)
    try:
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=timeout)
        except Exception as e:
            print(f"    [Playwrightタイムアウト/警告] {url} -> {e}（取得済みHTMLで続行を試みます）", flush=True)

        try:
            page.wait_for_timeout(1500)
            # 遅延読み込み対策：ページ下部まで段階的にスクロール
            total_height = page.evaluate("document.body ? document.body.scrollHeight : 0")
            for y in range(0, min(total_height, 8000) + 500, 600):
                page.evaluate(f"window.scrollTo(0, {y})")
                page.wait_for_timeout(150)
        except Exception:
            pass

        html = page.content()
        if html and len(html.strip()) > 50:
            return BeautifulSoup(html, "html.parser")
        return None
    except Exception as e:
        print(f"    [Playwrightエラー] {url} -> {e}", flush=True)
        return None
    finally:
        context.close()


class BrowserManager:
    """Playwrightを必要になった瞬間だけ1回起動して使い回し、終了時に確実に閉じる管理クラス"""

    def __init__(self):
        self._pw_manager = None
        self._browser = None

    def get_browser(self):
        if self._browser is None:
            from playwright.sync_api import sync_playwright

            self._pw_manager = sync_playwright().start()
            self._browser = self._pw_manager.chromium.launch(
                headless=True,
                args=["--disable-blink-features=AutomationControlled"],
            )
        return self._browser

    def close(self):
        if self._browser:
            self._browser.close()
            self._browser = None
        if self._pw_manager:
            self._pw_manager.stop()
            self._pw_manager = None

    def __enter__(self):
        return self.get_browser

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.close()
