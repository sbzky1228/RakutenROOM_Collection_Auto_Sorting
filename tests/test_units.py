"""部品ごとのテスト（設計書 4.10 の T-01〜T-15、T-21〜T-27、T-29）"""
import json
import subprocess
from datetime import datetime
from types import SimpleNamespace

import pytest
import requests

from collection_naming import (claude_runner, furusato_detector, line_notifier, name_cleaner, name_normalizer,
                               rule_engine, rule_validator, target_filter)
from collection_naming.models import STATUS_PARTIAL, Decision, Rule, RunSummary
from conftest import BATTLE, FURUSATO, KITCHEN, PAN, make_row

SHOP_REGEX = r'^f\d{6}-'
NAME_PATTERNS = ['【ふるさと納税】', 'ふるさと納税']


# ------------------------------------------------------------
# name_cleaner
# ------------------------------------------------------------
def test_t01_clean_removes_market_prefix_and_shop_name():
    assert name_cleaner.clean('【楽天市場】商品名：ショップ名') == '商品名'


def test_clean_removes_store_prefix():
    assert name_cleaner.clean('楽天ブックス: カグラバチ 11 - 外薗健 - 4970000000000') == 'カグラバチ 11 - 外薗健 - 4970000000000'
    assert name_cleaner.clean('【楽天市場】楽天Kobo電子書籍ストア: 結界師への転生 (2)：楽天Kobo') == '結界師への転生 (2)'


def test_t02_series_key_with_brackets_and_parenthesized_volume():
    assert name_cleaner.series_key('結界師への転生 (2) 【電子限定おまけ付き】 - 装一 - 123') == '結界師への転生'


def test_t03_series_key_with_plain_volume():
    assert name_cleaner.series_key('カグラバチ 11 - 外薗健 - 4970000000000') == 'カグラバチ'


@pytest.mark.parametrize('name', ['結界師への転生（３）', '結界師への転生 第3巻', '結界師への転生 3巻', '結界師への転生 上'])
def test_series_key_volume_variations(name):
    assert name_cleaner.series_key(name) == '結界師への転生'


@pytest.mark.parametrize('name', ['お金の大学 - 両学長 - 9784000000000', '貝印 ターナー', 'Anker PowerCore 10000'])
def test_t04_series_key_none_without_volume(name):
    assert name_cleaner.series_key(name) is None


# ------------------------------------------------------------
# target_filter
# ------------------------------------------------------------
def _select(rows):
    return target_filter.select(rows, ['お探しのページが見つかりません'], ['楽天市場 |'])


def test_t05_row_with_collection_name_is_not_target():
    targets, excluded = _select([make_row(2, 'shop:a', '【楽天市場】貝印 ターナー：店', KITCHEN)])
    assert targets == [] and excluded == []


def test_t06_non_item_rows_are_excluded():
    rows = [
        make_row(2, 'kobo:x', '楽天Kobo電子書籍ストア: お探しのページが見つかりません'),
        make_row(3, 'grande:top', '楽天市場 | グランデワイルド - 釣具のお店'),
        make_row(4, 'grande:top2', '【楽天市場】楽天市場 | グランデワイルド：グランデワイルド'),
        make_row(5, '', ''),
        make_row(6, 'shop:b', '【楽天市場】OXO サラダスピナー：店'),
    ]
    targets, excluded = _select(rows)
    assert [row.row_number for row in targets] == [6]
    assert [row.row_number for row, _ in excluded] == [2, 3, 4]


# ------------------------------------------------------------
# rule_engine
# ------------------------------------------------------------
def test_t07_item_code_rule_wins_over_keyword():
    row = make_row(2, 'shop:pan', '【楽天市場】バッラリーニ フライパン 28cm：店')
    rules = [
        Rule('R0001', 'keyword', 'フライパン', PAN, True),
        Rule('R0002', 'item_code', 'shop:pan', KITCHEN, True),
    ]
    decision = rule_engine.match(row, rules)
    assert (decision.collection_name, decision.rule_id, decision.method) == (KITCHEN, 'R0002', 'rule')


def test_series_rule_matches_other_volume():
    row = make_row(2, 'kobo:k12', '楽天Kobo電子書籍ストア: カグラバチ 12 - 外薗健 - 123')
    assert rule_engine.match(row, [Rule('R0001', 'series', 'カグラバチ', BATTLE, True)]).collection_name == BATTLE


