"""シートの読み書きと処理全体のテスト（設計書 4.10 の T-16〜T-19、T-24、T-28）"""
import copy
import re

import pytest

from cli import name_collections
from collection_naming import service
from collection_naming.claude_runner import JudgeResult
from collection_naming.models import STATUS_FAILED, STATUS_PARTIAL, STATUS_SUCCESS, Decision
from conftest import BATTLE, FURUSATO, KITCHEN, LIST_HEADER, PAN, FakeSheets, list_row
from repository.sheets_repo import RULE_HEADER, SheetsRepo

NEW_NAME = '在宅ワークの疲れをとるリラックスグッズ｜一日のごほうび'


def base_list() -> list[list]:
    return [
        LIST_HEADER,
        list_row('shop:turner', '【楽天市場】貝印 ターナー：キッチンの店', KITCHEN),                         # 2
        list_row('shop:pan', '【楽天市場】バッラリーニ フライパン：鍋の店', PAN),                            # 3
        list_row('kobo:k1', '楽天Kobo電子書籍ストア: カグラバチ 1 - 外薗健 - 1', BATTLE),                    # 4
        list_row('kobo:none', '楽天Kobo電子書籍ストア: お探しのページが見つかりません'),                     # 5 対象外
        list_row('shop:turner', '【楽天市場】貝印 ターナー：キッチンの店'),                                  # 6 item_code
        list_row('kobo:k2', '楽天Kobo電子書籍ストア: カグラバチ 2 - 外薗健 - 2'),                            # 7 series
        list_row('f011002-sa:tp', '【楽天市場】【ふるさと納税】トイレットペーパー 12ロール：北海道札幌市'),  # 8 ふるさと納税
        list_row('shop:mask', '【楽天市場】めぐりズム 蒸気でホットアイマスク：ドラッグストア'),              # 9 Claude
        list_row('shop:pan2', '【楽天市場】ティファール フライパン 26cm：鍋の店'),                           # 10 Claude
    ]


def seeded_rules() -> list[list]:
    return [
        RULE_HEADER,
        ['R0001', 'item_code', 'shop:turner', KITCHEN, 'seed', 'TRUE', '2026-11-15 20:00:00', ''],
        ['R0002', 'series', 'カグラバチ', BATTLE, 'seed', 'TRUE', '2026-11-15 20:00:00', ''],
        ['R0003', 'keyword', 'トイレットペーパー', KITCHEN, 'manual', 'TRUE', '2026-11-15 20:00:00', ''],
    ]


def fake_judge(rows, collections, settings):
    names = {'shop:mask': (NEW_NAME, True, 0.6, []), 'shop:pan2': (PAN, False, 0.95, ['フライパン'])}
    return JudgeResult(decisions=[
        Decision(row.item_code, row.row_number, names[row.item_code][0], 'claude', None, names[row.item_code][1],
                 names[row.item_code][2], 'テスト', tuple(names[row.item_code][3]))
        for row in rows if row.item_code in names
    ])


class Sent:
    def __init__(self):
        self.messages = []

    def __call__(self, message, settings):
        self.messages.append(message)
        return True, ''


@pytest.fixture
def fake():
    return FakeSheets({'リスト': base_list(), '仕分けルール': seeded_rules()})


def run(settings, fake, **kwargs):
    kwargs.setdefault('judge', fake_judge)
    kwargs.setdefault('send', Sent())
    return service.run(settings, lambda: SheetsRepo(fake, settings, sleep=lambda s: None), **kwargs)


def collection_names(fake) -> dict[int, str]:
    return {n: (row[5] if len(row) > 5 else '') for n, row in enumerate(fake.tabs['リスト'], start=1) if n > 1}


# ------------------------------------------------------------
# sheets_repo
# ------------------------------------------------------------
def test_t16_cell_filled_by_human_just_before_write_is_not_overwritten(settings, fake):
    repo = SheetsRepo(fake, settings)
    rows = {row.row_number: row for row in repo.load_rows()}
    decisions = [Decision(rows[n].item_code, n, KITCHEN, 'rule', 'R0001', False, 1.0, '') for n in (6, 7, 9)]

    fake.tabs['リスト'][5].extend([''] * 3)
    fake.tabs['リスト'][5][5] = '人が先に書いた名前'                       # 行6に人が値を入れた
    fake.tabs['リスト'][8] = list_row('shop:other', '【楽天市場】別の商品：店')   # 行9が別の商品になった（行のずれ）

    written, skipped = repo.write_collection_names(decisions)
    assert [d.row_number for d in written] == [7]
    assert [(d.row_number, reason[:6]) for d, reason in skipped] == [(9, '行がずれてい'), (6, '書き込み直前')] or \
        sorted(d.row_number for d, _ in skipped) == [6, 9]
    names = collection_names(fake)
    assert (names[6], names[7], names[9]) == ('人が先に書いた名前', KITCHEN, '')


