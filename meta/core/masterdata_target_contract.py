# -*- coding: utf-8 -*-
"""主数据目标依赖契约（spec-masterdata-target-dependency-2026-12-23 §4.5）。

单点实现：
- 三分类统一 resolver（master_data_profile / system_object / 豁免），
  其他模块禁止硬编码系统对象、白名单、豁免、快照默认策略；
- 规则 MD-TARGET-01..05 / MD-DEP-01..03（策略层，结构约束复用 relation_contract）；
- 生成物：``meta/generated/masterdata_target_graph.json``（节点/边/窗口）与
  ``meta/generated/masterdata_target_report.json``（只读汇总，不参与规则判定）。

CLI::

    python -m meta.core.masterdata_target_contract --emit-graph --emit-report
    python -m meta.core.masterdata_target_contract --check
"""
from __future__ import annotations

import argparse
import datetime as _dt
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from meta.core import yaml_compat
from meta.core import location_domain as ld
from meta.core import reference_contract as refc
from meta.core import relation_contract as rc
from meta.core import parameter_reader
from meta.core import declaration_consumers
from meta.core import legacy_registry
from meta.core.declaration_schema import SNAPSHOT_INVALIDATION_VALUES, SYSTEM_OBJECT_ROLES

ROOT = Path(__file__).resolve().parents[2]

PACK_ID = 'masterdata_target'
SPEC_REF = 'docs/specs/spec-masterdata-target-dependency-2026-12-23.md §4.5'
CONFIG_REL = 'meta/config/masterdata_target_domain.yaml'
GRAPH_REL = 'meta/generated/masterdata_target_graph.json'
REPORT_REL = 'meta/generated/masterdata_target_report.json'
BASELINES_REL = 'meta/config/masterdata_baselines.yaml'
BASELINE_SEGMENT = 'masterdata_target'
LOCATION_CONFIG_REL = 'meta/config/location_domain.yaml'
GENERATOR = 'meta/core/masterdata_target_contract.py'

RULES: Tuple[str, ...] = (
    'MD-TARGET-01', 'MD-TARGET-02', 'MD-TARGET-03', 'MD-TARGET-04', 'MD-TARGET-05',
    'MD-DEP-01', 'MD-DEP-02', 'MD-DEP-03',
)
RULE_META: Dict[str, Dict[str, str]] = {
    rule: {'severity': 'ERROR', 'owner': 'masterdata-governance', 'source': GENERATOR}
    for rule in RULES
}
RULE_TITLES: Dict[str, str] = {
    'MD-TARGET-01': '主数据对象引用目标必须命中三分类之一（profile/system_object/有效豁免）',
    'MD-TARGET-02': '关系与字段声明完整性（悬空 target / 豁免与关系冲突 / profile 未生效）',
    'MD-TARGET-03': 'system_object 声明完整性与视图一致性',
    'MD-TARGET-04': '豁免登记有效性（字段封闭 / 到期 / 入向关系只减不增）',
    'MD-TARGET-05': 'location profile 引用合法性与无僵尸 profile',
    'MD-DEP-01': '主数据→交易对象边必须声明 reference_kind: evidence_snapshot',
    'MD-DEP-02': 'evidence_snapshot 策略与结构约束（白名单 + relation_contract 单点输出）',
    'MD-DEP-03': '依赖域配置与迁移窗口有效性（根键封闭 / 白名单对应真实关系 / 窗口）',
}
ERROR_CODES: Dict[str, str] = {rule: rule.replace('-', '_') for rule in RULES}

# 配置根键（封闭）
ROOT_KEYS = frozenset({'version', 'exemptions', 'evidence_snapshots',
                       'migration_windows', 'snapshot_defaults'})
EXEMPTION_KEYS = frozenset({'object', 'owner', 'reason', 'expires_on', 'decision_ref'})
EVIDENCE_KEYS = frozenset({'id', 'source_object', 'relation', 'target',
                           'reference_kind', 'owner', 'reason', 'expires_on',
                           'decision_ref'})
WINDOW_KEYS = frozenset({'id', 'legacy_ref', 'new_ref', 'mode', 'rollback_switch',
                         'parity_metrics', 'archive_path', 'owner', 'expires_on',
                         'decision_ref'})
SNAPSHOT_DEFAULT_KEYS = frozenset({'existing_objects', 'new_objects'})
WINDOW_MODES = frozenset({'dual_write', 'dual_read', 'closed'})
WARN_DAYS = 60
MIN_REASON_LEN = 8
SYSTEM_OBJECT_KEYS = frozenset({'role', 'derived_from', 'constraint',
                                'write_owner', 'owner', 'reason'})
TRANSACTION_CATEGORIES = frozenset({'business_document', 'business_object'})
WRITE_ACTION_TYPES = frozenset({
    'create', 'update', 'delete', 'write', 'import', 'upsert', 'patch', 'remove',
})
READ_METHODS = frozenset({'GET', 'HEAD', 'OPTIONS'})
WINDOW_SWITCH_PREFIX = 'md_dep_'
LEGACY_READONLY_MODES = frozenset({'read_only_projection', 'legacy_readonly'})


# ------------------------------------------------------------------ 基础工具
def _parse_date(value: Any) -> Optional[_dt.date]:
    if isinstance(value, _dt.date) and not isinstance(value, _dt.datetime):
        return value
    if isinstance(value, _dt.datetime):
        return value.date()
    if not value:
        return None
    try:
        return _dt.date.fromisoformat(str(value).strip()[:10])
    except ValueError:
        return None


def _load_yaml(path: Path) -> Any:
    if not path.is_file():
        return None
    try:
        return yaml_compat.safe_load(path.read_text(encoding='utf-8'))
    except Exception:  # noqa: BLE001
        return None


def _as_mapping(value: Any) -> Dict[str, Any]:
    return dict(value) if isinstance(value, Mapping) else {}


def _fields_map(schema: Any) -> Dict[str, Mapping]:
    result: Dict[str, Mapping] = {}
    if not isinstance(schema, Mapping):
        return result
    for field in schema.get('fields') or ():
        if isinstance(field, Mapping) and field.get('id'):
            result[str(field.get('id'))] = field
    return result


def _relations_list(schema: Any) -> List[Mapping]:
    if not isinstance(schema, Mapping):
        return []
    return [r for r in (schema.get('relations') or ()) if isinstance(r, Mapping)]


def _is_view(schema: Any) -> bool:
    if not isinstance(schema, Mapping):
        return False
    return str(schema.get('object_type') or '').strip().lower() in ('view', 'virtual') \
        or bool(schema.get('is_view'))


def _has_profile(schema: Any) -> bool:
    if not isinstance(schema, Mapping):
        return False
    return isinstance(schema.get('master_data_profile'), Mapping) \
        and bool(schema.get('master_data_profile'))


def _semantics_category(schema: Any) -> str:
    if not isinstance(schema, Mapping):
        return ''
    semantics = schema.get('semantics')
    if isinstance(semantics, Mapping):
        return str(semantics.get('category') or '').strip()
    if isinstance(semantics, str):
        return semantics.strip()
    return str(schema.get('bo_category') or '').strip()


def _view_sql(schema: Mapping) -> str:
    vd = schema.get('view_definition')
    if isinstance(vd, Mapping):
        return str(vd.get('sql') or vd.get('definition') or '')
    if isinstance(vd, str):
        return vd
    return str(schema.get('sql') or '')


# ------------------------------------------------------------------ 配置加载
def load_domain_config(root: Optional[Path] = None) -> Dict[str, Any]:
    """读取 masterdata_target_domain.yaml；失败时返回带 __error__ 的映射。"""
    root = Path(root or ROOT)
    path = root / CONFIG_REL
    if not path.is_file():
        return {'__exists__': False, '__error__': '缺少配置文件 %s' % CONFIG_REL}
    try:
        data = yaml_compat.safe_load(path.read_text(encoding='utf-8'))
    except Exception as exc:  # noqa: BLE001
        return {'__exists__': False, '__error__': '配置解析失败: %s' % exc}
    if not isinstance(data, Mapping):
        return {'__exists__': False, '__error__': '配置根节点必须是映射'}
    out = dict(data)
    out['__exists__'] = True
    out['__error__'] = ''
    return out


def _raw_config(config: Optional[Mapping]) -> Dict[str, Any]:
    if not isinstance(config, Mapping):
        return {}
    return {str(k): v for k, v in config.items() if not str(k).startswith('__')}


def _config_exists(config: Optional[Mapping]) -> bool:
    return isinstance(config, Mapping) and bool(config.get('__exists__'))


def _entries(config: Optional[Mapping], key: str) -> List[Mapping]:
    raw = _raw_config(config)
    items = raw.get(key)
    if not isinstance(items, list):
        return []
    return [item for item in items if isinstance(item, Mapping)]


def snapshot_default_policy(existing: bool, config: Optional[Mapping] = None,
                            *, root: Optional[Path] = None) -> Optional[str]:
    """读取快照默认失效策略（resolver 单点提供，禁止调用方隐式默认）。"""
    if config is None:
        config = load_domain_config(root)
    defaults = _raw_config(config).get('snapshot_defaults')
    if not isinstance(defaults, Mapping):
        return None
    key = 'existing_objects' if existing else 'new_objects'
    value = defaults.get(key)
    if value is None:
        return None
    return str(value).strip()


