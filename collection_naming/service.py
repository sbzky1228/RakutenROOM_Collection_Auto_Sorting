"""処理全体の司令塔（load → validate rules → classify → write → learn & report → notify）"""
import logging
from datetime import datetime, timedelta, timezone

from collection_naming import (claude_runner, furusato_detector, line_notifier, name_normalizer, report_writer,
                               rule_engine, rule_validator, target_filter)
from collection_naming.config import Settings
from collection_naming.models import STATUS_FAILED, STATUS_PARTIAL, Decision, ItemRow, Rule, RunSummary

JST = timezone(timedelta(hours=9))
LOG_NAME_LENGTH = 50
logger = logging.getLogger('collection_naming')


def now_jst() -> datetime:
    return datetime.now(JST)


def _is_furusato(row: ItemRow, settings: Settings) -> bool:
    return furusato_detector.is_furusato(row, settings.furusato_name_patterns, settings.furusato_shop_regex)


def build_collections(rows: list[ItemRow], examples: int) -> dict[str, list[str]]:
    """「リスト」に入っている CollectionName の一覧と、それぞれの商品例を作る"""
    collections: dict[str, list[str]] = {}
    for row in rows:
        if row.collection_name:
            names = collections.setdefault(row.collection_name, [])
            if len(names) < examples and row.clean_name and row.clean_name not in names:
                names.append(row.clean_name)
    return collections


def _classify(summary: RunSummary, rows: list[ItemRow], rules: list[Rule], settings: Settings, judge):
    """対象行を、ふるさと納税の判別 → 辞書 → Claude Code の順で判定する"""
    collections = build_collections(rows, settings.examples_per_collection)
    summary.targets, summary.excluded = target_filter.select(
        rows, settings.non_item_contains, settings.non_item_prefixes)

    # 同じ商品が別の行ですでにコレクションに入っていれば、それに合わせる（同じ商品は必ず同じコレクション）
    known: dict[str, set[str]] = {}
    for row in rows:
        if row.collection_name and row.item_code:
            known.setdefault(row.item_code, set()).add(row.collection_name)

    decisions: list[Decision] = []
    pending: list[ItemRow] = []
    for row in summary.targets:
        if _is_furusato(row, settings):
            decisions.append(Decision(row.item_code, row.row_number, settings.furusato_collection,
                                      'furusato', None, False, 1.0, 'ふるさと納税の返礼品'))
            continue
        if len(known.get(row.item_code, ())) == 1:
            decisions.append(Decision(row.item_code, row.row_number, next(iter(known[row.item_code])),
                                      'rule', None, False, 1.0, '同じ商品コードの既存の行に合わせた'))
            continue
        decision = rule_engine.match(row, rules)
        if decision:
            decisions.append(decision)
        else:
            pending.append(row)

    failures = []
    calls = 0
    for start in range(0, len(pending), max(1, settings.claude_batch_size)):
        batch = pending[start:start + max(1, settings.claude_batch_size)]
        if not summary.claude_available:
            summary.not_written += [(row, 'Claude Code が使えないため未判定') for row in batch]
            continue
        calls += 1
        result = judge(batch, collections, settings)
        if result.error:
            logger.warning('Claude Code の判定に失敗: %s', result.error)
            failures.append(result.error)
            if result.unavailable:
                summary.claude_available = False
            summary.not_written += [(row, f'Claude Code の判定に失敗（{result.error}）') for row in batch]
            continue
        decided = {decision.row_number for decision in result.decisions}
        summary.not_written += [(row, 'Claude Code が結果を返さなかった（名前が空・長すぎる場合を含む）')
                                for row in batch if row.row_number not in decided]
        decisions += result.decisions
        # 次のバッチでも同じ新規名が選ばれるよう、今回付いた名前を候補に加える
        for decision in result.decisions:
            names = collections.setdefault(decision.collection_name, [])
            row = summary.rows_by_number[decision.row_number]
            if len(names) < settings.examples_per_collection and row.clean_name not in names:
                names.append(row.clean_name)

    existing_names = list(build_collections(rows, 0))
    summary.decisions = name_normalizer.unify(decisions, existing_names)
    if not summary.targets:
        summary.claude_status = '呼び出しなし（対象の行がない）'
    elif not pending:
        summary.claude_status = '呼び出しなし（辞書とふるさと納税の判別ですべて決まった）'
    elif not summary.claude_available:
        summary.claude_status = f'使えない（{failures[0]}）'
    elif failures:
        summary.claude_status = f'{calls}回中{len(failures)}回失敗（{failures[0]}）'
    else:
        summary.claude_status = f'正常（{calls}回呼び出し）'


