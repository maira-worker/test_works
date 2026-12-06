import csv
import re
import time
import urllib.robotparser
from pathlib import Path
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)
HEADERS = {"User-Agent": USER_AGENT}

# 規約・ポリシー系リンクを探すためのキーワード（優先度順）
TERMS_TEXT_KEYWORDS = [
    "サイトポリシー",
    "利用規約",
    "サイトのご利用",
    "ご利用にあたって",
    "ご利用条件",
    "このサイトについて",
    "免責事項",
    "ウェブサイト利用",
    "規約",
]
TERMS_HREF_KEYWORDS = [
    "terms",
    "sitepolicy",
    "site-policy",
    "site_policy",
    "disclaimer",
    "legal",
    "rule",
]
# プライバシーポリシー・個人情報保護方針単体のページはノイズになりやすいため除外ワードに設定
EXCLUDE_LINK_KEYWORDS = [
    "プライバシー",
    "個人情報",
    "privacy",
    "cookie",
    "クッキー",
    "セキュリティ",
    "security",
    "反社会的勢力",
    "ハラスメント",
]

# 本文から検出するスクレイピング・自動収集関連キーワード
# (表示名, 正規表現パターン)
CHECK_PATTERNS = [
    ("スクレイピング", re.compile(r"スクレイピング", re.IGNORECASE)),
    ("自動収集・自動取得", re.compile(r"自動(?:的)?(?:に)?(?:収集|取得|抽出|アクセス)")),
    ("クローリング・クローラー", re.compile(r"クロー(?:リング|ラー|ラ)")),
    ("自動化された手段", re.compile(r"自動化(?:された)?(?:手段|プログラム|ツール|システム)")),
    ("ロボット・Bot", re.compile(r"(?:ロボット|(?<![a-zA-Z])bot(?![a-zA-Z])|spider)", re.IGNORECASE)),
    ("scraping/crawling", re.compile(r"\b(?:scraping|crawling|crawler)\b", re.IGNORECASE)),
]

_ROBOT_PARSERS = {}


def is_allowed_by_robots(url, timeout=5):
    """robots.txt を確認し、アクセスが許可されているか判定する"""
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
            rp.allow_all = True
        _ROBOT_PARSERS[base_origin] = rp

    rp = _ROBOT_PARSERS[base_origin]
    return rp.can_fetch("*", url) and rp.can_fetch(USER_AGENT, url)


def fetch_soup_requests(url, timeout=10):
    """requests でページのHTMLを取得する"""
    try:
        res = requests.get(url, headers=HEADERS, timeout=timeout)
        res.raise_for_status()
        res.encoding = res.apparent_encoding
        return BeautifulSoup(res.text, "html.parser")
    except Exception:
        return None


def fetch_soup_playwright(browser, url):
    """JS描画が必要なサイト用に Playwright でHTMLを取得する"""
    context = browser.new_context(user_agent=USER_AGENT, locale="ja-JP")
    page = context.new_page()
    try:
        page.goto(url, wait_until="domcontentloaded", timeout=20000)
        page.wait_for_timeout(2000)

        # 遅延読み込み対策：フッターの規約リンクを描画させるため下部までスクロール
        total_height = page.evaluate("document.body.scrollHeight")
        for y in range(0, min(total_height, 8000) + 500, 600):
            page.evaluate(f"window.scrollTo(0, {y})")
            page.wait_for_timeout(150)

        html = page.content()
        return BeautifulSoup(html, "html.parser")
    except Exception as e:
        print(f"    [Playwrightエラー] {url} -> {e}")
        return None
    finally:
        context.close()