def test_t08_keywords_pointing_to_different_collections_are_not_used():
    row = make_row(2, 'shop:x', '【楽天市場】フライパン用 ターナー：店')
    rules = [Rule('R0001', 'keyword', 'フライパン', PAN, True), Rule('R0002', 'keyword', 'ターナー', KITCHEN, True)]
    assert rule_engine.match(row, rules) is None
    assert rule_engine.match(row, rules[:1]).collection_name == PAN


def test_disabled_rule_is_ignored():
    row = make_row(2, 'shop:x', '【楽天市場】フライパン：店')
    assert rule_engine.match(row, [Rule('R0001', 'keyword', 'フライパン', PAN, False)]) is None


# ------------------------------------------------------------
# rule_validator
# ------------------------------------------------------------
def _claude(row, collection, keywords=()):
    return Decision(row.item_code, row.row_number, collection, 'claude', None, False, 0.9, '', tuple(keywords))


def _make_rules(decisions, target_rows, existing, rules=(), stopwords=('送料無料',)):
    rows_by_number = {row.row_number: row for row in [*existing, *target_rows]}
    return rule_validator.make_rules(decisions, rows_by_number, existing, decisions, list(rules),
                                     list(stopwords), '2026-11-15 21:00:00')


def test_make_rules_registers_item_code_series_and_safe_keyword():
    existing = [make_row(2, 'shop:p1', '【楽天市場】バッラリーニ フライパン：店', PAN),
                make_row(3, 'kobo:k1', '楽天Kobo電子書籍ストア: カグラバチ 1 - 外薗健 - 1', BATTLE)]
    pan = make_row(10, 'shop:p2', '【楽天市場】ティファール フライパン 26cm：店')
    manga = make_row(11, 'kobo:s1', '楽天Kobo電子書籍ストア: サカモトデイズ 1 - 鈴木祐斗 - 2')
    rules = _make_rules([_claude(pan, PAN, ['フライパン']), _claude(manga, BATTLE)], [pan, manga], existing)
    assert [(r.rule_id, r.rule_type, r.key, r.collection_name) for r in rules] == [
        ('R0001', 'item_code', 'shop:p2', PAN),
        ('R0002', 'keyword', 'フライパン', PAN),
        ('R0003', 'item_code', 'kobo:s1', BATTLE),
        ('R0004', 'series', 'サカモトデイズ', BATTLE),
    ]
    assert all(r.enabled and r.source == 'claude' for r in rules)


def test_t09_keyword_used_in_another_collection_is_not_registered():
    existing = [make_row(2, 'shop:p1', '【楽天市場】フライパン：店', PAN),
                make_row(3, 'shop:t1', '【楽天市場】フライパン用 ターナー：店', KITCHEN)]
    row = make_row(10, 'shop:p2', '【楽天市場】鉄 フライパン：店')
    rules = _make_rules([_claude(row, PAN, ['フライパン'])], [row], existing)
    assert [r.rule_type for r in rules] == ['item_code']


def test_t10_stopword_is_not_registered():
    existing = [make_row(2, 'shop:p1', '【楽天市場】送料無料 フライパン：店', PAN)]
    row = make_row(10, 'shop:p2', '【楽天市場】送料無料 鉄 フライパン：店')
    rules = _make_rules([_claude(row, PAN, ['送料無料', '鉄'])], [row], existing)
    assert [r.rule_type for r in rules] == ['item_code']   # 「鉄」は1文字、「送料無料」は除外語


def test_keyword_needs_existing_row_and_no_conflict_in_this_run():
    existing = [make_row(2, 'shop:p1', '【楽天市場】フライパン：店', PAN)]
    a = make_row(10, 'shop:a', '【楽天市場】アイマスク：店')
    b = make_row(11, 'shop:b', '【楽天市場】卵焼き フライパン：店')
    c = make_row(12, 'shop:c', '【楽天市場】フライパン 収納ラック：店')
    decisions = [_claude(a, '新しい名前｜テスト', ['アイマスク']), _claude(b, PAN, ['フライパン']), _claude(c, KITCHEN)]
    rules = _make_rules(decisions, [a, b, c], existing)
    assert [r.rule_type for r in rules] == ['item_code', 'item_code', 'item_code']


def test_make_rules_does_not_revive_disabled_rule():
    row = make_row(10, 'shop:a', '【楽天市場】アイマスク：店')
    disabled = Rule('R0007', 'item_code', 'shop:a', PAN, False)
    assert _make_rules([_claude(row, PAN)], [row], [], rules=[disabled]) == []
    assert _make_rules([_claude(row, KITCHEN)], [row], [], rules=[disabled])[0].rule_id == 'R0008'


