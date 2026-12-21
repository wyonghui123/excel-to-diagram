# -*- coding: utf-8 -*-
"""交易业务数据运行态健康检查（TBG spec §5，v1.1，只读）。

采集器：
  TRT-01 迁移/表存在性：缺表且存在迁移 -> migration_pending（WARN，不是 PASS）；
        缺表且无迁移 -> ERROR
  TRT-02 schema 期望列与实时表列对齐：缺列 -> ERROR
  TRT-03 核心链路空置度：整条 core_flow 为空 -> empty_flow WARN

用法：
  python -m meta.tools.transaction_health --db <path> [--root .] [--tenant 1]
      [--json] [--strict]
退出码：0 无 ERROR；1 存在 ERROR（或 strict 且存在关键 skipped）；2 配置/DB 异常。
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from meta.governance import health as ghealth
from meta.governance import runtime
from meta.governance.schema_index import SchemaIndex
from meta.transaction import config as tcfg
from meta.transaction import collectors as tcollectors

_SPEC = tcfg.SPEC_REF
_MIG_RE = re.compile(r'^v(\d+)__')


def _repo_migrations(root: Path) -> Tuple[int, List[Tuple[str, str]]]:
    mig_dir = root / 'meta' / 'migrations'
    latest = 0
    texts: List[Tuple[str, str]] = []
    if not mig_dir.exists():
        return latest, texts
    for path in sorted(mig_dir.glob('*.py')):
        match = _MIG_RE.match(path.name)
        if match:
            latest = max(latest, int(match.group(1)))
        try:
            texts.append((path.name, path.read_text(encoding='utf-8', errors='replace')))
        except OSError:
            continue
    return latest, texts


def _migration_for_table(table: str, texts: Sequence[Tuple[str, str]]) -> str:
    pattern = re.compile(r'\b%s\b' % re.escape(table))
    for name, text in texts:
        if pattern.search(text):
            return name
    return ''


def _db_version(ds: ghealth.SqliteReadOnlyDataSource) -> Optional[int]:
    for table in ('schema_migrations', 'migrations'):
        if not ds.table_exists(table):
            continue
        cols = ds.table_columns(table)
        for col in ('version', 'name', 'filename', 'id'):
            if col not in cols:
                continue
            try:
                rows = ds.query('SELECT "%s" AS v FROM "%s"' % (col, table))
            except ghealth.DataSourceUnavailable:
                continue
            versions = []
            for row in rows:
                match = re.search(r'(\d+)', str(row.get('v') or ''))
                if match:
                    versions.append(int(match.group(1)))
            if versions:
                return max(versions)
    return None


def _count_rows(ds: ghealth.SqliteReadOnlyDataSource, table: str, tenant: int) -> int:
    cols = set(ds.table_columns(table))
    if 'tenant_id' in cols:
        return ds.scalar('SELECT COUNT(*) FROM "%s" WHERE tenant_id = ?' % table, (tenant,))
    return ds.scalar('SELECT COUNT(*) FROM "%s"' % table)


def _parent_links(rec: Dict[str, Any], index: SchemaIndex,
                  scope_ids: Optional[set] = None) -> List[Tuple[str, str, str, str]]:
    """从 parent_object/hierarchy/relations 推导孤儿检查链接 (父对象, 源列, 目标列, 来源)。"""
    raw = rec.get('raw') or {}
    links: List[Tuple[str, str, str, str]] = []
    seen = set()

    def _add(parent_obj: str, source_col: str, target_col: str, label: str) -> None:
        key = (parent_obj, source_col)
        if not parent_obj or not source_col or key in seen:
            return
        seen.add(key)
        links.append((parent_obj, source_col, target_col or 'id', label))

    parent = str(raw.get('parent_object') or '').strip()
    if parent:
        source_col = ''
        hierarchy = raw.get('hierarchy')
        if isinstance(hierarchy, dict):
            source_col = str(hierarchy.get('parent_field') or '')
        target_col = 'id'
        if not source_col:
            for rel in raw.get('relations') or []:
                if not isinstance(rel, dict) or str(rel.get('target') or '') != parent:
                    continue
                source_col = str(rel.get('source_field') or '')
                target_col = str(rel.get('target_field') or 'id')
                break
        if not source_col:
            fields = set(rec.get('fields') or ())
            for cand in ('parent_id', '%s_id' % parent):
                if cand in fields:
                    source_col = cand
                    break
        if not source_col:
            source_col = '%s_id' % parent
        _add(parent, source_col, target_col, 'parent_object')

    for rel in raw.get('relations') or []:
        if not isinstance(rel, dict):
            continue
        rel_type = str(rel.get('type') or '').strip()
        if rel_type and rel_type not in ('reference', 'parent_child', 'foreign_key'):
            continue
        target = str(rel.get('target') or '').strip()
        source_col = str(rel.get('source_field') or '').strip()
        target_col = str(rel.get('target_field') or 'id').strip() or 'id'
        if not target or not source_col:
            continue
        if index.get(target) is None:
            continue
        # 仅对交易范围内目标做孤儿扫描（主数据父引用由主数据健康检查负责）
        if scope_ids is not None and target not in scope_ids:
            continue
        _add(target, source_col, target_col, str(rel.get('id') or 'relation'))
    return links


def _orphan_count(ds: ghealth.SqliteReadOnlyDataSource, child_table: str,
                  child_col: str, parent_table: str, parent_col: str,
                  tenant: int) -> int:
    child_cols = set(ds.table_columns(child_table))
    parent_cols = set(ds.table_columns(parent_table))
    where = ['c."%s" IS NOT NULL' % child_col]
    params: List[Any] = []
    if 'tenant_id' in child_cols:
        where.append('c.tenant_id = ?')
        params.append(tenant)
    join_tenant = ''
    if 'tenant_id' in parent_cols and 'tenant_id' in child_cols:
        join_tenant = ' AND p.tenant_id = c.tenant_id'
    sql = (
        'SELECT COUNT(*) FROM "%s" c WHERE %s AND NOT EXISTS ('
        'SELECT 1 FROM "%s" p WHERE p."%s" = c."%s"%s)'
    ) % (child_table, ' AND '.join(where), parent_table, parent_col, child_col, join_tenant)
    return ds.scalar(sql, tuple(params))


def _distinct_values(ds: ghealth.SqliteReadOnlyDataSource, table: str,
                     column: str, tenant: int) -> List[str]:
    cols = set(ds.table_columns(table))
    where = '"%s" IS NOT NULL' % column
    params: Tuple[Any, ...] = ()
    if 'tenant_id' in cols:
        where = 'tenant_id = ? AND ' + where
        params = (tenant,)
    rows = ds.query(
        'SELECT DISTINCT "%s" AS v FROM "%s" WHERE %s' % (column, table, where), params)
    return sorted({str(r.get('v')) for r in rows if r.get('v') is not None})


def collect_health(
        root: Optional[Path] = None,
        db_path: Optional[Path] = None,
        *,
        tenant: int = 1,
        strict: bool = False,
        today: Optional[Any] = None,
) -> Dict[str, Any]:
    del today
    root = Path(root or runtime.default_root())
    if db_path is None:
        raise ghealth.DataSourceUnavailable('必须传入 --db（只读数据库路径）')
    db_path = Path(db_path)
    cfg = tcfg.load_config(root)
    index = SchemaIndex(root)
    scope_records = [r for r in index.all() if tcfg.in_scope(r, cfg)]
    ds = ghealth.SqliteReadOnlyDataSource(db_path)
    ds.ensure_available()  # 不存在/不可读 -> 显式异常，绝不 skipped PASS
    # 触发一次真实只读查询，确认数据库可打开（防止空文件/坏文件）
    ds.query('SELECT name FROM sqlite_master LIMIT 1')

    repo_version, migration_texts = _repo_migrations(root)
    db_version = _db_version(ds)

    trt01_issues: List[Dict[str, Any]] = []
    trt02_issues: List[Dict[str, Any]] = []
    trt03_issues: List[Dict[str, Any]] = []
    trt04_issues: List[Dict[str, Any]] = []
    trt05_issues: List[Dict[str, Any]] = []
    migration_pending: List[Dict[str, Any]] = []
    orphan_summary: List[Dict[str, Any]] = []
    status_drift: List[Dict[str, Any]] = []

    for rec in scope_records:
        table = rec.get('table_name') or rec.get('object_id')
        rel = 'meta/schemas/%s' % rec.get('filename')
        if not ds.table_exists(table):
            mig = _migration_for_table(table, migration_texts)
            if mig:
                migration_pending.append({
                    'object': rec['object_id'], 'table': table,
                    'migration': mig, 'reason': '表缺失但存在迁移，待执行迁移',
                })
                trt01_issues.append(runtime.make_issue(
                    'TRT-01', '交易表 %s 尚未创建，存在待执行迁移 %s（migration_pending，非 PASS）' % (
                        table, mig),
                    severity='WARN', check_id='TRT-01', file=rel, object=rec['object_id'],
                    fix_hint='执行对应迁移后再运行健康检查，不得把 migration_pending 当作通过',
                    owner='platform-governance', spec_ref=_SPEC, status='warn',
                    baseline_key='TRT-01|%s|%s|pending' % (rel, table)))
            else:
                trt01_issues.append(runtime.make_issue(
                    'TRT-01', '交易表 %s 缺失且未找到对应迁移' % table,
                    check_id='TRT-01', file=rel, object=rec['object_id'],
                    fix_hint='确认 table_name 与迁移定义；补充/执行迁移，禁止手工建表绕过',
                    owner='platform-governance', spec_ref=_SPEC,
                    baseline_key='TRT-01|%s|%s|missing' % (rel, table)))
            continue
        actual_cols = set(ds.table_columns(table))
        expected_cols = set(rec.get('all_columns') or set())
        missing_cols = sorted(expected_cols - actual_cols)
        if missing_cols:
            trt02_issues.append(runtime.make_issue(
                'TRT-02', '交易表 %s 缺少 schema 期望列：%s' % (table, ','.join(missing_cols[:10])),
                check_id='TRT-02', file=rel, object=rec['object_id'],
                fix_hint='运行 sync_schema/迁移使实时表列与 schema 一致',
                owner='platform-governance', spec_ref=_SPEC,
                baseline_key='TRT-02|%s|%s|%s' % (rel, table, ','.join(missing_cols))))

    # TRT-04 孤儿关系（P1）：parent_object/hierarchy + 交易范围内 reference relations
    scope_ids = {rec['object_id'] for rec in scope_records}
    for rec in scope_records:
        child_table = rec.get('table_name') or rec['object_id']
        if not ds.table_exists(child_table):
            continue
        for parent_obj, child_col, parent_col, link_source in _parent_links(
                rec, index, scope_ids):
            parent_rec = index.get(parent_obj)
            if parent_rec is None:
                continue
            parent_table = parent_rec.get('table_name') or parent_obj
            if not ds.table_exists(parent_table):
                continue
            child_cols = set(ds.table_columns(child_table))
            parent_cols = set(ds.table_columns(parent_table))
            if child_col not in child_cols or parent_col not in parent_cols:
                continue
            try:
                orphan_count = _orphan_count(
                    ds, child_table, child_col, parent_table, parent_col, tenant)
            except ghealth.DataSourceUnavailable:
                continue
            if orphan_count > 0:
                rel = 'meta/schemas/%s' % rec.get('filename')
                orphan_summary.append({
                    'object': rec['object_id'], 'table': child_table,
                    'parent_object': parent_obj, 'parent_table': parent_table,
                    'parent_field': child_col, 'count': orphan_count,
                    'relation': link_source,
                })
                trt04_issues.append(runtime.make_issue(
                    'TRT-04', '交易表 %s 存在 %d 条孤儿行（%s -> %s 父行缺失）' % (
                        child_table, orphan_count, child_col, parent_table),
                    check_id='TRT-04', file=rel, object=rec['object_id'],
                    field=child_col,
                    fix_hint='核对子表 %s 的 %s 引用：补父单或按人工审批流程清理孤儿行，禁止自动修数' % (
                        child_table, child_col),
                    owner='platform-governance', spec_ref=_SPEC,
                    baseline_key='TRT-04|%s|%s|%s' % (rel, child_table, child_col)))

    # TRT-05 状态值域漂移（P1）：对存在表检查 status/state 等列与 schema enum_values
    for rec in scope_records:
        table = rec.get('table_name') or rec['object_id']
        if not ds.table_exists(table):
            continue
        actual_cols = set(ds.table_columns(table))
        field_map = rec.get('field_map') or {}
        for field in tcfg.status_fields(rec, cfg):
            if field not in actual_cols:
                continue
            raw_field = field_map.get(field) or {}
            enum_values = raw_field.get('enum_values') or []
            allowed = {str(e.get('value')) for e in enum_values
                       if isinstance(e, dict) and e.get('value') is not None}
            if not allowed:
                continue
            try:
                actual = _distinct_values(ds, table, field, tenant)
            except ghealth.DataSourceUnavailable:
                continue
            unknown = sorted(v for v in actual if v not in allowed)
            if not unknown:
                continue
            rel = 'meta/schemas/%s' % rec.get('filename')
            status_drift.append({
                'object': rec['object_id'], 'table': table, 'field': field,
                'unknown_values': unknown, 'allowed_values': sorted(allowed),
            })
            trt05_issues.append(runtime.make_issue(
                'TRT-05', '交易表 %s.%s 存在枚举值域外状态：%s' % (
                    table, field, ','.join(unknown[:10])),
                severity='WARN', check_id='TRT-05', file=rel,
                object=rec['object_id'], field=field, status='warn',
                fix_hint='核对 %s 的 %s enum_values 与存量状态值；必要时走受控迁移/人工审批修数' % (
                    rel, field),
                owner='platform-governance', spec_ref=_SPEC,
                baseline_key='TRT-05|%s|%s|%s' % (rel, table, field)))

    # TRT-03 核心链路空置度
    empty_flows: List[Dict[str, Any]] = []
    for flow in cfg.get('core_flows') or []:
        flow_id = str(flow.get('id') or 'flow')
        objs = [str(x) for x in (flow.get('objects') or [])]
        counts: Dict[str, Any] = {}
        unknown: List[str] = []
        for obj in objs:
            rec = index.get(obj)
            if rec is None:
                unknown.append(obj)
                continue
            table = rec.get('table_name') or obj
            if not ds.table_exists(table):
                counts[obj] = None
                continue
            try:
                counts[obj] = _count_rows(ds, table, tenant)
            except ghealth.DataSourceUnavailable:
                counts[obj] = None
        if unknown:
            trt03_issues.append(runtime.make_issue(
                'TRT-03', 'core_flow %s 引用了不存在的对象：%s' % (flow_id, ','.join(unknown)),
                check_id='TRT-03', file=tcfg.CONFIG_REL, object=flow_id,
                fix_hint='修正 %s 的 core_flows 对象 id 为已存在 schema' % tcfg.CONFIG_REL,
                owner='platform-governance', spec_ref=_SPEC,
                baseline_key='TRT-03|%s|%s|unknown' % (tcfg.CONFIG_REL, flow_id)))
        present_values = [v for v in counts.values() if isinstance(v, int)]
        incomplete = any(v is None for v in counts.values()) or not present_values
        empty = bool(present_values) and all(v == 0 for v in present_values)
        if incomplete or empty:
            empty_flows.append({
                'id': flow_id, 'objects': objs, 'counts': counts,
                'reason': 'tables_missing' if incomplete else 'all_zero_rows',
            })
            trt03_issues.append(runtime.make_issue(
                'TRT-03', '核心链路 %s 无完整运行态证据（%s：%s）' % (
                    flow_id, '部分表缺失/待迁移' if incomplete else '全链路 0 行',
                    flow_id),
                severity='WARN', check_id='TRT-03', file=tcfg.CONFIG_REL, object=flow_id,
                fix_hint='在隔离/演练环境执行核心链路演练并补齐待迁移后再评估；空/不完整不等于通过',
                owner='platform-governance', spec_ref=_SPEC, status='warn',
                baseline_key='TRT-03|%s|%s|empty' % (tcfg.CONFIG_REL, flow_id)))

    domain_issues, domain_summaries = tcollectors.run_domain_collectors(
        root, ds, tenant,
        lambda table: _migration_for_table(table, migration_texts))

    def check_for(rule_id: str, issues: List[Dict[str, Any]]) -> Dict[str, Any]:
        has_error = any(i.get('severity') == 'ERROR' and not i.get('baseline_hit')
                        for i in issues)
        if has_error:
            return runtime.fail_check(rule_id, issues)
        has_warn = any(i.get('severity') == 'WARN' and not i.get('baseline_hit')
                       for i in issues)
        if has_warn:
            # WARN 与 migration_pending/empty_flow 不得显示为 PASS 状态
            return {'id': rule_id, 'status': 'warn', 'ok': True,
                    'reason': '', 'issues': list(issues)}
        return runtime.pass_check(rule_id, issues)

    ds.close()

    checks = [
        check_for('TRT-01', trt01_issues),
        check_for('TRT-02', trt02_issues),
        check_for('TRT-03', trt03_issues),
        check_for('TRT-04', trt04_issues),
        check_for('TRT-05', trt05_issues),
        check_for(tcollectors._RULE, domain_issues),
    ]
    db_key = str(db_path).replace('\\', '/')

    def _collector_entry(cid: str, issues: List[Dict[str, Any]], status: str,
                         **extra: Any) -> Dict[str, Any]:
        first = next((i for i in issues if i.get('severity') == 'ERROR'), None) \
            or next(iter(issues), None) or {}
        return {
            'id': cid, 'status': status,
            'reason': str(first.get('reason') or ''),
            'fix_hint': str(first.get('fix_hint') or ''),
            'source_path': str(first.get('file') or 'meta/tools/transaction_health.py'),
            'issues': len(issues),
            **extra,
        }

    trt01_status = 'fail' if any(
        i.get('severity') == 'ERROR' for i in trt01_issues) else (
        'warn' if trt01_issues else 'ok')
    trt06_status = 'fail' if any(
        i.get('severity') == 'ERROR' for i in domain_issues) else (
        'warn' if domain_issues else 'ok')
    collector_entries = [
        _collector_entry('TRT-01', trt01_issues, trt01_status,
                         migration_pending=len(migration_pending)),
        _collector_entry('TRT-02', trt02_issues,
                         'fail' if trt02_issues else 'ok'),
        _collector_entry('TRT-03', trt03_issues,
                         'warn' if empty_flows else 'ok',
                         empty_flows=[e['id'] for e in empty_flows]),
        _collector_entry('TRT-04', trt04_issues,
                         'fail' if trt04_issues else 'ok',
                         orphans=len(orphan_summary)),
        _collector_entry('TRT-05', trt05_issues,
                         'warn' if status_drift else 'ok',
                         status_drift=len(status_drift)),
        _collector_entry(tcollectors._RULE, domain_issues, trt06_status,
                         source_path=tcollectors.MANIFEST_REL,
                         collectors=domain_summaries),
    ]
    report = runtime.build_report(
        'transaction_health', root, checks, strict=strict,
        summary_extra={
            'scope_objects': len(scope_records),
            'migration_pending': len(migration_pending),
            'empty_flows': len(empty_flows),
            'orphan_count': len(orphan_summary),
            'status_drift_count': len(status_drift),
            'domain_collectors': len(domain_summaries),
        })
    report.update({
        'db': {
            'path': db_key,
            'engine': 'sqlite', 'readonly': True,
            'version': db_version, 'repo_version': repo_version,
            'version_gap': (repo_version - db_version) if (
                repo_version and db_version) else None,
        },
        'tenant': tenant,
        'evaluation_scope': {
            'mode': 'full',
            'objects_in_scope': len(scope_records),
            'tenant': tenant,
            'db': db_key,
            'checks': [c['id'] for c in checks],
            'collectors': [c['id'] for c in collector_entries],
        },
        'collectors': collector_entries,
        'migration_pending': migration_pending,
        'empty_flows': empty_flows,
        'orphans': orphan_summary,
        'status_drift': status_drift,
        'domain_collectors': domain_summaries,
    })
    return report


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description='交易业务数据运行态健康检查（只读）')
    parser.add_argument('--root', default='')
    parser.add_argument('--db', required=True)
    parser.add_argument('--tenant', type=int, default=1)
    parser.add_argument('--phase', choices=('report', 'preflight', 'postcheck'), default='report')
    parser.add_argument('--with-orphans', action='store_true')
    parser.add_argument('--strict', action='store_true')
    parser.add_argument('--json', action='store_true')
    args = parser.parse_args(argv)
    root = Path(args.root).resolve() if args.root else runtime.default_root()
    try:
        report = collect_health(
            root, Path(args.db), tenant=args.tenant, strict=args.strict)
    except ghealth.DataSourceUnavailable as exc:
        if args.json:
            print(json.dumps({
                'version': runtime.CONTRACT_VERSION, 'tool': 'transaction_health',
                'ok': False, 'error': 'db_unavailable', 'message': str(exc),
            }, ensure_ascii=False, indent=2))
        else:
            print('ERROR: transaction_health db_unavailable: %s' % exc, file=sys.stderr)
        return 2
    except Exception as exc:  # noqa: BLE001 - 配置/运行异常固定 exit 2
        print('ERROR: transaction_health: %s' % exc, file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        runtime.print_report_lines(report)
        print('db=%s tenant=%s pending_tables=%d empty_flows=%d' % (
            report['db']['path'], report['tenant'],
            len(report.get('migration_pending') or []),
            len(report.get('empty_flows') or [])))
    return runtime.report_exit_code(report)


if __name__ == '__main__':
    sys.exit(main())
