# Corporate Info & Terms Checker Pipeline

企業サイトの **利用規約・`robots.txt` の事前審査** から、審査を通過した企業のみを対象とした **会社概要・連絡先（住所・電話番号・代表者・メールアドレス・問い合わせURL・Instagram）の自動抽出** までを一気通貫で行う Python ツールです。

## 主な特徴

- **コンプライアンス重視の2段階安全設計**
  - アクセス前に `urllib.robotparser` で `robots.txt` を確認し、禁止されているURL・サブページは自動スキップ
  - `check_terms.py` により各サイトの「利用規約」「サイトポリシー」「免責事項」を事前探索し、「スクレイピング」「自動収集」「クローリング」等の禁止文言がないか審査
  - 審査通過企業のみを `input_ok.csv` に自動出力し、グレー判定（要目視確認）は `review_needed.csv` に分離
- **高速・高精度なハイブリッド取得**
  - 第1段階：`requests` + `BeautifulSoup` による高速2階層探索
  - 第2段階：JS描画が必要なサイトのみ `Playwright`（Chromium）を遅延起動して自動フォールバック（タイムアウト15秒・部分HTMLフォールバック対応）
  - 特定ドメイン専用の抽出ルール辞書（`rules.py`）を汎用ロジックより最優先で適用可能
- **データクレンジング & レジューム機能**
  - `<table>` / `<dl>` 両対応、`<a>` リンクテキストや「新規タブで開く」「アクセスマップ」「TEL/FAX」等のノイズ自動除去
  - 1社ごとに `output.csv` へ逐次保存し、中断時は処理済みURLを自動スキップして途中から再開

---

## 処理フローとアーキテクチャ

```text
[input.csv]
    │
    ▼  (1) 利用規約・robots.txt の事前審査
check_terms.py ──┬──▶ terms_check.csv   （全社の審査結果）
                 ├──▶ review_needed.csv （グレー判定・要目視確認のみ）
                 └──▶ input_ok.csv      （審査OKのみ抽出）
                          │
                          ▼  (2) 企業情報・連絡先のスクレイピング
                 company_scraper.py ──▶ output.csv （最終結果・11列）

※ run_pipeline.py を実行すると (1) → (2) を一括実行します。
```

### モジュール構成

循環依存のない一方向レイヤー構造で責任分離しています。

```text
rules.py  ──▶  fetcher.py  ──▶  extractor.py  ──▶  company_scraper.py  ◀──  run_pipeline.py
                                                                                ▲
                                                                          check_terms.py
```

| ファイル | 役割 |
| :--- | :--- |
| `rules.py` | User-Agent、探索優先キーワード、特定ドメイン専用抽出ルール辞書（`DOMAIN_RULES`） |
| `fetcher.py` | `robots.txt` 判定（キャッシュ付き）、`requests` 取得、`Playwright` 取得・`BrowserManager` |
| `extractor.py` | `<table>` / `<dl>` 汎用抽出、専用ルール適用、メール・問い合わせURL・Instagram抽出、テキストクレンジング |
| `company_scraper.py` | 2階層探索・フォールバック制御、レジューム機能、CSV逐次保存 |
| `check_terms.py` | 利用規約・サイトポリシー探索、禁止文言チェック、`input_ok.csv` / `review_needed.csv` 出力 |
| `run_pipeline.py` | `check_terms.py` → `company_scraper.py` の統合エントリーポイント |

---

## セットアップ

**対応環境**: Python 3.10 以上

```bash
# 1. 依存パッケージのインストール
pip install -r requirements.txt

# 2. Playwright用ブラウザ（Chromium）のインストール
playwright install chromium

# 3. 入力CSVの作成（サンプルをコピーして編集）
cp input.example.csv input.csv
```

### 入力ファイル形式（`input.csv`）

```csv
企業名,URL
サンプル株式会社,https://example.com/
テスト株式会社,https://example.org/
```

---

## 使い方

### パターンA：規約審査からスクレイピングまで一括実行（推奨）

```bash
python run_pipeline.py
```

### パターンB：個別実行・オプション指定

```bash
# 1. 利用規約チェックのみ実行（terms_check.csv / review_needed.csv / input_ok.csv を生成）
python check_terms.py

# 2. 審査通過リスト（input_ok.csv）のみスクレイピング実行
python run_pipeline.py --skip-check

# 任意の入力・出力CSVを指定してスクレイピング実行
python company_scraper.py --input input_ok.csv --output output.csv
```

---

## 出力CSV（`output.csv`）の列構成

| 列名 | 内容 |
| :--- | :--- |
| `企業名` | 入力CSVの企業名 |
| `トップURL` | 入力CSVのURL（レジューム判定キー） |
| `取得先URL` | 実際に情報を抽出したページURL |
| `郵便番号` | 抽出した郵便番号（`XXX-XXXX`） |
| `住所` | クレンジング済みの所在地 |
| `電話番号` | 抽出した代表電話番号（FAX除外） |
| `代表者` | 抽出した代表者名・役職 |
| `ステータス` | `成功(requests)` / `成功(Playwright)` / `成功(専用ルール-...)` / `成功(連絡先のみ)` / `robots.txt禁止(スキップ)` / `要目視確認` 等 |
| `メールアドレス` | `mailto:` または本文から抽出した有効なメールアドレス（ダミー・画像ファイル除外） |
| `問い合わせURL` | 公式お問い合わせフォーム・ヘルプページのURL |
| `Instagram` | 公式 Instagram プロフィールURL（投稿単体・シェアリンク除外） |

---

## 免責事項 / Disclaimer

- 本ツールは **技術検証・学習および適正な業務効率化** を目的として公開しています。
- 実際の利用にあたっては、対象ウェブサイトの **利用規約・`robots.txt`・関連法令（著作権法・個人情報保護法等）** を必ず確認・遵守し、サーバーに過度な負荷をかけないよう適切な間隔（アクセス制御）を守ってご利用ください。
- 本ツールの使用によって生じたいかなる損害・トラブルについても、作者は一切の責任を負いません。