def test_write_is_aborted_when_columns_moved(settings, fake):
    repo = SheetsRepo(fake, settings)
    row = repo.load_rows()[4]
    fake.tabs['リスト'] = [['新しい列', *r] for r in fake.tabs['リスト']]
    with pytest.raises(Exception, match='列の並び'):
        repo.write_collection_names([Decision(row.item_code, row.row_number, KITCHEN, 'rule', None, False, 1.0, '')])
    assert not fake.writes


def test_t17_only_empty_collection_name_cells_are_written(settings, fake):
    before = copy.deepcopy(fake.tabs['リスト'])
    summary = run(settings, fake)
    assert summary.status == STATUS_SUCCESS

    list_writes = [range_ for _, range_ in fake.writes if range_.startswith("'リスト'")]
    assert sorted(list_writes) == sorted(f"'リスト'!F{n}" for n in (6, 7, 8, 9, 10))
    assert all(re.fullmatch(r"'リスト'!F\d+", range_) for range_ in list_writes)

    # 書き込んだセル以外は、1セルも変わっていない
    for index, old in enumerate(before):
        new = fake.tabs['リスト'][index]
        width = max(len(old), len(new))
        old, new = old + [''] * (width - len(old)), new + [''] * (width - len(new))
        changed = [column for column in range(width) if old[column] != new[column]]
        assert changed == ([5] if index + 1 in (6, 7, 8, 9, 10) else [])
        assert old[5] == '' or old[5] == new[5]


# ------------------------------------------------------------
# service
# ------------------------------------------------------------
def test_run_classifies_writes_learns_logs_and_notifies(settings, fake):
    sent = Sent()
    summary = run(settings, fake, send=sent)

    names = collection_names(fake)
    assert names[5] == ''                       # 商品ページではない行には書かない
    assert (names[6], names[7], names[9], names[10]) == (KITCHEN, BATTLE, NEW_NAME, PAN)
    assert {d.row_number: d.method for d in summary.decisions} == {
        6: 'rule', 7: 'rule', 8: 'furusato', 9: 'claude', 10: 'claude'}
    assert [row.row_number for row, _ in summary.excluded] == [5]

    # 辞書への即登録（ふるさと納税の行はルールにしない）
    added = [(r.rule_type, r.key, r.collection_name) for r in summary.added_rules]
    assert added == [('item_code', 'shop:mask', NEW_NAME), ('item_code', 'shop:pan2', PAN), ('keyword', 'フライパン', PAN)]
    assert [row[0] for row in fake.tabs['仕分けルール'][4:]] == ['R0004', 'R0005', 'R0006']
    assert all(row[4:6] == ['claude', 'TRUE'] for row in fake.tabs['仕分けルール'][4:])

    # 実行ログ
    log = fake.tabs['仕分けログ']
    assert log[0][0] == 'run_at' and len(log) == 6
    assert {row[1]: (row[4], row[9]) for row in log[1:]}['f011002-sa:tp'] == ('furusato', 'TRUE')

    # レポートと通知
    report = (settings.base_dir / summary.report_path).read_text(encoding='utf-8')
    assert NEW_NAME in report and '事後確認' in report and 'お探しのページ' in report
    assert len(sent.messages) == 1
    assert '実行結果：成功' in sent.messages[0] and 'コレクション名を書き込んだ件数：5件' in sent.messages[0]
    assert '新規コレクション名：あり（2件）' in sent.messages[0]   # ふるさと納税の専用コレクションも初回は新規


def test_second_run_is_idempotent_and_uses_learned_rules(settings, fake):
    run(settings, fake)
    fake.tabs['リスト'].append(list_row('shop:mask', '【楽天市場】めぐりズム 蒸気でホットアイマスク：ドラッグストア'))
    fake.tabs['リスト'].append(list_row('shop:pan3', '【楽天市場】鉄のフライパン 24cm：鍋の店'))
    summary = run(settings, fake, judge=lambda *a: pytest.fail('辞書で決まるので Claude Code は呼ばない'))
    assert {d.row_number: (d.method, d.collection_name) for d in summary.decisions} == {
        11: ('rule', NEW_NAME), 12: ('rule', PAN)}
    assert summary.claude_status.startswith('呼び出しなし')


def test_t24_furusato_wins_over_keyword_rule(settings, fake):
    summary = run(settings, fake)
    decision = next(d for d in summary.decisions if d.row_number == 8)
    assert (decision.collection_name, decision.method) == (FURUSATO, 'furusato')
    assert collection_names(fake)[8] == FURUSATO
    # ふるさと納税の行が別のコレクションに入っても、キーワードルールは無効にならない
    assert run(settings, fake).disabled_rules == []


