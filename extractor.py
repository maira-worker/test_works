import re
from urllib.parse import unquote, urljoin, urlparse

from bs4 import BeautifulSoup

from fetcher import is_allowed_by_robots
from rules import PRIORITY_KEYWORDS_1, PRIORITY_KEYWORDS_2

# メールアドレス抽出・除外ルール
EMAIL_REGEX = re.compile(r"[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,}")
INVALID_EMAIL_EXTENSIONS = (
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".webp",
    ".svg",
    ".ico",
    ".bmp",
    ".css",
    ".js",
    ".pdf",
    ".woff",
    ".woff2",
    ".mp4",
)
INVALID_EMAIL_DOMAINS = (
    "example.com",
    "example.jp",
    "example.org",
    "example.net",
    "test.com",
    "sample.com",
    "sample.jp",
    "domain.com",
    "yourdomain.com",
    "sentry.io",
    "wixpress.com",
    "w3.org",
    "schema.org",
    "googleusercontent.com",
)

# 問い合わせリンク検出キーワード
CONTACT_TEXT_KEYWORDS = [
    "お問い合わせ",
    "お問合せ",
    "お問い合せ",
    "問い合わせ",
    "問い合せ",
    "contact",
    "inquiry",
    "enquiry",
]
CONTACT_HREF_KEYWORDS = ["contact", "inquiry", "enquiry", "toiawase"]
CONTACT_DEPRIORITIZE_KEYWORDS = ["採用", "recruit", "career", "ir", "株主", "投資家", "報道", "取材", "press", "media"]

# Instagram プロフィール以外の除外パス
INSTAGRAM_EXCLUDE_PREFIXES = {
    "p",
    "reel",
    "reels",
    "tv",
    "stories",
    "explore",
    "accounts",
    "about",
    "developer",
    "legal",
    "sharer",
    "share",
    "oauth",
    "direct",
}


def find_company_page_url(base_url, soup, exclude_urls=None):
    """優先度付きで「会社概要」ページのURLを探し出す"""
    if exclude_urls is None:
        exclude_urls = set()

    links = []
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        if not href or href.startswith(("javascript:", "mailto:", "tel:", "#")):
            continue
        full_url = urljoin(base_url, href)
        if full_url in exclude_urls or full_url.rstrip("/") == base_url.rstrip("/"):
            continue
        text = a.get_text(strip=True).lower()
        links.append((text, href.lower(), full_url))

    # 1. 日本語の「会社概要・企業情報」系を最優先で検索
    for text, href, full_url in links:
        if any(kw in text for kw in PRIORITY_KEYWORDS_1):
            if is_allowed_by_robots(full_url):
                return full_url
            print(f"    [robots.txt禁止] サブページをスキップ: {full_url}", flush=True)

    # 2. 英語の「outline / overview / company」系を検索
    for kw in PRIORITY_KEYWORDS_2:
        for text, href, full_url in links:
            if kw in text or kw in href:
                if is_allowed_by_robots(full_url):
                    return full_url
                print(f"    [robots.txt禁止] サブページをスキップ: {full_url}", flush=True)

    return None


def is_valid_email(email):
    """抽出したメールアドレスが画像ファイル名やダミー・システム用アドレスでないか検証する"""
    if not email:
        return False
    email_lower = email.strip().lower()
    if "@" not in email_lower or len(email_lower) > 120:
        return False
    if email_lower.endswith(INVALID_EMAIL_EXTENSIONS):
        return False

    local_part, domain_part = email_lower.rsplit("@", 1)
    if not local_part or "." not in domain_part:
        return False

    # TLDが数字のみ（例: @2x.123）等を除外
    tld = domain_part.rsplit(".", 1)[-1]
    if not tld.isalpha() or len(tld) < 2 or len(tld) > 12:
        return False

    for bad_domain in INVALID_EMAIL_DOMAINS:
        if domain_part == bad_domain or domain_part.endswith("." + bad_domain):
            return False

    return True


def extract_email(soup):
    """ページ内の mailto: リンクおよび本文テキストから有効なメールアドレスを抽出する"""
    if not soup:
        return ""

    # 1. mailto: リンクを最優先で探索
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        if href.lower().startswith("mailto:"):
            raw_addr = unquote(href[7:].split("?", 1)[0]).strip()
            for candidate in re.split(r"[;,]", raw_addr):
                candidate = candidate.strip()
                if is_valid_email(candidate):
                    return candidate

    # 2. スクリプト・スタイルを除外した本文テキストから正規表現で抽出
    body_copy = BeautifulSoup(str(soup), "html.parser")
    for tag in body_copy.find_all(["script", "style", "noscript"]):
        tag.decompose()
    text = body_copy.get_text(" ", strip=True)

    for match in EMAIL_REGEX.findall(text):
        if is_valid_email(match):
            return match

    return ""


