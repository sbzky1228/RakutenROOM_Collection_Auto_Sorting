# 楽天ROOM コレクション名 自動付与

スプレッドシート「楽天_お気に入り商品一覧」のタブ「リスト」で、`CollectionName` が空欄の商品行にコレクション名を書き込むツールです。ルール辞書と Claude Code（ヘッドレスモード）で名前を決め、結果をLINEに通知します。Windowsタスクスケジューラで2週間に1回、無人で動かす想定です。

仕様は [rakuten_room_collection_naming_spec_v4.md](rakuten_room_collection_naming_spec_v4.md) を参照してください。

- **書き込むのは `CollectionName` の空欄セルだけ**です。値が入っているセルや、ほかの列には書き込みません
- 楽天ROOMは操作しません（コレクションへの登録は `RakutenRoom_Collection_Registration` が担当）
- 管理用のタブ「仕分けルール」「仕分けログ」は、初回の実行時に同じスプレッドシートへ自動で追加します

## セットアップ

1. パッケージを入れる

   ```bash
   python -m venv .venv
   ```

   ```bash
   .venv\Scripts\pip install -r requirements.txt
   ```

   `.venv` がない場合、バッチファイルはPCに入っている Python をそのまま使います。

2. `.env.example` をコピーして `.env` を作り、次の4つを設定する

   | 項目 | 内容 |
   | --- | --- |
   | `SPREADSHEET_ID` | スプレッドシートのID |
   | `SERVICE_ACCOUNT_PATH` | サービスアカウントの鍵（JSON）のパス。スプレッドシートに「編集者」で共有しておく |
   | `LINE_CHANNEL_ACCESS_TOKEN` | LINE公式アカウントのチャネルアクセストークン（長期） |
   | `LINE_USER_ID` | 通知先の自分のユーザーID（公式アカウントを友だち追加しておく） |

3. Claude Code にログインする（ターミナルで `claude` を起動し、`/login`）。ログインしていないと、辞書で決まる分しか処理されません

4. LINE通知を確かめる

   ```bash
   python -X utf8 -m cli.name_collections --test-notify
   ```

## 使い方

```bash
python -X utf8 -m cli.name_collections --seed
```

導入時に一度だけ実行します。既存の行から辞書（商品コードとシリーズ名）を作り、「仕分けルール」タブに登録します。何度実行しても同じルールは増えません。

```bash
python -X utf8 -m cli.name_collections --dry-run
```

判定とレポートだけ行います。スプレッドシートには何も書き込みません（管理用タブの作成・辞書の登録・ログの追記もしません）。`--seed --dry-run` とすると、登録される件数だけ確認できます。

```bash
python -X utf8 -m cli.name_collections
```

本実行です。`--no-notify` を付けるとLINE通知を送りません。

実行すると `reports/YYYYMMDD_HHMM.md` にレポートが出ます。「新しく付けたコレクション名」「事後確認」を見て、違うと思ったら「リスト」の `CollectionName` を手で書き換えてください。次回の実行で、矛盾するルールは自動で無効になります。

## 判定の順番

1. **ふるさと納税の判別**：商品名に「ふるさと納税」を含むか、ショップコードが `f`＋数字6桁＋`-` で始まる商品は、品目に関係なく専用コレクションに入れる
2. **辞書**：商品コード → シリーズ名 → キーワードの順に「仕分けルール」を当てる
3. **Claude Code**：残りをまとめて渡し、既存のコレクションから選ぶか、新しい名前を付けさせる。結果は辞書に登録する

## タスクスケジューラの設定

| 項目 | 設定 |
| --- | --- |
| トリガー | 毎週、間隔「2」週、曜日と時刻を指定 |
| 操作 | `scripts\run_collection_naming.bat` を実行 |
| セキュリティ | 「ユーザーがログオンしているときのみ実行する」（Claude Code のログイン情報を使うため） |
| 条件 | 「タスクを実行するためにスリープを解除する」にチェック |
| 設定 | 「スケジュールされた時刻にタスクを開始できなかった場合、すぐにタスクを実行する」にチェック |
| 設定 | 「タスクを停止するまでの時間」1時間 |

バッチファイルの出力は `logs\collection_naming.log` に、詳細ログは `logs\collection_naming_detail.log` に残ります。

## 設定（config.yaml）

タブ名、Claude Code のモデルや1回に渡す件数、対象外にする商品名、キーワードルールにしない語、ふるさと納税の専用コレクション名などを変えられます。各項目の説明は [config.yaml](config.yaml) のコメントを参照してください。

## 設計書と違うところ

| 項目 | 設計書 | このプログラム | 理由 |
| --- | --- | --- | --- |
| 新しい名前の長さの上限 | 60文字 | 50文字（`MAX_COLLECTION_NAME_LENGTH`） | 楽天ROOMのコレクション名は50文字までで、登録ツールは50文字を超える名前を対象外にするため |
| 対象外の商品名の設定 | `NON_ITEM_PATTERNS` | `NON_ITEM_CONTAINS`（含む）と `NON_ITEM_PREFIXES`（で始まる） | 「含む」と「で始まる」で判定方法が違うため |
| ドライラン | ログの written=FALSE | スプレッドシートには一切書き込まない | 試しに何度実行しても辞書やログが汚れないようにするため |
| ログの method 列 | rule / claude / skipped | furusato を追加 | ふるさと納税の判別で決まったことを区別するため |
| 辞書の検証と登録 | 全行が材料 | ふるさと納税の行は材料にしない | 返礼品が専用コレクションに入ることで、「トイレットペーパー」などのキーワードルールが無効になるのを防ぐため |
| 商品コード・シリーズ名のルール登録 | 常に登録 | 既存データや今回の判定と矛盾する場合、人が無効にした同じルールがある場合は登録しない | 次回すぐ無効になるルールを増やさないため |
| Claude Code の起動 | `claude -p` | `--tools ""`、`--strict-mcp-config`、`--no-session-persistence` を追加し、空のフォルダで実行 | ツールとMCPを確実に使わせず、このフォルダの CLAUDE.md を読み込ませないため |

## テスト

```bash
python -X utf8 -m pytest tests
```

```bash
python -m pyflakes collection_naming repository cli tests
```

スプレッドシート・Claude Code・LINEには接続しません。設計書 4.10 の T-01〜T-19、T-21〜T-29 に対応するテストが入っています（T-20 と T-30 は手動）。
