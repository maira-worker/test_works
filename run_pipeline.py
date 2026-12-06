"""
利用規約チェック（check_terms.py）と企業情報スクレイピング（company_scraper.py）を
一気通貫で安全に実行するパイプラインスクリプト。

フロー:
  1. check_terms.py で input.csv の全サイトを審査
     - 全件結果 -> terms_check.csv
     - グレー判定 -> review_needed.csv
     - 審査OK（禁止文言なし）のみ -> input_ok.csv
  2. company_scraper.py で input_ok.csv のURLだけを対象にスクレイピング実行 -> output.csv
"""

import argparse
from pathlib import Path

import check_terms
import company_scraper


def run_pipeline(skip_check=False, output_file=None):
    base_dir = Path(__file__).resolve().parent
    ok_input_file = base_dir / "input_ok.csv"
    terms_file = base_dir / "terms_check.csv"

    if skip_check:
        if not ok_input_file.exists():
            if terms_file.exists():
                ok_count = check_terms.export_ok_input(terms_file, ok_input_file)
                print(f"既存の {terms_file.name} から {ok_input_file.name}（{ok_count}件）を生成しました。")
            else:
                print(f"エラー: {ok_input_file.name} も {terms_file.name} も存在しません。先に審査を実行してください。")
                return
    else:
        ok_input_file, ok_count = check_terms.main()
        if ok_count == 0:
            print("\n審査OKの企業が0件だったため、スクレイピングを中止しました。")
            return

    print("\n" + "=" * 70)
    print(f" 審査通過リスト（{ok_input_file.name}）のスクレイピングを開始します")
    print("=" * 70)
    company_scraper.main(input_file=ok_input_file, output_file=output_file)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="利用規約審査 -> input_ok.csv -> スクレイピング実行パイプライン")
    parser.add_argument(
        "--skip-check",
        action="store_true",
        help="利用規約の再審査をスキップし、既存の input_ok.csv（または terms_check.csv）からスクレイピングのみ実行",
    )
    parser.add_argument(
        "--output",
        dest="output_file",
        default=None,
        help="スクレイピング結果の出力CSVパス（省略時は output.csv）",
    )
    args = parser.parse_args()
    run_pipeline(skip_check=args.skip_check, output_file=args.output_file)