def extract_contact_url(base_url, soup):
    """ページ内の <a> タグから問い合わせフォームURLを優先度付きで抽出する"""
    if not soup:
        return ""

    candidates = []
    seen = set()

    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        if not href or href.startswith(("javascript:", "mailto:", "tel:", "#")):
            continue

        full_url = urljoin(base_url, href)
        normalized = full_url.rstrip("/")
        if normalized in seen or normalized == base_url.rstrip("/"):
            continue

        text = a.get_text(" ", strip=True)
        text_lower = text.lower()
        href_lower = full_url.lower()

        text_matched = any(kw in text_lower for kw in CONTACT_TEXT_KEYWORDS)
        href_matched = any(kw in href_lower for kw in CONTACT_HREF_KEYWORDS)
        if not text_matched and not href_matched:
            continue

        seen.add(normalized)
        is_specialized = any(kw in text_lower or kw in href_lower for kw in CONTACT_DEPRIORITIZE_KEYWORDS)

        # スコアが小さいほど優先度が高い（一般的な総合お問い合わせを最優先）
        if text_matched and not is_specialized:
            score = 1
        elif href_matched and not is_specialized:
            score = 2
        elif text_matched:
            score = 3
        else:
            score = 4

        candidates.append((score, len(full_url), full_url))

    if not candidates:
        return ""

    candidates.sort(key=lambda x: (x[0], x[1]))
    return candidates[0][2]


def extract_instagram_url(base_url, soup):
    """ページ内のリンクから Instagram 公式アカウントURLを抽出する（投稿単体・シェア用URLは除外）"""
    if not soup:
        return ""

    candidates = []
    seen = set()

    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        if not href or href.startswith(("javascript:", "mailto:", "tel:", "#")):
            continue

        full_url = urljoin(base_url, href)
        parsed = urlparse(full_url)
        netloc = parsed.netloc.lower()
        if netloc != "instagram.com" and not netloc.endswith(".instagram.com"):
            continue

        parts = [p for p in parsed.path.split("/") if p]
        if not parts:
            continue

        first_segment = parts[0].lower()
        if first_segment in INSTAGRAM_EXCLUDE_PREFIXES:
            continue

        # シェア系クエリを含むURLは除外
        if "sharer" in parsed.query.lower() or "url=" in parsed.query.lower():
            continue

        # 公式プロフィールURL形式に正規化（トラッキングクエリを除去）
        profile_url = f"https://www.instagram.com/{parts[0]}/"
        if profile_url in seen:
            continue
        seen.add(profile_url)

        # 1階層パス（プロフィール直リンク）を最優先
        priority = 1 if len(parts) == 1 else 2
        candidates.append((priority, profile_url))

    if not candidates:
        return ""

    candidates.sort(key=lambda x: x[0])
    return candidates[0][1]


def extract_extra_contacts(base_url, soup):
    """1ページから (メールアドレス, 問い合わせURL, Instagram URL) をまとめて抽出する"""
    if not soup:
        return "", "", ""
    return (
        extract_email(soup),
        extract_contact_url(base_url, soup),
        extract_instagram_url(base_url, soup),
    )


def extract_clean_text(element, remove_links=True):
    """要素(td/dd等)から不要な <a> タグ（リンクテキスト）やボタン・スクリプト等を除外してテキストを取得する"""
    if element is None:
        return ""
    el_copy = BeautifulSoup(str(element), "html.parser")
    remove_tags = ["script", "style", "button", "noscript"]
    if remove_links:
        remove_tags.append("a")
    for tag in el_copy.find_all(remove_tags):
        tag.decompose()
    text = el_copy.get_text(" ", strip=True)
    # 要素全体が <a> タグ1つだけで構成されていて空になった場合のみ、<a> を残したテキストにフォールバック
    if not text and remove_links:
        el_fallback = BeautifulSoup(str(element), "html.parser")
        for tag in el_fallback.find_all(["script", "style", "button", "noscript"]):
            tag.decompose()
        text = el_fallback.get_text(" ", strip=True)
    return text