def _valid_exemption(object_id: str, config: Optional[Mapping],
                     today: Optional[_dt.date] = None) -> Optional[Mapping]:
    for entry in _entries(config, 'exemptions'):
        if str(entry.get('object') or '') != object_id:
            continue
        exp = _parse_date(entry.get('expires_on'))
        if exp is None:
            return None
        if today is not None and exp < today:
            return None
        return entry
    return None


# ------------------------------------------------------------------ 统一 resolver
def load_schemas(root: Optional[Path] = None) -> Dict[str, Mapping]:
    return rc.load_schema_documents(Path(root or ROOT))


def _prepare_location(root: Optional[Path] = None) -> Path:
    root = Path(root or ROOT)
    ld.clear_cache()
    path = root / LOCATION_CONFIG_REL
    if path.is_file():
        ld.load_config(str(path))
    else:
        ld.load_config()
    return root


def _as_schema(obj: Any, schemas: Optional[Mapping] = None,
               root: Optional[Path] = None) -> Optional[Mapping]:
    if isinstance(obj, Mapping):
        return obj
    if schemas is None:
        schemas = load_schemas(root)
    schema = schemas.get(str(obj))
    return schema if isinstance(schema, Mapping) else None


def is_system_object(obj: Any, schemas: Optional[Mapping] = None,
                     root: Optional[Path] = None) -> bool:
    schema = _as_schema(obj, schemas, root)
    if not isinstance(schema, Mapping):
        return False
    so = schema.get('system_object')
    return isinstance(so, Mapping) and bool(so)


def is_evidence_snapshot(relation: Any) -> bool:
    if not isinstance(relation, Mapping):
        return False
    return str(relation.get('reference_kind') or '').strip() == 'evidence_snapshot'


def is_readonly(obj: Any, schemas: Optional[Mapping] = None,
                root: Optional[Path] = None) -> bool:
    """派生只读性：derived_view=True；system_reference=无 write_owner；其余取 write_owners.readonly。"""
    schema = _as_schema(obj, schemas, root)
    if not isinstance(schema, Mapping):
        return False
    so = schema.get('system_object')
    if isinstance(so, Mapping) and so.get('role') == 'derived_view':
        return True
    if isinstance(so, Mapping) and so.get('role') == 'system_reference':
        return not str(so.get('write_owner') or '').strip()
    wo = schema.get('write_owners')
    if isinstance(wo, Mapping):
        return bool(wo.get('readonly'))
    return False


def classify_target(object_id: str, schemas: Optional[Mapping] = None,
                    config: Optional[Mapping] = None, *,
                    root: Optional[Path] = None,
                    today: Optional[_dt.date] = None) -> Dict[str, Any]:
    """三分类统一 resolver：master_data / system_object / exemption / unclassified。"""
    if schemas is None:
        schemas = load_schemas(root)
    if config is None:
        config = load_domain_config(root)
    schema = schemas.get(object_id)
    if not isinstance(schema, Mapping):
        return {'object': object_id, 'classification': 'unclassified',
                'owner': '', 'role': '', 'write_owner': '', 'readonly': False}
    if _has_profile(schema):
        profile = schema.get('master_data_profile') or {}
        return {
            'object': object_id,
            'classification': 'master_data',
            'owner': str(profile.get('owner') or ''),
            'role': '',
            'write_owner': '',
            'readonly': is_readonly(schema),
        }
    so = schema.get('system_object')
    if isinstance(so, Mapping) and so:
        return {
            'object': object_id,
            'classification': 'system_object',
            'owner': str(so.get('owner') or ''),
            'role': str(so.get('role') or ''),
            'write_owner': str(so.get('write_owner') or ''),
            'readonly': is_readonly(schema),
        }
    exemption = _valid_exemption(object_id, config, today)
    if exemption is not None:
        return {
            'object': object_id,
            'classification': 'exemption',
            'owner': str(exemption.get('owner') or ''),
            'role': '',
            'write_owner': '',
            'readonly': True,
        }
    return {'object': object_id, 'classification': 'unclassified',
            'owner': '', 'role': '', 'write_owner': '', 'readonly': False}


def is_whitelisted(source_object: str, relation: Any, target: Optional[str] = None, *,
                   config: Optional[Mapping] = None, root: Optional[Path] = None,
                   today: Optional[_dt.date] = None) -> Optional[Mapping]:
    """evidence_snapshots 白名单精确匹配（source_object+relation+target，且未过期）。"""
    if config is None:
        config = load_domain_config(root)
    if not _config_exists(config):
        return None
    if isinstance(relation, Mapping):
        rel_id = str(relation.get('id') or '')
        if target is None:
            target = rc.relation_target(relation)
    else:
        rel_id = str(relation or '')
    target = str(target or '')
    for entry in _entries(config, 'evidence_snapshots'):
        if str(entry.get('source_object') or '') != source_object:
            continue
        if str(entry.get('relation') or '') != rel_id:
            continue
        if str(entry.get('target') or '') != target:
            continue
        if str(entry.get('reference_kind') or '') != 'evidence_snapshot':
            continue
        exp = _parse_date(entry.get('expires_on'))
        if exp is None:
            continue
        if today is not None and exp < today:
            continue
        return entry
    return None


def get_window_state(window_id: str, data_source: Any = None, default: str = 'off', *,
                     config: Optional[Mapping] = None,
                     root: Optional[Path] = None) -> str:
    """读取迁移窗口回滚开关状态（经 parameter_reader，开关名以配置为准）。"""
    if config is None:
        config = load_domain_config(root)
    code = str(window_id)
    for entry in _entries(config, 'migration_windows'):
        if str(entry.get('id') or '') == str(window_id):
            code = str(entry.get('rollback_switch') or window_id)
            break
    try:
        value = parameter_reader.read_parameter(data_source, code, default=default)
    except Exception:  # noqa: BLE001
        return default
    return default if value is None else str(value)


# ------------------------------------------------------------------ issue 工厂
def issue(rule: str, code: str, *, object: str = '', relation: Optional[str] = None,
          field: Optional[str] = None, target: Optional[str] = None,
          message: str = '', hint: str = '', severity: str = 'ERROR',
          baseline_key: Optional[str] = None, path: str = '') -> Dict[str, Any]:
    obj = str(object or '')
    rel = None if relation is None else str(relation)
    fld = None if field is None else str(field)
    tgt = None if target is None else str(target)
    file_path = path or (('meta/schemas/%s.yaml' % obj) if obj else CONFIG_REL)
    return {
        'rule': rule,
        'rule_id': rule,
        'code': code,
        'severity': severity,
        'status': 'fail' if severity == 'ERROR' else 'warn',
        'object': obj,
        'relation': rel,
        'field': fld,
        'target': tgt,
        'path': path or (('fields.%s' % fld) if fld else ''),
        'file': file_path,
        'line': 0,
        'owner': RULE_META[rule]['owner'],
        'spec_ref': SPEC_REF,
        'message': message,
        'hint': hint,
        'fix_hint': hint,
        'reason': '',
        'baseline_key': baseline_key or ('%s|%s' % (rule, code)),
        'baseline_hit': False,
    }


def _write_entry_problems(schema: Mapping) -> List[str]:
    problems: List[str] = []
    ie = schema.get('import_export')
    ie_map = ie if isinstance(ie, Mapping) else {}
    if ie_map.get('auto_crud') is not False:
        problems.append('auto_crud 未显式置为 false')
    for action in schema.get('actions') or ():
        if not isinstance(action, Mapping):
            continue
        method = str(action.get('method') or '').strip().upper()
        atype = str(action.get('type') or '').strip().lower()
        aid = str(action.get('id') or action.get('name') or '')
        if method and method not in READ_METHODS:
            problems.append('action %s method=%s 非只读' % (aid or '?', method))
        if atype in WRITE_ACTION_TYPES:
            problems.append('action %s type=%s 为写类' % (aid or '?', atype))
    return problems