def test_t18_rules_still_work_when_claude_is_unavailable(settings, fake):
    sent = Sent()
    summary = run(settings, fake, send=sent,
                  judge=lambda *a: JudgeResult(error='Claude Code が見つかりません', unavailable=True))
    names = collection_names(fake)
    assert (names[6], names[7], names[8]) == (KITCHEN, BATTLE, FURUSATO)
    assert (names[9], names[10]) == ('', '')
    assert summary.status == STATUS_PARTIAL and not summary.claude_available
    assert '実行結果：一部未処理' in sent.messages[0]
    assert 'Claude Code が使えませんでした' in (settings.base_dir / summary.report_path).read_text(encoding='utf-8')


def test_row_not_returned_by_claude_stays_empty(settings, fake):
    summary = run(settings, fake, judge=lambda rows, c, s: JudgeResult(decisions=fake_judge(rows[:1], c, s).decisions))
    assert collection_names(fake)[10] == '' and summary.status == STATUS_PARTIAL
    assert [row.row_number for row, _ in summary.not_written] == [10]


def test_manual_edit_disables_conflicting_rule(settings, fake):
    fake.tabs['リスト'][1][5] = PAN   # 人がターナーのコレクションを書き換えた
    summary = run(settings, fake)
    assert [r.rule_id for r in summary.disabled_rules] == ['R0001']
    assert fake.tabs['仕分けルール'][1][5] == 'FALSE' and '自動無効化' in fake.tabs['仕分けルール'][1][7]
    assert not any(d.rule_id == 'R0001' for d in summary.decisions)


def test_rules_and_log_tabs_are_created_on_first_run(settings):
    fake = FakeSheets({'リスト': base_list()})
    run(settings, fake)
    assert fake.tabs['仕分けルール'][0] == RULE_HEADER
    assert fake.tabs['仕分けログ'][0][0] == 'run_at'


def test_t28_exception_is_reported_as_failure_by_line(settings):
    sent = Sent()

    def broken_factory():
        raise RuntimeError('シートを読めません')
    summary = service.run(settings, broken_factory, send=sent)
    assert summary.status == STATUS_FAILED
    assert len(sent.messages) == 1 and '実行結果：失敗' in sent.messages[0] and 'シートを読めません' in sent.messages[0]


def test_line_failure_does_not_change_result(settings, fake):
    summary = run(settings, fake, send=lambda message, s: (False, 'HTTP 401'))
    assert summary.status == STATUS_SUCCESS
    assert 'LINE通知を送れませんでした' in (settings.base_dir / summary.report_path).read_text(encoding='utf-8')


def test_no_notify_option(settings, fake):
    run(settings, fake, notify=False, send=lambda *a: pytest.fail('通知してはいけない'))


def test_seed_registers_existing_rows(settings):
    fake = FakeSheets({'リスト': base_list()})
    rules = service.seed(settings, lambda: SheetsRepo(fake, settings))
    assert [(r.rule_type, r.key) for r in rules] == [
        ('item_code', 'shop:turner'), ('item_code', 'shop:pan'), ('item_code', 'kobo:k1'), ('series', 'カグラバチ')]
    assert len(fake.tabs['仕分けルール']) == 5 and fake.tabs['仕分けルール'][1][4] == 'seed'
    assert service.seed(settings, lambda: SheetsRepo(fake, settings)) == []   # 2回実行しても増えない


# ------------------------------------------------------------
# cli
# ------------------------------------------------------------
def test_t19_dry_run_writes_nothing_to_the_spreadsheet(settings, monkeypatch):
    fake = FakeSheets({'リスト': base_list()})
    before = copy.deepcopy(fake.tabs)
    sent = Sent()
    monkeypatch.setattr(name_collections, 'load_settings', lambda: settings)
    monkeypatch.setattr(name_collections, '_setup_logging', lambda logs_dir: None)
    monkeypatch.setattr(name_collections.SheetsRepo, 'connect', classmethod(lambda cls, s: SheetsRepo(fake, s)))
    monkeypatch.setattr(service.claude_runner, 'judge', fake_judge)
    monkeypatch.setattr(service.line_notifier, 'send', sent)

    assert name_collections.main(['--dry-run']) == 0
    assert fake.writes == [] and fake.tabs == before
    assert sent.messages[0].startswith('【ドライラン】') and '書き込む予定の件数' in sent.messages[0]
    reports = list((settings.base_dir / 'reports').glob('*.md'))
    assert len(reports) == 1 and 'ドライラン' in reports[0].read_text(encoding='utf-8')
    assert not (settings.logs_dir / 'collection_naming.lock').exists()


def test_second_instance_exits_without_running(settings, monkeypatch):
    monkeypatch.setattr(name_collections, 'load_settings', lambda: settings)
    monkeypatch.setattr(name_collections, '_setup_logging', lambda logs_dir: None)
    monkeypatch.setattr(service, 'run', lambda *a, **k: pytest.fail('二重起動では実行しない'))
    lock = settings.logs_dir / 'collection_naming.lock'
    assert name_collections.acquire_lock(lock)
    assert name_collections.main([]) == 0
    assert lock.exists()
