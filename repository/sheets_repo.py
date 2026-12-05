"""
スプレッドシートの読み書き

- 「リスト」タブに書き込むのは CollectionName 列の空欄セルだけ（セル単位のバッチ更新）
- 「仕分けルール」「仕分けログ」タブは、このプログラムが追加・管理する
- 列は見出し名で探す（並び順が変わっても動く）
"""
import logging
import time

import httplib2
from google.auth.exceptions import TransportError
from google.oauth2 import service_account
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

from collection_naming import name_cleaner
from collection_naming.config import Settings
from collection_naming.models import Decision, ItemRow, Rule

SCOPES = ['https://www.googleapis.com/auth/spreadsheets']
LIST_REQUIRED_COLUMNS = ['ItemCode', 'ItemName', 'CollectionName']
RULE_HEADER = ['rule_id', 'rule_type', 'key', 'collection_name', 'source', 'enabled', 'created_at', 'note']
LOG_HEADER = ['run_at', 'item_code', 'clean_name', 'collection_name', 'method', 'rule_id',
              'is_new_collection', 'confidence', 'reason', 'written']
RULE_TYPES = ('item_code', 'series', 'keyword')
RETRY_STATUS = (429, 500, 502, 503, 504)
RETRY_WAITS_SEC = (5, 15, 45)
# 通信の一時的な失敗（スリープ復帰直後の名前解決の失敗など）
NETWORK_ERRORS = (OSError, httplib2.HttpLib2Error, TransportError)
_ENABLED_TRUE = {'TRUE', '1', 'YES', 'Y', 'ON', '有効', '○', '✓'}
_ENABLED_FALSE = {'FALSE', '0', 'NO', 'N', 'OFF', '無効', '×', ''}
logger = logging.getLogger('collection_naming')


class SheetsError(Exception):
    """スプレッドシートの読み書きができなかった"""


def column_letter(index: int) -> str:
    """0始まりの列番号をA1形式の列名にする（0 → A、26 → AA）"""
    letters = ''
    index += 1
    while index:
        index, rem = divmod(index - 1, 26)
        letters = chr(65 + rem) + letters
    return letters


def _quote(tab: str) -> str:
    return "'" + tab.replace("'", "''") + "'"


def _cell(row: list, index: int | None) -> str:
    if index is None or index >= len(row) or row[index] is None:
        return ''
    return str(row[index])


def parse_enabled(text: str) -> bool | None:
    """enabled 列の値を読む。TRUE/FALSE のどちらとも読めなければ None"""
    value = str(text).strip().upper()
    if value in _ENABLED_TRUE:
        return True
    if value in _ENABLED_FALSE:
        return False
    return None


def _bool_text(value: bool) -> str:
    return 'TRUE' if value else 'FALSE'