def find_terms_urls(base_url, soup, max_links=3):
    """ページ内から『利用規約』『サイトポリシー』『免責事項』などのURLを抽出する"""
    if not soup:
        return []

    candidates = []
    seen = {base_url.rstrip("/")}

    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        if not href or href.startswith(("javascript:", "mailto:", "tel:", "#")):
            continue

        full_url = urljoin(base_url, href)
        normalized = full_url.rstrip("/")
        if normalized in seen:
            continue

        text = a.get_text(" ", strip=True)
        text_lower = text.lower()
        href_lower = href.lower()

        # プライバシーポリシー単体などは除外（ただし「利用規約・プライバシーポリシー」のように併記されている場合は残す）
        has_terms_text = any(kw in text for kw in TERMS_TEXT_KEYWORDS)
        has_exclude = any(ex in text_lower or ex in href_lower for ex in EXCLUDE_LINK_KEYWORDS)
        if has_exclude and not has_terms_text:
            continue

        # 優先度スコア付け（1: リンク文字列が規約・ポリシー系に一致, 2: URLパスが一致）
        if has_terms_text:
            seen.add(normalized)
            candidates.append((1, text or full_url, full_url))
        elif any(kw in href_lower for kw in TERMS_HREF_KEYWORDS):
            seen.add(normalized)
            candidates.append((2, text or full_url, full_url))

    candidates.sort(key=lambda x: x[0])
    return [(label, url) for _, label, url in candidates[:max_links]]


def inspect_terms_text(soup):
    """規約ページの本文から禁止関連ワードと前後の文脈（抜粋）を抽出する"""
    if not soup:
        return [], []

    # ナビゲーションやヘッダー・フッターのノイズを減らし本文テキストを取得
    text = soup.get_text("\n", strip=True)
    found_keywords = []
    snippets = []

    for label, pattern in CHECK_PATTERNS:
        match = pattern.search(text)
        if match:
            found_keywords.append(label)
            start = max(0, match.start() - 35)
            end = min(len(text), match.end() + 45)
            snippet = re.sub(r"\s+", " ", text[start:end]).strip()
            snippets.append(f"【{label}】…{snippet}…")

    return found_keywords, snippets


def check_company_terms(top_url, get_browser):
    """1社分の規約ページを探索し、スクレイピング禁止文言の有無を判定する"""
    if not is_allowed_by_robots(top_url):
        return "robots.txt禁止", "", "robots.txtによる拒否", "トップページへのアクセスがrobots.txtで禁止されています"

    use_playwright = False
    top_soup = fetch_soup_requests(top_url)
    terms_links = find_terms_urls(top_url, top_soup) if top_soup else []

    # requestsで規約リンクが見つからない（または取得失敗）の場合はPlaywrightで再試行
    if not terms_links:
        browser = get_browser()
        pw_top_soup = fetch_soup_playwright(browser, top_url)
        if pw_top_soup:
            use_playwright = True
            top_soup = pw_top_soup
            terms_links = find_terms_urls(top_url, top_soup)

    if not top_soup:
        return "アクセス失敗", "", "", "トップページを取得できませんでした"

    if not terms_links:
        return "規約ページ未発見", "", "", "トップページ上に利用規約・サイトポリシー等のリンクが見つかりませんでした"

    checked_urls = []
    all_found_keywords = []
    all_snippets = []

    for link_label, terms_url in terms_links:
        if not is_allowed_by_robots(terms_url):
            continue

        time.sleep(1.0)
        soup = fetch_soup_requests(terms_url)
        if not soup or len(soup.get_text(strip=True)) < 100 or use_playwright:
            browser = get_browser()
            pw_soup = fetch_soup_playwright(browser, terms_url)
            if pw_soup:
                soup = pw_soup

        if not soup:
            continue

        checked_urls.append(f"{link_label} ({terms_url})")
        kws, snips = inspect_terms_text(soup)
        for kw in kws:
            if kw not in all_found_keywords:
                all_found_keywords.append(kw)
        all_snippets.extend(snips)

    if not checked_urls:
        return "規約ページ取得失敗", "", "", "規約リンクは見つかりましたがページ本文を取得できませんでした"

    urls_str = " / ".join(checked_urls)
    if all_found_keywords:
        return (
            "要確認(禁止関連ワードあり)",
            urls_str,
            ", ".join(all_found_keywords),
            " | ".join(all_snippets),
        )

    return "OK(禁止文言なし)", urls_str, "なし", "該当する禁止文言は検出されませんでした"