def clean_address(addr):
    """住所文字列からTEL/FAX表記やマップ誘導リンク、「新規タブで開く」等のノイズを除去する"""
    # TEL. / TEL: / TEL03-... / FAX. / 電話 以降を切り落とす（ピリオド付き・スペースなし数字直結にも対応）
    addr = re.split(r"(?:TEL|Tel|tel|FAX|Fax|電話|代表電話)(?:[\.．:：\s]|(?=\d))", addr)[0]
    # アクセスマップや「新規タブで開く」などの不要ワードを除去
    noise_patterns = [
        r"[（(\[【]?\s*(?:新規タブ|別タブ|別ウィンドウ|新しいタブ|新しいウィンドウ)で開(?:く|きます)\s*[）)\]】]?",
        r"[（(\[【]?\s*(?:本社)?アクセスマップ\s*[）)\]】]?",
        r"[（(\[【]?\s*(?:Google\s*Maps?|GoogleGoogle|Google|地図を見る|地図|MAP|Map|マップ)\s*[）)\]】]?",
        r"オフィス(?:風景|紹介)(?:はこちら)?",
        r"各支社の住所[^\s]*",
        r"(?:詳細)?はこちら",
        r"[（(]\s*代表(?:番号)?\s*[）)]",
        r"[（(]\s*[）)]",
    ]
    for pat in noise_patterns:
        addr = re.sub(pat, "", addr, flags=re.IGNORECASE)
    return re.sub(r"\s+", " ", addr).strip()


def clean_ceo(ceo):
    """代表者名から役員紹介リンクや「新規タブで開く」「はこちら」などのノイズを除去する"""
    noise_patterns = [
        r"[（(\[【]?\s*(?:新規タブ|別タブ|別ウィンドウ|新しいタブ|新しいウィンドウ)で開(?:く|きます)\s*[）)\]】]?",
        r"役員(?:紹介|一覧)?[・／/]?顧問紹介",
        r"(?:役員|顧問)(?:紹介|一覧)",
        r"(?:代表|社長|トップ)?(?:メッセージ|ご挨拶|プロフィール|略歴)(?:はこちら)?",
        r"(?:詳細|一覧)?はこちら",
        r"[（(]\s*[）)]",
    ]
    for pat in noise_patterns:
        ceo = re.sub(pat, "", ceo, flags=re.IGNORECASE)
    return re.sub(r"\s+", " ", ceo).strip()


def parse_postal_and_address(text):
    """テキストから郵便番号とクレンジング済み住所を分離して返す"""
    if not text:
        return "", ""
    m = re.search(r"〒?\s*(\d{3}-\d{4})\s*(.+)", text)
    if m:
        return m.group(1), clean_address(m.group(2))
    return "", clean_address(text)