def test_t11_rule_conflicting_with_manual_edit_is_disabled():
    rows = [make_row(2, 'shop:a', '【楽天市場】蒸し器：店', PAN),
            make_row(3, 'shop:b', '【楽天市場】貝印 ターナー：店', KITCHEN)]
    rules = [Rule('R0001', 'item_code', 'shop:a', KITCHEN, True), Rule('R0002', 'keyword', 'ターナー', KITCHEN, True)]
    updated, disabled = rule_validator.disable_conflicts(rules, rows)
    assert [r.rule_id for r in disabled] == ['R0001']
    assert [r.enabled for r in updated] == [False, True]
    assert '自動無効化' in updated[0].note and '行2' in updated[0].note


def test_seed_rules_skip_series_spanning_collections():
    rows = [make_row(2, 'kobo:k1', '楽天Kobo電子書籍ストア: カグラバチ 1 - 外薗健 - 1', BATTLE),
            make_row(3, 'kobo:k2', '楽天Kobo電子書籍ストア: カグラバチ 2 - 外薗健 - 2', BATTLE),
            make_row(4, 'kobo:m1', '楽天Kobo電子書籍ストア: まざった作品 1 - 著者 - 3', BATTLE),
            make_row(5, 'kobo:m2', '楽天Kobo電子書籍ストア: まざった作品 2 - 著者 - 4', PAN)]
    rules = rule_validator.make_seed_rules(rows, [], '2026-11-15 21:00:00')
    assert [r.key for r in rules if r.rule_type == 'item_code'] == ['kobo:k1', 'kobo:k2', 'kobo:m1', 'kobo:m2']
    assert [r.key for r in rules if r.rule_type == 'series'] == ['カグラバチ']
    assert {r.source for r in rules} == {'seed'}


# ------------------------------------------------------------
# name_normalizer
# ------------------------------------------------------------
def _decision(row_number, name, is_new):
    return Decision(f'shop:{row_number}', row_number, name, 'claude', None, is_new, 0.9, '')


def test_t12_new_name_differing_only_in_width_becomes_existing():
    result = name_normalizer.unify([_decision(2, '買ってよかったキッチンツール|もう手放せない 名脇役', True)], [KITCHEN])
    assert (result[0].collection_name, result[0].is_new_collection) == (KITCHEN, False)


def test_t13_same_new_name_in_different_notation_is_merged():
    result = name_normalizer.unify([_decision(2, '在宅ワークのリラックスグッズ｜疲れをとる', True),
                                    _decision(3, '在宅ワークの リラックスグッズ|疲れをとる', False)], [KITCHEN])
    assert {d.collection_name for d in result} == {'在宅ワークのリラックスグッズ｜疲れをとる'}
    assert all(d.is_new_collection for d in result)


# ------------------------------------------------------------
# claude_runner
# ------------------------------------------------------------
def _fake_run(stdout='', returncode=0, calls=None):
    def run(args, **kwargs):
        if calls is not None:
            calls.append((args, kwargs))
        return SimpleNamespace(stdout=stdout, stderr='', returncode=returncode)
    return run


def _output(results):
    return json.dumps({'type': 'result', 'is_error': False, 'structured_output': {'results': results}})


def _result(code, name, **extra):
    return {'item_code': code, 'collection_name': name, 'is_new_collection': False, 'confidence': 0.95,
            'reason': '理由', 'keywords': [], **extra}


@pytest.fixture
def claude_settings(settings, monkeypatch):
    monkeypatch.setattr(claude_runner, 'resolve_command', lambda command: 'claude')
    return settings


def test_t14_exit_code_1_returns_no_decisions_without_exception(claude_settings):
    rows = [make_row(2, 'shop:a', '【楽天市場】ターナー：店')]
    result = claude_runner.judge(rows, {KITCHEN: []}, claude_settings, run=_fake_run('', returncode=1))
    assert result.decisions == [] and result.error


def test_judge_handles_timeout_and_login_error(claude_settings):
    rows = [make_row(2, 'shop:a', '【楽天市場】ターナー：店')]

    def timeout(args, **kwargs):
        raise subprocess.TimeoutExpired(args, 1)
    assert claude_runner.judge(rows, {}, claude_settings, run=timeout).error

    stdout = json.dumps({'is_error': True, 'result': 'Failed to authenticate: OAuth session expired'})
    result = claude_runner.judge(rows, {}, claude_settings, run=_fake_run(stdout, returncode=1))
    assert result.unavailable and result.decisions == []


