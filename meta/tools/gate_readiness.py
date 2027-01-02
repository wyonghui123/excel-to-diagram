# -*- coding: utf-8 -*-
"""质量门禁运营就绪单一入口（L23 C 23.8–23.11；MGI 统一 JSON/退出码契约）。

唯一配置 owner：``meta/config/gate_readiness.yaml``；本工具不重复实现质量域
校验规则（scope_map / 校准规格校验复用既有 service owner），只在统一报告里
汇总：数据完整率、映射完整率、开关默认值/灰度/回滚、告警/runbook 可达、人工签字。

用法::

    python -m meta.tools.gate_readiness --json
    python -m meta.tools.gate_readiness --phase declaration --json
    python -m meta.tools.gate_readiness --gate quality_supplier_qualification --json
    python -m meta.tools.gate_readiness --db /tmp/meta.db --json

退出码：0 通过；1 存在阻断（declaration 错误或 preflight 未就绪）；2 配置/运行异常。
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from meta.tools import masterdata_common as common

TOOL = 'gate_readiness'
_CONFIG_REL = 'meta/config/gate_readiness.yaml'
_SPEC = 'docs/specs/spec-governance-agent-native-execution-2026-12-21.md §8.1/§8.3'
_GATE_REQUIRED = (
    'gate_id', 'title', 'owner', 'spec_ref', 'enable_flag',
    'rollback_flag', 'default_state', 'data_readiness', 'mapping_readiness',
    'prerequisites', 'decision_ref', 'human_approver', 'expires_on',
    'rollback_steps', 'canary_plan', 'alerts_ref', 'slo_ref', 'runbook_ref',
)


class GateConfigError(ValueError):
    """配置/参数/运行异常（退出码 2）。"""


# --------------------------------------------------------------------------- helpers
def _config_path(root: Path) -> Path:
    return Path(root) / _CONFIG_REL


def load_gate_config(root: Optional[Path] = None) -> Dict[str, Any]:
    root = Path(root or common.default_root())
    path = _config_path(root)
    if not path.exists():
        raise GateConfigError('缺少门禁就绪配置: %s' % _CONFIG_REL)
    try:
        data = common.load_yaml_file(path)
    except Exception as exc:  # noqa: BLE001
        raise GateConfigError('门禁就绪配置解析失败: %s' % exc) from exc
    if not isinstance(data, dict):
        raise GateConfigError('gate_readiness 配置根节点必须是 mapping')
    gates = data.get('gates')
    if not isinstance(gates, list) or not gates:
        raise GateConfigError('gate_readiness.gates 必须是非空列表')
    return data


def _issue(rule_id: str, check_id: str, message: str, *, fix_hint: str,
           file: str = _CONFIG_REL, owner: str = 'quality-platform',
           **extra: Any) -> Dict[str, Any]:
    return common.make_issue(
        rule_id, message, check_id=check_id, file=file, owner=owner,
        spec_ref=_SPEC, fix_hint=fix_hint, **extra)


def _resolve_db_path(root: Path, db_arg: Optional[str]) -> str:
    if db_arg:
        return str(db_arg)
    try:
        from meta.core.db_path import get_meta_db_path
        return str(get_meta_db_path())
    except Exception:  # noqa: BLE001
        return str(Path(root) / 'meta' / 'architecture.db')


def _open_db(path: str) -> sqlite3.Connection:
    if not Path(path).exists():
        raise GateConfigError('数据库不存在: %s' % path)
    try:
        return sqlite3.connect('file:%s?mode=ro' % Path(path).as_posix(), uri=True)
    except sqlite3.Error as exc:
        raise GateConfigError('数据库不可读: %s' % exc) from exc


def _table_exists(conn: sqlite3.Connection, table: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
        (table,)).fetchone()
    return row is not None


def _count(conn: sqlite3.Connection, sql: str, params: Sequence[Any] = ()) -> int:
    row = conn.execute(sql, tuple(params)).fetchone()
    return int(row[0] or 0) if row else 0


def _ref_reachable(root: Path, ref: Any, *, anchors: Sequence[str] = ()) -> Tuple[bool, str]:
    if not isinstance(ref, Mapping):
        return False, 'ref 必须是 {file, anchor?}'
    rel = str(ref.get('file') or '').strip()
    if not rel:
        return False, 'ref 缺 file'
    path = Path(root) / rel
    if not path.exists():
        return False, '引用文件不存在: %s' % rel
    text = path.read_text(encoding='utf-8', errors='replace')
    anchor = str(ref.get('anchor') or '').strip()
    if anchor and anchor not in text:
        return False, '引用锚点不存在: %s#%s' % (rel, anchor)
    for item in anchors:
        if str(item) not in text:
            return False, 'runbook 缺少章节锚点: %s' % item
    return True, ''


# --------------------------------------------------------------------------- readiness checks
def _check_table_min(conn: sqlite3.Connection, check_id: str, *,
                     table: str, sql: str, min_rows: int = 1,
                     fix_hint: str) -> Dict[str, Any]:
    if not _table_exists(conn, table):
        return {
            'id': check_id, 'ok': False, 'rows': 0, 'min_rows': min_rows,
            'completeness': 0.0,
            'issues': [{
                'code': 'TABLE_MISSING', 'field': table,
                'message': '表不存在: %s' % table,
                'fix_hint': fix_hint,
            }],
        }
    try:
        rows = _count(conn, sql)
    except sqlite3.Error as exc:
        raise GateConfigError('就绪检查 %s 查询失败: %s' % (check_id, exc)) from exc
    ok = rows >= min_rows
    return {
        'id': check_id, 'ok': ok, 'rows': rows, 'min_rows': min_rows,
        'completeness': min(1.0, rows / float(min_rows)) if min_rows else 1.0,
        'issues': [] if ok else [{
            'code': 'INSUFFICIENT_DATA', 'field': table,
            'message': '表 %s 有效数据不足（%d < %d）' % (table, rows, min_rows),
            'fix_hint': fix_hint,
        }],
    }


def _check_supplier_qualification_rows(conn: sqlite3.Connection) -> Dict[str, Any]:
    """供应商资格结论就绪：写方登记已生效 + 存在 ≥1 条 active 结论（SASS B1）。"""
    writer_issue = None
    try:
        from meta.services.supplier_qualification_service import (
            SupplierQualificationService)
        if not callable(getattr(SupplierQualificationService, 'record_conclusion', None)):
            writer_issue = {
                'code': 'WRITER_NOT_REGISTERED', 'field': 'supplier_qualification',
                'message': 'supplier_qualification 写方未登记 record_conclusion',
                'fix_hint': '确认 meta.services.supplier_qualification_service 已实现结论写入',
            }
    except Exception as exc:  # noqa: BLE001
        writer_issue = {
            'code': 'WRITER_NOT_REGISTERED', 'field': 'supplier_qualification',
            'message': 'supplier_qualification 写方不可导入: %s' % exc,
            'fix_hint': '确认 meta.services.supplier_qualification_service 可导入',
        }
    base = _check_table_min(
        conn, 'supplier_qualification_rows', table='supplier_qualification',
        sql="SELECT COUNT(*) FROM supplier_qualification WHERE status='active'",
        fix_hint='先由供应商准入动作（party_relation.qualify）产出 active 资格结论再启用门禁')
    base['writer_registered'] = writer_issue is None
    if writer_issue:
        base['ok'] = False
        base['completeness'] = 0.0
        base['issues'] = [writer_issue] + list(base.get('issues') or [])
    return base


def _check_supplier_vendor_relations(conn: sqlite3.Connection) -> Dict[str, Any]:
    return _check_table_min(
        conn, 'supplier_vendor_relations', table='party_relations',
        sql="SELECT COUNT(*) FROM party_relations WHERE role='vendor'",
        fix_hint='维护供应商 party_relations(role=vendor) 往来关系，确保每个供应商唯一')


def _check_supplier_scope_map(conn: sqlite3.Connection) -> Dict[str, Any]:
    from meta.services import quality_qualification_service as qq
    try:
        result = qq.validate_scope_map_config(conn)
    except Exception as exc:  # noqa: BLE001
        raise GateConfigError('scope_map 校验异常: %s' % exc) from exc
    issues = []
    for item in result.get('issues') or ():
        issues.append({
            'code': item.get('code') or qq.CODE_MAPPING_MISSING,
            'field': item.get('field') or 'scope_map',
            'message': item.get('message') or '',
            'fix_hint': item.get('fix_hint') or '',
        })
    counts = result.get('mapping_counts') or {}
    total = sum(int(counts.get(key) or 0) for key in ('groups', 'orgs', 'sites'))
    return {
        'id': 'supplier_scope_map',
        'ok': bool(result.get('ok')),
        'version': result.get('version') or '',
        'mapping_counts': counts,
        'completeness': 1.0 if result.get('ok') else 0.0,
        'total_mappings': total,
        'issues': issues if issues else ([] if result.get('ok') else [{
            'code': qq.CODE_MAPPING_MISSING, 'field': 'scope_map',
            'message': 'scope_map 未就绪',
            'fix_hint': '在 quality.qualification.scope_map 补全 version/groups/orgs/sites',
        }]),
    }


def _check_equipment_rows(conn: sqlite3.Connection) -> Dict[str, Any]:
    return _check_table_min(
        conn, 'equipment_rows', table='equipment',
        sql='SELECT COUNT(*) FROM equipment',
        fix_hint='补齐设备主数据 equipment 记录后再启用校准门禁')


def _check_calibration_specs_active(conn: sqlite3.Connection) -> Dict[str, Any]:
    return _check_table_min(
        conn, 'calibration_specs_active',
        table='equipment_calibration_specs',
        sql="SELECT COUNT(*) FROM equipment_calibration_specs "
            "WHERE status='active' AND is_required=1",
        fix_hint='为设备或设备类型维护 active 且 is_required=1 的校准规格')


def _check_calibration_records_active(conn: sqlite3.Connection) -> Dict[str, Any]:
    return _check_table_min(
        conn, 'calibration_records_active', table='equipment_calibrations',
        sql="SELECT COUNT(*) FROM equipment_calibrations WHERE status='active'",
        fix_hint='补齐设备校准记录 equipment_calibrations(status=active)')


def _check_calibration_spec_scope(conn: sqlite3.Connection) -> Dict[str, Any]:
    from meta.services import equipment_calibration_service as eq
    from meta.services.quality_decision import QualityError
    if not _table_exists(conn, 'equipment_calibration_specs'):
        return {
            'id': 'calibration_spec_scope', 'ok': False, 'completeness': 0.0,
            'issues': [{
                'code': 'TABLE_MISSING', 'field': 'equipment_calibration_specs',
                'message': '表不存在: equipment_calibration_specs',
                'fix_hint': '执行迁移创建校准规格表',
            }],
        }
    rows = conn.execute(
        "SELECT * FROM equipment_calibration_specs "
        "WHERE status='active' AND is_required=1").fetchall()
    cols = [item[0] for item in conn.execute(
        "SELECT * FROM equipment_calibration_specs LIMIT 0").description or ()]
    issues: List[Dict[str, Any]] = []
    for row in rows:
        data = dict(zip(cols, row))
        try:
            eq.validate_spec_scope(conn, data, current_id=data.get('id'))
        except QualityError as exc:
            issues.append({
                'code': getattr(exc, 'code', 'EQUIPMENT_CALIBRATION_SPEC_INVALID'),
                'field': getattr(exc, 'field', None) or 'equipment_calibration_specs',
                'message': str(exc),
                'fix_hint': '修正该 active 校准规格：归属 equipment_id / equipment_kind 二选一、'
                            'cycle_unit 合法且同设备/类型唯一 active 强制规格（spec_no=%s）'
                            % data.get('spec_no'),
            })
    if not rows:
        issues.append({
            'code': 'INSUFFICIENT_DATA', 'field': 'equipment_calibration_specs',
            'message': '缺少 active 且 is_required=1 的校准规格',
            'fix_hint': '先维护至少一条 active 强制校准规格',
        })
    return {
        'id': 'calibration_spec_scope', 'ok': not issues,
        'checked_rows': len(rows), 'completeness': 1.0 if not issues else 0.0,
        'issues': issues,
    }


READINESS_CHECKS: Dict[str, Callable[[sqlite3.Connection], Dict[str, Any]]] = {
    'supplier_qualification_rows': _check_supplier_qualification_rows,
    'supplier_vendor_relations': _check_supplier_vendor_relations,
    'supplier_scope_map': _check_supplier_scope_map,
    'equipment_rows': _check_equipment_rows,
    'calibration_specs_active': _check_calibration_specs_active,
    'calibration_records_active': _check_calibration_records_active,
    'calibration_spec_scope': _check_calibration_spec_scope,
}


# --------------------------------------------------------------------------- declaration
def _declaration_issues(root: Path, config: Mapping[str, Any]) -> List[Dict[str, Any]]:
    from meta.tools import masterdata_confirmations as conf
    issues: List[Dict[str, Any]] = []
    check_id = 'DECL'
    ledger, _ledger_error = conf.load_ledger(root)
    ledger_items = {str(item.get('id')): item
                    for item in (ledger.get('items') or ())
                    if isinstance(item, Mapping)}
    top_spec_ref = str(config.get('spec_ref') or '')
    if not top_spec_ref or not (Path(root) / top_spec_ref).exists():
        issues.append(_issue(
            'GATE-CONFIG', check_id, '缺 spec_ref 或引用文件不存在: %r' % top_spec_ref,
            fix_hint='在 gate_readiness.yaml 顶层补充存在的 spec_ref',
            file=_CONFIG_REL))
    if str(config.get('single_owner') or '') != _CONFIG_REL:
        issues.append(_issue(
            'GATE-OWNER', check_id,
            'single_owner 必须声明唯一配置 owner=%s' % _CONFIG_REL,
            fix_hint='设置 single_owner: %s，禁止第二个就绪检查配置/入口' % _CONFIG_REL))
    aql = config.get('aql_boundary') or {}
    if not isinstance(aql, Mapping):
        issues.append(_issue(
            'GATE-AQL', check_id, 'aql_boundary 必须是 mapping',
            fix_hint='声明 auto_accept_reject_decision: false 与 decision_ref: MDC-001'))
    else:
        if aql.get('auto_accept_reject_decision') is not False:
            issues.append(_issue(
                'GATE-AQL', check_id,
                'B2 自动接收/拒收判定不做；aql_boundary.auto_accept_reject_decision 必须为 false',
                fix_hint='改回 false 并先立 ADR 后才能引入自动判定'))
        decision_ref = str(aql.get('decision_ref') or '').strip()
        if not decision_ref:
            issues.append(_issue(
                'GATE-AQL', check_id, 'aql_boundary 缺业务复核 decision_ref',
                fix_hint='引用待确认台账唯一真源中的 AQL 复核条目（MDC-001）'))
        else:
            item = ledger_items.get(decision_ref)
            if item is None:
                issues.append(_issue(
                    'GATE-AQL', check_id,
                    'AQL 业务复核条目不存在于唯一台账: %s' % decision_ref,
                    fix_hint='在 docs/masterdata/open-confirmations.yaml 登记 AQL 复核条目'))
            elif str(item.get('status') or '') != 'confirmed' or not str(
                    item.get('decision_ref') or '').strip():
                issues.append(_issue(
                    'GATE-AQL', check_id,
                    'AQL 业务复核未确认（需人类 approver 确认并填写 decision_ref）: %s'
                    % decision_ref,
                    fix_hint='由质量总监/PM 在待确认台账确认 AQL 复核条目'))
            else:
                missing_review = [key for key in (
                    'reviewer', 'reviewed_version', 'reviewed_scope',
                    'review_date', 'conclusion_ref')
                    if not str(item.get(key) or '').strip()]
                if missing_review:
                    issues.append(_issue(
                        'GATE-AQL', check_id,
                        'AQL 业务复核记录缺字段: %s' % ','.join(missing_review),
                        fix_hint='在待确认台账唯一 AQL 复核条目补齐 owner/reviewer/'
                                 'version/date/scope/conclusion_ref（禁止双写第二台账）',
                        field=','.join(missing_review)))

    seen_ids: set = set()
    for index, gate in enumerate(config.get('gates') or ()):
        label = 'gates[%d]' % index
        if not isinstance(gate, Mapping):
            issues.append(_issue(
                'GATE-CONFIG', check_id, '%s 必须是 mapping' % label,
                fix_hint='按 gate_id/title/owner/... 结构声明'))
            continue
        gate_id = str(gate.get('gate_id') or '').strip()
        label = gate_id or label
        if not gate_id:
            issues.append(_issue(
                'GATE-CONFIG', check_id, '%s 缺 gate_id' % label,
                fix_hint='补充唯一 gate_id'))
        elif gate_id in seen_ids:
            issues.append(_issue(
                'GATE-CONFIG', check_id, '重复 gate_id: %s' % gate_id,
                fix_hint='合并/重命名重复门禁'))
        seen_ids.add(gate_id)
        missing = [field for field in _GATE_REQUIRED
                   if gate.get(field) in (None, '', [], {})]
        if missing:
            issues.append(_issue(
                'GATE-CONFIG', check_id,
                '%s 缺必填字段: %s' % (label, ','.join(missing)),
                fix_hint='补齐 gate_readiness.yaml 声明字段'))
            continue
        if str(gate.get('default_state')) != 'off':
            issues.append(_issue(
                'GATE-DEFAULT', check_id,
                '%s default_state 必须为 off（默认关闭 fail-closed）' % label,
                fix_hint='将 default_state 改为 off'))
        # 参数默认值静态校验（复用待确认台账 owner 的迁移解析）
        from meta.tools import masterdata_confirmations as conf
        for param_key in (gate.get('enable_flag'), gate.get('rollback_flag')):
            default_val = conf.resolve_param_default(root, str(param_key))
            if default_val is None:
                issues.append(_issue(
                    'GATE-PARAM', check_id,
                    '%s 参数 %s 未在迁移 PARAM_DEFS 中注册默认值' % (label, param_key),
                    fix_hint='在参数迁移中注册该控制参数默认值（默认 false/off）'))
            elif str(default_val).strip().lower() not in ('false', '0', 'off', ''):
                issues.append(_issue(
                    'GATE-PARAM', check_id,
                    '%s 参数 %s 默认值必须关闭（当前 %r）' % (
                        label, param_key, default_val),
                    fix_hint='将 enable/rollback 参数默认值改为 false'))
        for param_key in gate.get('related_flags') or ():
            if conf.resolve_param_default(root, str(param_key)) is None:
                issues.append(_issue(
                    'GATE-PARAM', check_id,
                    '%s 关联参数 %s 未注册默认值' % (label, param_key),
                    fix_hint='确认关联参数在迁移 PARAM_DEFS 中注册'))
        expires_on = str(gate.get('expires_on') or '').strip()
        try:
            import datetime as _dt
            _dt.date.fromisoformat(expires_on)
        except ValueError:
            issues.append(_issue(
                'GATE-EXPIRES', check_id,
                '%s expires_on 必须是 ISO 日期(YYYY-MM-DD): %r' % (
                    label, expires_on),
                fix_hint='设置 expires_on（YYYY-MM-DD）；到期需重新评审启用'))
        # 数据/映射检查必须已在 READINESS_CHECKS 登记（单一 owner）
        for key in ('data_readiness', 'mapping_readiness'):
            for check_name in gate.get(key) or ():
                if str(check_name) not in READINESS_CHECKS:
                    issues.append(_issue(
                        'GATE-CHECK', check_id,
                        '%s %s 引用了未登记检查: %s' % (label, key, check_name),
                        fix_hint='在 gate_readiness.READINESS_CHECKS 登记唯一实现'))
        # 引用可达性：spec / runbook / 告警 / SLO
        spec_ref = str(gate.get('spec_ref') or '')
        if not spec_ref or not (Path(root) / spec_ref.split(' ')[0]).exists():
            issues.append(_issue(
                'GATE-REF', check_id, '%s spec_ref 文件不存在: %r' % (label, spec_ref),
                fix_hint='改为存在的规格文档路径（含 § 章节可保留）'))
        runbook_ref = gate.get('runbook_ref')
        ok, reason = _ref_reachable(
            root, {'file': runbook_ref},
            anchors=tuple(gate.get('runbook_anchors') or ()))
        if not ok:
            issues.append(_issue(
                'GATE-RUNBOOK', check_id, '%s runbook 不可达: %s' % (label, reason),
                fix_hint='按 runbook_ref 创建操作文档并包含启用/灰度/回滚/数据修复/验证章节'))
        for ref_key in ('alerts_ref', 'slo_ref'):
            ok, reason = _ref_reachable(root, gate.get(ref_key))
            if not ok:
                issues.append(_issue(
                    'GATE-REF', check_id,
                    '%s %s 不可达: %s' % (label, ref_key, reason),
                    fix_hint='指向既有告警映射/环境阈值 owner，不新增阈值'))
        # 人工签字条目必须在待确认台账存在
        decision_ref = str(gate.get('decision_ref') or '').strip()
        if decision_ref and decision_ref not in ledger_items:
            issues.append(_issue(
                'GATE-SIGNOFF', check_id,
                '%s decision_ref 不在待确认台账: %s' % (label, decision_ref),
                fix_hint='在 docs/masterdata/open-confirmations.yaml 登记/引用 %s'
                         % decision_ref))
        for conf_id in gate.get('prerequisites') or ():
            if str(conf_id) not in ledger_items:
                issues.append(_issue(
                    'GATE-SIGNOFF', check_id,
                    '%s 前置人工确认项不存在于待确认台账: %s' % (label, conf_id),
                    fix_hint='在 docs/masterdata/open-confirmations.yaml 登记/引用 %s' % conf_id))
    return issues


# --------------------------------------------------------------------------- preflight
def _evaluate_signoff(root: Path, gate: Mapping[str, Any]) -> Dict[str, Any]:
    from meta.tools import masterdata_confirmations as conf
    ledger, _error = conf.load_ledger(root)
    items = {str(item.get('id')): item
             for item in (ledger.get('items') or ())
             if isinstance(item, Mapping)}
    required = [str(item) for item in gate.get('prerequisites') or ()]
    records = []
    confirmed = True
    for conf_id in required:
        item = items.get(conf_id) or {}
        status = str(item.get('status') or 'missing')
        decision_ref = str(item.get('decision_ref') or '').strip()
        is_confirmed = status == 'confirmed' and bool(decision_ref)
        if not is_confirmed:
            confirmed = False
        records.append({
            'id': conf_id, 'status': status,
            'decision_ref': decision_ref, 'confirmed': is_confirmed,
        })
    return {
        'required': bool(required),
        'confirmed': confirmed if required else True,
        'approver': gate.get('human_approver'),
        'confirmations': records,
    }


def _gate_ready_check(
        root: Path, conn: sqlite3.Connection, gate: Mapping[str, Any],
        *, config_owner: str = 'quality-platform',
) -> Dict[str, Any]:
    gate_id = str(gate.get('gate_id') or '')
    check_id = 'GATE-%s' % gate_id.upper().replace('-', '_')
    issues: List[Dict[str, Any]] = []
    data_results: List[Dict[str, Any]] = []
    mapping_results: List[Dict[str, Any]] = []

    def _run(name: str) -> Dict[str, Any]:
        func = READINESS_CHECKS.get(name)
        if func is None:
            raise GateConfigError('未登记就绪检查: %s' % name)
        result = func(conn)
        result['id'] = result.get('id') or name
        return result

    for name in gate.get('data_readiness') or ():
        data_results.append(_run(str(name)))
    for name in gate.get('mapping_readiness') or ():
        mapping_results.append(_run(str(name)))
    for result in data_results:
        for item in result.get('issues') or ():
            issues.append(_issue(
                'GATE-DATA', check_id, '[%s] %s' % (result['id'], item['message']),
                fix_hint=item.get('fix_hint') or '修复数据并复跑 gate_readiness',
                owner=str(gate.get('owner') or config_owner),
                field=item.get('field') or ''))
    for result in mapping_results:
        for item in result.get('issues') or ():
            issues.append(_issue(
                'GATE-MAPPING', check_id,
                '[%s] %s' % (result['id'], item['message']),
                fix_hint=item.get('fix_hint') or '修复映射并复跑 gate_readiness',
                owner=str(gate.get('owner') or config_owner),
                field=item.get('field') or ''))

    def _avg(results: Sequence[Mapping[str, Any]]) -> float:
        if not results:
            return 1.0
        return round(sum(float(item.get('completeness') or 0.0)
                         for item in results) / len(results), 4)

    data_completeness = _avg(data_results)
    mapping_completeness = _avg(mapping_results)
    signoff = _evaluate_signoff(root, gate)
    if not signoff['confirmed']:
        missing = [item['id'] for item in signoff['confirmations']
                   if not item['confirmed']]
        issues.append(_issue(
            'GATE-SIGNOFF', check_id,
            '人工签字未完成: %s（须 confirmed 且填 decision_ref）' % ','.join(missing),
            fix_hint='由人类 approver（%s）在 docs/masterdata/open-confirmations.yaml '
                     '确认 %s 并填写 decision_ref，Agent 不得代签'
                     % (gate.get('human_approver'), ','.join(missing)),
            owner=str(gate.get('owner') or config_owner)))

    default_off = str(gate.get('default_state')) == 'off'
    rollback_ready = bool(gate.get('rollback_flag')) and bool(
        gate.get('rollback_steps'))
    alerts_ok, alerts_reason = _ref_reachable(root, gate.get('alerts_ref'))
    slo_ok, slo_reason = _ref_reachable(root, gate.get('slo_ref'))
    runbook_ok, runbook_reason = _ref_reachable(
        root, {'file': gate.get('runbook_ref')},
        anchors=tuple(gate.get('runbook_anchors') or ()))
    if not alerts_ok:
        issues.append(_issue(
            'GATE-ALERT', check_id, '告警引用不可达: %s' % alerts_reason,
            fix_hint='修正 alerts_ref 指向既有告警事件映射 owner'))
    if not slo_ok:
        issues.append(_issue(
            'GATE-SLO', check_id, 'SLO/阈值引用不可达: %s' % slo_reason,
            fix_hint='修正 slo_ref 指向既有环境阈值 owner'))
    if not runbook_ok:
        issues.append(_issue(
            'GATE-RUNBOOK', check_id, 'runbook 不可达: %s' % runbook_reason,
            fix_hint='补齐 docs/runbooks/quality-gate-enablement.md'))
    ready = not issues and default_off and rollback_ready
    result = {
        'gate_id': gate_id,
        'title': gate.get('title'),
        'owner': gate.get('owner'),
        'spec_ref': gate.get('spec_ref'),
        'status': 'ready' if ready else 'blocked',
        'ready': ready,
        'default_state': gate.get('default_state'),
        'switch': {
            'enable_flag': gate.get('enable_flag'),
            'rollback_flag': gate.get('rollback_flag'),
            'default_off': default_off,
            'canary_plan': list(gate.get('canary_plan') or ()),
        },
        'rollback': {
            'ready': rollback_ready,
            'flag': gate.get('rollback_flag'),
            'steps': list(gate.get('rollback_steps') or ()),
        },
        'decision_ref': gate.get('decision_ref'),
        'expires_on': gate.get('expires_on'),
        'data': {
            'completeness': data_completeness,
            'checks': data_results,
        },
        'mapping': {
            'completeness': mapping_completeness,
            'checks': mapping_results,
        },
        'human_signoff': signoff,
        'alerts': {'reachable': alerts_ok, 'ref': gate.get('alerts_ref')},
        'slo': {'reachable': slo_ok, 'ref': gate.get('slo_ref')},
        'runbook': {'reachable': runbook_ok, 'ref': gate.get('runbook_ref')},
        'fix_hints': [item.get('fix_hint') for item in issues
                      if item.get('fix_hint')],
    }
    return {'result': result,
            'check': (common.fail_check(check_id, issues, reason='gate blocked')
                      if issues else common.pass_check(check_id))}


# --------------------------------------------------------------------------- run
def run_gate_readiness(
        root: Optional[Path] = None,
        *,
        phase: str = 'preflight',
        gate_id: Optional[str] = None,
        db_path: Optional[str] = None,
        conn=None,
) -> Dict[str, Any]:
    root = Path(root or common.default_root())
    config = load_gate_config(root)
    gates = [gate for gate in config.get('gates') or ()
             if isinstance(gate, Mapping)]
    selected = gates
    if gate_id:
        selected = [gate for gate in gates
                    if str(gate.get('gate_id')) == str(gate_id)]
        if not selected:
            raise GateConfigError('未知 gate_id: %s' % gate_id)
    owner = str(config.get('owner') or 'quality-platform')
    declaration_issues = _declaration_issues(root, config)
    checks: List[Dict[str, Any]] = []
    gate_results: List[Dict[str, Any]] = []
    if phase == 'declaration':
        checks.append(
            common.fail_check('GATE-DECLARATION', declaration_issues,
                              reason='declaration errors')
            if declaration_issues else common.pass_check('GATE-DECLARATION'))
    elif phase == 'preflight':
        if declaration_issues:
            checks.append(common.fail_check(
                'GATE-DECLARATION', declaration_issues,
                reason='declaration errors'))
        else:
            checks.append(common.pass_check('GATE-DECLARATION'))
            if conn is None:
                resolved_db = _resolve_db_path(root, db_path)
                conn = _open_db(resolved_db)
                own_conn = True
            else:
                own_conn = False
            try:
                for gate in selected:
                    outcome = _gate_ready_check(root, conn, gate, config_owner=owner)
                    checks.append(outcome['check'])
                    gate_results.append(outcome['result'])
            finally:
                if own_conn:
                    conn.close()
    else:
        raise GateConfigError('unknown phase: %s' % phase)
    summary_extra = {
        'phase': phase,
        'selected_gate': gate_id or 'all',
        'gates_total': len(selected),
        'gates_ready': sum(1 for item in gate_results if item.get('ready')),
        'gates_blocked': sum(1 for item in gate_results if not item.get('ready')),
        'single_owner': config.get('single_owner'),
        'aql_boundary': dict(config.get('aql_boundary') or {}),
    }
    report = common.build_report(
        TOOL, root, checks, strict=False, summary_extra=summary_extra)
    report['gates'] = gate_results
    report['config_owner'] = owner
    report['spec_ref'] = config.get('spec_ref')
    report['single_owner'] = config.get('single_owner')
    report['aql_boundary'] = dict(config.get('aql_boundary') or {})
    return report


def main(argv: Optional[Sequence[str]] = None, *, conn=None) -> int:
    parser = argparse.ArgumentParser(
        description='质量门禁运营就绪检查（L23 C 23.8-23.11）')
    parser.add_argument('--phase', choices=('declaration', 'preflight'),
                        default='preflight')
    parser.add_argument('--gate', default=None, help='仅检查指定 gate_id')
    parser.add_argument('--db', default=None, help='SQLite 数据库路径')
    parser.add_argument('--root', default='')
    parser.add_argument('--json', nargs='?', const='-', default='')
    args = parser.parse_args(argv)
    try:
        root = Path(args.root).resolve() if args.root else common.default_root()
        report = run_gate_readiness(
            root, phase=args.phase, gate_id=args.gate, db_path=args.db,
            conn=conn)
    except GateConfigError as exc:
        print('ERROR: gate_readiness: %s' % exc, file=sys.stderr)
        return 2
    except Exception as exc:  # noqa: BLE001
        print('ERROR: gate_readiness 运行异常: %s' % exc, file=sys.stderr)
        return 2
    common.emit_report(report, args.json)
    if args.json != '-':
        common.print_report_lines(report)
    fix_hints = []
    for gate in report.get('gates') or ():
        for hint in gate.get('fix_hints') or ():
            if hint and hint not in fix_hints:
                fix_hints.append(hint)
    if args.json == '-' and fix_hints:
        print(json.dumps({'fix_hints': fix_hints}, ensure_ascii=False))
    return common.report_exit_code(report)


if __name__ == '__main__':
    sys.exit(main())
