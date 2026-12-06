from urllib.parse import urlparse

# ブラウザからのアクセスに見せるヘッダー
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)
HEADERS = {"User-Agent": USER_AGENT}

# 会社概要リンクの優先度（日本語の本丸を最優先し、英語を次点にする）
PRIORITY_KEYWORDS_1 = ["会社概要", "企業概要", "法人概要", "企業情報", "運営会社", "会社案内"]
PRIORITY_KEYWORDS_2 = ["outline", "overview", "company", "profile", "corporate", "about"]

# 特定ドメイン専用の抽出ルール辞書（汎用ロジックより最優先で適用）
DOMAIN_RULES = {
    "recruit.co.jp": {
        "base_pages": ["/company/profile/"],
        "ceo_rules": [
            {
                "type": "table_or_dl_first_item",
                "path": "/company/profile/",
                "label_keywords": ["取締役", "役員", "代表"],
            },
            {
                "type": "card_sub_selectors",
                "path": "/company/leadership/",
                "card_selector": ".people-card",
                "sub_selectors": [".pc-title", ".pc-name-kanji"],
                "filter_keywords": ["代表", "社長", "CEO"],
            },
        ],
    },
    "corp.rakuten.co.jp": {
        "base_pages": ["/about/"],
        "address_rules": [
            {
                "type": "css_selector",
                "path": "/about/map/",
                "selector": ".mapInfo_text--addr p, [class*='mapInfo'][class*='addr'] p",
                "fallback_selector": ".mapInfo_text--addr, [class*='mapInfo'][class*='addr']",
            },
            {
                "type": "css_selector",
                "path": "/about/",
                "selector": ".mapInfo_text--addr p, [class*='mapInfo'][class*='addr'] p",
                "fallback_selector": ".mapInfo_text--addr, [class*='mapInfo'][class*='addr']",
            },
        ],
    },
    "dena.com": {
        "base_pages": ["/jp/company/overview.html"],
        "address_rules": [
            {
                "type": "heading_next_tag",
                "path": "/jp/company/access.html",
                "heading_keywords": ["渋谷オフィス（本社）", "渋谷オフィス"],
                "next_tag": "p",
            },
        ],
    },
    "fastretailing.com": {
        "base_pages": ["/jp/about/company/profile.html", "/jp/about/company/"],
        "ceo_rules": [
            {
                "type": "list_item_span",
                "path": "/jp/about/company/profile.html",
                "item_selector": "ul.about-profile li",
                "span_selector": "span",
                "filter_keywords": ["代表", "社長", "会長", "CEO"],
            },
            {
                "type": "table_row",
                "path": "/jp/about/company/executiveofficers.html",
                "row_selector": "table.executiveofficers tr",
                "filter_keywords": ["代表", "社長", "会長", "CEO"],
            },
        ],
    },
}


def get_domain_rule(url):
    """URLのドメインが DOMAIN_RULES に登録されていればそのルール辞書を返す"""
    netloc = urlparse(url).netloc.lower()
    for domain, rule in DOMAIN_RULES.items():
        if netloc == domain or netloc.endswith("." + domain):
            return domain, rule
    return None, None