def _log_records(summary: RunSummary) -> list[dict]:
    run_at = summary.run_at.strftime('%Y-%m-%d %H:%M:%S')
    written = {decision.row_number for decision in summary.written}
    records = []
    for decision in summary.decisions:
        row = summary.rows_by_number[decision.row_number]
        records.append({
            'run_at': run_at, 'item_code': decision.item_code, 'clean_name': row.clean_name[:LOG_NAME_LENGTH],
            'collection_name': decision.collection_name, 'method': decision.method,
            'rule_id': decision.rule_id or '', 'is_new_collection': 'TRUE' if decision.is_new_collection else 'FALSE',
            'confidence': decision.confidence, 'reason': decision.reason,
            'written': 'TRUE' if decision.row_number in written else 'FALSE',
        })
    decided = {decision.row_number for decision in summary.decisions}
    for row, reason in summary.not_written:
        if row.row_number not in decided:
            records.append({
                'run_at': run_at, 'item_code': row.item_code, 'clean_name': row.clean_name[:LOG_NAME_LENGTH],
                'method': 'skipped', 'is_new_collection': 'FALSE', 'reason': reason, 'written': 'FALSE',
            })
    return records


def _process(summary: RunSummary, settings: Settings, repo_factory, judge):
    dry_run = summary.dry_run

    # 1. load
    repo = repo_factory()
    rows = repo.load_rows()
    rules = repo.load_rules(create_if_missing=not dry_run)
    summary.rows_by_number = {row.row_number: row for row in rows}
    # ふるさと納税の行は判別ルールで決まるため、辞書の検証・登録の材料にしない
    existing_rows = [row for row in rows if row.collection_name and not _is_furusato(row, settings)]
    logger.info('読み込み: %d行、ルール%d件', len(rows), len(rules))

    # 2. validate rules
    rules, summary.disabled_rules = rule_validator.disable_conflicts(rules, existing_rows)
    if summary.disabled_rules and not dry_run:
        try:
            repo.disable_rules(summary.disabled_rules)
        except Exception as e:
            summary.errors.append(f'ルールの無効化をシートに反映できませんでした（今回の判定では無効として扱った）: {e}')

    # 3. classify
    _classify(summary, rows, rules, settings, judge)
    logger.info('対象%d件、判定%d件、対象外%d件', len(summary.targets), len(summary.decisions), len(summary.excluded))

    # 4. write
    if not dry_run:
        try:
            summary.written, skipped = repo.write_collection_names(summary.decisions)
        except Exception as e:
            summary.status = STATUS_FAILED
            summary.status_reason = f'シートに書き込めませんでした: {e}'
            summary.errors.append(summary.status_reason)
            summary.not_written += [(summary.rows_by_number[d.row_number], '書き込みを中止した') for d in summary.decisions]
            return
        summary.not_written += [(summary.rows_by_number[d.row_number], reason) for d, reason in skipped]
        logger.info('書き込み%d件、スキップ%d件', len(summary.written), len(skipped))

    # 5. learn（ふるさと納税と判定されたものはルールにしない）
    # 書き込みは済んでいるので、ここから先の失敗は記録だけして実行結果は変えない
    try:
        furusato = name_normalizer.normalize(settings.furusato_collection)
        learn_from = [d for d in summary.effective
                      if d.method == 'claude' and name_normalizer.normalize(d.collection_name) != furusato]
        summary.added_rules = rule_validator.make_rules(
            learn_from, summary.rows_by_number, existing_rows, summary.effective, rules,
            settings.keyword_stopwords, summary.run_at.strftime('%Y-%m-%d %H:%M:%S'))
        if not dry_run:
            repo.append_rules(summary.added_rules)
    except Exception as e:
        logger.exception('ルールを登録できませんでした')
        summary.errors.append(f'ルールを登録できませんでした: {e}')
        summary.added_rules = []
    if not dry_run:
        try:
            repo.append_logs(_log_records(summary))
        except Exception as e:
            logger.exception('実行ログをシートに残せませんでした')
            summary.errors.append(f'実行ログをシートに残せませんでした: {e}')