# ------------------------------------------------------------------ system_object（MD-TARGET-03 / L-M9）
def _check_derived_view(oid: str, schema: Mapping, so: Mapping,
                        schemas: Mapping, add) -> None:
    derived_from = str(so.get('derived_from') or '').strip()
    src = schemas.get(derived_from) if derived_from else None
    if not derived_from or not isinstance(src, Mapping):
        add('DERIVED_FROM', 'derived_from 必须指向已注册 schema，当前=%r' % derived_from)
    if not _is_view(schema):
        ie = schema.get('import_export')
        ie_map = ie if isinstance(ie, Mapping) else {}
        if ie_map.get('auto_crud') is not False:
            add('VIEW', 'derived_view 必须 object_type: view 或 import_export.auto_crud: false')
    sql = _view_sql(schema)
    predicates = set()
    if sql:
        m = re.search(r'\bFROM\s+[`"\[]?([A-Za-z_]\w*)', sql, re.I)
        if m and isinstance(src, Mapping):
            table = m.group(1)
            src_table = str(src.get('table_name') or '')
            if src_table and table != src_table:
                add('VIEW_SQL', 'view_definition 的 FROM %s 与 derived_from=%s 的表 %s 不一致'
                    % (table, derived_from, src_table))
        for fm in re.finditer(r'([A-Za-z_]\w*)\s*=\s*\'([^\']*)\'', sql):
            predicates.add((fm.group(1), fm.group(2)))
    constraint = so.get('constraint')
    if constraint is not None:
        if not isinstance(constraint, Mapping):
            add('CONSTRAINT', 'constraint 必须是 {field, value|values}')
        else:
            extra = sorted(set(str(k) for k in constraint) - {'field', 'value', 'values'})
            if extra:
                add('CONSTRAINT', 'constraint 含未知键: %s' % ','.join(extra))
            fld = str(constraint.get('field') or '').strip()
            has_value = constraint.get('value') not in (None, '')
            has_values = constraint.get('values') not in (None, '')
            if not fld or (has_value == has_values):
                add('CONSTRAINT', 'constraint 必须提供 field 且 value/values 二选一')
            elif isinstance(src, Mapping):
                sfield = _fields_map(src).get(fld)
                if sfield is None:
                    add('CONSTRAINT_FIELD', 'constraint.field=%s 不存在于源对象 %s'
                        % (fld, derived_from))
                else:
                    vals = [constraint.get('value')] if has_value \
                        else list(constraint.get('values') or ())
                    allowed = rc.field_allowed_values(sfield)
                    if allowed:
                        allowed_s = {str(v) for v in allowed}
                        for v in vals:
                            if str(v) not in allowed_s:
                                add('CONSTRAINT_VALUE', 'constraint 值 %r 不在源字段 %s.%s 枚举中'
                                    % (v, derived_from, fld))
                    val_s = {str(v) for v in vals}
                    if predicates:
                        matched = [(f, v) for f, v in predicates
                                   if f == fld and v in val_s]
                        if not matched:
                            add('VIEW_SQL', 'constraint 与 view_definition SQL 谓词不一致'
                                '（constraint=%s.%s=%s）' % (derived_from, fld, sorted(val_s)))
                    else:
                        add('VIEW_SQL', 'view_definition 缺少与 constraint 一致的过滤谓词')
    elif predicates:
        add('CONSTRAINT', 'view_definition 存在过滤谓词但未声明 constraint')
    base_objects = schema.get('base_objects')
    vd = schema.get('view_definition')
    if base_objects is None and isinstance(vd, Mapping):
        base_objects = vd.get('base_objects')
    if base_objects and derived_from not in [str(x) for x in base_objects]:
        add('BASE_OBJECTS', 'derived_from=%s 不在 base_objects=%s 中'
            % (derived_from, list(base_objects)))
    probs = _write_entry_problems(schema)
    if _is_view(schema):
        probs = [p for p in probs if not p.startswith('auto_crud')]
    if probs:
        add('WRITE_ENTRY', '只读派生视图不得声明写入入口: %s' % '；'.join(probs))


def _check_system_reference(oid: str, schema: Mapping, so: Mapping, add) -> None:
    if _is_view(schema):
        add('ROLE', 'system_reference 不得为 view 对象')
    write_owner = str(so.get('write_owner') or '').strip()
    readonly = write_owner == ''
    wo = schema.get('write_owners')
    if isinstance(wo, Mapping) and 'readonly' in wo:
        if bool(wo.get('readonly')) != readonly:
            add('READONLY', 'write_owners.readonly=%r 与派生只读性 %r 不一致'
                % (wo.get('readonly'), readonly))
    if readonly:
        probs = _write_entry_problems(schema)
        if probs:
            add('WRITE_ENTRY', '只读系统对象不得声明写入入口: %s' % '；'.join(probs))


def system_object_issues(schemas: Mapping) -> List[Dict[str, Any]]:
    """MD-TARGET-03：system_object 声明完整性与视图一致性（L-M9 同源）。"""
    issues: List[Dict[str, Any]] = []
    for oid in sorted(schemas):
        schema = schemas[oid]
        if not isinstance(schema, Mapping) or 'system_object' not in schema:
            continue
        so = schema.get('system_object')
        if so is None:
            continue
        collected: Dict[str, List[str]] = {}

        def add(code: str, msg: str, _c: Dict[str, List[str]] = collected) -> None:
            _c.setdefault(code, []).append(msg)

        if not isinstance(so, Mapping):
            add('SHAPE', 'system_object 必须是映射')
        else:
            extra = sorted(set(str(k) for k in so) - SYSTEM_OBJECT_KEYS)
            if extra:
                add('KEYS', 'system_object 含未知键: %s' % ','.join(extra))
            role = str(so.get('role') or '').strip()
            if role not in SYSTEM_OBJECT_ROLES:
                add('ROLE', 'role 必须为 derived_view/system_reference，当前=%r' % role)
            if not str(so.get('owner') or '').strip():
                add('OWNER', 'owner 必填')
            if len(str(so.get('reason') or '').strip()) < MIN_REASON_LEN:
                add('REASON', 'reason 必填且不少于 %d 字符' % MIN_REASON_LEN)
            if _has_profile(schema):
                add('EXCLUSIVE', 'system_object 不得与 master_data_profile 并存')
            if role == 'derived_view':
                _check_derived_view(oid, schema, so, schemas, add)
            elif role == 'system_reference':
                _check_system_reference(oid, schema, so, add)
        for code in sorted(collected):
            issues.append(issue(
                'MD-TARGET-03', code, object=oid,
                baseline_key='MD-TARGET-03|%s|%s' % (oid, code),
                message='system_object 声明不合法（%s）: %s'
                        % (oid, '；'.join(collected[code])),
                hint='按 spec §4.1.1 修正 meta/schemas/%s.yaml 的 system_object 声明' % oid,
                path='meta/schemas/%s.yaml' % oid))
    return issues


def classification_exclusivity_issues(schemas: Mapping,
                                      config: Optional[Mapping] = None, *,
                                      root: Optional[Path] = None) -> List[Dict[str, Any]]:
    """三分类互斥（L-M10 / MD-TARGET-03 EXCLUSIVE / MD-TARGET-04 CONFLICT 同源）。"""
    if config is None:
        config = load_domain_config(root)
    result: List[Dict[str, Any]] = []
    exempt_objects: Dict[str, int] = {}
    for entry in _entries(config, 'exemptions'):
        oid = str(entry.get('object') or '')
        if oid:
            exempt_objects[oid] = exempt_objects.get(oid, 0) + 1
    for oid in sorted(schemas):
        schema = schemas[oid]
        if not isinstance(schema, Mapping):
            continue
        has_profile = _has_profile(schema)
        has_system = is_system_object(schema)
        has_exempt = oid in exempt_objects
        if has_profile and has_system:
            result.append({'object': oid, 'kind': 'profile_system',
                           'message': '对象 %s 同时声明 master_data_profile 与 system_object' % oid,
                           'hint': '二者互斥，仅保留一种分类'})
        if has_exempt and has_profile:
            result.append({'object': oid, 'kind': 'profile_exemption',
                           'message': '对象 %s 已有 master_data_profile 却在 exemptions 登记豁免' % oid,
                           'hint': '移除冗余豁免条目'})
        if has_exempt and has_system:
            result.append({'object': oid, 'kind': 'system_exemption',
                           'message': '对象 %s 已有 system_object 却在 exemptions 登记豁免' % oid,
                           'hint': '移除冗余豁免条目'})
        if exempt_objects.get(oid, 0) > 1:
            result.append({'object': oid, 'kind': 'exemption_duplicate',
                           'message': '对象 %s 在 exemptions 中重复登记 %d 次'
                                      % (oid, exempt_objects[oid]),
                           'hint': '每个对象仅保留一条豁免条目'})
    return result


# ------------------------------------------------------------------ MD-TARGET-01 / 02
def _is_transaction_target(target: str, schemas: Mapping) -> bool:
    schema = schemas.get(target)
    if not isinstance(schema, Mapping):
        return False
    if _has_profile(schema) or is_system_object(schema):
        return False
    return _semantics_category(schema) in TRANSACTION_CATEGORIES