class SheetsRepo:
    def __init__(self, service, settings: Settings, sleep=time.sleep):
        self.service = service
        self.spreadsheet_id = settings.spreadsheet_id
        self.sheet_name = settings.sheet_name
        self.rules_sheet_name = settings.rules_sheet_name
        self.log_sheet_name = settings.log_sheet_name
        self._sleep = sleep
        self._list_col: dict[str, int] = {}       # 「リスト」の見出し名 → 列番号
        self._rule_header: list[str] = []         # 「仕分けルール」の見出し（シート上の並び）

    @classmethod
    def connect(cls, settings: Settings) -> 'SheetsRepo':
        if not settings.spreadsheet_id or not settings.service_account_path:
            raise SheetsError('.env に SPREADSHEET_ID と SERVICE_ACCOUNT_PATH を設定してください')
        try:
            creds = service_account.Credentials.from_service_account_file(
                settings.service_account_path, scopes=SCOPES)
            service = build('sheets', 'v4', credentials=creds, cache_discovery=False)
        except Exception as e:
            raise SheetsError(f'スプレッドシートに接続できません: {e}') from e
        return cls(service, settings)

    # ------------------------------------------------------------
    # 共通
    # ------------------------------------------------------------
    def _execute(self, request_factory, action: str, retry: bool = True):
        """
        APIを呼ぶ。一時的なエラー・クォータ超過・通信の失敗は、待って3回まで再試行する
        retry=False は、失敗に見えてもサーバー側で反映済みのことがある追記用（再試行で二重に追記しない）
        """
        for wait in (*(RETRY_WAITS_SEC if retry else ()), None):
            try:
                return request_factory().execute()
            except HttpError as e:
                if e.resp.status not in RETRY_STATUS or wait is None:
                    raise SheetsError(f'{action}に失敗しました: {e}') from e
            except NETWORK_ERRORS as e:
                if wait is None:
                    raise SheetsError(f'{action}に失敗しました: {type(e).__name__}: {e}') from e
            logger.warning('%sが一時的に失敗したため、%d秒後に再試行します', action, wait)
            self._sleep(wait)

    def _values(self):
        return self.service.spreadsheets().values()

    def _get_values(self, tab: str, formulas: bool = False) -> list[list]:
        """タブの値を読む。formulas=True なら、数式のセルは表示値ではなく数式そのものを返す"""
        render = 'FORMULA' if formulas else 'FORMATTED_VALUE'
        result = self._execute(
            lambda: self._values().get(spreadsheetId=self.spreadsheet_id, range=_quote(tab),
                                       valueRenderOption=render),
            f'「{tab}」の読み込み')
        return result.get('values', [])

    def _tab_titles(self) -> list[str]:
        result = self._execute(
            lambda: self.service.spreadsheets().get(
                spreadsheetId=self.spreadsheet_id, fields='sheets.properties.title'),
            'タブ一覧の取得')
        return [sheet['properties']['title'] for sheet in result.get('sheets', [])]

    def _ensure_tab(self, tab: str, header: list[str]):
        """タブがなければ作り、見出しがなければ書く"""
        if tab not in self._tab_titles():
            self._execute(
                lambda: self.service.spreadsheets().batchUpdate(
                    spreadsheetId=self.spreadsheet_id,
                    body={'requests': [{'addSheet': {'properties': {'title': tab}}}]}),
                f'「{tab}」タブの作成')
        if not self._get_values(tab):
            self._execute(
                lambda: self._values().update(
                    spreadsheetId=self.spreadsheet_id, range=f'{_quote(tab)}!A1',
                    valueInputOption='RAW', body={'values': [header]}),
                f'「{tab}」の見出しの書き込み')

    def _append(self, tab: str, rows: list[list]):
        if not rows:
            return
        self._execute(
            lambda: self._values().append(
                spreadsheetId=self.spreadsheet_id, range=f'{_quote(tab)}!A1',
                valueInputOption='RAW', insertDataOption='INSERT_ROWS', body={'values': rows}),
            f'「{tab}」への追記', retry=False)

    # ------------------------------------------------------------
    # 「リスト」
    # ------------------------------------------------------------
    def _read_list(self, formulas: bool = False) -> tuple[list[list], dict[str, int]]:
        values = self._get_values(self.sheet_name, formulas)
        header = [str(v).strip() for v in values[0]] if values else []
        missing = [name for name in LIST_REQUIRED_COLUMNS if name not in header]
        if missing:
            raise SheetsError(f'「{self.sheet_name}」の1行目に必須列が見つかりません: {", ".join(missing)}')
        return values, {name: index for index, name in reversed(list(enumerate(header))) if name}

    def load_rows(self) -> list[ItemRow]:
        """「リスト」の全行を読み込む"""
        values, self._list_col = self._read_list()
        col = self._list_col
        rows = []
        for row_number, row in enumerate(values[1:], start=2):
            item_name = _cell(row, col['ItemName'])
            clean_name = name_cleaner.clean(item_name)
            rows.append(ItemRow(
                row_number=row_number,
                shop_code=_cell(row, col.get('ShopCode')).strip(),
                item_code=_cell(row, col['ItemCode']).strip(),
                item_name=item_name,
                clean_name=clean_name,
                series_key=name_cleaner.book_series_key(item_name),
                collection_name=_cell(row, col['CollectionName']).strip(),
            ))
        return rows

    def write_collection_names(self, decisions: list[Decision]
                               ) -> tuple[list[Decision], list[tuple[Decision, str]]]:
        """
        CollectionName の空欄セルに書き込む
        書き込み直前にシートを読み直し、まだ空欄で ItemCode が判定時と同じ行だけを書き込む
        （表示が空でも数式が入っているセルは空欄とみなさない）

        Returns:
            (書き込んだ判定, 書き込まなかった判定と理由)
        """
        if not decisions:
            return [], []
        values, col = self._read_list(formulas=True)
        if any(col[name] != self._list_col.get(name) for name in ('ItemCode', 'CollectionName')):
            raise SheetsError(f'「{self.sheet_name}」の列の並びが読み込み時から変わったため、書き込みを中止しました')

        name_col = column_letter(col['CollectionName'])
        written, skipped, data = [], [], []
        for decision in decisions:
            row = values[decision.row_number - 1] if decision.row_number <= len(values) else []
            if _cell(row, col['ItemCode']).strip() != decision.item_code:
                skipped.append((decision, '行がずれている（ItemCode が判定時と違う）'))
            elif _cell(row, col['CollectionName']).strip():
                skipped.append((decision, '書き込み直前に確認したら、すでに値が入っていた'))
            else:
                data.append({
                    'range': f'{_quote(self.sheet_name)}!{name_col}{decision.row_number}',
                    'values': [[decision.collection_name]],
                })
                written.append(decision)

        if data:
            self._execute(
                lambda: self._values().batchUpdate(
                    spreadsheetId=self.spreadsheet_id, body={'valueInputOption': 'RAW', 'data': data}),
                'CollectionName の書き込み')
        return written, skipped

    # ------------------------------------------------------------
    # 「仕分けルール」
    # ------------------------------------------------------------
    def load_rules(self, create_if_missing: bool) -> list[Rule]:
        """
        ルール辞書を読み込む。タブがないときは、create_if_missing なら作る（どちらの場合も空の辞書を返す）
        種類が不明・キーが空など使えない行も、rule_id の採番のため enabled=False として返す（シートは変えない）
        """
        if self.rules_sheet_name not in self._tab_titles():
            if create_if_missing:
                self._ensure_tab(self.rules_sheet_name, RULE_HEADER)
            self._rule_header = list(RULE_HEADER)
            return []
        values = self._get_values(self.rules_sheet_name)
        if not values:
            if create_if_missing:
                self._ensure_tab(self.rules_sheet_name, RULE_HEADER)
            self._rule_header = list(RULE_HEADER)
            return []

        header = [str(v).strip() for v in values[0]]
        missing = [name for name in RULE_HEADER if name not in header]
        if missing:
            raise SheetsError(f'「{self.rules_sheet_name}」の1行目に列が見つかりません: {", ".join(missing)}')
        self._rule_header = header
        col = {name: header.index(name) for name in RULE_HEADER}

        rules = []
        for row_number, row in enumerate(values[1:], start=2):
            if not any(str(value).strip() for value in row):
                continue  # 空行
            rule_type = _cell(row, col['rule_type']).strip().lower()
            key = _cell(row, col['key']).strip()
            enabled = parse_enabled(_cell(row, col['enabled']))
            if rule_type not in RULE_TYPES or not key:
                logger.warning('「%s」の%d行目は種類（%s）かキーが正しくないため使いません',
                               self.rules_sheet_name, row_number, rule_type or '空')
                enabled = False
            elif enabled is None:
                logger.warning('「%s」の%d行目の enabled（%s）が TRUE/FALSE ではないため、無効として扱います',
                               self.rules_sheet_name, row_number, _cell(row, col['enabled']))
            rules.append(Rule(
                rule_id=_cell(row, col['rule_id']).strip(),
                rule_type=rule_type,
                key=key,
                collection_name=_cell(row, col['collection_name']).strip(),
                enabled=bool(enabled),
                source=_cell(row, col['source']).strip(),
                created_at=_cell(row, col['created_at']).strip(),
                note=_cell(row, col['note']),
                row_number=row_number,
            ))
        return rules

    def disable_rules(self, rules: list[Rule]):
        """無効にしたルールの enabled と note を、読み込んだときの行に書き換える"""
        values = self._get_values(self.rules_sheet_name)
        header = [str(v).strip() for v in values[0]] if values else []
        if header != self._rule_header:
            raise SheetsError(f'「{self.rules_sheet_name}」の列が読み込み時から変わったため、無効化を書き込みませんでした')
        id_col, key_col = header.index('rule_id'), header.index('key')
        data = []
        for rule in rules:
            row_number = rule.row_number
            row = values[row_number - 1] if 0 < row_number <= len(values) else []
            # 読み込み後に人が行を並べ替え・削除していたら、別の行を書き換えないよう飛ばす
            if _cell(row, id_col).strip() != rule.rule_id or _cell(row, key_col).strip() != rule.key:
                logger.warning('ルール %s（%s）の行が見つからないため、無効化をシートに書き込みませんでした',
                               rule.rule_id or '（rule_idなし）', rule.key)
                continue
            for name, value in (('enabled', _bool_text(False)), ('note', rule.note)):
                column = column_letter(self._rule_header.index(name))
                data.append({'range': f'{_quote(self.rules_sheet_name)}!{column}{row_number}', 'values': [[value]]})
        if data:
            self._execute(
                lambda: self._values().batchUpdate(
                    spreadsheetId=self.spreadsheet_id, body={'valueInputOption': 'RAW', 'data': data}),
                'ルールの無効化')

    def append_rules(self, rules: list[Rule]):
        """新しいルールを追記する"""
        rows = []
        for rule in rules:
            record = {
                'rule_id': rule.rule_id, 'rule_type': rule.rule_type, 'key': rule.key,
                'collection_name': rule.collection_name, 'source': rule.source,
                'enabled': _bool_text(rule.enabled), 'created_at': rule.created_at, 'note': rule.note,
            }
            rows.append([record.get(name, '') for name in self._rule_header])
        self._append(self.rules_sheet_name, rows)

    # ------------------------------------------------------------
    # 「仕分けログ」
    # ------------------------------------------------------------
    def append_logs(self, records: list[dict]):
        """実行ログを追記する（タブがなければ作る）"""
        if not records:
            return
        self._ensure_tab(self.log_sheet_name, LOG_HEADER)
        self._append(self.log_sheet_name, [[record.get(name, '') for name in LOG_HEADER] for record in records])