def _finish_status(summary: RunSummary):
    if summary.status == STATUS_FAILED:
        return
    done = {decision.row_number for decision in summary.effective}
    remaining = [row for row in summary.targets if row.row_number not in done]
    if remaining:
        reasons = [reason for row, reason in summary.not_written if row.row_number == remaining[0].row_number]
        summary.status = STATUS_PARTIAL
        summary.status_reason = f'{len(remaining)}件が未処理（{reasons[0] if reasons else "理由不明"}）'


def run(settings: Settings, repo_factory, *, dry_run: bool = False, notify: bool = True,
        judge=None, send=None, now: datetime | None = None) -> RunSummary:
    """
    1回分の処理を最後まで行う。途中で例外が起きても、レポートの出力とLINE通知は必ず行う

    Args:
        repo_factory: SheetsRepo を作る関数（接続の失敗も「失敗」として通知できるよう、中で呼ぶ）
        judge / send: テストで差し替えるためのもの。省略時は Claude Code とLINEを使う
    """
    judge = judge or claude_runner.judge
    send = send or line_notifier.send
    summary = RunSummary(run_at=now or now_jst(), dry_run=dry_run)
    try:
        _process(summary, settings, repo_factory, judge)
        _finish_status(summary)
    except Exception as e:
        logger.exception('想定外のエラーで途中終了しました')
        summary.status = STATUS_FAILED
        summary.status_reason = f'{type(e).__name__}: {e}'[:300]
        summary.errors.append(summary.status_reason)

    will_notify = notify and settings.line_notify_enabled
    try:
        report_writer.assign_path(summary, settings.base_dir)
        report_writer.write(summary, settings.base_dir, settings.review_confidence)
    except Exception as e:
        logger.exception('レポートを出力できませんでした')
        summary.report_path = ''
        summary.errors.append(f'レポートを出力できませんでした: {e}')

    if will_notify:
        try:
            ok, error = send(line_notifier.build_message(summary, settings.line_max_new_collections), settings)
        except Exception as e:  # 通知の失敗で実行結果を変えない
            ok, error = False, type(e).__name__
        if ok:
            logger.info('LINEに通知しました')
        else:
            logger.warning('LINE通知を送れませんでした: %s', error)
            summary.errors.append(f'LINE通知を送れませんでした: {error}')
            try:
                report_writer.write(summary, settings.base_dir, settings.review_confidence)
            except Exception:
                logger.exception('レポートを更新できませんでした')

    logger.info('実行結果: %s %s', summary.status, summary.status_reason)
    return summary


def seed(settings: Settings, repo_factory, *, dry_run: bool = False) -> list[Rule]:
    """導入時に一度だけ、既存の行から辞書（item_code と series）を作る"""
    repo = repo_factory()
    rows = repo.load_rows()
    rules = repo.load_rules(create_if_missing=not dry_run)
    existing_rows = [row for row in rows if row.collection_name and not _is_furusato(row, settings)]
    new_rules = rule_validator.make_seed_rules(existing_rows, rules, now_jst().strftime('%Y-%m-%d %H:%M:%S'))
    if not dry_run:
        repo.append_rules(new_rules)
    return new_rules