def _target_issues(schemas: Mapping, config: Mapping,
                   today: _dt.date) -> List[Dict[str, Any]]:
    issues: List[Dict[str, Any]] = []
    for oid in sorted(schemas):
        schema = schemas[oid]
        if not isinstance(schema, Mapping) or not _has_profile(schema):
            continue
        rels = _relations_list(schema)
        rel_by_field: Dict[str, List[Mapping]] = {}
        for rel in rels:
            sf = rel.get('source_field')
            if sf:
                rel_by_field.setdefault(str(sf), []).append(rel)
        for rel in rels:
            rid = str(rel.get('id') or '')
            target = rc.relation_target(rel)
            if not target or target not in schemas or target == oid:
                continue
            evidence = is_evidence_snapshot(rel)
            if not evidence:
                cls = classify_target(target, schemas=schemas, config=config,
                                      today=today)
                if cls['classification'] == 'unclassified':
                    issues.append(issue(
                        'MD-TARGET-01', 'UNCLASSIFIED', object=oid, relation=rid,
                        target=target,
                        baseline_key='MD-TARGET-01|%s.%s|%s' % (oid, rid, target),
                        message='主数据对象 %s 的关系 %s 引用未分类目标 %s'
                                % (oid, rid, target),
                        hint='为目标补齐 master_data_profile / system_object 声明，'
                             '或在 masterdata_target_domain.yaml#exemptions 登记有效豁免'))
            if _is_transaction_target(target, schemas) and not evidence:
                issues.append(issue(
                    'MD-DEP-01', 'DIRECTION', object=oid, relation=rid, target=target,
                    baseline_key='MD-DEP-01|%s.%s|%s' % (oid, rid, target),
                    message='主数据对象 %s 的关系 %s 指向交易对象 %s，'
                            '但未声明 reference_kind: evidence_snapshot' % (oid, rid, target),
                    hint='优先反转依赖方向（交易侧引用主数据）；若确为审计追溯，'
                         '声明 reference_kind: evidence_snapshot 并登记 evidence_snapshots'))
        fields = _fields_map(schema)
        for fid in sorted(fields):
            f = fields[fid]
            if f.get('relation_exempt_reason') and fid in rel_by_field:
                rel_ids = [str(r.get('id') or '') for r in rel_by_field[fid]]
                issues.append(issue(
                    'MD-TARGET-02', 'EXEMPT_WITH_RELATION', object=oid, field=fid,
                    relation=rel_ids[0] if rel_ids else None,
                    baseline_key='MD-TARGET-02|exempt|%s.%s' % (oid, fid),
                    message='字段 %s.%s 已建模关系 %s，却仍保留 relation_exempt_reason'
                            % (oid, fid, ','.join(rel_ids)),
                    hint='移除 relation_exempt_reason，改为关系 + reference_profile 声明'))
            if f.get('reference_profile') not in (None, ''):
                if fid not in rel_by_field:
                    issues.append(issue(
                        'MD-TARGET-02', 'PROFILE_WITHOUT_RELATION', object=oid, field=fid,
                        baseline_key='MD-TARGET-02|profile_relation|%s.%s' % (oid, fid),
                        message='字段 %s.%s 声明 reference_profile 但缺少 source_field=%s 的关系'
                                % (oid, fid, fid),
                        hint='补充关系声明（target 指向真实对象）并保留 reference_profile'))
                else:
                    for rel in rel_by_field[fid]:
                        if rel.get('target_constraint') is not None:
                            rid = str(rel.get('id') or '')
                            issues.append(issue(
                                'MD-TARGET-02', 'INLINE_CONSTRAINT', object=oid,
                                relation=rid, field=fid, target=rc.relation_target(rel),
                                baseline_key='MD-TARGET-02|inline|%s.%s|%s' % (oid, rid, fid),
                                message='关系 %s.%s 内联 target_constraint 与字段 %s 的 '
                                        'reference_profile 并存' % (oid, rid, fid),
                                hint='移除内联 target_constraint，值域校验统一走 reference_profile'))
    # 全量悬空 target
    for oid in sorted(schemas):
        for rel in _relations_list(schemas[oid]):
            rid = str(rel.get('id') or '')
            target = rc.relation_target(rel)
            if target and target in schemas:
                continue
            issues.append(issue(
                'MD-TARGET-02', 'DANGLING_TARGET', object=oid, relation=rid,
                target=target or None,
                baseline_key='MD-TARGET-02|dangling|%s.%s|%s' % (oid, rid, target),
                message='对象 %s 的关系 %s 指向不存在的目标 %r' % (oid, rid, target),
                hint='修正 target 为已注册对象，或移除悬空关系'))
    return issues


# ------------------------------------------------------------------ MD-TARGET-04 豁免
def _exemption_issues(config: Mapping, schemas: Mapping,
                      today: _dt.date) -> List[Dict[str, Any]]:
    issues: List[Dict[str, Any]] = []
    if not _config_exists(config):
        return issues
    raw = _raw_config(config)
    items = raw.get('exemptions')
    if items is None:
        items = []
    if not isinstance(items, list):
        issues.append(issue(
            'MD-TARGET-04', 'SHAPE', baseline_key='MD-TARGET-04|shape|exemptions',
            message='exemptions 必须是列表', hint='按 spec §4.1.3 修正配置',
            path=CONFIG_REL))
        return issues
    exempt_objects: Dict[str, int] = {}
    for entry in items:
        if isinstance(entry, Mapping) and entry.get('object'):
            oid = str(entry.get('object'))
            exempt_objects[oid] = exempt_objects.get(oid, 0) + 1
    for idx, entry in enumerate(items):
        if not isinstance(entry, Mapping):
            issues.append(issue(
                'MD-TARGET-04', 'ENTRY_SHAPE',
                baseline_key='MD-TARGET-04|entry|#%d|shape' % idx,
                message='exemptions[%d] 必须是映射' % idx,
                hint='按 spec §4.1.3 修正配置', path=CONFIG_REL))
            continue
        oid = str(entry.get('object') or '').strip()
        label = oid or ('#%d' % idx)
        collected: Dict[str, List[str]] = {}

        def add(code: str, msg: str, _c: Dict[str, List[str]] = collected) -> None:
            _c.setdefault(code, []).append(msg)

        extra = sorted(set(str(k) for k in entry) - EXEMPTION_KEYS)
        if extra:
            add('KEYS', '含未知键: %s' % ','.join(extra))
        missing = sorted(EXEMPTION_KEYS - set(str(k) for k in entry))
        if missing:
            add('REQUIRED', '缺少必填键: %s' % ','.join(missing))
        if not oid:
            add('OBJECT', 'object 必填')
        elif oid not in schemas:
            add('UNKNOWN', '豁免对象 %s 不存在' % oid)
        elif _has_profile(schemas[oid]) or is_system_object(schemas[oid]):
            add('CONFLICT', '豁免对象 %s 已具备正式分类（profile/system_object）' % oid)
        if exempt_objects.get(oid, 0) > 1:
            add('DUP', '同一对象重复登记 %d 条豁免' % exempt_objects[oid])
        if not str(entry.get('owner') or '').strip():
            add('OWNER', 'owner 必填')
        if len(str(entry.get('reason') or '').strip()) < MIN_REASON_LEN:
            add('REASON', 'reason 必填且不少于 %d 字符' % MIN_REASON_LEN)
        if not str(entry.get('decision_ref') or '').strip():
            add('DECISION', 'decision_ref 必填')
        exp = _parse_date(entry.get('expires_on'))
        if exp is None:
            add('EXPIRES', 'expires_on 缺失或非 ISO 日期: %r' % entry.get('expires_on'))
        elif exp < today:
            add('EXPIRED', '豁免已于 %s 过期' % exp.isoformat())
        for code in sorted(collected):
            issues.append(issue(
                'MD-TARGET-04', code, object=oid,
                baseline_key='MD-TARGET-04|%s|%s' % (label, code),
                message='豁免条目 %s 不合法（%s）: %s'
                        % (label, code, '；'.join(collected[code])),
                hint='按 spec §4.1.3 修正 masterdata_target_domain.yaml#exemptions',
                path=CONFIG_REL))
        if exp is not None and exp >= today and (exp - today).days <= WARN_DAYS:
            issues.append(issue(
                'MD-TARGET-04', 'EXPIRING', object=oid, severity='WARN',
                baseline_key='MD-TARGET-04|%s|EXPIRING' % label,
                message='豁免条目 %s 将于 %s 到期（剩余 %d 天）'
                        % (label, exp.isoformat(), (exp - today).days),
                hint='尽快完成分类或续期评审', path=CONFIG_REL))
        # 豁免对象不得有入向关系（存量只减不增）
        if oid and oid in schemas:
            for src in sorted(schemas):
                for rel in _relations_list(schemas[src]):
                    if rc.relation_target(rel) != oid:
                        continue
                    rid = str(rel.get('id') or '')
                    issues.append(issue(
                        'MD-TARGET-04', 'INBOUND', object=oid, relation=rid, target=oid,
                        baseline_key='MD-TARGET-04|inbound|%s.%s|%s' % (src, rid, oid),
                        message='豁免对象 %s 存在入向关系 %s.%s（只减不增）'
                                % (oid, src, rid),
                        hint='移除指向豁免对象的入向关系，或将其正式分类'))
    return issues


