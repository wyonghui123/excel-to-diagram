# -*- coding: utf-8 -*-
"""MG-03 种子 ↔ 迁移清单门禁（MGI spec §4.2/§4.3，D-MGI-15 单源）。

检查：
  - 迁移模块顶层 SEED_MANIFEST 结构合法（seed_id/table/natural_key/row_count），
    禁止在 manifest 中再写 rows（与 YAML 双源）；
  - 声明表/自然键字段/行字段存在于 meta/schemas；
  - seed_id 全局唯一（YAML 与迁移不得重复声明同一 seed）；
  - YAML 种子若声明 migration/table/natural_key 则校验其指向与字段；
    未声明的历史种子产生 WARN（可登记统一基线 seed 段）；
  - 迁移模块存在 migrate/rollback 入口。

用法：
  python -m meta.tools.masterdata_seed_gate [--root .] [--json out.json] [--strict]
退出码：0 通过（无 ERROR）；1 存在 ERROR；2 配置/运行异常。
"""
from __future__ import annotations

import argparse
import ast
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from meta.tools import masterdata_common as common

_RULE = 'MG-03'
_SPEC = 'docs/specs/spec-masterdata-governance-infra-2026-12-21.md §4.2/§4.3'
_FIX_MANIFEST = (
    "在迁移模块顶层声明 SEED_MANIFEST={'seed_id','table','natural_key','row_count'}，"
    "行数据只保留迁移/YAML 一处真源")


def _schema_index(root: Path) -> Dict[str, Dict[str, set]]:
    index: Dict[str, Dict[str, set]] = {}
    schema_dir = root / 'meta' / 'schemas'
    if not schema_dir.exists():
        return index
    for path in sorted(schema_dir.glob('*.yaml')):
        try:
            data = common.load_yaml_file(path)
        except Exception:  # noqa: BLE001 - 损坏 YAML 由 schema 工具报错
            continue
        if not isinstance(data, dict):
            continue
        table = str(data.get('table_name') or data.get('id') or path.stem)
        fields = data.get('fields') or ()
        ids = {str(f.get('id')) for f in fields if isinstance(f, dict) and f.get('id')}
        cols = {str(f.get('db_column')) for f in fields
                if isinstance(f, dict) and f.get('db_column')}
        index[table] = {'fields': ids, 'db_columns': cols, 'all': ids | cols}
    return index


def _literal(node: ast.AST) -> Any:
    try:
        return ast.literal_eval(node)
    except Exception:  # noqa: BLE001
        return None


def _scan_migrations(root: Path) -> List[Dict[str, Any]]:
    """返回迁移清单信息：[{file, has_migrate, has_rollback, manifest, error}]。"""
    results: List[Dict[str, Any]] = []
    mig_dir = root / 'meta' / 'migrations'
    if not mig_dir.exists():
        return results
    for path in sorted(mig_dir.glob('v*.py')):
        try:
            tree = ast.parse(path.read_text(encoding='utf-8', errors='replace'))
        except SyntaxError as exc:
            results.append({'file': path.name, 'syntax_error': str(exc),
                            'manifest': None})
            continue
        names = {node.name for node in tree.body
                 if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))}
        manifest = None
        for node in tree.body:
            target = None
            if isinstance(node, ast.Assign):
                targets = [t.id for t in node.targets if isinstance(t, ast.Name)]
                if 'SEED_MANIFEST' in targets:
                    target = node.value
            elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) \
                    and node.target.id == 'SEED_MANIFEST':
                target = node.value
            if target is not None:
                manifest = _literal(target)
                if manifest is None:
                    manifest = {'__unparsable__': True}
                break
        if manifest is None:
            continue
        results.append({
            'file': path.name,
            'has_migrate': 'migrate' in names,
            'has_rollback': 'rollback' in names,
            'manifest': manifest,
        })
    return results


