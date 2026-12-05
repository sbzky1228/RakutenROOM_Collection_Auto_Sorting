"""テスト共通の部品（スプレッドシート・Claude Code・LINEには接続しない）"""
import re

import pytest

from collection_naming import name_cleaner
from collection_naming.config import Settings
from collection_naming.models import ItemRow

LIST_HEADER = ['ItemURL', 'ShopCode', 'ItemID', 'ItemCode', 'ItemName', 'CollectionName', 'CollectionGenre',
               'PostStatus', 'PostedDate', 'CollectionStatus', 'CollectedDate']
KITCHEN = '買ってよかったキッチンツール｜もう手放せない名脇役'
PAN = '一生ものの鍋とフライパン｜料理が楽しくなる名品だけ'
BATTLE = '全巻一気読みしたい、今話題のバトル漫画'
FURUSATO = 'ふるさと納税で頼んでよかった返礼品｜食材から日用品まで'

_RANGE = re.compile(r"^'(.+?)'(?:!([A-Z]+)(\d+))?$")


def make_row(row_number: int, item_code: str, item_name: str, collection: str = '', shop_code: str = '') -> ItemRow:
    clean = name_cleaner.clean(item_name)
    return ItemRow(row_number, shop_code or item_code.split(':')[0], item_code, item_name, clean,
                   name_cleaner.book_series_key(item_name), collection)


def list_row(item_code: str, item_name: str, collection: str = '') -> list[str]:
    """「リスト」シートの1行（末尾の空セルはAPIと同じく省く）"""
    shop, item_id = item_code.split(':')
    row = [f'https://item.rakuten.co.jp/{shop}/{item_id}/', shop, item_id, item_code, item_name,
           collection, '', '未', '', '未', '']
    while row and row[-1] == '':
        row.pop()
    return row


class _Request:
    def __init__(self, action):
        self._action = action

    def execute(self):
        return self._action()


def _column_index(letters: str) -> int:
    index = 0
    for ch in letters:
        index = index * 26 + ord(ch) - 64
    return index - 1


class FakeSheets:
    """Google Sheets API の代わり。タブごとの値をメモリに持ち、書き込みを記録する"""

    def __init__(self, tabs: dict[str, list[list]]):
        self.tabs = {name: [list(row) for row in rows] for name, rows in tabs.items()}
        self.writes: list[tuple[str, str]] = []   # (操作, 範囲)
        self.formulas: dict[tuple[str, int, int], str] = {}   # (タブ, 行, 列0始まり) → 数式（表示値は tabs 側）

    def spreadsheets(self):
        return self

    def values(self):
        return self

    def _parse(self, range_: str):
        m = _RANGE.match(range_)
        assert m, f'想定外の範囲: {range_}'
        tab, column, row = m.groups()
        return tab, (_column_index(column) if column else None), (int(row) if row else None)

    def _set(self, tab: str, row: int, column: int, value):
        rows = self.tabs[tab]
        while len(rows) < row:
            rows.append([])
        while len(rows[row - 1]) <= column:
            rows[row - 1].append('')
        rows[row - 1][column] = value

    def get(self, spreadsheetId, range=None, fields=None, valueRenderOption='FORMATTED_VALUE'):
        if range is None:
            return _Request(lambda: {'sheets': [{'properties': {'title': name}} for name in self.tabs]})
        tab, _, _ = self._parse(range)

        def action():
            values = [list(row) for row in self.tabs[tab]]
            if valueRenderOption == 'FORMULA':
                for (formula_tab, row, column), formula in self.formulas.items():
                    if formula_tab == tab and row <= len(values):
                        values[row - 1] += [''] * (column + 1 - len(values[row - 1]))
                        values[row - 1][column] = formula
            return {'values': values} if values else {}
        return _Request(action)

    def batchUpdate(self, spreadsheetId, body):
        def action():
            if 'requests' in body:
                for request in body['requests']:
                    title = request['addSheet']['properties']['title']
                    self.tabs[title] = []
                    self.writes.append(('addSheet', title))
                return {}
            assert body['valueInputOption'] == 'RAW'
            for data in body['data']:
                tab, column, row = self._parse(data['range'])
                assert len(data['values']) == 1 and len(data['values'][0]) == 1, 'セル単位で書き込むこと'
                self._set(tab, row, column, data['values'][0][0])
                self.writes.append(('batchUpdate', data['range']))
            return {}
        return _Request(action)

    def update(self, spreadsheetId, range, valueInputOption, body):
        def action():
            tab, _, _ = self._parse(range)
            self.tabs[tab] = [list(row) for row in body['values']]
            self.writes.append(('update', range))
            return {}
        return _Request(action)

    def append(self, spreadsheetId, range, valueInputOption, insertDataOption, body):
        def action():
            tab, _, _ = self._parse(range)
            self.tabs[tab] += [list(row) for row in body['values']]
            self.writes.append(('append', range))
            return {}
        return _Request(action)


@pytest.fixture
def settings(tmp_path) -> Settings:
    return Settings(base_dir=tmp_path, spreadsheet_id='sheet-id', service_account_path='key.json',
                    line_channel_access_token='token', line_user_id='user')