# ------------------------------------------------------------------ MD-TARGET-05 profile
def _profile_issues(schemas: Mapping, root: Path) -> List[Dict[str, Any]]:
    issues: List[Dict[str, Any]] = []
    _prepare_location(root)
    try:
        known = {str(p) for p in ld.profile_names()}
    except Exception:  # noqa: BLE001
        known = set()
    used = set()
    for oid in sorted(schemas):
        schema = schemas[oid]
        if not isinstance(schema, Mapping):
            continue
        for f in schema.get('fields') or ():
            if not isinstance(f, Mapping):
                continue
            ref = f.get('reference_profile')
            if ref in (None, ''):
                continue
            try:
                name = str(ld.normalize_ref(ref).get('profile') or '')
            except Exception:  # noqa: BLE001
                name = str(ref.get('profile') or '') if isinstance(ref, Mapping) else str(ref)
            if not name:
                continue
            used.add(name)
            if name not in known:
                fid = str(f.get('id') or '')
                issues.append(issue(
                    'MD-TARGET-05', 'UNKNOWN_PROFILE', object=oid, field=fid,
                    target=name,
                    baseline_key='MD-TARGET-05|ref|%s.%s|%s' % (oid, fid, name),
                    message='字段 %s.%s 的 reference_profile=%s 未在 location_domain.yaml 注册'
                            % (oid, fid, name),
                    hint='在 meta/config/location_domain.yaml 注册 profile 或修正引用'))
        for rel in _relations_list(schema):
            try:
                rp = refc.relation_profile(schema, rel)
            except Exception:  # noqa: BLE001
                rp = None
            if not rp:
                continue
            name = str((rp or {}).get('profile') or '')
            if not name:
                continue
            used.add(name)
            if name not in known:
                rid = str(rel.get('id') or '')
                issues.append(issue(
                    'MD-TARGET-05', 'UNKNOWN_PROFILE', object=oid, relation=rid,
                    target=name,
                    baseline_key='MD-TARGET-05|rel|%s.%s|%s' % (oid, rid, name),
                    message='关系 %s.%s 解析出的 profile=%s 未在 location_domain.yaml 注册'
                            % (oid, rid, name),
                    hint='在 meta/config/location_domain.yaml 注册 profile 或修正引用'))
    for name in sorted(known - used):
        issues.append(issue(
            'MD-TARGET-05', 'ZOMBIE_PROFILE', target=name,
            baseline_key='MD-TARGET-05|zombie|%s' % name,
            message='location_domain.yaml 的 profile %s 未被任何字段/关系引用（僵尸 profile）' % name,
            hint='删除未使用的 profile，或让字段/关系引用它', path=LOCATION_CONFIG_REL))
    return issues


# ------------------------------------------------------------------ MD-DEP-03 配置/窗口
def _legacy_fields_index(root: Path) -> Dict[Tuple[str, str], Mapping]:
    try:
        reg = legacy_registry.collect_registry(root)
        fields = reg.get('legacy_fields') or []
    except Exception:  # noqa: BLE001
        try:
            fields = legacy_registry._merged_entries(root)[0]  # noqa: SLF001
        except Exception:  # noqa: BLE001
            fields = []
    index: Dict[Tuple[str, str], Mapping] = {}
    for entry in fields:
        if isinstance(entry, Mapping):
            index[(str(entry.get('object') or ''), str(entry.get('field') or ''))] = entry
    return index


def _resolve_ref(ref: Any, schemas: Mapping) -> Tuple[bool, str, str, str, str]:
    """解析 object.field / object.relation / object.(f1, f2) 引用。"""
    if not isinstance(ref, str) or '.' not in ref:
        return (False, '', '', '', 'ref 必须形如 object.field / object.relation / object.(f1, f2)')
    obj, member = ref.split('.', 1)
    schema = schemas.get(obj)
    if not isinstance(schema, Mapping):
        return (False, obj, '', member, '对象 %s 不存在' % obj)
    fields = _fields_map(schema)
    if member.startswith('(') and member.endswith(')'):
        names = [x.strip() for x in member[1:-1].split(',') if x.strip()]
        missing = [n for n in names if n not in fields]
        if not names or missing:
            return (False, obj, 'fields', member,
                    '复合字段 %s 含不存在字段: %s' % (member, ','.join(missing) or '(空)'))
        return (True, obj, 'fields', member, '')
    if member in fields:
        return (True, obj, 'field', member, '')
    if member in {str(r.get('id')) for r in _relations_list(schema)}:
        return (True, obj, 'relation', member, '')
    return (False, obj, '', member, '字段/关系 %s 不存在于对象 %s' % (member, obj))


def _window_issues(windows: Any, schemas: Mapping, root: Path,
                   today: _dt.date) -> List[Dict[str, Any]]:
    issues: List[Dict[str, Any]] = []
    if windows is None:
        windows = []
    if not isinstance(windows, list):
        issues.append(issue(
            'MD-DEP-03', 'WINDOWS_SHAPE', baseline_key='MD-DEP-03|windows|shape',
            message='migration_windows 必须是列表', hint='按 spec §4.1.3 修正配置',
            path=CONFIG_REL))
        return issues
    legacy = _legacy_fields_index(root)
    seen_ids = set()
    for idx, w in enumerate(windows):
        if not isinstance(w, Mapping):
            issues.append(issue(
                'MD-DEP-03', 'WINDOW_SHAPE',
                baseline_key='MD-DEP-03|window|#%d|shape' % idx,
                message='migration_windows[%d] 必须是映射' % idx,
                hint='按 spec §4.1.3 修正配置', path=CONFIG_REL))
            continue
        wid = str(w.get('id') or '').strip() or ('#%d' % idx)
        collected: Dict[str, List[str]] = {}
        warns: Dict[str, List[str]] = {}

        def add(code: str, msg: str, _c: Dict[str, List[str]] = collected) -> None:
            _c.setdefault(code, []).append(msg)

        extra = sorted(set(str(k) for k in w) - WINDOW_KEYS)
        if extra:
            add('KEYS', '含未知键: %s' % ','.join(extra))
        missing = sorted(WINDOW_KEYS - set(str(k) for k in w))
        if missing:
            add('REQUIRED', '缺少必填键: %s' % ','.join(missing))
        if wid in seen_ids:
            add('DUP', '窗口 id 重复')
        seen_ids.add(wid)
        mode = str(w.get('mode') or '').strip()
        if mode not in WINDOW_MODES:
            add('MODE', 'mode 必须为 dual_write/dual_read/closed，当前=%r' % mode)
        switch = str(w.get('rollback_switch') or '').strip()
        if not switch.startswith(WINDOW_SWITCH_PREFIX):
            add('SWITCH', 'rollback_switch 必须以 %s 开头，当前=%r'
                % (WINDOW_SWITCH_PREFIX, switch))
        elif True:
            try:
                parameter_reader.read_parameter(None, switch, default=None)
            except Exception as exc:  # noqa: BLE001
                add('SWITCH_READ', 'rollback_switch 无法经 parameter_reader 读取: %s' % exc)
        legacy_ref = w.get('legacy_ref')
        new_ref = w.get('new_ref')
        ok_legacy, l_obj, l_kind, l_member, l_msg = _resolve_ref(legacy_ref, schemas)
        ok_new, _n_obj, _n_kind, _n_member, n_msg = _resolve_ref(new_ref, schemas)
        if not ok_new:
            add('REF_NEW', 'new_ref 无效: %s' % n_msg)
        if not ok_legacy and mode != 'closed':
            add('REF_LEGACY', 'legacy_ref 无效: %s' % l_msg)
        for key in ('parity_metrics', 'archive_path', 'decision_ref', 'owner'):
            if not str(w.get(key) or '').strip():
                add('REQUIRED_VALUE', '%s 不能为空' % key)
        exp = _parse_date(w.get('expires_on'))
        if exp is None:
            add('EXPIRES', 'expires_on 缺失或非 ISO 日期: %r' % w.get('expires_on'))
        if mode != 'closed':
            if exp is not None and exp < today:
                add('EXPIRED', '窗口已于 %s 过期且 mode != closed' % exp.isoformat())
            if ok_legacy and l_kind == 'field':
                lentry = legacy.get((l_obj, l_member))
                if lentry is None:
                    add('LEGACY_REGISTRY', 'legacy 字段 %s 未登记 legacy_registry' % legacy_ref)
                else:
                    lfield = _fields_map(schemas.get(l_obj) or {}).get(l_member) or {}
                    lmode = str(lentry.get('mode') or '')
                    if not bool(lfield.get('readonly')) and lmode not in LEGACY_READONLY_MODES:
                        add('LEGACY_READONLY', 'legacy 字段 %s 未标记只读（legacy_readonly）'
                            % legacy_ref)
            if exp is not None and exp >= today and (exp - today).days <= WARN_DAYS:
                warns.setdefault('EXPIRING', []).append(
                    '窗口将于 %s 到期（剩余 %d 天）' % (exp.isoformat(), (exp - today).days))
        else:
            if ok_legacy:
                add('CLOSED_NOT_DROPPED', 'closed 窗口的 legacy_ref %s 仍存在于 schema' % legacy_ref)
            if isinstance(legacy_ref, str) and '.' in legacy_ref:
                p_obj, p_member = legacy_ref.split('.', 1)
                if (p_obj, p_member) in legacy:
                    add('CLOSED_REGISTRY', 'closed 窗口的 legacy 字段 %s 仍登记在 legacy_registry'
                        % legacy_ref)
            archive = str(w.get('archive_path') or '').strip()
            if archive and not (root / archive).is_file():
                add('ARCHIVE', 'closed 窗口归档报告不存在: %s' % archive)
        for code in sorted(collected):
            issues.append(issue(
                'MD-DEP-03', code, baseline_key='MD-DEP-03|window|%s|%s' % (wid, code),
                message='migration_windows[%s] 不合法（%s）: %s'
                        % (wid, code, '；'.join(collected[code])),
                hint='按 spec §4.1.3 修正 masterdata_target_domain.yaml#migration_windows',
                path=CONFIG_REL))
        for code in sorted(warns):
            issues.append(issue(
                'MD-DEP-03', code, severity='WARN',
                baseline_key='MD-DEP-03|window|%s|%s' % (wid, code),
                message='migration_windows[%s] %s' % (wid, '；'.join(warns[code])),
                hint='尽快完成窗口收敛并置 mode=closed', path=CONFIG_REL))
    return issues