def extract_info(soup):
    """表組み(<table>: th/td)・定義リスト(<dl>: dt/dd)・正規表現から企業情報を抽出する"""
    if not soup:
        return "", "", "", ""

    postal_code = ""
    address = ""
    tel = ""
    ceo = ""

    # (ラベル, <a>除去済みテキスト, 生テキスト) のリストを収集
    pairs = []

    # 1. 表組み <table> 内の th/td ペアを収集
    for tr in soup.find_all("tr"):
        if tr.find_parent(["header", "footer", "nav"]):
            continue
        cells = tr.find_all(["th", "td"])
        if len(cells) >= 2:
            label = extract_clean_text(cells[0], remove_links=False)
            # 3列以上のテーブルでもデータ列を取りこぼさないよう2列目以降を結合
            clean_val = " ".join(
                filter(None, (extract_clean_text(c, remove_links=True) for c in cells[1:]))
            )
            raw_val = " ".join(
                filter(None, (extract_clean_text(c, remove_links=False) for c in cells[1:]))
            )
            pairs.append((label, clean_val, raw_val))

    # 2. 定義リスト <dl> (<dt>, <dd>) ペアを収集（1つの <dt> に複数の <dd> が続く構造にも対応）
    for dl in soup.find_all("dl"):
        if dl.find_parent(["header", "footer", "nav"]):
            continue
        current_dt = None
        clean_dds = []
        raw_dds = []
        for tag in dl.find_all(["dt", "dd"]):
            if tag.name == "dt":
                if current_dt is not None and (clean_dds or raw_dds):
                    pairs.append((current_dt, " ".join(clean_dds), " ".join(raw_dds)))
                current_dt = extract_clean_text(tag, remove_links=False)
                clean_dds = []
                raw_dds = []
            elif tag.name == "dd" and current_dt is not None:
                c_text = extract_clean_text(tag, remove_links=True)
                r_text = extract_clean_text(tag, remove_links=False)
                if c_text:
                    clean_dds.append(c_text)
                if r_text:
                    raw_dds.append(r_text)
        if current_dt is not None and (clean_dds or raw_dds):
            pairs.append((current_dt, " ".join(clean_dds), " ".join(raw_dds)))

    address_keywords = ["所在地", "住所", "本社"]
    tel_keywords = ["電話", "TEL", "tel", "連絡先"]
    ceo_keywords = ["代表", "社長", "CEO", "ＣＥＯ", "最高経営責任者", "取締役会長", "代表執行役"]

    for label, clean_val, raw_val in pairs:
        label_upper = label.upper()

        if any(k in label for k in address_keywords) and not address:
            # 所在地セル内に電話番号が同居している場合は先に生テキストから電話番号も確保
            if not tel:
                tel_in_addr = re.search(r"(?<!FAX[\.．:：\s])(0\d{1,4}-\d{1,4}-\d{3,4})", raw_val)
                if tel_in_addr:
                    tel = tel_in_addr.group(1)

            m = re.search(r"〒?\s*(\d{3}-\d{4})\s*(.+)", clean_val)
            if m:
                candidate_addr = clean_address(m.group(2))
                if candidate_addr:
                    postal_code = m.group(1)
                    address = candidate_addr
            else:
                candidate_addr = clean_address(clean_val)
                if len(candidate_addr) >= 5:
                    address = candidate_addr

        elif any(k in label for k in tel_keywords) and not tel:
            m = re.search(r"(0\d{1,4}-\d{1,4}-\d{3,4})", raw_val)
            if m:
                tel = m.group(1)

        elif any(k.upper() in label_upper for k in ceo_keywords) and not ceo:
            # 「代表メッセージ」などの見出し行は除外
            if "メッセージ" not in label and "挨拶" not in label:
                candidate_ceo = clean_ceo(clean_val)
                if candidate_ceo:
                    ceo = candidate_ceo

    # 3. 表・定義リストで取れなかった項目をページ全体テキスト（<a>除去版）から補完
    body_copy = BeautifulSoup(str(soup), "html.parser")
    for tag in body_copy.find_all(["header", "footer", "nav", "script", "style"]):
        tag.decompose()
    raw_text = body_copy.get_text("\n", strip=True)

    for a in body_copy.find_all(["a", "button"]):
        a.decompose()
    clean_text = body_copy.get_text("\n", strip=True)

    if not tel:
        tel_matches = re.findall(r"(?<!FAX[\.．:：\s])(0\d{1,4}-\d{1,4}-\d{3,4})", raw_text)
        tel = tel_matches[0] if tel_matches else ""
    if not address:
        addr_match = re.search(r"〒?\s*(\d{3}-\d{4})\s+([^\n]{5,60})", clean_text)
        if addr_match:
            postal_code = addr_match.group(1)
            address = clean_address(addr_match.group(2))

    return postal_code, address, tel, ceo


def apply_address_rule(rule, soup):
    """ドメイン専用の住所抽出ルールを適用する"""
    if not soup:
        return "", "", ""

    rule_type = rule.get("type")
    if rule_type == "css_selector":
        elements = soup.select(rule["selector"])
        if not elements and rule.get("fallback_selector"):
            elements = soup.select(rule["fallback_selector"])
        if elements:
            # まず個別要素（先頭の本社ブロック）を優先評価し、郵便番号と住所が別要素に分かれている場合のみ結合テキストにフォールバック
            candidates = [
                (extract_clean_text(el, remove_links=False), extract_clean_text(el, remove_links=True))
                for el in elements
            ] + [
                (
                    " ".join(extract_clean_text(el, remove_links=False) for el in elements),
                    " ".join(extract_clean_text(el, remove_links=True) for el in elements),
                )
            ]
            for raw_text, clean_text in candidates:
                tel_match = re.search(r"(?<!FAX[\.．:：\s])(0\d{1,4}-\d{1,4}-\d{3,4})", raw_text)
                found_tel = tel_match.group(1) if tel_match else ""
                postal, addr = parse_postal_and_address(clean_text)
                if addr and (postal or any(pref in addr for pref in ["都", "道", "府", "県", "市", "区"])):
                    return postal, addr, found_tel

    elif rule_type == "heading_next_tag":
        keywords = rule.get("heading_keywords", [])
        next_tag_name = rule.get("next_tag", "p")
        for kw in keywords:
            for tag in soup.find_all(["h1", "h2", "h3", "h4", "h5", "h6", "dt", "th", "strong", "div", "span", "p"]):
                tag_text = tag.get_text(" ", strip=True)
                if kw in tag_text and len(tag_text) < 60:
                    for next_p in tag.find_all_next(next_tag_name, limit=5):
                        if next_p == tag:
                            continue
                        p_text = extract_clean_text(next_p, remove_links=True)
                        if not p_text or kw in p_text:
                            continue
                        postal, addr = parse_postal_and_address(p_text)
                        if addr and len(addr) >= 5:
                            return postal, addr, ""

    return "", "", ""


