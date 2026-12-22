# -*- coding: utf-8 -*-
"""共享健康 collector manifest 加载/执行内核（中性模块，不含领域私有规则）。

manifest 结构：
  version: 1
  domains:
    <domain>:
      title: ...
      required_tables: [table]
      required_columns: {table: [col]}
      metrics:
        - key: metric_name
          table: table_name
          optional_table: false
          columns: [col]
          sql: "SELECT COUNT(*) AS c FROM table WHERE ({tenant_predicate}) ..."
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from meta.governance import runtime

_RULE = 'HEALTH-COLLECTOR'


def _issue(message: str, *, file: str, object_name: str, reason: str,
           fix_hint: str, owner: str = 'platform-governance',
           spec_ref: str = '') -> Dict[str, Any]:
    return runtime.make_issue(
        _RULE, message, severity='ERROR', check_id=_RULE, file=file,
        object=object_name, field='domain', reason=reason, fix_hint=fix_hint,
        owner=owner, spec_ref=spec_ref,
        baseline_key='%s|%s|%s|%s' % (_RULE, file, object_name, reason))


def load_domain_manifest(
        root: Path,
        manifest_rel: str,
        allowed_domains: Sequence[str],
        *,
        owner: str = 'platform-governance',
        spec_ref: str = '',
) -> Tuple[Dict[str, Dict[str, Any]], List[Dict[str, Any]]]:
    path = Path(root) / manifest_rel
    if not path.exists():
        return {}, []
    try:
        data = runtime.load_yaml_file(path)
    except Exception as exc:  # noqa: BLE001
        return {}, [_issue(
            'collector manifest 解析失败：%s' % exc, file=manifest_rel,
            object_name='manifest', reason='manifest_parse',
            fix_hint='修正 %s YAML 语法' % manifest_rel, owner=owner, spec_ref=spec_ref)]
    raw = data.get('domains') if isinstance(data, dict) else None
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        return {}, [_issue(
            'manifest.domains 必须是 mapping', file=manifest_rel,
            object_name='manifest', reason='invalid_manifest',
            fix_hint='将 domains 改为 mapping', owner=owner, spec_ref=spec_ref)]
    allowed = set(str(x) for x in allowed_domains)
    domains: Dict[str, Dict[str, Any]] = {}
    issues: List[Dict[str, Any]] = []
    for name, cfg in raw.items():
        dname = str(name)
        if dname not in allowed:
            issues.append(_issue(
                'unsupported_domain: %s' % dname, file=manifest_rel,
                object_name=dname, reason='unsupported_domain',
                fix_hint='domain 仅允许：%s' % ','.join(sorted(allowed)),
                owner=owner, spec_ref=spec_ref))
            continue
        if not isinstance(cfg, dict):
            issues.append(_issue(
                'domain %s 配置必须是 mapping' % dname, file=manifest_rel,
                object_name=dname, reason='invalid_manifest',
                fix_hint='修正 %s 的 domains.%s' % (manifest_rel, dname),
                owner=owner, spec_ref=spec_ref))
            continue
        metrics = cfg.get('metrics') or []
        if not isinstance(metrics, list) or not metrics:
            issues.append(_issue(
                'domain %s 缺 metrics 列表' % dname, file=manifest_rel,
                object_name=dname, reason='invalid_manifest',
                fix_hint='为 domains.%s 增加 metrics（SQL 必须含 {tenant_predicate}）' % dname,
                owner=owner, spec_ref=spec_ref))
            continue
        norm_metrics: List[Dict[str, Any]] = []
        bad = False
        for idx, metric in enumerate(metrics):
            if not isinstance(metric, dict):
                bad = True
                break
            sql = str(metric.get('sql') or '').strip()
            key = str(metric.get('key') or '').strip()
            if not key or not sql or '{tenant_predicate}' not in sql:
                issues.append(_issue(
                    'domain %s metrics[%d] 缺 key/sql 或未含 {tenant_predicate}' % (dname, idx),
                    file=manifest_rel, object_name=dname,
                    reason='invalid_manifest',
                    fix_hint='补充 key/sql，SQL 必须显式包含 {tenant_predicate}',
                    owner=owner, spec_ref=spec_ref))
                bad = True
                break
            norm_metrics.append({
                'key': key,
                'table': str(metric.get('table') or '').strip(),
                'optional_table': bool(metric.get('optional_table')),
                'columns': [str(c) for c in (metric.get('columns') or [])],
                'sql': sql,
            })
        if bad:
            continue
        domains[dname] = {
            'title': str(cfg.get('title') or dname),
            'profile_domains': [
                str(x) for x in (cfg.get('profile_domains') or [])],
            'required_tables': [str(t) for t in (cfg.get('required_tables') or [])],
            'required_columns': {
                str(t): [str(c) for c in cols]
                for t, cols in (cfg.get('required_columns') or {}).items()
            },
            'metrics': norm_metrics,
        }
    return domains, issues


def run_domain(
        data_source: Any,
        cfg: Dict[str, Any],
        tenant: int,
) -> Optional[Dict[str, Any]]:
    """执行单域 manifest；必需表/列缺失返回 None（由调用方标记 skipped）。"""
    for table in cfg.get('required_tables') or []:
        if not data_source.table_exists(table):
            return None
    for table, required_cols in (cfg.get('required_columns') or {}).items():
        if not data_source.table_exists(table):
            return None
        cols = set(data_source.table_columns(table))
        if any(c not in cols for c in required_cols):
            return None
    metrics: Dict[str, Any] = {}
    for metric in cfg.get('metrics') or []:
        table = metric.get('table') or ''
        if table and not data_source.table_exists(table):
            if metric.get('optional_table'):
                continue
            return None
        if table:
            cols = set(data_source.table_columns(table))
            if any(c not in cols for c in metric.get('columns') or []):
                return None
            predicate = 'tenant_id = ?' if 'tenant_id' in cols else '1=1'
        else:
            predicate = '1=1'
        params = (tenant,) if predicate == 'tenant_id = ?' else ()
        sql = metric['sql'].format(tenant_predicate=predicate)
        try:
            rows = data_source.query(sql, params)
        except Exception:  # noqa: BLE001 - 由调用方按缺表/缺列 skipped 处理
            return None
        if not rows:
            return None
        metrics[metric['key']] = int(rows[0].get('c') or 0)
    if not metrics:
        return None
    return {'status': 'ok', 'metrics': metrics}