def _config_issues(config: Mapping, schemas: Mapping, root: Path,
                   today: _dt.date) -> List[Dict[str, Any]]:
    issues: List[Dict[str, Any]] = []
    if not _config_exists(config):
        return [issue(
            'MD-DEP-03', 'MISSING', baseline_key='MD-DEP-03|config|missing',
            message='缺少依赖域配置文件或解析失败: %s' % config.get('__error__', CONFIG_REL),
            hint='按 spec §4.1.3 新建 meta/config/masterdata_target_domain.yaml',
            path=CONFIG_REL)]
    raw = _raw_config(config)
    extra = sorted(set(raw) - ROOT_KEYS)
    if extra:
        issues.append(issue(
            'MD-DEP-03', 'UNKNOWN_KEYS',
            baseline_key='MD-DEP-03|config|unknown:' + ','.join(extra),
            message='配置根节点含未知键: %s' % ','.join(extra),
            hint='根键封闭：%s' % ','.join(sorted(ROOT_KEYS)), path=CONFIG_REL))
    for key in ('version', 'snapshot_defaults'):
        if key not in raw:
            issues.append(issue(
                'MD-DEP-03', 'MISSING_KEY',
                baseline_key='MD-DEP-03|config|missing:%s' % key,
                message='配置缺少必填根键: %s' % key,
                hint='按 spec §4.1.3 补齐配置根键', path=CONFIG_REL))
    if 'version' in raw and raw.get('version') != 1:
        issues.append(issue(
            'MD-DEP-03', 'VERSION',
            baseline_key='MD-DEP-03|config|version',
            message='配置 version 必须为 1，当前=%r' % raw.get('version'),
            hint='修正 version 字段', path=CONFIG_REL))
    defaults = raw.get('snapshot_defaults')
    if 'snapshot_defaults' in raw:
        if not isinstance(defaults, Mapping):
            issues.append(issue(
                'MD-DEP-03', 'SNAPSHOT_SHAPE',
                baseline_key='MD-DEP-03|snapshot|shape',
                message='snapshot_defaults 必须是映射',
                hint='格式：{existing_objects: on_write, new_objects: read_through}',
                path=CONFIG_REL))
        else:
            keys = set(str(k) for k in defaults)
            unknown = sorted(keys - SNAPSHOT_DEFAULT_KEYS)
            missing = sorted(SNAPSHOT_DEFAULT_KEYS - keys)
            if unknown or missing:
                issues.append(issue(
                    'MD-DEP-03', 'SNAPSHOT_KEYS',
                    baseline_key='MD-DEP-03|snapshot|keys',
                    message='snapshot_defaults 键不合法（未知=%s，缺失=%s）'
                            % (','.join(unknown) or '-', ','.join(missing) or '-'),
                    hint='键封闭为 existing_objects/new_objects', path=CONFIG_REL))
            for key in sorted(keys & SNAPSHOT_DEFAULT_KEYS):
                value = str(defaults.get(key) or '').strip()
                if value not in SNAPSHOT_INVALIDATION_VALUES:
                    issues.append(issue(
                        'MD-DEP-03', 'SNAPSHOT_VALUE',
                        baseline_key='MD-DEP-03|snapshot|value:%s' % key,
                        message='snapshot_defaults.%s 值 %r 不在失效策略枚举 %s 中'
                                % (key, value, sorted(SNAPSHOT_INVALIDATION_VALUES)),
                        hint='取值为 read_through / on_write / ttl 之一', path=CONFIG_REL))
    # evidence_snapshots 条目
    ev_items = raw.get('evidence_snapshots')
    if ev_items is None:
        ev_items = []
    if not isinstance(ev_items, list):
        issues.append(issue(
            'MD-DEP-03', 'EVIDENCE_SHAPE',
            baseline_key='MD-DEP-03|evidence|shape',
            message='evidence_snapshots 必须是列表',
            hint='按 spec §4.1.3 修正配置', path=CONFIG_REL))
    else:
        seen_ids = set()
        for idx, entry in enumerate(ev_items):
            if not isinstance(entry, Mapping):
                issues.append(issue(
                    'MD-DEP-03', 'ENTRY_SHAPE',
                    baseline_key='MD-DEP-03|evidence|#%d|shape' % idx,
                    message='evidence_snapshots[%d] 必须是映射' % idx,
                    hint='按 spec §4.1.3 修正配置', path=CONFIG_REL))
                continue
            eid = str(entry.get('id') or '').strip() or ('#%d' % idx)
            collected: Dict[str, List[str]] = {}
            warns: Dict[str, List[str]] = {}

            def add(code: str, msg: str, _c: Dict[str, List[str]] = collected) -> None:
                _c.setdefault(code, []).append(msg)

            extra = sorted(set(str(k) for k in entry) - EVIDENCE_KEYS)
            if extra:
                add('KEYS', '含未知键: %s' % ','.join(extra))
            missing = sorted(EVIDENCE_KEYS - set(str(k) for k in entry))
            if missing:
                add('REQUIRED', '缺少必填键: %s' % ','.join(missing))
            if eid in seen_ids:
                add('DUP', 'id 重复')
            seen_ids.add(eid)
            if str(entry.get('reference_kind') or '') != 'evidence_snapshot':
                add('REFERENCE_KIND', 'reference_kind 必须为 evidence_snapshot')
            if len(str(entry.get('reason') or '').strip()) < MIN_REASON_LEN:
                add('REASON', 'reason 必填且不少于 %d 字符' % MIN_REASON_LEN)
            for key in ('owner', 'decision_ref', 'source_object', 'relation', 'target'):
                if not str(entry.get(key) or '').strip():
                    add('REQUIRED_VALUE', '%s 不能为空' % key)
            src = str(entry.get('source_object') or '')
            rel_id = str(entry.get('relation') or '')
            target = str(entry.get('target') or '')
            if src and not _has_profile(schemas.get(src)):
                add('SOURCE', 'source_object=%s 不是主数据对象（缺 master_data_profile）' % src)
            if target and target not in schemas:
                add('TARGET', 'target=%s 不存在' % target)
            elif target and not _is_transaction_target(target, schemas):
                add('TARGET', 'target=%s 不是交易对象' % target)
            found_rel = None
            for rel in _relations_list(schemas.get(src)):
                if str(rel.get('id') or '') == rel_id:
                    found_rel = rel
                    break
            if found_rel is None:
                add('RELATION', '来源对象 %s 不存在关系 %s' % (src, rel_id))
            else:
                actual_target = rc.relation_target(found_rel)
                if actual_target != target:
                    add('RELATION', '关系 %s.%s 的目标为 %s，与配置 target=%s 不一致'
                        % (src, rel_id, actual_target, target))
                elif not is_evidence_snapshot(found_rel):
                    add('NOT_EVIDENCE', '关系 %s.%s 尚未声明 reference_kind: evidence_snapshot'
                        % (src, rel_id))
            exp = _parse_date(entry.get('expires_on'))
            if exp is None:
                add('EXPIRES', 'expires_on 缺失或非 ISO 日期: %r' % entry.get('expires_on'))
            elif exp < today:
                add('EXPIRED', '白名单条目已于 %s 过期' % exp.isoformat())
            elif (exp - today).days <= WARN_DAYS:
                warns.setdefault('EXPIRING', []).append(
                    '白名单条目将于 %s 到期（剩余 %d 天）'
                    % (exp.isoformat(), (exp - today).days))
            for code in sorted(collected):
                issues.append(issue(
                    'MD-DEP-03', code, baseline_key='MD-DEP-03|evidence|%s|%s' % (eid, code),
                    message='evidence_snapshots[%s] 不合法（%s）: %s'
                            % (eid, code, '；'.join(collected[code])),
                    hint='按 spec §4.1.3 修正 masterdata_target_domain.yaml#evidence_snapshots',
                    path=CONFIG_REL))
            for code in sorted(warns):
                issues.append(issue(
                    'MD-DEP-03', code, severity='WARN',
                    baseline_key='MD-DEP-03|evidence|%s|%s' % (eid, code),
                    message='evidence_snapshots[%s] %s' % (eid, '；'.join(warns[code])),
                    hint='尽快完成依赖反转并收敛白名单', path=CONFIG_REL))
    issues.extend(_window_issues(raw.get('migration_windows'), schemas, root, today))
    return issues