def apply_ceo_rule(rule, soup):
    """ドメイン専用の代表者抽出ルールを適用する"""
    if not soup:
        return ""

    rule_type = rule.get("type")

    if rule_type == "table_or_dl_first_item":
        label_kws = rule.get("label_keywords", ["取締役", "役員", "代表"])
        # dl (dt/dd) および table (th/td) から対象ラベルを探し、先頭項目を取得
        candidates = []
        for dl in soup.find_all("dl"):
            current_dt = None
            for tag in dl.find_all(["dt", "dd"]):
                if tag.name == "dt":
                    current_dt = extract_clean_text(tag, remove_links=False)
                elif tag.name == "dd" and current_dt:
                    if any(k in current_dt for k in label_kws):
                        candidates.append(tag)
        for tr in soup.find_all("tr"):
            cells = tr.find_all(["th", "td"])
            if len(cells) >= 2:
                label = extract_clean_text(cells[0], remove_links=False)
                if any(k in label for k in label_kws):
                    candidates.extend(cells[1:])

        for cell in candidates:
            # リスト(li)や段落(p)や改行で区切られている場合は先頭（または代表を含む行）を取得
            items = [extract_clean_text(li, remove_links=True) for li in cell.find_all(["li", "p"])]
            if not items:
                cell_copy = BeautifulSoup(str(cell), "html.parser")
                for a in cell_copy.find_all(["a", "button", "script", "style"]):
                    a.decompose()
                items = [line.strip() for line in cell_copy.get_text("\n", strip=True).splitlines() if line.strip()]
            items = [clean_ceo(it) for it in items if clean_ceo(it)]
            if items:
                for it in items:
                    if any(k in it.upper() for k in ["代表", "社長", "CEO"]):
                        return it
                return items[0]

    elif rule_type == "card_sub_selectors":
        cards = soup.select(rule["card_selector"])
        sub_sels = rule.get("sub_selectors", [])
        filter_kws = [k.upper() for k in rule.get("filter_keywords", [])]
        extracted_cards = []
        for card in cards:
            parts = []
            for sel in sub_sels:
                sub_el = card.select_one(sel)
                if sub_el:
                    txt = extract_clean_text(sub_el, remove_links=False)
                    if txt:
                        parts.append(txt)
            if not parts:
                txt = extract_clean_text(card, remove_links=False)
                if txt:
                    parts.append(txt)
            combined = clean_ceo(" ".join(parts))
            if combined:
                extracted_cards.append(combined)

        if extracted_cards:
            if filter_kws:
                for c in extracted_cards:
                    if any(kw in c.upper() for kw in filter_kws):
                        return c
            return extracted_cards[0]

    elif rule_type == "list_item_span":
        items = soup.select(rule["item_selector"])
        span_sel = rule.get("span_selector", "span")
        filter_kws = [k.upper() for k in rule.get("filter_keywords", ["代表", "社長", "会長", "CEO"])]
        for li in items:
            li_text = extract_clean_text(li, remove_links=True)
            if any(kw in li_text.upper() for kw in filter_kws):
                spans = [extract_clean_text(s, remove_links=True) for s in li.select(span_sel)]
                spans = [s for s in spans if s and s not in ("代表者", "役員")]
                # li全体テキスト（ラベル「代表者」を除去したもの）の方が役職＋氏名を完全に含んでいる場合はそちらを優先
                cleaned_li = clean_ceo(re.sub(r"^代表者[\s　:：]*", "", li_text))
                cleaned_spans = clean_ceo(" ".join(spans)) if spans else ""
                if cleaned_spans and len(cleaned_spans) >= len(cleaned_li):
                    return cleaned_spans
                if cleaned_li:
                    return cleaned_li
                if cleaned_spans:
                    return cleaned_spans

    elif rule_type == "table_row":
        rows = soup.select(rule["row_selector"])
        filter_kws = [k.upper() for k in rule.get("filter_keywords", ["代表", "社長", "会長", "CEO"])]
        fallback_first = ""
        for tr in rows:
            cells = [extract_clean_text(c, remove_links=True) for c in tr.find_all(["th", "td"])]
            cells = [c for c in cells if c]
            if not cells:
                continue
            row_text = clean_ceo(" ".join(cells))
            if not fallback_first and len(cells) >= 2:
                fallback_first = row_text
            if any(kw in row_text.upper() for kw in filter_kws):
                return row_text
        if fallback_first:
            return fallback_first

    return ""