def _scan_yaml_seeds(root: Path) -> List[Dict[str, Any]]:
    results: List[Dict[str, Any]] = []
    seeds_dir = root / 'meta' / 'seeds'
    if not seeds_dir.exists():
        return results
    for path in sorted(seeds_dir.glob('*.yaml')):
        try:
            data = common.load_yaml_file(path)
        except Exception as exc:  # noqa: BLE001
            results.append({'file': path.name, 'error': str(exc)})
            continue
        if not isinstance(data, dict):
            results.append({'file': path.name, 'error': 'YAML 根节点不是 mapping'})
            continue
        results.append({'file': path.name, 'data': data})
    return results


def _replay_target(
        root: Path,
        target: Dict[str, Any],
        issues: List[Dict[str, Any]],
) -> None:
    """在临时 SQLite 上执行迁移回放：核验表/行数/自然键/幂等/YAML 行集。"""
    import hashlib
    import importlib.util
    import sqlite3
    import tempfile
    import uuid

    seed_id = str(target.get('seed_id') or '')
    table = str(target.get('table') or '')
    natural_key = [str(k) for k in (target.get('natural_key') or [])]
    migration = str(target.get('migration') or '')
    mig_path = root / 'meta' / 'migrations' / migration
    file_rel = 'meta/migrations/%s' % migration

    def add(message: str, fix_hint: str) -> None:
        issues.append(common.make_issue(
            'MG-03-REPLAY', message, check_id='MG-03-replay', file=file_rel,
            object=seed_id or table, field='replay', fix_hint=fix_hint,
            spec_ref=_SPEC,
            baseline_key='MG-03-REPLAY|%s|%s|replay' % (file_rel, seed_id or table)))

    if not mig_path.exists():
        add('回放目标 %s 的迁移文件不存在：%s' % (seed_id or table, migration),
            '修正 migration 声明为 meta/migrations 下真实文件名')
        return
    if not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', table):
        add('回放目标 %s 的 table=%r 非法标识符' % (seed_id or table, table),
            '修正 table 为合法表名')
        return
    if not natural_key:
        add('回放目标 %s 缺 natural_key，无法核验行集' % (seed_id or table),
            '声明 natural_key 字段列表')
        return
    try:
        spec = importlib.util.spec_from_file_location(
            'mgi_replay_%s' % uuid.uuid4().hex, str(mig_path))
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    except Exception as exc:  # noqa: BLE001
        add('加载迁移模块失败：%s: %s' % (type(exc).__name__, exc),
            '修正迁移模块导入错误后重试 --replay')
        return
    migrate = getattr(module, 'migrate', None)
    if not callable(migrate):
        add('迁移模块缺 migrate(db_path)，无法回放', '补 def migrate(db_path, skip_backup=False)')
        return
    replay_schema = getattr(module, 'REPLAY_SCHEMA_SQL', None)
    with tempfile.TemporaryDirectory(prefix='mgi_seed_replay_') as tmp:
        db_path = Path(tmp) / 'replay.sqlite'
        if isinstance(replay_schema, str) and replay_schema.strip():
            try:
                conn = sqlite3.connect(str(db_path))
                try:
                    conn.executescript(replay_schema)
                    conn.commit()
                finally:
                    conn.close()
            except Exception as exc:  # noqa: BLE001
                add('回放前置建表失败：%s: %s' % (type(exc).__name__, exc),
                    '确保 REPLAY_SCHEMA_SQL 可在空 SQLite 幂等建表')
                return

        def run_once() -> None:
            if migrate(str(db_path), skip_backup=True) is False:
                raise RuntimeError('migrate() 返回 False')

        try:
            run_once()
        except Exception as exc:  # noqa: BLE001
            add('首次回放失败：%s: %s' % (type(exc).__name__, exc),
                '确保 migrate 可在空 SQLite 上幂等建表/播种（依赖表缺失时跳过）')
            return

        def snapshot():
            conn = sqlite3.connect(str(db_path))
            try:
                exists = conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
                    (table,)).fetchone()
                if exists is None:
                    raise RuntimeError('回放后表 %s 不存在' % table)
                count = conn.execute('SELECT COUNT(*) FROM "%s"' % table).fetchone()[0]
                cols = ', '.join('"%s"' % k for k in natural_key)
                keys = conn.execute('SELECT %s FROM "%s"' % (cols, table)).fetchall()
            finally:
                conn.close()
            normalized = sorted(
                tuple('' if value is None else str(value) for value in row) for row in keys)
            dup = any(normalized[i] == normalized[i - 1] for i in range(1, len(normalized)))
            digest = hashlib.sha256(repr(normalized).encode('utf-8')).hexdigest()
            return int(count), normalized, dup, digest

        try:
            count1, keys1, dup1, digest1 = snapshot()
        except Exception as exc:  # noqa: BLE001
            add('回放结果核验失败：%s' % exc,
                '确保 migrate 在空库创建表 %s 并写入 seed 行' % table)
            return
        if dup1:
            add('自然键重复（natural_key=%s）' % ','.join(natural_key),
                '为 natural_key 建唯一约束/播种前按自然键去重')
        if target.get('kind') == 'manifest':
            expected = target.get('row_count')
            if isinstance(expected, int) and count1 != expected:
                add('SEED_MANIFEST.row_count=%s 与回放后实际行数 %d 不一致'
                    % (expected, count1),
                    '更新 manifest.row_count 或修正播种行')
        rows = target.get('rows')
        if isinstance(rows, list):
            expected_keys = sorted(
                tuple('' if row.get(k) is None else str(row.get(k)) for k in natural_key)
                for row in rows if isinstance(row, dict))
            if expected_keys != keys1:
                add('YAML 种子自然键集合与迁移回放结果不一致（YAML %d / DB %d）'
                    % (len(expected_keys), len(keys1)),
                    '对齐 YAML rows 与迁移播种，只保留一个行源（D-MGI-15）')
        try:
            run_once()
            count2, _keys2, _dup2, digest2 = snapshot()
        except Exception as exc:  # noqa: BLE001
            add('二次回放失败（幂等性）：%s: %s' % (type(exc).__name__, exc),
                '确保 migrate 可重复执行不报错')
            return
        if count2 != count1 or digest2 != digest1:
            add('回放不幂等：首次 %d 行 / 二次 %d 行' % (count1, count2),
                'migrate 需支持幂等重跑（不存在才插入/重复跳过）')