# ------------------------------------------------------------------ MD-DEP-02 evidence_snapshot
def _dependency_issues(schemas: Mapping, config: Mapping, today: _dt.date,
                       relation_issues: Sequence[Mapping]) -> List[Dict[str, Any]]:
    issues: List[Dict[str, Any]] = []
    rel_map: Dict[Tuple[str, str], List[Mapping]] = {}
    for item in relation_issues or ():
        if not isinstance(item, Mapping):
            continue
        key = (str(item.get('object') or ''), str(item.get('relation') or ''))
        rel_map.setdefault(key, []).append(item)
    for oid in sorted(schemas):
        schema = schemas[oid]
        if not isinstance(schema, Mapping):
            continue
        for rel in _relations_list(schema):
            if not is_evidence_snapshot(rel):
                continue
            rid = str(rel.get('id') or '')
            target = rc.relation_target(rel)
            entry = is_whitelisted(oid, rel, target, config=config, today=today)
            if entry is None:
                issues.append(issue(
                    'MD-DEP-02', 'NOT_WHITELISTED', object=oid, relation=rid, target=target,
                    baseline_key='MD-DEP-02|%s.%s|whitelist' % (oid, rid),
                    message='evidence_snapshot 关系 %s.%s 未命中有效 evidence_snapshots 白名单条目'
                            % (oid, rid),
                    hint='在 masterdata_target_domain.yaml#evidence_snapshots 登记精确条目'
                         '（source_object+relation+target）且未过期'))
            if not _has_profile(schema):
                issues.append(issue(
                    'MD-DEP-02', 'SOURCE_NOT_PROFILE', object=oid, relation=rid,
                    target=target,
                    baseline_key='MD-DEP-02|%s.%s|source' % (oid, rid),
                    message='evidence_snapshot 来源 %s 不是主数据对象（缺 master_data_profile）' % oid,
                    hint='仅主数据对象可声明指向交易对象的 evidence_snapshot'))
            if target in schemas and not _is_transaction_target(target, schemas):
                issues.append(issue(
                    'MD-DEP-02', 'TARGET_NOT_TRANSACTION', object=oid, relation=rid,
                    target=target,
                    baseline_key='MD-DEP-02|%s.%s|target' % (oid, rid),
                    message='evidence_snapshot 目标 %s 不是交易对象' % target,
                    hint='evidence_snapshot 仅用于主数据→交易对象审计追溯；'
                         '配置/参考/主数据目标应改为普通引用关系'))
            for item in rel_map.get((oid, rid), ()):
                code = str(item.get('code') or item.get('error_code') or '')
                issues.append(issue(
                    'MD-DEP-02', 'STRUCTURE', object=oid, relation=rid,
                    field=item.get('field'), target=target,
                    baseline_key='MD-DEP-02|%s.%s|%s' % (oid, rid, code),
                    message='evidence_snapshot 结构约束（%s）: %s'
                            % (code, item.get('message') or ''),
                    hint=item.get('hint') or '按 relation_contract 结构约束修正该关系'))
    return issues


# ------------------------------------------------------------------ 规则汇总
def validate_all(schemas: Optional[Mapping] = None, *,
                 root: Optional[Path] = None,
                 today: Optional[_dt.date] = None,
                 config: Optional[Mapping] = None,
                 relation_issues: Optional[Sequence[Mapping]] = None
                 ) -> List[Dict[str, Any]]:
    root = Path(root or ROOT)
    today = today or _dt.date.today()
    if schemas is None:
        schemas = load_schemas(root)
    if config is None:
        config = load_domain_config(root)
    if relation_issues is None:
        relation_issues = rc.validate_all(schemas)
    issues: List[Dict[str, Any]] = []
    issues.extend(_target_issues(schemas, config, today))
    issues.extend(system_object_issues(schemas))
    issues.extend(_exemption_issues(config, schemas, today))
    issues.extend(_profile_issues(schemas, root))
    issues.extend(_config_issues(config, schemas, root, today))
    issues.extend(_dependency_issues(schemas, config, today, relation_issues))
    # 三分类互斥（与 L-M10 同源；此处只补豁免冲突，profile/system 由 MD-TARGET-03 覆盖）
    for item in classification_exclusivity_issues(schemas, config):
        kind = item.get('kind')
        if kind in ('profile_exemption', 'system_exemption', 'exemption_duplicate'):
            oid = item.get('object') or ''
            code = 'DUP' if kind == 'exemption_duplicate' else 'CONFLICT'
            issues.append(issue(
                'MD-TARGET-04', code, object=oid,
                baseline_key='MD-TARGET-04|%s|%s' % (oid, code),
                message=item.get('message') or '',
                hint=item.get('hint') or '', path=CONFIG_REL))
    issues.sort(key=lambda x: (x['rule'], x['object'], x['relation'] or '',
                               x['field'] or '', x['code'], x['baseline_key']))
    return issues


# ------------------------------------------------------------------ 汇总 / 基线
def summarize(issues: Iterable[Mapping[str, Any]]) -> Dict[str, Any]:
    items = list(issues)
    by_rule: Dict[str, int] = {rule: 0 for rule in RULES}
    for item in items:
        rule = str(item.get('rule') or '')
        if rule in by_rule:
            by_rule[rule] += 1
    baselined = [i for i in items if i.get('baseline_hit')]
    errors = [i for i in items
              if str(i.get('severity') or 'ERROR').upper() == 'ERROR'
              and not i.get('baseline_hit')]
    warnings = [i for i in items if i not in errors and i not in baselined]
    return {'issues': len(items), 'errors': len(errors),
            'warnings': len(warnings), 'baselined': len(baselined),
            'by_rule': by_rule}


def _baseline_spec():
    from meta.governance import baseline as baseline_mod
    return baseline_mod.BaselineSpec(
        path=BASELINES_REL,
        segments=('gate', 'hardcode', 'lint', 'seed', BASELINE_SEGMENT),
        owner='masterdata-governance', spec_ref=SPEC_REF)


