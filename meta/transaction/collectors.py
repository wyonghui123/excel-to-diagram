# -*- coding: utf-8 -*-
"""交易运行态领域 collector 插件（TBG spec §5.1 / §5.4，P1）。

manifest：`meta/config/transaction_health_collectors.yaml`，声明 domain/表/对象/
严重度/SQL/fix_hint；SQL 用 `{tenant_predicate}` 占位，health 在表含 tenant_id 时
下沉 `tenant_id = ?`，否则替换为 `1=1`。缺表且存在迁移 -> migration_pending；
未知 domain/非法 manifest 显式 ERROR（unsupported_domain），不得静默 skipped PASS。
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from meta.governance import runtime
from meta.transaction import config as tcfg

MANIFEST_REL = 'meta/config/transaction_health_collectors.yaml'
DOMAINS = ('inventory', 'quality', 'finance')
_SEVERITIES = ('WARN', 'ERROR')
_SPEC = tcfg.SPEC_REF + ' §5.1 / §5.4'
_RULE = 'TRT-06'


def _config_issue(message: str, *, file: str = MANIFEST_REL,
                  object_name: str = '', fix_hint: str = '') -> Dict[str, Any]:
    return runtime.make_issue(
        _RULE, message, severity='ERROR', check_id=_RULE, file=file,
        object=object_name, field='domain',
        fix_hint=fix_hint or '修正 %s 的 domain/必填字段，domain 仅支持 %s' % (
            MANIFEST_REL, ','.join(DOMAINS)),
        owner='platform-governance', spec_ref=_SPEC,
        reason='unsupported_domain' if 'domain' in message else 'invalid_manifest',
        baseline_key='%s|%s|%s|manifest' % (_RULE, MANIFEST_REL, object_name))


def load_manifest(root: Path) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    path = Path(root) / MANIFEST_REL
    if not path.exists():
        return [], []
    try:
        data = runtime.load_yaml_file(path)
    except Exception as exc:  # noqa: BLE001
        return [], [_config_issue(
            '领域 collector manifest 解析失败：%s' % exc,
            fix_hint='修正 %s 的 YAML 语法' % MANIFEST_REL)]
    raw = data.get('collectors') if isinstance(data, dict) else None
    if raw is None:
        raw = []
    if not isinstance(raw, list):
        return [], [_config_issue(
            'manifest.collectors 必须是 list',
            fix_hint='将 collectors 改为列表')]
    collectors: List[Dict[str, Any]] = []
    issues: List[Dict[str, Any]] = []
    seen = set()
    for index_no, item in enumerate(raw):
        if not isinstance(item, dict):
            issues.append(_config_issue(
                'collectors[%d] 必须是 mapping' % index_no))
            continue
        cid = str(item.get('id') or '').strip()
        domain = str(item.get('domain') or '').strip()
        table = str(item.get('table') or '').strip()
        object_name = str(item.get('object') or table).strip()
        sql = str(item.get('sql') or '').strip()
        severity = str(item.get('severity') or 'WARN').upper()
        fix_hint = str(item.get('fix_hint') or '').strip()
        owner = str(item.get('owner') or 'platform-governance').strip()
        if not cid:
            issues.append(_config_issue(
                'collectors[%d] 缺 id' % index_no, object_name=object_name))
            continue
        if cid in seen:
            issues.append(_config_issue(
                'collectors 重复 id：%s' % cid, object_name=cid))
            continue
        if domain not in DOMAINS:
            issues.append(_config_issue(
                'unsupported_domain: %s（collector=%s）' % (domain, cid),
                object_name=cid))
            continue
        if not table or not sql or '{tenant_predicate}' not in sql:
            issues.append(_config_issue(
                'collector %s 缺 table/sql 或 sql 未包含 {tenant_predicate}' % cid,
                object_name=cid))
            continue
        if severity not in _SEVERITIES:
            issues.append(_config_issue(
                'collector %s severity 必须属于 %s' % (cid, '/'.join(_SEVERITIES)),
                object_name=cid))
            continue
        if not fix_hint:
            issues.append(_config_issue(
                'collector %s 缺 fix_hint' % cid, object_name=cid))
            continue
        columns = item.get('columns') or []
        if not isinstance(columns, list):
            issues.append(_config_issue(
                'collector %s columns 必须是 list' % cid, object_name=cid))
            continue
        seen.add(cid)
        collectors.append({
            'id': cid, 'domain': domain, 'table': table,
            'object': object_name, 'sql': sql, 'severity': severity,
            'fix_hint': fix_hint, 'owner': owner,
            'columns': [str(c) for c in columns],
            'title': str(item.get('title') or cid),
        })
    return collectors, issues


def run_domain_collectors(
        root: Path,
        ds: Any,
        tenant: int,
        migration_for: Callable[[str], str],
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """运行 manifest 领域 collector；返回 (issues, summaries)。"""
    collectors, issues = load_manifest(root)
    summaries: List[Dict[str, Any]] = []
    for item in collectors:
        cid = item['id']
        table = item['table']
        base = {
            'id': cid, 'domain': item['domain'], 'table': table,
            'object': item['object'], 'severity': item['severity'],
            'tenant': tenant, 'source_file': MANIFEST_REL,
        }
        if not ds.table_exists(table):
            mig = migration_for(table)
            if mig:
                summaries.append({**base, 'status': 'migration_pending',
                                  'violations': None, 'migration': mig})
                issues.append(runtime.make_issue(
                    cid, '领域 collector %s 目标表 %s 待迁移（%s，migration_pending）' % (
                        cid, table, mig),
                    severity='WARN', check_id=_RULE, file=MANIFEST_REL,
                    object=item['object'], field='table', status='warn',
                    fix_hint='执行对应迁移后再评估领域 collector；不得把 migration_pending 当 PASS',
                    owner=item['owner'], spec_ref=_SPEC,
                    reason='migration_pending',
                    baseline_key='%s|%s|%s|migration-pending' % (_RULE, cid, table)))
            else:
                summaries.append({**base, 'status': 'fail', 'violations': None})
                issues.append(runtime.make_issue(
                    cid, '领域 collector %s 目标表 %s 不存在且未找到迁移' % (cid, table),
                    severity='ERROR', check_id=_RULE, file=MANIFEST_REL,
                    object=item['object'], field='table',
                    fix_hint='确认表名/迁移；补充迁移或修正 manifest 声明',
                    owner=item['owner'], spec_ref=_SPEC,
                    baseline_key='%s|%s|%s|missing-table' % (_RULE, cid, table)))
            continue
        cols = set(ds.table_columns(table))
        missing_cols = [c for c in item.get('columns') or [] if c not in cols]
        if missing_cols:
            summaries.append({**base, 'status': 'column_pending',
                              'violations': None,
                              'missing_columns': missing_cols})
            issues.append(runtime.make_issue(
                cid, '领域 collector %s 目标表 %s 缺少列 %s（column_pending，交由 TRT-02/迁移处理）' % (
                    cid, table, ','.join(missing_cols)),
                severity='WARN', check_id=_RULE, file=MANIFEST_REL,
                object=item['object'], field=missing_cols[0], status='warn',
                fix_hint='先按 TRT-02 缺列/迁移流程修复表结构；本 collector 不重复报 ERROR',
                owner=item['owner'], spec_ref=_SPEC, reason='column_missing',
                baseline_key='%s|%s|%s|column-missing' % (_RULE, cid, table)))
            continue
        if 'tenant_id' in cols:
            predicate = 'tenant_id = ?'
            params: Tuple[Any, ...] = (tenant,)
        else:
            predicate = '1=1'
            params = ()
        sql = item['sql'].format(tenant_predicate=predicate)
        try:
            violations = int(ds.scalar(sql, params) or 0)
        except Exception as exc:  # noqa: BLE001
            summaries.append({**base, 'status': 'fail', 'violations': None})
            issues.append(runtime.make_issue(
                cid, '领域 collector %s SQL 执行失败：%s' % (cid, exc),
                severity='ERROR', check_id=_RULE, file=MANIFEST_REL,
                object=item['object'], field='sql',
                fix_hint='修正 manifest SQL 或目标表结构',
                owner=item['owner'], spec_ref=_SPEC,
                baseline_key='%s|%s|%s|exec' % (_RULE, cid, table)))
            continue
        if violations > 0:
            summaries.append({**base, 'status': 'warn' if item['severity'] == 'WARN'
                              else 'fail', 'violations': violations})
            issues.append(runtime.make_issue(
                cid, '领域 collector %s 发现 %d 条违规（%s）' % (
                    cid, violations, item['title']),
                severity=item['severity'], check_id=_RULE, file=MANIFEST_REL,
                object=item['object'], field='violations',
                status='warn' if item['severity'] == 'WARN' else 'fail',
                fix_hint=item['fix_hint'], owner=item['owner'],
                spec_ref=_SPEC,
                baseline_key='%s|%s|%s|violations' % (_RULE, cid, table)))
        else:
            summaries.append({**base, 'status': 'ok', 'violations': 0})
    return issues, summaries
