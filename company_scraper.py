import argparse
import csv
import time
from pathlib import Path
from urllib.parse import urljoin, urlparse

from extractor import (
    apply_address_rule,
    apply_ceo_rule,
    extract_extra_contacts,
    extract_info,
    find_company_page_url,
)
from fetcher import BrowserManager, fetch_soup_playwright, fetch_soup_requests, is_allowed_by_robots
from rules import get_domain_rule

OUTPUT_COLUMNS = [
    "企業名",
    "トップURL",
    "取得先URL",
    "郵便番号",
    "住所",
    "電話番号",
    "代表者",
    "ステータス",
    "メールアドレス",
    "問い合わせURL",
    "Instagram",
]


def _merge_extra(current, base_url, soup):
    """ページから (email, contact_url, instagram_url) を抽出し、未取得の項目を補完する"""
    email, contact_url, instagram_url = current
    if not soup or (email and contact_url and instagram_url):
        return email, contact_url, instagram_url
    e, c, ig = extract_extra_contacts(base_url, soup)
    return email or e, contact_url or c, instagram_url or ig


def _enrich_from_contact_page(extra, visited_urls):
    """問い合わせページが見つかっていてメール未取得の場合、問い合わせページも確認してメール・SNSを補完する"""
    email, contact_url, instagram_url = extra
    if not contact_url or email:
        return email, contact_url, instagram_url

    normalized = contact_url.rstrip("/")
    if normalized in {u.rstrip("/") for u in visited_urls}:
        return email, contact_url, instagram_url
    if not is_allowed_by_robots(contact_url):
        return email, contact_url, instagram_url

    time.sleep(1.0)
    contact_soup = fetch_soup_requests(contact_url)
    if contact_soup:
        e, _, ig = extract_extra_contacts(contact_url, contact_soup)
        email = email or e
        instagram_url = instagram_url or ig
    return email, contact_url, instagram_url


def scrape_with_domain_rule(top_url, domain, rule, get_browser):
    """辞書に登録されたドメイン専用ルールを最優先で実行し、不足項目を汎用ロジックで補完する"""
    parsed = urlparse(top_url)
    base_origin = f"{parsed.scheme}://{parsed.netloc}"
    soup_cache = {}
    visited_urls = set()
    used_playwright = False

    def get_page_soup(path_or_url, force_pw=False):
        nonlocal used_playwright
        target_url = urljoin(base_origin, path_or_url)
        cache_key = (target_url, force_pw)
        if cache_key in soup_cache:
            return target_url, soup_cache[cache_key]
        if not is_allowed_by_robots(target_url):
            print(f"    [robots.txt禁止] 専用ルール対象ページをスキップ: {target_url}", flush=True)
            soup_cache[cache_key] = None
            return target_url, None

        visited_urls.add(target_url)
        time.sleep(1.0)
        if not force_pw:
            soup = fetch_soup_requests(target_url)
            if soup:
                soup_cache[cache_key] = soup
                return target_url, soup

        used_playwright = True
        soup = fetch_soup_playwright(get_browser(), target_url)
        soup_cache[cache_key] = soup
        return target_url, soup

    print(f"  -> [専用ルール適用] {domain} のカスタム抽出ルールを実行します...", flush=True)
    postal, addr, tel, ceo = "", "", "", ""
    extra = ("", "", "")
    primary_url = top_url

    # 1. まず base_pages から汎用ロジックでベース情報を抽出（トップページの誤爆を防止）
    for base_path in rule.get("base_pages", []):
        b_url, b_soup = get_page_soup(base_path, force_pw=False)
        if not b_soup:
            b_url, b_soup = get_page_soup(base_path, force_pw=True)
        if b_soup:
            primary_url = b_url
            p_b, a_b, t_b, c_b = extract_info(b_soup)
            postal = postal or p_b
            addr = addr or a_b
            tel = tel or t_b
            ceo = ceo or c_b
            extra = _merge_extra(extra, b_url, b_soup)
            if addr or ceo:
                break

    # 2. 専用住所ルール (address_rules) が定義されていれば最優先で上書き取得
    if "address_rules" in rule:
        for addr_rule in rule["address_rules"]:
            r_url, r_soup = get_page_soup(addr_rule["path"], force_pw=False)
            extra = _merge_extra(extra, r_url, r_soup)
            p_r, a_r, t_r = apply_address_rule(addr_rule, r_soup)
            if not a_r:
                r_url, r_soup = get_page_soup(addr_rule["path"], force_pw=True)
                extra = _merge_extra(extra, r_url, r_soup)
                p_r, a_r, t_r = apply_address_rule(addr_rule, r_soup)
            if a_r:
                primary_url = r_url
                postal = p_r or postal
                addr = a_r
                tel = tel or t_r
                break

    # 3. 専用代表者ルール (ceo_rules) が定義されていれば最優先で上書き取得
    if "ceo_rules" in rule:
        for ceo_rule in rule["ceo_rules"]:
            r_url, r_soup = get_page_soup(ceo_rule["path"], force_pw=False)
            extra = _merge_extra(extra, r_url, r_soup)
            c_r = apply_ceo_rule(ceo_rule, r_soup)
            if not c_r:
                r_url, r_soup = get_page_soup(ceo_rule["path"], force_pw=True)
                extra = _merge_extra(extra, r_url, r_soup)
                c_r = apply_ceo_rule(ceo_rule, r_soup)
            if c_r:
                if not addr:
                    primary_url = r_url
                ceo = c_r
                break

    # 4. メール・問い合わせURL・Instagramのいずれかが未取得ならトップページも確認（住所・代表者は上書きしない）
    if not all(extra):
        t_url, t_soup = get_page_soup(top_url, force_pw=False)
        extra = _merge_extra(extra, t_url, t_soup)

    # 5. 問い合わせページからメールアドレス等を補完
    extra = _enrich_from_contact_page(extra, visited_urls)

    if addr or ceo or tel:
        method = "Playwright" if used_playwright else "requests"
        email, contact_url, instagram_url = extra
        return primary_url, postal, addr, tel, ceo, f"成功(専用ルール-{method})", email, contact_url, instagram_url

    return None