def _apply_baseline(root: Path, issues: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    from meta.governance import baseline as baseline_mod
    try:
        baselines = baseline_mod.load_baselines(root, _baseline_spec())
    except Exception:  # noqa: BLE001
        return issues
    entries = baselines.get(BASELINE_SEGMENT) or []
    flagged, matched = baseline_mod.apply_baseline(issues, entries)
    stale = baseline_mod.stale_baseline_issues(
        entries, matched, spec=_baseline_spec(),
        segment=BASELINE_SEGMENT, strict=True)
    for item in stale:
        key = str(item.get('baseline_key') or '')
        flagged.append(issue(
            'MD-TARGET-04', 'BASELINE_STALE',
            baseline_key='MD-TARGET-04|baseline-stale|%s' % key,
            message=item.get('message') or ('存量基线条目已失效（stale）: %s' % key),
            hint='删除 masterdata_baselines.yaml#masterdata_target 中已不再命中的条目',
            path=BASELINES_REL))
    return flagged


def check_pack(root: Optional[Path] = None, *,
               today: Optional[_dt.date] = None) -> Dict[str, Any]:
    """ssot_lint pack 入口：返回 {ok, summary, issues}（issues 含基线命中标记）。"""
    root = Path(root or ROOT)
    today = today or _dt.date.today()
    schemas = load_schemas(root)
    config = load_domain_config(root)
    issues = validate_all(schemas, root=root, today=today, config=config)
    issues = _apply_baseline(root, issues)
    summary = summarize(issues)
    return {'ok': summary['errors'] == 0, 'summary': summary, 'issues': issues}


# ------------------------------------------------------------------ 生成物：依赖图 / 报告
def _window_nodes(config: Optional[Mapping]) -> List[Dict[str, Any]]:
    nodes: List[Dict[str, Any]] = []
    for entry in _entries(config, 'migration_windows'):
        wid = str(entry.get('id') or '')
        if not wid:
            continue
        nodes.append({
            'id': wid,
            'mode': str(entry.get('mode') or ''),
            'rollback_switch': str(entry.get('rollback_switch') or ''),
            'state': get_window_state(wid, config=config),
            'expires_on': str(entry.get('expires_on') or ''),
            'legacy_ref': str(entry.get('legacy_ref') or ''),
            'new_ref': str(entry.get('new_ref') or ''),
        })
    nodes.sort(key=lambda x: x['id'])
    return nodes


def _edge_window(source: str, relation: Mapping,
                 windows: Sequence[Mapping]) -> str:
    sf = str(relation.get('source_field') or '')
    legacy_ref = ('%s.%s' % (source, sf)) if sf else ''
    for w in windows:
        refs = [str(w.get('legacy_ref') or ''), str(w.get('new_ref') or '')]
        for ref in refs:
            if not ref:
                continue
            head = ref.split('.', 1)[0]
            if ref == legacy_ref or head == source:
                return str(w.get('id') or '')
    return ''


def build_graph(schemas: Optional[Mapping] = None, *,
                root: Optional[Path] = None,
                today: Optional[_dt.date] = None,
                config: Optional[Mapping] = None) -> Dict[str, Any]:
    root = Path(root or ROOT)
    today = today or _dt.date.today()
    if schemas is None:
        schemas = load_schemas(root)
    if config is None:
        config = load_domain_config(root)
    nodes: List[Dict[str, Any]] = []
    for oid in sorted(schemas):
        schema = schemas[oid]
        cls = classify_target(oid, schemas=schemas, config=config, today=today)
        nodes.append({
            'object': oid,
            'classification': cls['classification'],
            'category': _semantics_category(schema),
            'role': cls.get('role') or '',
            'owner': cls.get('owner') or '',
            'readonly': bool(cls.get('readonly')),
            'write_owner': cls.get('write_owner') or '',
        })
    windows = _window_nodes(config)
    edges: List[Dict[str, Any]] = []
    for oid in sorted(schemas):
        for rel in _relations_list(schemas[oid]):
            rid = str(rel.get('id') or '')
            target = rc.relation_target(rel)
            edges.append({
                'source': oid,
                'relation': rid,
                'target': target,
                'cardinality': str(rel.get('cardinality') or ''),
                'enforcement': rc.resolve_enforcement(rel),
                'reference_kind': str(rel.get('reference_kind') or ''),
                'evidence_snapshot': is_evidence_snapshot(rel),
                'window': _edge_window(oid, rel, windows),
            })
    edges.sort(key=lambda e: (e['source'], e['relation'], e['target']))
    return {
        'schema_version': 1,
        'generated_by': GENERATOR,
        'spec': SPEC_REF,
        'nodes': nodes,
        'edges': edges,
        'windows': windows,
    }


def build_report(graph: Optional[Mapping] = None, *,
                 schemas: Optional[Mapping] = None,
                 config: Optional[Mapping] = None,
                 root: Optional[Path] = None,
                 today: Optional[_dt.date] = None) -> Dict[str, Any]:
    """只读汇总（不参与规则判定）；报告生成日期随文件固化以保证漂移校验确定性。"""
    root = Path(root or ROOT)
    today = today or _dt.date.today()
    if graph is None:
        graph = build_graph(schemas=schemas, root=root, today=today, config=config)
    if config is None:
        config = load_domain_config(root)
    nodes = list(graph.get('nodes') or [])
    edges = list(graph.get('edges') or [])
    node_map = {str(n.get('object') or ''): n for n in nodes}
    # 报告口径与 MD-TARGET-01 一致：只统计主数据对象经非 evidence_snapshot 关系
    # 引用的目标对象（自引用 / 交易证据快照不计入"未分类目标"）。
    scoped_edges = []
    targets = set()
    for edge in edges:
        source = str(edge.get('source') or '')
        target = str(edge.get('target') or '')
        if not target or target == source or target not in node_map:
            continue
        src_node = node_map.get(source) or {}
        if src_node.get('classification') != 'master_data':
            continue
        if str(edge.get('reference_kind') or '') == 'evidence_snapshot':
            continue
        scoped_edges.append(edge)
        targets.add(target)
    counts: Dict[str, int] = {'master_data': 0, 'system_object': 0,
                              'exemption': 0, 'unclassified': 0}
    for oid in targets:
        cls = str(node_map[oid].get('classification') or 'unclassified')
        counts[cls] = counts.get(cls, 0) + 1
    unclassified = {oid for oid in targets
                    if node_map[oid].get('classification') == 'unclassified'}
    inbound: Dict[str, List[Dict[str, str]]] = {}
    for edge in scoped_edges:
        target = str(edge.get('target') or '')
        if target in unclassified:
            inbound.setdefault(target, []).append({
                'source': edge['source'], 'relation': edge['relation']})
    unclassified_targets = [
        {'object': oid,
         'inbound': sorted(inbound[oid], key=lambda x: (x['source'], x['relation']))}
        for oid in sorted(inbound)]
    expiring: List[Dict[str, Any]] = []

    def _collect(kind: str, ident: str, expires_on: Any) -> None:
        exp = _parse_date(expires_on)
        if exp is None:
            return
        days = (exp - today).days
        if days <= WARN_DAYS:
            expiring.append({'kind': kind, 'id': ident,
                             'expires_on': exp.isoformat(), 'expired': days < 0})

    for entry in _entries(config, 'exemptions'):
        _collect('exemption', str(entry.get('object') or ''), entry.get('expires_on'))
    for entry in _entries(config, 'evidence_snapshots'):
        _collect('evidence_snapshot', str(entry.get('id') or ''), entry.get('expires_on'))
    for entry in _entries(config, 'migration_windows'):
        _collect('migration_window', str(entry.get('id') or ''), entry.get('expires_on'))
    expiring.sort(key=lambda x: (x['expires_on'], x['kind'], x['id']))
    open_windows = [dict(w) for w in (graph.get('windows') or [])
                    if str(w.get('mode') or '') != 'closed']
    unconsumed = sorted(declaration_consumers.unconsumed_keys().keys())
    return {
        'schema_version': 1,
        'generated_by': GENERATOR,
        'spec': SPEC_REF,
        'generated_on': today.isoformat(),
        'classification_counts': counts,
        'unclassified_targets': unclassified_targets,
        'expiring': expiring,
        'unconsumed_keys': unconsumed,
        'open_windows': open_windows,
        'exemptions': sorted(
            [{'object': str(e.get('object') or ''),
              'owner': str(e.get('owner') or ''),
              'expires_on': str(e.get('expires_on') or ''),
              'decision_ref': str(e.get('decision_ref') or '')}
             for e in _entries(config, 'exemptions')],
            key=lambda x: x['object']),
        'evidence_snapshots': sorted(
            [{'id': str(e.get('id') or ''),
              'source_object': str(e.get('source_object') or ''),
              'relation': str(e.get('relation') or ''),
              'target': str(e.get('target') or ''),
              'expires_on': str(e.get('expires_on') or '')}
             for e in _entries(config, 'evidence_snapshots')],
            key=lambda x: x['id']),
    }


def _dump_json(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + '\n'


def emit_graph(root: Optional[Path] = None,
               *, today: Optional[_dt.date] = None) -> Path:
    root = Path(root or ROOT)
    graph = build_graph(root=root, today=today)
    path = root / GRAPH_REL
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(_dump_json(graph), encoding='utf-8')
    return path


def emit_report(root: Optional[Path] = None,
                *, today: Optional[_dt.date] = None) -> Path:
    root = Path(root or ROOT)
    graph = build_graph(root=root, today=today)
    report = build_report(graph=graph, root=root, today=today)
    path = root / REPORT_REL
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(_dump_json(report), encoding='utf-8')
    return path


def check_generated(root: Optional[Path] = None) -> Tuple[bool, List[str]]:
    root = Path(root or ROOT)
    today = _dt.date.today()
    report_path = root / REPORT_REL
    if report_path.is_file():
        try:
            data = json.loads(report_path.read_text(encoding='utf-8'))
            stored = _parse_date(data.get('generated_on'))
            if stored is not None:
                today = stored
        except Exception:  # noqa: BLE001
            pass
    graph = build_graph(root=root, today=today)
    report = build_report(graph=graph, root=root, today=today)
    problems: List[str] = []
    for rel, payload in ((GRAPH_REL, graph), (REPORT_REL, report)):
        path = root / rel
        expected = _dump_json(payload)
        if not path.is_file():
            problems.append('生成物缺失: %s（运行 --emit-graph/--emit-report 生成）' % rel)
        elif path.read_text(encoding='utf-8') != expected:
            problems.append('生成物漂移: %s（运行 --emit-graph/--emit-report 重新生成）' % rel)
    return (not problems, problems)


# ------------------------------------------------------------------ CLI
def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog='meta.core.masterdata_target_contract',
        description='主数据目标依赖契约（MD-TARGET-01..05 / MD-DEP-01..03）')
    parser.add_argument('--root', default=str(ROOT), help='仓库根目录')
    parser.add_argument('--check', action='store_true', help='校验生成物无漂移')
    parser.add_argument('--emit-graph', action='store_true', help='生成依赖图 JSON')
    parser.add_argument('--emit-report', action='store_true', help='生成汇总报告 JSON')
    parser.add_argument('--json', action='store_true', help='以 JSON 输出 pack 结果')
    args = parser.parse_args(list(argv) if argv is not None else None)
    root = Path(args.root)
    if args.emit_graph:
        print(str(emit_graph(root)))
    if args.emit_report:
        print(str(emit_report(root)))
    if args.check:
        ok, problems = check_generated(root)
        for item in problems:
            print(item)
        if ok:
            print('OK: 生成物无漂移')
        return 0 if ok else 1
    if args.emit_graph or args.emit_report:
        return 0
    result = check_pack(root)
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        summary = result['summary']
        print('masterdata_target pack: errors=%d warnings=%d issues=%d ok=%s'
              % (summary['errors'], summary['warnings'], summary['issues'], result['ok']))
        for item in result['issues']:
            if not item.get('baseline_hit'):
                print('[%s] %s %s: %s' % (item['severity'], item['rule'],
                                          item['baseline_key'], item['message']))
    return 0 if result['ok'] else 1


if __name__ == '__main__':
    sys.exit(main())