def export_review_needed(terms_csv_path, review_csv_path):
    """terms_check.csv から『OK(禁止文言なし)』『robots.txt禁止』以外の行を review_needed.csv に抽出する"""
    exclude_statuses = {"OK(禁止文言なし)", "robots.txt禁止"}
    review_rows = []
    fieldnames = ["企業名", "トップURL", "判定結果", "確認した規約ページ", "検出キーワード", "該当箇所の抜粋"]

    with open(terms_csv_path, "r", encoding="utf-8-sig") as f_in:
        reader = csv.DictReader(f_in)
        if reader.fieldnames:
            fieldnames = reader.fieldnames
        for row in reader:
            if row.get("判定結果", "").strip() not in exclude_statuses:
                review_rows.append(row)

    with open(review_csv_path, "w", newline="", encoding="utf-8-sig") as f_out:
        writer = csv.DictWriter(f_out, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(review_rows)

    return len(review_rows)


def export_ok_input(terms_csv_path, ok_csv_path):
    """terms_check.csv から判定結果が『OK(禁止文言なし)』の企業だけを抽出し、スクレイピング用の input_ok.csv に保存する"""
    ok_rows = []
    with open(terms_csv_path, "r", encoding="utf-8-sig") as f_in:
        reader = csv.DictReader(f_in)
        for row in reader:
            if row.get("判定結果", "").strip() == "OK(禁止文言なし)":
                name = row.get("企業名", "").strip()
                url = row.get("トップURL", "").strip()
                if url:
                    ok_rows.append({"企業名": name, "URL": url})

    with open(ok_csv_path, "w", newline="", encoding="utf-8-sig") as f_out:
        writer = csv.DictWriter(f_out, fieldnames=["企業名", "URL"])
        writer.writeheader()
        writer.writerows(ok_rows)

    return len(ok_rows)


def main():
    base_dir = Path(__file__).resolve().parent
    input_file = base_dir / "input.csv"
    output_file = base_dir / "terms_check.csv"
    review_file = base_dir / "review_needed.csv"
    ok_input_file = base_dir / "input_ok.csv"

    pw_manager = None
    browser_instance = None

    def get_browser():
        nonlocal pw_manager, browser_instance
        if browser_instance is None:
            from playwright.sync_api import sync_playwright

            pw_manager = sync_playwright().start()
            browser_instance = pw_manager.chromium.launch(
                headless=True,
                args=["--disable-blink-features=AutomationControlled"],
            )
        return browser_instance

    print("=" * 70)
    print(" 利用規約・サイトポリシー スクレイピング禁止文言チェック開始")
    print("=" * 70)

    try:
        with (
            open(input_file, "r", encoding="utf-8-sig") as f_in,
            open(output_file, "w", newline="", encoding="utf-8-sig") as f_out,
        ):
            reader = csv.DictReader(f_in)
            writer = csv.writer(f_out)
            writer.writerow(
                ["企業名", "トップURL", "判定結果", "確認した規約ページ", "検出キーワード", "該当箇所の抜粋"]
            )

            for idx, row in enumerate(reader, start=1):
                name = row.get("企業名", "").strip()
                top_url = row.get("URL", "").strip()
                if not top_url:
                    continue

                print(f"\n[{idx}] {name} ({top_url})")
                status, checked_urls, keywords, snippets = check_company_terms(top_url, get_browser)

                print(f"  ・判定結果      : {status}")
                print(f"  ・確認した規約  : {checked_urls or 'なし'}")
                if keywords and keywords != "なし":
                    print(f"  ・検出キーワード: {keywords}")
                    print(f"  ・本文抜粋      : {snippets}")

                writer.writerow([name, top_url, status, checked_urls, keywords, snippets])
                f_out.flush()
                time.sleep(1.0)
    finally:
        if browser_instance:
            browser_instance.close()
        if pw_manager:
            pw_manager.stop()

    review_count = export_review_needed(output_file, review_file)
    ok_count = export_ok_input(output_file, ok_input_file)

    print("\n" + "=" * 70)
    print(f"チェック完了！全件結果は {output_file} に保存されました。")
    print(f"審査OK（スクレイピング許可: {ok_count}件）は {ok_input_file} に保存されました。")
    print(f"要目視確認（グレー判定: {review_count}件）は {review_file} に抽出されました。")
    print("=" * 70)

    return ok_input_file, ok_count


if __name__ == "__main__":
    main()