def scrape_company(top_url, get_browser):
    """1社分のデータを取得する（専用ルール最優先 ＋ robots.txt確認 ＋ 2階層探索 ＋ Playwrightフォールバック）"""
    if not is_allowed_by_robots(top_url):
        print(f"  -> [robots.txt禁止] クロールが禁止されているためスキップします: {top_url}", flush=True)
        return top_url, "", "", "", "", "robots.txt禁止(スキップ)", "", "", ""

    # --- フェーズ0：辞書に登録されたドメイン専用ルールがあれば最優先で実行 ---
    domain, domain_rule = get_domain_rule(top_url)
    if domain_rule:
        rule_result = scrape_with_domain_rule(top_url, domain, domain_rule, get_browser)
        if rule_result:
            return rule_result

    visited = {top_url}
    extra = ("", "", "")

    # --- フェーズ1：爆速の requests で2階層まで探索 ---
    top_soup = fetch_soup_requests(top_url)
    if top_soup:
        extra = _merge_extra(extra, top_url, top_soup)
        postal, addr, tel, ceo = extract_info(top_soup)
        if addr and ceo:
            email, contact_url, instagram_url = _enrich_from_contact_page(extra, visited)
            return top_url, postal, addr, tel, ceo, "成功(requests)", email, contact_url, instagram_url

        # 1階層目の会社概要リンクを探索
        url_lv1 = find_company_page_url(top_url, top_soup, visited)
        if url_lv1:
            visited.add(url_lv1)
            time.sleep(1.0)
            soup_lv1 = fetch_soup_requests(url_lv1)
            extra = _merge_extra(extra, url_lv1, soup_lv1)
            postal1, addr1, tel1, ceo1 = extract_info(soup_lv1)
            if addr1 or ceo1:
                email, contact_url, instagram_url = _enrich_from_contact_page(extra, visited)
                return (
                    url_lv1,
                    postal1 or postal,
                    addr1 or addr,
                    tel1 or tel,
                    ceo1 or ceo,
                    "成功(requests)",
                    email,
                    contact_url,
                    instagram_url,
                )

            # GMOのように一覧ページだった場合、もう1階層奥（2階層目）を探索
            if soup_lv1:
                url_lv2 = find_company_page_url(url_lv1, soup_lv1, visited)
                if url_lv2:
                    visited.add(url_lv2)
                    time.sleep(1.0)
                    soup_lv2 = fetch_soup_requests(url_lv2)
                    extra = _merge_extra(extra, url_lv2, soup_lv2)
                    postal2, addr2, tel2, ceo2 = extract_info(soup_lv2)
                    if addr2 or ceo2 or tel2:
                        email, contact_url, instagram_url = _enrich_from_contact_page(extra, visited)
                        return (
                            url_lv2,
                            postal2 or postal1 or postal,
                            addr2 or addr1 or addr,
                            tel2 or tel1 or tel,
                            ceo2 or ceo1 or ceo,
                            "成功(requests-2階層)",
                            email,
                            contact_url,
                            instagram_url,
                        )

    # --- フェーズ2：requests で取れなかった場合のみ Playwright 出動 ---
    print("  -> JSサイト判定：Playwrightで再取得します...", flush=True)
    browser = get_browser()
    pw_visited = {top_url}
    pw_top_soup = fetch_soup_playwright(browser, top_url)
    if not pw_top_soup:
        email, contact_url, instagram_url = extra
        return top_url, "", "", "", "", "アクセス失敗", email, contact_url, instagram_url

    extra = _merge_extra(extra, top_url, pw_top_soup)
    postal, addr, tel, ceo = extract_info(pw_top_soup)
    if addr and ceo:
        email, contact_url, instagram_url = _enrich_from_contact_page(extra, pw_visited)
        return top_url, postal, addr, tel, ceo, "成功(Playwright)", email, contact_url, instagram_url

    pw_url_lv1 = find_company_page_url(top_url, pw_top_soup, pw_visited)
    if pw_url_lv1:
        pw_visited.add(pw_url_lv1)
        print(f"  -> Playwrightで会社概要発見: {pw_url_lv1}", flush=True)
        pw_soup_lv1 = fetch_soup_playwright(browser, pw_url_lv1)
        extra = _merge_extra(extra, pw_url_lv1, pw_soup_lv1)
        postal1, addr1, tel1, ceo1 = extract_info(pw_soup_lv1)
        if addr1 or ceo1:
            email, contact_url, instagram_url = _enrich_from_contact_page(extra, pw_visited)
            return (
                pw_url_lv1,
                postal1 or postal,
                addr1 or addr,
                tel1 or tel,
                ceo1 or ceo,
                "成功(Playwright)",
                email,
                contact_url,
                instagram_url,
            )

        if pw_soup_lv1:
            pw_url_lv2 = find_company_page_url(pw_url_lv1, pw_soup_lv1, pw_visited)
            if pw_url_lv2:
                pw_visited.add(pw_url_lv2)
                print(f"  -> Playwrightで2階層目の会社概要発見: {pw_url_lv2}", flush=True)
                pw_soup_lv2 = fetch_soup_playwright(browser, pw_url_lv2)
                extra = _merge_extra(extra, pw_url_lv2, pw_soup_lv2)
                postal2, addr2, tel2, ceo2 = extract_info(pw_soup_lv2)
                if addr2 or ceo2 or tel2:
                    email, contact_url, instagram_url = _enrich_from_contact_page(extra, pw_visited)
                    return (
                        pw_url_lv2,
                        postal2 or postal1 or postal,
                        addr2 or addr1 or addr,
                        tel2 or tel1 or tel,
                        ceo2 or ceo1 or ceo,
                        "成功(Playwright-2階層)",
                        email,
                        contact_url,
                        instagram_url,
                    )

    email, contact_url, instagram_url = _enrich_from_contact_page(extra, pw_visited)
    if addr or tel or ceo:
        return top_url, postal, addr, tel, ceo, "成功(Playwright)", email, contact_url, instagram_url
    if email or contact_url or instagram_url:
        return pw_url_lv1 or top_url, postal, addr, tel, ceo, "成功(連絡先のみ)", email, contact_url, instagram_url

    return pw_url_lv1 or top_url, postal, addr, tel, ceo, "要目視確認", email, contact_url, instagram_url


