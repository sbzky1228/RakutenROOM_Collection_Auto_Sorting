# CLAUDE.md

スプレッドシート「リスト」の `CollectionName` 空欄にコレクション名を書き込むツール（Python）。仕様は `rakuten_room_collection_naming_spec_v4.md`、使い方と設計書との違いは `README.md` を参照。ROOMへの登録は兄弟ツール `../RakutenRoom_Collection_Registration` が担当する。

## 実行・テスト

- テスト: `python -X utf8 -m pytest tests`（シート・Claude Code・LINEに接続しない。`tests/conftest.py` の `FakeSheets` で置き換え）
- 静的チェック: `python -m pyflakes collection_naming repository cli tests`（指摘ゼロを保つ）
- ドライラン: `python -X utf8 -m cli.name_collections --dry-run --no-notify`（シートは読み取りのみ）

## 動作確認の注意（重要）

- **本実行（オプションなし）と `--seed` は実シートに書き込む。** 実行前にユーザーの許可を取る
- `CollectionName` の空欄以外のセルを変えないことが最重要の要件。書き込みは `SheetsRepo.write_collection_names` だけで行い、T-16・T-17 のテストを必ず通す
- `.env`（シートID・LINEのトークン）と鍵のJSONはコミットしない。値をログやレポートに出さない

## コーディング規約

- コメント・ログ・ユーザー向けメッセージは日本語
- シートの列は見出し名で探す（固定の列番号を使わない）
- 不要になった変数・関数・設定は残さない
- コミットメッセージは日本語で簡潔に（1行目＋箇条書き数行）