def test_judge_reports_missing_command(settings, monkeypatch):
    monkeypatch.setattr(claude_runner, 'resolve_command', lambda command: None)
    result = claude_runner.judge([make_row(2, 'shop:a', 'x')], {}, settings, run=_fake_run())
    assert result.unavailable and result.decisions == []


def test_t15_unknown_item_code_and_invalid_names_are_dropped(claude_settings):
    rows = [make_row(2, 'shop:a', '【楽天市場】ターナー：店'), make_row(3, 'shop:b', '【楽天市場】フライパン：店'),
            make_row(4, 'shop:c', '【楽天市場】鍋：店'), make_row(5, 'shop:a', '【楽天市場】ターナー：店')]
    stdout = _output([
        _result('shop:a', KITCHEN, keywords=['ターナー', 'x', 'y'], confidence=3),
        _result('shop:zzz', KITCHEN),     # 入力にない商品コード
        _result('shop:b', ''),            # 名前が空
        _result('shop:c', 'あ' * 51),     # 長すぎる
    ])
    result = claude_runner.judge(rows, {KITCHEN: ['貝印 ターナー']}, claude_settings, run=_fake_run(stdout))
    assert result.error is None
    assert [(d.row_number, d.collection_name) for d in result.decisions] == [(2, KITCHEN), (5, KITCHEN)]
    assert result.decisions[0].keyword_candidates == ('ターナー', 'x')
    assert result.decisions[0].confidence == 1.0


def test_judge_passes_data_by_stdin_and_disables_tools(claude_settings):
    calls = []
    rows = [make_row(2, 'shop:a', '【楽天市場】ターナー：店')]
    claude_runner.judge(rows, {KITCHEN: ['貝印 ターナー']}, claude_settings, run=_fake_run(_output([]), calls=calls))
    args, kwargs = calls[0]
    assert args[args.index('--tools') + 1] == ''
    assert json.loads(args[args.index('--json-schema') + 1])['required'] == ['results']
    assert '"item_code": "shop:a"' in kwargs['input'] and KITCHEN in kwargs['input'] and FURUSATO in kwargs['input']
    assert not any('ターナー' in arg for arg in args)   # 商品データはコマンドラインに載せない


# ------------------------------------------------------------
# furusato_detector
# ------------------------------------------------------------
def test_t21_name_with_furusato_mark():
    row = make_row(2, 'shop:a', '【楽天市場】【ふるさと納税】トイレットペーパー：北海道〇〇市')
    assert furusato_detector.is_furusato(row, NAME_PATTERNS, SHOP_REGEX)


def test_t22_municipality_shop_code():
    row = make_row(2, 'f011002-sa:1', '【楽天市場】蒸し器：札幌市', shop_code='f011002-sa')
    assert furusato_detector.is_furusato(row, NAME_PATTERNS, SHOP_REGEX)


def test_t23_ordinary_shop_code():
    row = make_row(2, 'freshshop:1', '【楽天市場】蒸し器：フレッシュショップ', shop_code='freshshop')
    assert not furusato_detector.is_furusato(row, NAME_PATTERNS, SHOP_REGEX)


# ------------------------------------------------------------
# line_notifier
# ------------------------------------------------------------
def _summary(new_count: int, dry_run: bool = False) -> RunSummary:
    summary = RunSummary(run_at=datetime(2026, 11, 29, 21, 12), dry_run=dry_run, report_path='reports/20261129_2112.md')
    rows = [make_row(2, 'shop:0', '【楽天市場】貝印 ターナー：店')]
    decisions = [Decision('shop:0', 2, KITCHEN, 'rule', 'R0001', False, 1.0, '')]
    for i in range(new_count):
        rows += [make_row(10 + i * 2, f'shop:n{i}', f'【楽天市場】新商品{i}の長い長い長い長い長い長い長い長い長い長い長い商品名：店'),
                 make_row(11 + i * 2, f'shop:m{i}', f'【楽天市場】二つ目の商品{i}：店')]
        decisions += [Decision(row.item_code, row.row_number, f'新コレクション{i}｜テスト', 'claude', None, True, 0.9, '')
                      for row in rows[-2:]]
    summary.rows_by_number = {row.row_number: row for row in rows}
    summary.targets = rows
    summary.decisions = decisions
    summary.written = [] if dry_run else decisions
    return summary