def run_seed_gate(
        root: Optional[Path] = None,
        *,
        strict: bool = False,
        replay: bool = False,
) -> Dict[str, Any]:
    root = Path(root or common.default_root())
    schemas = _schema_index(root)
    issues: List[Dict[str, Any]] = []
    entries = []
    replay_targets: List[Dict[str, Any]] = []

    def rel_file(name: str) -> str:
        return 'meta/migrations/%s' % name

    migrations = _scan_migrations(root)
    migration_files = {item.name for item in
                       (root / 'meta' / 'migrations').glob('v*.py')} \
        if (root / 'meta' / 'migrations').exists() else set()
    seen_seed_ids: Dict[str, str] = {}

    for item in migrations:
        if item.get('syntax_error'):
            continue
        manifest = item.get('manifest')
        file_rel = rel_file(item['file'])
        if manifest is None:
            continue
        entries.append(item['file'])
        if isinstance(manifest, dict) and not manifest.get('__unparsable__'):
            _seed_id = str(manifest.get('seed_id') or '').strip()
            _table = str(manifest.get('table') or '').strip()
            _natural_key = manifest.get('natural_key')
            if _seed_id and _table and isinstance(_natural_key, list) and _natural_key \
                    and 'rows' not in manifest:
                replay_targets.append({
                    'kind': 'manifest', 'migration': item['file'],
                    'seed_id': _seed_id, 'table': _table,
                    'natural_key': _natural_key,
                    'row_count': manifest.get('row_count'),
                })
        if not isinstance(manifest, dict) or manifest.get('__unparsable__'):
            issues.append(common.make_issue(
                _RULE, 'SEED_MANIFEST 必须是纯字面量 dict', check_id=_RULE,
                file=file_rel, object=item['file'], field='SEED_MANIFEST',
                fix_hint=_FIX_MANIFEST, spec_ref=_SPEC))
            continue
        seed_id = str(manifest.get('seed_id') or '').strip()
        table = str(manifest.get('table') or '').strip()
        natural_key = manifest.get('natural_key')
        row_count = manifest.get('row_count')
        if not seed_id:
            issues.append(common.make_issue(
                _RULE, 'SEED_MANIFEST 缺 seed_id', check_id=_RULE, file=file_rel,
                object=item['file'], field='seed_id', fix_hint=_FIX_MANIFEST,
                spec_ref=_SPEC))
        if not table:
            issues.append(common.make_issue(
                _RULE, 'SEED_MANIFEST 缺 table', check_id=_RULE, file=file_rel,
                object=item['file'], field='table', fix_hint=_FIX_MANIFEST,
                spec_ref=_SPEC))
        if not isinstance(natural_key, list) or not natural_key:
            issues.append(common.make_issue(
                _RULE, 'SEED_MANIFEST 缺 non-empty natural_key 列表', check_id=_RULE,
                file=file_rel, object=item['file'], field='natural_key',
                fix_hint=_FIX_MANIFEST, spec_ref=_SPEC))
            natural_key = []
        if not isinstance(row_count, int) or isinstance(row_count, bool) or row_count < 0:
            issues.append(common.make_issue(
                _RULE, 'SEED_MANIFEST 缺非负整数 row_count', check_id=_RULE,
                file=file_rel, object=item['file'], field='row_count',
                fix_hint=_FIX_MANIFEST, spec_ref=_SPEC))
        if 'rows' in manifest:
            issues.append(common.make_issue(
                _RULE, 'SEED_MANIFEST 禁止再写 rows（与 YAML/迁移双源，D-MGI-15）',
                check_id=_RULE, file=file_rel, object=seed_id or item['file'],
                field='rows', fix_hint='删除 manifest.rows；行数据只保留迁移或 YAML 一处',
                spec_ref=_SPEC))
        if not item.get('has_migrate'):
            issues.append(common.make_issue(
                _RULE, '含 SEED_MANIFEST 的迁移缺 migrate(db_path) 入口', check_id=_RULE,
                file=file_rel, object=item['file'], field='migrate',
                fix_hint='补 def migrate(db_path, skip_backup=False) -> bool',
                spec_ref=_SPEC))
        if not item.get('has_rollback'):
            issues.append(common.make_issue(
                _RULE, '含 SEED_MANIFEST 的迁移缺 rollback(db_path) 入口', check_id=_RULE,
                file=file_rel, object=item['file'], field='rollback',
                fix_hint='补 def rollback(db_path) -> bool 以支持回滚残留校验',
                spec_ref=_SPEC))
        if table:
            if table not in schemas:
                issues.append(common.make_issue(
                    _RULE, 'SEED_MANIFEST.table=%s 不存在于 meta/schemas' % table,
                    check_id=_RULE, file=file_rel, object=seed_id or item['file'],
                    field='table', fix_hint='修正 table 为 schema 的 table_name/id',
                    spec_ref=_SPEC))
            else:
                for key_field in natural_key:
                    if str(key_field) not in schemas[table]['all']:
                        issues.append(common.make_issue(
                            _RULE, 'natural_key 字段 %s 不在表 %s 的 schema 字段中'
                            % (key_field, table), check_id=_RULE, file=file_rel,
                            object=seed_id or item['file'], field=str(key_field),
                            fix_hint='改用 schema 中真实字段 id/db_column',
                            spec_ref=_SPEC))
        if seed_id:
            if seed_id in seen_seed_ids:
                issues.append(common.make_issue(
                    _RULE, 'seed_id 重复声明：%s（%s 与 %s）' % (
                        seed_id, seen_seed_ids[seed_id], file_rel),
                    check_id=_RULE, file=file_rel, object=seed_id, field='seed_id',
                    fix_hint='每个 seed 只保留一个声明真源（D-MGI-15）', spec_ref=_SPEC))
            else:
                seen_seed_ids[seed_id] = file_rel

    for item in _scan_yaml_seeds(root):
        file_rel = 'meta/seeds/%s' % item['file']
        if item.get('error'):
            issues.append(common.make_issue(
                _RULE, '种子 YAML 解析失败：%s' % item['error'], check_id=_RULE,
                file=file_rel, object=item['file'],
                fix_hint='修正 YAML 语法或根节点结构', spec_ref=_SPEC))
            continue
        data = item.get('data') or {}
        declared = any(k in data for k in ('migration', 'table', 'natural_key'))
        if not declared:
            issues.append(common.make_issue(
                _RULE, '历史种子 YAML 未声明 migration/table/natural_key（未纳管）',
                severity='WARN', check_id=_RULE, file=file_rel, object=item['file'],
                field='manifest', status='warn',
                fix_hint='补顶层 migration/table/natural_key 声明并纳入 seed 回放；'
                         '暂时无法纳管则登记 masterdata_baselines.yaml seed 段（带 owner/expires_on）',
                spec_ref=_SPEC))
            continue
        entries.append(item['file'])
        seed_id = str(data.get('seed_id') or '').strip()
        migration = str(data.get('migration') or '').strip()
        table = str(data.get('table') or '').strip()
        natural_key = data.get('natural_key')
        if seed_id and migration and table and isinstance(natural_key, list) and natural_key:
            replay_targets.append({
                'kind': 'yaml', 'migration': migration, 'seed_id': seed_id,
                'table': table, 'natural_key': natural_key,
                'rows': data.get('rows') if isinstance(data.get('rows'), list) else None,
            })
        if seed_id:
            if seed_id in seen_seed_ids:
                issues.append(common.make_issue(
                    _RULE, 'seed_id 重复声明：%s（%s 与 %s）' % (
                        seed_id, seen_seed_ids[seed_id], file_rel),
                    check_id=_RULE, file=file_rel, object=seed_id, field='seed_id',
                    fix_hint='删除 YAML 或迁移其中一处行数据源（D-MGI-15）',
                    spec_ref=_SPEC))
            else:
                seen_seed_ids[seed_id] = file_rel
        if not seed_id:
            issues.append(common.make_issue(
                _RULE, 'YAML 种子声明缺少 seed_id', check_id=_RULE, file=file_rel,
                object=item['file'], field='seed_id', fix_hint='补顶层 seed_id',
                spec_ref=_SPEC))
        if migration and migration not in migration_files:
            issues.append(common.make_issue(
                _RULE, 'YAML 种子声明的 migration=%s 不存在' % migration,
                check_id=_RULE, file=file_rel, object=seed_id or item['file'],
                field='migration', fix_hint='修正 migration 为 meta/migrations 下真实文件名',
                spec_ref=_SPEC))
        if not table or table not in schemas:
            issues.append(common.make_issue(
                _RULE, 'YAML 种子声明的 table=%s 不存在于 meta/schemas' % (table or ''),
                check_id=_RULE, file=file_rel, object=seed_id or item['file'],
                field='table', fix_hint='修正 table 为 schema 的 table_name/id',
                spec_ref=_SPEC))
            continue
        if not isinstance(natural_key, list) or not natural_key:
            issues.append(common.make_issue(
                _RULE, 'YAML 种子声明缺少 natural_key 列表', check_id=_RULE,
                file=file_rel, object=seed_id or item['file'], field='natural_key',
                fix_hint='声明 natural_key 字段列表用于行集核对', spec_ref=_SPEC))
            natural_key = []
        for key_field in natural_key:
            if str(key_field) not in schemas[table]['all']:
                issues.append(common.make_issue(
                    _RULE, 'natural_key 字段 %s 不在表 %s 的 schema 字段中' % (
                        key_field, table), check_id=_RULE, file=file_rel,
                    object=seed_id or item['file'], field=str(key_field),
                    fix_hint='改用 schema 中真实字段 id/db_column', spec_ref=_SPEC))
        rows = data.get('rows')
        if rows is not None:
            if not isinstance(rows, list):
                issues.append(common.make_issue(
                    _RULE, 'YAML 种子 rows 必须是列表', check_id=_RULE, file=file_rel,
                    object=seed_id or item['file'], field='rows',
                    fix_hint='将 rows 改为 record 列表', spec_ref=_SPEC))
            else:
                for row_index, row in enumerate(rows):
                    if not isinstance(row, dict):
                        continue
                    for col in row:
                        if str(col) not in schemas[table]['all']:
                            issues.append(common.make_issue(
                                _RULE, 'YAML 种子 row[%d] 字段 %s 不存在于表 %s'
                                % (row_index, col, table), check_id=_RULE,
                                file=file_rel, object='%s.row[%d]' % (
                                    seed_id or item['file'], row_index),
                                field=str(col),
                                fix_hint='修正字段名或删除 schema 中不存在的列',
                                spec_ref=_SPEC))

    replay_issues: List[Dict[str, Any]] = []
    if replay:
        for target in replay_targets:
            _replay_target(root, target, replay_issues)

    baselines = common.load_baselines(root)
    entries_b = baselines.get('seed') or []
    flagged, matched = common.apply_baseline(issues, entries_b)
    replay_flagged, replay_matched = common.apply_baseline(replay_issues, entries_b)
    matched = set(matched) | set(replay_matched)
    meta_issues = common.baseline_meta_issues(baselines)
    meta_issues.extend(common.stale_baseline_issues(entries_b, matched, segment='seed'))
    checks = [common.fail_check(_RULE, flagged) if any(
        i.get('severity') == 'ERROR' and not i.get('baseline_hit') for i in flagged)
        else common.pass_check(_RULE, flagged)]
    if not replay:
        checks.append(common.skipped_check(
            'MG-03-replay',
            '未请求 --replay（nightly job 使用 --replay 在临时 SQLite 执行回放）'))
    elif any(i.get('severity') == 'ERROR' and not i.get('baseline_hit')
             for i in replay_flagged):
        checks.append(common.fail_check('MG-03-replay', replay_flagged))
    else:
        checks.append({
            'id': 'MG-03-replay', 'status': 'pass', 'ok': True,
            'reason': '%d 个回放目标通过' % len(replay_targets),
            'issues': replay_flagged,
        })
    return common.build_report(
        'masterdata_seed_gate', root, checks,
        extra_issues=meta_issues, strict=strict)


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description='MG-03 种子↔迁移门禁')
    parser.add_argument('--root', default='')
    parser.add_argument('--json', nargs='?', const='-', default='',
                        help='JSON 输出（省略值=stdout；带路径=写文件）')
    parser.add_argument('--strict', action='store_true',
                        help='基线过期/死豁免按严格输出（ERROR 仍然阻断）')
    parser.add_argument('--replay', action='store_true',
                        help='在临时 SQLite 执行 seed 迁移回放（幂等/行数/自然键/YAML 行集）')
    args = parser.parse_args(argv)
    try:
        root = Path(args.root).resolve() if args.root else common.default_root()
        report = run_seed_gate(root, strict=args.strict, replay=args.replay)
    except Exception as exc:  # noqa: BLE001 - 配置/运行异常必须 exit 2
        print('ERROR: masterdata_seed_gate 运行异常: %s' % exc, file=sys.stderr)
        return 2
    common.emit_report(report, args.json)
    if args.json != '-':
        common.print_report_lines(report)
    return common.report_exit_code(report)


if __name__ == '__main__':
    sys.exit(main())
