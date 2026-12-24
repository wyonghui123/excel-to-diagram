# -*- coding: utf-8 -*-
"""[B1-0 2026-12-23] 声明层 lint 规则（temporal_semantics / master_data_profile.merge）。

MDL-03 ERROR 声明式：temporal_semantics 取值闭集 + 与有效期字段形态一致 + 解析器目标对象必须声明。
MDL-04 ERROR 声明式：master_data_profile.merge 形态与跨表引用校验（与加载期同源）。

[WP4 2026-12-23 hardening] 声明完备性规则（零 baseline）：
- MDL-05：master_data_profile.sharing 与表 tenancy 分类一致；
- MDL-06：所有表的 semantics.business_key 声明形状 fail-closed（非空字段 id 列表、
  字段存在且非 virtual、不得含 tenant_id）；租户表唯一键/业务键声明在生成 DDL 中
  具备租户内唯一语义（含 tenant_id）；
- MDL-07：master_data_profile.merge 引用目标表分类与源表一致。
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List

from meta.masterdata.lint_rules.registry import Rule, issue, register
from meta.tools import masterdata_common as common

_SPEC = 'docs/specs/spec-masterdata-ssot-b1-correctness-2026-12-23.md §2.3 / §2.4'
_SPEC_HARDENING = 'docs/specs/spec-tenant-defense-hardening-2026-12-23.md §WP4'

#: 无 schema 的历史表白名单（当前 merge 引用表均已有 schema；后续若有历史表按需显式登记）
LEGACY_MERGE_TABLES = frozenset()

#: MDL-05 可审计例外：豁免表但语义仍由父表租户隔离承载（必须同时有 schema tenancy_reason）
MDL05_EXCEPTIONS = {
    'org_functions': 'orgs 附属映射表（无独立 tenant_id，v073 结构）；'
                     '主数据共享语义由父表 orgs 的租户隔离承载',
}

#: MDL-06 可审计例外：业务键唯一性由租户作用域内的服务层校验，无 DB 唯一索引
MDL06_EXCEPTIONS = {
    'delivery_restrictions': '业务键 (name, restriction_type, valid_from) 含半开有效期，'
                             '服务层在租户作用域内校验唯一，不建 DB 唯一索引',
    'inventory_policies': 'policy_name 租户内唯一由库存策略服务写入前校验，'
                          'DB 唯一索引排队待迁移批次',
    'promotion_rules': '业务键 (promotion_id, type, version) 由促销规则服务在租户作用域内校验',
    'transport_lanes': '路线唯一性依赖半开有效期区间不重叠，由运输网络服务在租户作用域内校验',
    'cash_drawer_sessions': '「同一班次最多一个 open 会话」为状态相关约束，无法用静态唯一索引表达；'
                            '由收银会话服务在租户作用域内校验（schema index 注释同口径）',
    'store_shift_declarations': 'start_amount 声明「恰好一次」由班次声明服务在租户作用域内校验，'
                                '非静态唯一键；同班次其他类型声明允许随时间多次',
}

_RULES: List[Rule] = []
_RULE_MAP: Dict[str, Rule] = {}


_SCHEMA_CACHE: Dict[str, Any] = {}


def _load_schemas(root: Path):
    """按 root 缓存 schema 解析结果（文件签名变化时失效），避免每条规则重复解析全量 YAML。"""
    root = Path(root)
    schema_dir = root / 'meta' / 'schemas'
    if not schema_dir.exists():
        return []
    files = sorted(schema_dir.glob('*.yaml'))
    sig = tuple((p.name, p.stat().st_mtime_ns, p.stat().st_size) for p in files)
    cached = _SCHEMA_CACHE.get(str(root))
    if cached is not None and cached[0] == sig:
        return cached[1]
    rows = []
    for path in files:
        try:
            data = common.load_yaml_file(path)
        except Exception:  # noqa: BLE001
            continue
        if not isinstance(data, dict) or not data.get('id'):
            continue
        rows.append((path.relative_to(root).as_posix(), data))
    _SCHEMA_CACHE[str(root)] = (sig, rows)
    return rows


def _schemas(root: Path):
    yield from _load_schemas(root)


def _field_names(data: Dict[str, Any]):
    names = set()
    for field in data.get('fields') or []:
        if isinstance(field, dict) and field.get('id'):
            names.add(str(field.get('id')))
        elif isinstance(field, str):
            names.add(field)
    return names


def _virtual_field_names(data: Dict[str, Any]):
    """virtual 字段 id 集合（storage=virtual 或 semantics.virtual=true）。"""
    names = set()
    for field in data.get('fields') or []:
        if not isinstance(field, dict) or not field.get('id'):
            continue
        sem = field.get('semantics') if isinstance(field.get('semantics'), dict) else {}
        if str(field.get('storage') or '') == 'virtual' or sem.get('virtual') is True:
            names.add(str(field.get('id')))
    return names


def _check_mdl03(root: Path) -> List[Dict[str, Any]]:
    from meta.core.declaration_schema import TEMPORAL_SEMANTICS_VALUES
    root = Path(root)
    issues: List[Dict[str, Any]] = []
    required = {'tax_rate': 'half_open', 'currency_rate': 'as_of_latest'}
    for rel, data in _schemas(root):
        oid = str(data.get('id'))
        declared = data.get('temporal_semantics')
        fields = _field_names(data)
        declared_err = False
        if declared not in (None, ''):
            if not isinstance(declared, str) or declared not in TEMPORAL_SEMANTICS_VALUES:
                declared_err = True
                issues.append(issue(
                    _RULE_MAP['MDL-03'],
                    'temporal_semantics 取值非法: %r' % (declared,),
                    file=rel, object=oid, field='temporal_semantics',
                    fix_hint='取值必须是 half_open 或 as_of_latest',
                    baseline_key='MDL-03|%s|invalid' % rel))
            elif declared == 'half_open' and 'effective_from' not in fields:
                declared_err = True
                issues.append(issue(
                    _RULE_MAP['MDL-03'],
                    'temporal_semantics=half_open 但对象无 effective_from 字段',
                    file=rel, object=oid, field='temporal_semantics',
                    baseline_key='MDL-03|%s|field' % rel))
            elif declared == 'as_of_latest' and 'valid_from' not in fields:
                declared_err = True
                issues.append(issue(
                    _RULE_MAP['MDL-03'],
                    'temporal_semantics=as_of_latest 但对象无 valid_from 字段',
                    file=rel, object=oid, field='temporal_semantics',
                    baseline_key='MDL-03|%s|field' % rel))
        # [B3 2026-12-23] 强制覆盖面：含 effective_from 的对象必须声明 half_open（不再只覆盖白名单）
        expected = 'half_open' if 'effective_from' in fields else required.get(oid)
        if expected and not declared_err and declared != expected:
            if expected == 'half_open' and 'effective_from' in fields:
                message = '含 effective_from 的对象必须声明 temporal_semantics: half_open（实际 %r）' % (declared,)
            else:
                message = '%s 必须声明 temporal_semantics: %s（实际 %r）' % (oid, expected, declared)
            issues.append(issue(
                _RULE_MAP['MDL-03'], message,
                file=rel, object=oid, field='temporal_semantics',
                fix_hint='在 schema 顶层补 temporal_semantics: %s' % expected,
                baseline_key='MDL-03|%s|required' % rel))
    return issues


def _party_relation_roles(root: Path):
    """party_relation.role 的枚举取值集合（无法解析返回 None）。"""
    path = root / 'meta' / 'schemas' / 'party_relation.yaml'
    if not path.is_file():
        return None
    try:
        data = common.load_yaml_file(path)
    except Exception:  # noqa: BLE001
        return None
    for field in (data or {}).get('fields') or []:
        if isinstance(field, dict) and field.get('id') == 'role':
            values = []
            for item in field.get('enum_values') or []:
                if isinstance(item, dict) and item.get('value') is not None:
                    values.append(str(item.get('value')))
            return frozenset(values) if values else None
    return None


def _check_mdl04(root: Path) -> List[Dict[str, Any]]:
    from meta.core.declaration_schema import ERROR, validate_master_data_profile_merge
    root = Path(root)
    issues: List[Dict[str, Any]] = []
    schema_tables = set()
    for rel, data in _schemas(root):
        table = str(data.get('table_name') or data.get('id') or '')
        if table:
            schema_tables.add(table)
    known_tables = schema_tables | LEGACY_MERGE_TABLES
    role_enum = _party_relation_roles(root)
    for rel, data in _schemas(root):
        profile = data.get('master_data_profile')
        if not isinstance(profile, dict) or 'merge' not in profile:
            continue
        oid = str(data.get('id'))
        for decl_issue in validate_master_data_profile_merge(profile, rel):
            if decl_issue.level != ERROR:
                continue
            issues.append(issue(
                _RULE_MAP['MDL-04'], decl_issue.message,
                file=rel, object=oid, field='master_data_profile.merge',
                baseline_key='MDL-04|%s|%s' % (rel, decl_issue.path)))
        merge = profile.get('merge')
        if not isinstance(merge, dict):
            continue
        for key in ('references', 'person_references', 'person_conflict_keys'):
            for entry in merge.get(key) or []:
                if not isinstance(entry, dict):
                    continue
                table = str(entry.get('table') or '')
                if table and table not in known_tables:
                    issues.append(issue(
                        _RULE_MAP['MDL-04'],
                        'merge.%s[].table=%r 不在 schema 表集合内' % (key, table),
                        file=rel, object=oid, field='master_data_profile.merge.' + key,
                        fix_hint='登记 schema 或加入 LEGACY_MERGE_TABLES 白名单',
                        baseline_key='MDL-04|%s|table|%s' % (rel, table)))
                # 规则 4：references[].role 必须在 party_relation.role 枚举内
                role = str(entry.get('role') or '').strip()
                if key == 'references' and role and role_enum is not None \
                        and role not in role_enum:
                    issues.append(issue(
                        _RULE_MAP['MDL-04'],
                        'merge.references[].role=%r 不在 party_relation.role 枚举内' % role,
                        file=rel, object=oid,
                        field='master_data_profile.merge.references',
                        fix_hint='取值须属于 %s' % ', '.join(sorted(role_enum)),
                        baseline_key='MDL-04|%s|role|%s' % (rel, role)))
    return issues


def _tenancy_kind(data: Dict[str, Any]) -> str:
    """schema 声明的分类（tenant/platform/exempt）；shared 归入 platform。"""
    raw = str(data.get('tenancy') or 'tenant').strip().lower()
    if raw in ('platform', 'shared'):
        return 'platform'
    if raw == 'exempt':
        return 'exempt'
    return 'tenant'


def _check_mdl05(root: Path) -> List[Dict[str, Any]]:
    """sharing × tenancy 矩阵：租户表只能 tenant；平台/豁免表不得声明租户共享语义。"""
    root = Path(root)
    issues: List[Dict[str, Any]] = []
    for rel, data in _schemas(root):
        if Path(rel).name.startswith('_') or not data.get('table_name'):
            continue
        profile = data.get('master_data_profile')
        if not isinstance(profile, dict):
            continue
        sharing = str(profile.get('sharing') or '').strip().lower()
        if not sharing:
            continue
        table = str(data.get('table_name') or data.get('id') or '')
        oid = str(data.get('id'))
        kind = _tenancy_kind(data)
        if kind == 'tenant':
            if sharing != 'tenant':
                issues.append(issue(
                    _RULE_MAP['MDL-05'],
                    '租户表 %s 的 master_data_profile.sharing=%r，必须为 tenant' % (table, sharing),
                    file=rel, object=oid, field='master_data_profile.sharing',
                    fix_hint='改为 sharing: tenant，或修正表 tenancy 分类',
                    baseline_key='MDL-05|%s|tenant-%s' % (rel, sharing)))
        elif sharing == 'tenant':
            reason = data.get('tenancy_reason')
            if table in MDL05_EXCEPTIONS and reason:
                continue
            issues.append(issue(
                _RULE_MAP['MDL-05'],
                '%s 表 %s 禁止声明 sharing: tenant（master_data_profile）%s' % (
                    kind, table,
                    '' if table not in MDL05_EXCEPTIONS else '：例外需同时填写 tenancy_reason'),
                file=rel, object=oid, field='master_data_profile.sharing',
                fix_hint='改为 sharing: shared；父表隔离的合法例外登记 MDL05_EXCEPTIONS 并补 tenancy_reason',
                baseline_key='MDL-05|%s|non-tenant-tenant' % rel))
    return issues


_SHAPE_ISSUE_KINDS = {
    'shape': 'shape',
    'missing-field': 'missing-field',
    'virtual-field': 'virtual-field',
    'tenant-id': 'tenant-id',
}


def _shape_issue_kind(path: str) -> str:
    suffix = str(path or '').rsplit('.', 1)[-1]
    return _SHAPE_ISSUE_KINDS.get(suffix, 'shape')


def _check_mdl06(root: Path) -> List[Dict[str, Any]]:
    """business_key 声明形状 fail-closed + 一致性(I11) + 租户表唯一约束 + legacy ratchet。"""
    from meta.core import identity_contract as contract

    root = Path(root)
    issues: List[Dict[str, Any]] = []
    unique_blobs, ddl_tables = contract.load_ddl_unique_index(root)
    policy = contract.load_policy(root)
    baseline_rel = str((policy.get('legacy_baselines') or {}).get('file')
                       or 'meta/schemas/.identity_legacy_baseline.json')
    baseline, baseline_issues = contract.load_legacy_baseline(
        root, policy=policy, require_file=False)
    for idx, item in enumerate(baseline_issues):
        issues.append(issue(
            _RULE_MAP['MDL-06'], item.message,
            file=baseline_rel, object='identity_legacy_baseline',
            field=item.path or 'sections',
            fix_hint='修复 legacy baseline 元数据（owner/approved_by/decision_ref/expires_on）或结构',
            baseline_key='MDL-06|identity_legacy_baseline|meta|%d' % idx))

    live_legacy: Dict[str, List[str]] = {'field_only': [], 'legacy_mirror': []}
    for rel, data in _schemas(root):
        if Path(rel).name.startswith('_') or not data.get('table_name'):
            continue  # 模板/非表 schema（配置文件）不参与
        table = str(data.get('table_name') or data.get('id') or '')
        oid = str(data.get('id'))
        if str(data.get('object_type') or '').strip().lower() == 'view':
            continue  # 视图无索引，唯一语义由底层表保证

        # 声明形状校验：统一走 identity_contract validator（与 loader 同源）
        shape_errors = contract.validate_canonical_declaration(data, source=rel)
        for item in shape_errors:
            issues.append(issue(
                _RULE_MAP['MDL-06'], item.message,
                file=rel, object=oid, field='semantics.business_key',
                fix_hint=item.suggestion or '改为非空 list[str]，如 business_key: [code]',
                baseline_key='MDL-06|%s|business_key|%s' % (
                    rel, _shape_issue_kind(item.path))))

        profile = contract.declaration_profile(data)
        canonical = tuple(profile['canonical'])
        if canonical and not shape_errors:
            unique_sets = [
                tuple(group['fields'])
                for group in contract.resolve_identity_groups(
                    data, unique_only=True, policy=policy)]
            if canonical not in unique_sets:
                issues.append(issue(
                    _RULE_MAP['MDL-06'],
                    '表 %s 的 canonical semantics.business_key=[%s] 未落入 resolver 唯一组 %s'
                    % (table, ','.join(canonical), [list(item) for item in unique_sets]),
                    file=rel, object=oid, field='semantics.business_key',
                    fix_hint='对齐 canonical 与 alternative_keys/字段级声明（禁止双口径漂移）',
                    baseline_key='MDL-06|%s|business_key|consistency' % rel))
        if profile['conflict_key'] and not (
                profile['canonical'] or profile['field_legacy']
                or profile['alternative_keys']):
            issues.append(issue(
                _RULE_MAP['MDL-06'],
                '表 %s 仅声明 import_export.conflict_key（conflict-only），不得作为身份来源'
                % table,
                file=rel, object=oid, field='semantics.business_key',
                fix_hint='声明顶层 semantics.business_key 或 alternative_keys；conflict_key 仅作导入策略',
                baseline_key='MDL-06|%s|business_key|conflict_only' % rel))

        legacy_class = contract.legacy_classification(profile)
        if _tenancy_kind(data) != 'tenant':
            continue
        if legacy_class in live_legacy:
            live_legacy[legacy_class].append(rel)
        if unique_blobs is None:
            issues.append(issue(
                _RULE_MAP['MDL-06'],
                '无法读取 generated_schema.sql，不能确认租户表 %s 的唯一键语义' % table,
                file=rel, object=oid, field='fields/indexes',
                fix_hint='重新生成 generated_schema.sql 后重跑 lint',
                baseline_key='MDL-06|%s|no-ddl' % rel))
            continue
        if table.lower() not in ddl_tables:
            issues.append(issue(
                _RULE_MAP['MDL-06'],
                '租户表 %s 不在 generated_schema.sql 中，无法确认唯一键是否含 tenant_id' % table,
                file=rel, object=oid, field='table_name',
                fix_hint='重新生成 schema DDL 或确认表是否为视图',
                baseline_key='MDL-06|%s|missing-table' % rel))
            continue
        blobs = unique_blobs.get(table.lower(), [])
        declarations = []
        for field in data.get('fields') or []:
            if isinstance(field, dict) and field.get('unique'):
                col = str(field.get('db_column') or field.get('id'))
                if col not in ('id', 'tenant_id', 'uid'):
                    declarations.append(('field', col, [col]))
        for index in data.get('indexes') or []:
            if isinstance(index, dict) and index.get('unique'):
                declarations.append(
                    ('index', str(index.get('name') or ''), index.get('fields') or []))
        for alt in data.get('alternative_keys') or []:
            if isinstance(alt, dict) and alt.get('unique'):
                declarations.append(
                    ('alt_key', str(alt.get('id') or ''), alt.get('fields') or []))
        if canonical and not shape_errors and table not in MDL06_EXCEPTIONS:
            declarations.append(('business_key', 'business_key', list(canonical)))
        for kind, name, cols in declarations:
            if contract.has_tenant_unique(blobs, cols):
                continue
            issues.append(issue(
                _RULE_MAP['MDL-06'],
                '租户表 %s 的 %s %s 声明未生成含 tenant_id 的唯一约束（列: %s）'
                % (table, kind, name, ','.join(str(c) for c in cols)),
                file=rel, object=oid, field='unique:%s' % kind,
                fix_hint='确保生成 DDL 的唯一约束以 tenant_id 为前导列，或在服务层校验并登记例外',
                baseline_key='MDL-06|%s|%s|%s' % (rel, kind, name)))

    # legacy baseline ratchet：只减不增（新增 field-only / 镜像未登记失败；失效条目不通过）
    for idx, item in enumerate(
            contract.check_legacy_ratchet(live_legacy, baseline, policy)):
        issues.append(issue(
            _RULE_MAP['MDL-06'], item.message,
            file=baseline_rel, object='identity_legacy_baseline',
            field=item.path or 'sections',
            fix_hint='存量只减不增：禁止新增 field-only/镜像；收敛后从基线删除条目',
            baseline_key='MDL-06|legacy_ratchet|%s|%s' % (
                item.path or 'sections', item.message[:96])))
    return issues


def _check_mdl07(root: Path) -> List[Dict[str, Any]]:
    """master_data_profile.merge 引用目标表分类必须与源表一致（租户表不得跨分类合并）。"""
    root = Path(root)
    issues: List[Dict[str, Any]] = []
    kinds: Dict[str, str] = {}
    schemas = list(_schemas(root))
    for _rel, data in schemas:
        table = str(data.get('table_name') or data.get('id') or '')
        if table:
            kinds[table] = _tenancy_kind(data)
    for rel, data in schemas:
        if Path(rel).name.startswith('_') or not data.get('table_name'):
            continue
        profile = data.get('master_data_profile')
        if not isinstance(profile, dict):
            continue
        merge = profile.get('merge')
        if not isinstance(merge, dict):
            continue
        source_table = str(data.get('table_name') or data.get('id') or '')
        source_kind = kinds.get(source_table, _tenancy_kind(data))
        oid = str(data.get('id'))
        entries = []
        for key in ('references', 'person_references', 'person_conflict_keys'):
            for entry in merge.get(key) or []:
                if isinstance(entry, dict):
                    entries.append((key, entry))
        for table in merge.get('forbidden_direct_tables') or []:
            entries.append(('forbidden_direct_tables', {'table': table}))
        for key, entry in entries:
            target = str(entry.get('table') or '')
            if not target:
                continue
            if target not in kinds:
                issues.append(issue(
                    _RULE_MAP['MDL-07'],
                    'merge.%s 引用目标表 %r 未在 schema 声明，无法确认分类一致' % (key, target),
                    file=rel, object=oid, field='master_data_profile.merge.' + key,
                    fix_hint='为目标表补充 schema 声明或从 merge 引用中移除',
                    baseline_key='MDL-07|%s|%s|unknown|%s' % (rel, key, target)))
                continue
            target_kind = kinds[target]
            if target_kind != source_kind:
                issues.append(issue(
                    _RULE_MAP['MDL-07'],
                    'merge.%s 引用目标表 %s 分类为 %s，与源表 %s（%s）不一致'
                    % (key, target, target_kind, source_table, source_kind),
                    file=rel, object=oid, field='master_data_profile.merge.' + key,
                    fix_hint='租户表不得合并/引用平台或跨租户共享表',
                    baseline_key='MDL-07|%s|%s|%s' % (rel, key, target)))
    return issues


def register_rules() -> None:
    if _RULES:
        return
    for rule in (
        Rule(rule_id='MDL-03', domain='common',
             name='temporal_semantics 声明与有效期字段一致', severity='ERROR',
             spec_ref=_SPEC, owner='masterdata-governance', check=_check_mdl03),
        Rule(rule_id='MDL-04', domain='common',
             name='master_data_profile.merge 声明与引用表一致', severity='ERROR',
             spec_ref=_SPEC, owner='masterdata-governance', check=_check_mdl04),
        Rule(rule_id='MDL-05', domain='common',
             name='master_data_profile.sharing 与表 tenancy 分类一致', severity='ERROR',
             spec_ref=_SPEC_HARDENING, owner='masterdata-governance', check=_check_mdl05),
        Rule(rule_id='MDL-06', domain='common',
             name='租户表唯一键/业务键声明具备租户内唯一语义', severity='ERROR',
             spec_ref=_SPEC_HARDENING, owner='masterdata-governance', check=_check_mdl06),
        Rule(rule_id='MDL-07', domain='common',
             name='master_data_profile.merge 引用目标分类与源表一致', severity='ERROR',
             spec_ref=_SPEC_HARDENING, owner='masterdata-governance', check=_check_mdl07),
    ):
        _RULES.append(rule)
        _RULE_MAP[rule.rule_id] = rule
        register(rule)


register_rules()