def test_t25_message_with_two_new_collections():
    message = line_notifier.build_message(_summary(2))
    assert message.startswith('【楽天ROOM コレクション名付与】\n2026/11/29 21:12 実行')
    assert '実行結果：成功' in message
    assert 'コレクション名を書き込んだ件数：5件' in message
    assert '新規コレクション名：あり（2件）' in message
    assert '・新コレクション0｜テスト\n  例：新商品0の長い' in message
    assert message.count('例：') == 2
    assert all(len(line) <= len('  例：') + 30 for line in message.splitlines() if line.startswith('  例：'))
    assert message.endswith('詳細：reports/20261129_2112.md')


def test_t26_message_without_new_collection():
    message = line_notifier.build_message(_summary(0))
    assert '新規コレクション名：なし' in message and '例：' not in message


def test_t27_message_limits_new_collections_to_ten():
    message = line_notifier.build_message(_summary(15), max_new_collections=10)
    assert '新規コレクション名：あり（15件）' in message
    assert message.count('例：') == 10 and 'ほか5件（レポート参照）' in message
    assert len(message) <= 5000


def test_message_for_dry_run_and_partial():
    summary = _summary(1, dry_run=True)
    summary.status, summary.status_reason = STATUS_PARTIAL, '2件が未処理（Claude Code の判定に失敗）'
    message = line_notifier.build_message(summary)
    assert message.startswith('【ドライラン】【楽天ROOM コレクション名付与】')
    assert '書き込む予定の件数：3件' in message
    assert '実行結果：一部未処理\n理由：2件が未処理' in message


def test_t29_send_retries_once_and_never_raises(settings):
    calls = []

    def post_500(url, headers, json, timeout):
        calls.append((url, headers, json, timeout))
        return SimpleNamespace(status_code=500, text='error')
    ok, error = line_notifier.send('本文', settings, post=post_500)
    assert (ok, len(calls)) == (False, 2) and 'HTTP 500' in error
    url, headers, body, timeout = calls[0]
    assert url == 'https://api.line.me/v2/bot/message/push' and timeout == 10
    assert headers['Authorization'] == 'Bearer token'
    assert body == {'to': 'user', 'messages': [{'type': 'text', 'text': '本文'}]}

    def post_error(url, **kwargs):
        raise requests.ConnectionError('接続できない')
    assert line_notifier.send('本文', settings, post=post_error)[0] is False


def test_send_succeeds_and_requires_settings(settings):
    assert line_notifier.send('本文', settings, post=lambda *a, **k: SimpleNamespace(status_code=200, text='{}')) == (True, '')
    settings.line_user_id = ''
    ok, error = line_notifier.send('本文', settings, post=lambda *a, **k: pytest.fail('送ってはいけない'))
    assert not ok and 'LINE_USER_ID' in error


# ------------------------------------------------------------
# レビューでの指摘への対応
# ------------------------------------------------------------
def test_clean_keeps_colon_in_book_title():
    assert name_cleaner.clean('楽天ブックス: 転生したらスライムだった件：外伝 3 - 著者 - 978') == '転生したらスライムだった件：外伝 3 - 著者 - 978'
    assert name_cleaner.book_series_key('楽天ブックス: 転生したらスライムだった件：外伝 3 - 著者 - 978') == '転生したらスライムだった件:外伝'


@pytest.mark.parametrize('name', ['【楽天市場】スニーカー 25：靴の店', '【楽天市場】Tシャツ キッズ 160：服の店',
                                  '【楽天市場】洗剤 詰め替え (400)：店', '【楽天市場】iPhoneケース iPhone 15：店'])
def test_series_key_is_only_for_books(name):
    assert name_cleaner.book_series_key(name) is None


def test_symbol_only_names_are_not_merged():
    assert name_normalizer.normalize('！！') != name_normalizer.normalize('？？')


def test_nonzero_exit_code_is_failure_even_with_valid_output(claude_settings):
    rows = [make_row(2, 'shop:a', '【楽天市場】ターナー：店')]
    result = claude_runner.judge(rows, {}, claude_settings, run=_fake_run(_output([_result('shop:a', KITCHEN)]), returncode=1))
    assert result.decisions == [] and '終了コード 1' in result.error


def test_child_env_keeps_user_settings(monkeypatch):
    monkeypatch.setenv('CLAUDECODE', '1')
    monkeypatch.setenv('CLAUDE_CODE_ENTRYPOINT', 'sdk')
    monkeypatch.setenv('CLAUDE_CODE_GIT_BASH_PATH', r'C:\Git\bin\bash.exe')
    env = claude_runner._child_env()
    assert 'CLAUDECODE' not in env and 'CLAUDE_CODE_ENTRYPOINT' not in env
    assert env['CLAUDE_CODE_GIT_BASH_PATH'] == r'C:\Git\bin\bash.exe'