def ensure_output_columns(output_file):
    """既存の output.csv が旧フォーマット（列不足）の場合、既存データを維持したまま新列を追加して整合性を保つ"""
    if not output_file.exists():
        return
    with open(output_file, "r", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        existing_fields = reader.fieldnames or []
        if existing_fields == OUTPUT_COLUMNS:
            return
        rows = list(reader)

    with open(output_file, "w", newline="", encoding="utf-8-sig") as f_out:
        writer = csv.DictWriter(f_out, fieldnames=OUTPUT_COLUMNS)
        writer.writeheader()
        for row in rows:
            writer.writerow({col: row.get(col, "") for col in OUTPUT_COLUMNS})


def load_processed_urls(output_file):
    """レジューム機能：すでに output.csv に保存済みのURLを読み込む"""
    processed = set()
    if not output_file.exists():
        return processed
    with open(output_file, "r", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        for row in reader:
            url = row.get("トップURL", "").strip()
            if url:
                processed.add(url)
    return processed


def save_row(filepath, row_data):
    """1社ごとにCSVへ追記保存"""
    with open(filepath, "a", newline="", encoding="utf-8-sig") as f:
        writer = csv.writer(f)
        writer.writerow(row_data)


def main(input_file=None, output_file=None):
    base_dir = Path(__file__).resolve().parent
    if input_file is None:
        ok_file = base_dir / "input_ok.csv"
        input_file = ok_file if ok_file.exists() else base_dir / "input.csv"
    else:
        input_file = Path(input_file)

    output_file = Path(output_file) if output_file is not None else base_dir / "output.csv"

    if not input_file.exists():
        print(f"エラー: 入力ファイルが見つかりません -> {input_file}", flush=True)
        return

    print(f"※ 入力ファイル: {input_file.name} を使用してスクレイピングを実行します。", flush=True)

    # 既存の output.csv があれば続きから再開（レジューム・列数整合性チェック込み）
    processed_urls = load_processed_urls(output_file)
    if not processed_urls:
        with open(output_file, "w", newline="", encoding="utf-8-sig") as f_out:
            writer = csv.writer(f_out)
            writer.writerow(OUTPUT_COLUMNS)
    else:
        ensure_output_columns(output_file)
        print(f"※ 既存データを検出：{len(processed_urls)}社分をスキップして続きから再開します。", flush=True)

    with BrowserManager() as get_browser:
        with open(input_file, "r", encoding="utf-8-sig") as f_in:
            reader = csv.DictReader(f_in)
            for idx, row in enumerate(reader, start=1):
                name = row.get("企業名", "").strip()
                top_url = row.get("URL", "").strip()

                if not top_url or top_url in processed_urls:
                    continue

                print(f"[{idx}] 処理中: {name} ({top_url})", flush=True)
                target_url, postal, addr, tel, ceo, status, email, contact_url, instagram_url = scrape_company(
                    top_url, get_browser
                )
                print(
                    f"  => {status} | {postal} {addr} | {tel} | {ceo}"
                    f" | {email} | {contact_url} | {instagram_url}",
                    flush=True,
                )

                save_row(
                    output_file,
                    [name, top_url, target_url, postal, addr, tel, ceo, status, email, contact_url, instagram_url],
                )
                time.sleep(1.0)

    print(f"\nすべて完了しました！結果は {output_file} に保存されています。", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="企業情報スクレイパー")
    parser.add_argument("--input", dest="input_file", default=None, help="入力CSVパス（省略時は input_ok.csv を優先使用）")
    parser.add_argument("--output", dest="output_file", default=None, help="出力CSVパス（省略時は output.csv）")
    args = parser.parse_args()
    main(input_file=args.input_file, output_file=args.output_file)
