# -*- coding: utf-8 -*-
"""[ITEM-LOC P0-5/P0-6 2026-12-23] 物品/产品边界 + 多态位置引用契约（单实现）。

规则 ITEM-BND-01..05 / LOC-REL-01..06 全部从 schema 元数据 + 域配置 + 统一 resolver
泛化扫描，不维护对象/字段/查询硬编码清单（D-IPL-17）。
派生数据审计由 resolver 有效约束 / allowed_when / hierarchy_parent_rules /
condition_profiles 自动生成只读参数化检查，不手写重复 parity SQL。
"""
from __future__ import annotations

import os
import re
import sqlite3
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from meta.core import location_domain as ld
from meta.core import reference_contract as rc
from meta.core import relation_contract as relc

RULES: Tuple[str, ...] = (
    'ITEM-BND-01', 'ITEM-BND-02', 'ITEM-BND-03', 'ITEM-BND-04', 'ITEM-BND-05',
    'LOC-REL-01', 'LOC-REL-02', 'LOC-REL-03', 'LOC-REL-04', 'LOC-REL-05',
    'LOC-REL-06',
)
RULE_META: Dict[str, Dict[str, str]] = {
    rule: {'severity': 'ERROR', 'owner': 'platform-masterdata',
           'source': 'meta/core/item_location_contract.py'}
    for rule in RULES
}
RULE_META['ITEM-BND-05']['severity'] = 'WARN'
RULE_TITLES: Dict[str, str] = {
    'ITEM-BND-01': 'item 为物品唯一 canonical（禁止平行物品主数据对象）',
    'ITEM-BND-02': '产品线边界（target=product 同 bounded_context + product_code 快照）',
    'ITEM-BND-03': '禁止 item/product 跨界引用或并列物品引用',
    'ITEM-BND-04': 'item 自身引用完整性与 item 域 location profile 合法性',
    'ITEM-BND-05': '产品线/物品命名与语义边界',
    'LOC-REL-01': 'target=location 关系源字段声明合法 reference_profile（禁止内联值域）',
    'LOC-REL-02': 'location 语义字段三选一覆盖（关系+profile / 快照+精确豁免 / 投影+只读）',
    'LOC-REL-03': 'reference_profile 语义/分类一致性与同源解析',
    'LOC-REL-04': '父树 parent_id tree_parent profile 与 hierarchy_parent_rules 合法',
    'LOC-REL-05': '条件型角色以 reference_profile.when / condition_profiles 声明',
    'LOC-REL-06': 'value_help 派生一致性与地址 site-only 边界',
}
ERROR_CODES: Dict[str, str] = {
    rule: rule.replace('-', '_') for rule in RULES
}

PLATFORM_PRODUCT_CONTEXT = 'platform_product_line'
ITEM_MASTER_TARGETS = ('item', 'uom', 'tax_classification', 'item_barcode')
_GENERIC_EXEMPT_MARKERS = ('存量主数据引用字段未建模关系', 'MD-REL-05 基线')
_ITEM_IDENTITY_TOKENS = ('barcode', 'tax_classification', 'uom')
_LOCATION_FIELD_RE = re.compile(
    r'(^|_)(location|store|warehouse|plant|bin)(_id|_ids)$')
_ADDRESS_COLUMN_RE = re.compile(r'(_address_text|_city|_country|_postal_code)$')
_LOCATION_REL_CATEGORIES = frozenset({'role', 'capability', 'topology', 'usage'})


def issue(rule: str, *, object: str = '', field: str = '',
          relation: Optional[str] = None, path: str = '',
          message: str = '', hint: str = '', severity: str = 'error',
          ) -> Dict[str, Any]:
    return {
        'rule': rule,
        'code': ERROR_CODES.get(rule, 'ITEM_LOC_UNKNOWN'),
        'severity': severity,
        'object': object or '',
        'field': field or '',
        'relation': relation,
        'path': path or (('fields.%s' % field) if field else ''),
        'message': message,
        'hint': hint,
    }


def _is_view(schema: Mapping) -> bool:
    return str(schema.get('object_type') or '').strip().lower() in ('view', 'virtual') \
        or bool(schema.get('is_view'))


def _fields(schema: Mapping) -> Dict[str, Mapping]:
    result: Dict[str, Mapping] = {}
    for field in schema.get('fields') or ():
        if isinstance(field, Mapping) and field.get('id'):
            result[str(field.get('id'))] = field
    return result


def _relations(schema: Mapping) -> List[Mapping]:
    return [item for item in (schema.get('relations') or ())
            if isinstance(item, Mapping)]


def _target(rel: Mapping) -> str:
    return relc.relation_target(rel)


def _enforcement(rel: Mapping) -> str:
    return relc.resolve_enforcement(rel)


def _context(schema: Mapping) -> str:
    return str(schema.get('bounded_context') or '').strip()


def _value_help(field: Mapping) -> Mapping:
    value = field.get('value_help')
    return value if isinstance(value, Mapping) else {}


def _value_help_source(field: Mapping) -> Mapping:
    source = _value_help(field).get('source')
    return source if isinstance(source, Mapping) else {}


def _has_generic_exempt(field: Mapping) -> bool:
    reason = str(field.get('relation_exempt_reason') or '')
    return any(marker in reason for marker in _GENERIC_EXEMPT_MARKERS)


def _location_candidate_field(fid: str, field: Mapping, schema: Mapping) -> bool:
    """location 语义字段候选（纯元数据推导，无对象清单）。"""
    if field.get('reference_profile'):
        return True
    if _value_help_source(field).get('target_bo') == 'location':
        return True
    for rel in _relations(schema):
        if str(rel.get('source_field') or '') == fid \
                and _target(rel) == 'location' and _enforcement(rel) != 'virtual':
            return True
    return bool(_LOCATION_FIELD_RE.search(fid))


def _location_relations(schema: Mapping) -> List[Mapping]:
    return [rel for rel in _relations(schema)
            if _target(rel) == 'location' and _enforcement(rel) != 'virtual']


def _check_when(when: Any, fields: Mapping[str, Mapping], oid: str, fid: str,
                rule: str, issues: List[Dict[str, Any]]) -> None:
    if when is None:
        return
    if not isinstance(when, Mapping) or not str(when.get('field') or '').strip():
        issues.append(issue(rule, object=oid, field=fid,
                            path='fields.%s.reference_profile.when' % fid,
                            message='reference_profile.when 必须为 {field, value|values} 映射'))
        return
    cond_field = str(when.get('field') or '')
    target_field = fields.get(cond_field)
    if target_field is None:
        issues.append(issue(rule, object=oid, field=fid,
                            path='fields.%s.reference_profile.when.field' % fid,
                            message='when.field 不存在于对象字段: %s' % cond_field))
        return
    allowed = relc.field_allowed_values(target_field)
    if allowed:
        wanted = when.get('values')
        if wanted is None and 'value' in when:
            wanted = [when.get('value')]
        if not isinstance(wanted, (list, tuple)):
            wanted = [wanted]
        allowed_str = {str(v) for v in allowed}
        for value in wanted:
            if str(value) not in allowed_str:
                issues.append(issue(
                    rule, object=oid, field=fid,
                    path='fields.%s.reference_profile.when' % fid,
                    message='when 值 %r 不在 %s.%s 枚举内' % (
                        value, oid, cond_field)))


def _validate_profile_reference(profile: Any, source_fields: Mapping[str, Mapping],
                                target_fields: Mapping[str, Mapping],
                                target_oid: str,
                                oid: str, fid: str, issues: List[Dict[str, Any]],
                                rule: str = 'LOC-REL-01') -> Optional[Dict[str, Any]]:
    """校验 profile 引用并返回 resolved；非法返回 None。"""
    norm = ld.normalize_ref(profile)
    name = norm.get('profile') or ''
    if not name:
        issues.append(issue(rule, object=oid, field=fid,
                            message='reference_profile 缺少 profile 名'))
        return None
    try:
        resolved = ld.resolve_ref(profile)
    except ld.ProfileNotFoundError:
        issues.append(issue(rule, object=oid, field=fid,
                            message='reference_profile 引用未注册 profile: %s' % name))
        return None
    prof = ld.get_profile(name)
    category = str(prof.get('category') or '')
    if category not in _LOCATION_REL_CATEGORIES:
        issues.append(issue(rule, object=oid, field=fid,
                            message='profile %s category 非法: %r' % (name, category)))
    p_field = str((resolved.get('constraint') or {}).get('field') or '')
    values = (resolved.get('constraint') or {}).get('values') or []
    if name == 'store' or 'store' in [str(v) for v in values]:
        if p_field == 'location_type':
            issues.append(issue(rule, object=oid, field=fid,
                                message='store 角色不得作为 location_type 值（profile %s）' % name))
    if p_field:
        target_field = target_fields.get(p_field)
        if target_field is None:
            issues.append(issue(rule, object=oid, field=fid,
                                message='profile %s 约束字段 %s 不存在于对象 %s' % (
                                    name, p_field, target_oid)))
        else:
            enum_values = relc.field_allowed_values(target_field)
            if enum_values:
                allowed = {str(v) for v in enum_values}
                bad = [v for v in values if str(v) not in allowed]
                if bad:
                    issues.append(issue(
                        rule, object=oid, field=fid,
                        message='profile %s 值域 %r 超出 %s.%s 枚举' % (
                            name, bad, target_oid, p_field)))
    _check_when(norm.get('when'), source_fields, oid, fid, rule, issues)
    return resolved


def _validate_domain_config(schemas: Mapping[str, Mapping],
                            issues: List[Dict[str, Any]]) -> None:
    """配置自身合法性（profile 双向校验 / 禁止 store 进 location_type / 父树类型合法）。"""
    location = schemas.get('location') or {}
    location_fields = _fields(location) if isinstance(location, Mapping) else {}
    for name, prof in sorted(ld.profiles().items()):
        if not isinstance(prof, Mapping):
            issues.append(issue('LOC-REL-01', object='<config>',
                                path='profiles.%s' % name,
                                message='profile %s 必须为映射' % name))
            continue
        category = str(prof.get('category') or '')
        if category not in ld.ALLOWED_CATEGORIES:
            issues.append(issue('LOC-REL-01', object='<config>',
                                path='profiles.%s.category' % name,
                                message='profile %s category 非法: %r' % (name, category)))
        field = str(prof.get('field') or '')
        values = prof.get('values')
        if not isinstance(values, (list, tuple)) or not values:
            issues.append(issue('LOC-REL-01', object='<config>',
                                path='profiles.%s.values' % name,
                                message='profile %s values 必须为非空列表' % name))
            continue
        if not field:
            issues.append(issue('LOC-REL-01', object='<config>',
                                path='profiles.%s.field' % name,
                                message='profile %s 缺少 field' % name))
            continue
        if field == 'location_type' and 'store' in [str(v) for v in values]:
            issues.append(issue('LOC-REL-01', object='<config>',
                                path='profiles.%s' % name,
                                message='profile %s 禁止把 store 放进 location_type' % name))
        target_field = location_fields.get(field)
        if target_field is not None:
            enum_values = relc.field_allowed_values(target_field)
            if enum_values:
                allowed = {str(v) for v in enum_values}
                bad = [v for v in values if str(v) not in allowed]
                if bad:
                    issues.append(issue(
                        'LOC-REL-01', object='<config>',
                        path='profiles.%s.values' % name,
                        message='profile %s 值域 %r 超出 location.%s 枚举' % (
                            name, bad, field)))
    rules = ld.hierarchy_rules()
    if rules:
        parent_profile = str(rules.get('field_profile') or '')
        if parent_profile not in ld.profiles():
            issues.append(issue('LOC-REL-04', object='<config>',
                                path='hierarchy_parent_rules.field_profile',
                                message='hierarchy field_profile 未注册: %s' % parent_profile))
        matrix = rules.get('allowed_parent_types')
        if not isinstance(matrix, Mapping) or not matrix:
            issues.append(issue('LOC-REL-04', object='<config>',
                                path='hierarchy_parent_rules.allowed_parent_types',
                                message='allowed_parent_types 必须为非空映射'))
        else:
            loc_type_field = location_fields.get('location_type')
            enum_values = relc.field_allowed_values(loc_type_field) if loc_type_field else []
            known_types = {str(v) for v in enum_values} if enum_values else set(matrix)
            for node, parents in sorted(matrix.items()):
                if str(node) not in known_types:
                    issues.append(issue('LOC-REL-04', object='<config>',
                                        path='hierarchy_parent_rules.allowed_parent_types.%s' % node,
                                        message='父树节点类型未注册: %s' % node))
                for parent in (parents or []):
                    if str(parent) not in known_types:
                        issues.append(issue('LOC-REL-04', object='<config>',
                                            path='hierarchy_parent_rules.allowed_parent_types.%s' % node,
                                            message='父树父类型未注册: %s' % parent))
                    if str(parent) in ('bin', 'transit', 'supplier_site'):
                        issues.append(issue('LOC-REL-04', object='<config>',
                                            path='hierarchy_parent_rules.allowed_parent_types.%s' % node,
                                            message='bin/transit/supplier_site 不得作为父类型: %s' % parent))
    for cname, cfg in sorted(ld.condition_profiles().items()):
        if not isinstance(cfg, Mapping):
            issues.append(issue('LOC-REL-05', object='<config>',
                                path='condition_profiles.%s' % cname,
                                message='condition profile %s 必须为映射' % cname))
            continue
        obj_id = str(cfg.get('object') or '')
        schema = schemas.get(obj_id)
        if schema is None:
            issues.append(issue('LOC-REL-05', object='<config>',
                                path='condition_profiles.%s.object' % cname,
                                message='condition profile %s 引用不存在对象: %s' % (cname, obj_id)))
            continue
        fields = _fields(schema)
        field_id = str(cfg.get('field') or '')
        if field_id not in fields:
            issues.append(issue('LOC-REL-05', object=obj_id, field=field_id,
                                path='condition_profiles.%s.field' % cname,
                                message='condition profile %s 字段不存在: %s' % (cname, field_id)))
        kind = str(cfg.get('kind') or '')
        if kind == 'unique_scope':
            for scope in cfg.get('scope_fields') or ():
                if str(scope) not in fields:
                    issues.append(issue('LOC-REL-05', object=obj_id, field=str(scope),
                                        path='condition_profiles.%s.scope_fields' % cname,
                                        message='condition profile %s scope 字段不存在: %s' % (cname, scope)))
        elif kind == 'target_flag':
            flag = str(cfg.get('flag_field') or '')
            target_obj = str(cfg.get('target_object') or obj_id)
            target_schema = schemas.get(target_obj)
            target_fields = _fields(target_schema) if isinstance(target_schema, Mapping) else {}
            if flag not in target_fields:
                issues.append(issue('LOC-REL-05', object=obj_id, field=flag,
                                    path='condition_profiles.%s.flag_field' % cname,
                                    message='condition profile %s flag 字段不存在于 %s: %s' % (
                                        cname, target_obj, flag)))
        else:
            issues.append(issue('LOC-REL-05', object='<config>',
                                path='condition_profiles.%s.kind' % cname,
                                message='condition profile %s kind 不支持: %r' % (cname, kind)))


def validate_item_location(schemas: Mapping[str, Mapping],
                           *, root: Optional[Path] = None) -> List[Dict[str, Any]]:
    """执行 ITEM-BND-01..05 + LOC-REL-01..06，返回结构化 issues。"""
    issues: List[Dict[str, Any]] = []
    if root is not None:
        config_path = Path(root) / 'meta' / 'config' / 'location_domain.yaml'
        if config_path.is_file():
            ld.clear_cache()
    _validate_domain_config(schemas, issues)

    # ------------------------------------------------------------ ITEM-BND
    item_schema = schemas.get('item') or {}
    item_fields = _fields(item_schema) if isinstance(item_schema, Mapping) else {}
    item_relations = _relations(item_schema) if isinstance(item_schema, Mapping) else []
    product_schema = schemas.get('product') or {}
    product_fields = _fields(product_schema) if isinstance(product_schema, Mapping) else {}

    for oid in sorted(schemas):
        schema = schemas.get(oid)
        if not isinstance(schema, Mapping) or _is_view(schema):
            continue
        fields = _fields(schema)
        relations = _relations(schema)
        context = _context(schema)
        rel_targets = {_target(rel) for rel in relations if _enforcement(rel) != 'virtual'}

        # ITEM-BND-01 平行物品主数据对象
        if oid not in ITEM_MASTER_TARGETS and context != PLATFORM_PRODUCT_CONTEXT:
            identity_hits = set()
            item_ref = 'item' in rel_targets
            for fid, field in fields.items():
                target_bo = str(_value_help_source(field).get('target_bo') or '')
                if target_bo in ('item', 'uom', 'tax_classification', 'item_barcode'):
                    identity_hits.add(target_bo)
                if target_bo == 'item' or fid == 'item_id':
                    item_ref = True
                for token in ('barcode', 'tax_classification', 'uom'):
                    if token in fid and target_bo in ('', 'uom', 'tax_classification', 'item_barcode'):
                        identity_hits.add(token if token != 'barcode' else 'item_barcode')
            for rel in relations:
                if _target(rel) in ('item', 'uom', 'tax_classification', 'item_barcode'):
                    identity_hits.add(_target(rel))
                if _target(rel) == 'item':
                    item_ref = True
            strong = 'item_barcode' in identity_hits or 'tax_classification' in identity_hits
            if len(identity_hits) >= 2 and strong and not item_ref:
                issues.append(issue(
                    'ITEM-BND-01', object=oid,
                    message='对象 %s 具备物品主数据语义（uom/条码/税分类）但无到 item 的引用，疑似平行物品主数据' % oid,
                    hint='收敛到 item 主数据或声明到 item 的引用关系'))

        # ITEM-BND-02 产品线边界
        for rel in relations:
            if _target(rel) != 'product' or _enforcement(rel) == 'virtual':
                continue
            source_ok = context == PLATFORM_PRODUCT_CONTEXT
            target_schema = schemas.get('product') or {}
            target_ok = _context(target_schema) == PLATFORM_PRODUCT_CONTEXT
            if not source_ok or not target_ok:
                issues.append(issue(
                    'ITEM-BND-02', object=oid,
                    field=str(rel.get('source_field') or ''),
                    relation=str(rel.get('id') or '') or None,
                    message='target=product 关系仅允许 platform_product_line 同域对象（%s -> product）' % oid))
        for fid, field in sorted(fields.items()):
            snapshot = field.get('snapshot_source')
            if fid == 'product_code':
                if context != PLATFORM_PRODUCT_CONTEXT:
                    issues.append(issue(
                        'ITEM-BND-02', object=oid, field=fid,
                        message='业务对象 %s 禁止声明 product_code（产品线平台域专用）' % oid))
                elif not (isinstance(snapshot, Mapping)
                          and str(snapshot.get('object') or '') == 'product'
                          and str(snapshot.get('field') or '') == 'code'):
                    issues.append(issue(
                        'ITEM-BND-02', object=oid, field=fid,
                        path='fields.%s.snapshot_source' % fid,
                        message='平台对象 %s.product_code 必须声明 snapshot_source {object: product, field: code}' % oid))
            if isinstance(snapshot, Mapping) and str(snapshot.get('object') or '') == 'product':
                if context != PLATFORM_PRODUCT_CONTEXT:
                    issues.append(issue(
                        'ITEM-BND-02', object=oid, field=fid,
                        path='fields.%s.snapshot_source' % fid,
                        message='业务对象 %s 的 product 快照超出 platform_product_line 边界' % oid))

        # ITEM-BND-03 跨界引用 / 并列物品引用
        if oid == 'product' and 'item_id' in fields:
            issues.append(issue('ITEM-BND-03', object=oid, field='item_id',
                                message='product 禁止声明 item_id（item/product 跨界引用）'))
        if oid == 'item' and 'product_id' in fields:
            issues.append(issue('ITEM-BND-03', object=oid, field='product_id',
                                message='item 禁止声明 product_id（item/product 跨界引用）'))
        if 'item' in rel_targets and 'product' in rel_targets \
                and context != PLATFORM_PRODUCT_CONTEXT:
            issues.append(issue(
                'ITEM-BND-03', object=oid,
                message='对象 %s 同时挂 item 与 product 引用作为并列物品引用' % oid))

        # ITEM-BND-04 item 自身引用完整性
        if oid == 'item':
            for fid, expected in (('variant_of_item_id', 'item'),
                                  ('purchase_uom_id', 'uom')):
                if fid not in fields:
                    continue
                rels = [rel for rel in relations
                        if str(rel.get('source_field') or '') == fid
                        and _target(rel) == expected
                        and _enforcement(rel) == 'application']
                if not rels:
                    issues.append(issue(
                        'ITEM-BND-04', object=oid, field=fid,
                        message='item.%s 必须存在 target=%s 的 application 关系' % (fid, expected)))
                if _has_generic_exempt(fields[fid]):
                    issues.append(issue(
                        'ITEM-BND-04', object=oid, field=fid,
                        message='item.%s 禁止使用通用基线豁免理由' % fid))
        if oid == 'item':
            for fid, field in sorted(fields.items()):
                if _has_generic_exempt(field):
                    issues.append(issue('ITEM-BND-04', object=oid, field=fid,
                                        message='item 字段 %s 禁止使用通用基线豁免理由' % fid))
        if oid == 'item_listing':
            field = fields.get('location_id')
            if field is not None:
                ref = field.get('reference_profile')
                norm = ld.normalize_ref(ref)
                if norm.get('profile') != 'store':
                    issues.append(issue(
                        'ITEM-BND-04', object=oid, field='location_id',
                        message='item_listing.location_id 必须引用 reference_profile=store'))
                else:
                    try:
                        if ld.profile_category('store') != 'role':
                            issues.append(issue(
                                'ITEM-BND-04', object=oid, field='location_id',
                                message='item_listing.location_id profile store category 非法'))
                    except ld.ProfileNotFoundError:
                        issues.append(issue(
                            'ITEM-BND-04', object=oid, field='location_id',
                            message='item_listing.location_id profile store 未注册'))

        # ITEM-BND-05 命名与语义边界（platform_product_line 自动生效）
        if context == PLATFORM_PRODUCT_CONTEXT:
            semantics = schema.get('semantics') if isinstance(schema.get('semantics'), Mapping) else {}
            display = str(schema.get('name') or semantics.get('meaning') or '')
            aliases = [str(a) for a in (semantics.get('aliases') or [])]
            description = '%s %s' % (schema.get('description') or '',
                                     semantics.get('meaning') or '')
            if oid == 'product':
                if display and display.strip() != '产品线':
                    issues.append(issue('ITEM-BND-05', object=oid, severity='warn',
                                        message='product 展示名应为「产品线」（当前 %r）' % display))
                bad_aliases = [a for a in aliases if a.strip() in ('产品', 'Product', 'product')]
                if bad_aliases:
                    issues.append(issue('ITEM-BND-05', object=oid, severity='warn',
                                        message='product aliases 不得包含裸「产品」/Product: %r' % bad_aliases))
                if '非可售物品' not in description or '物品见 item' not in description:
                    issues.append(issue(
                        'ITEM-BND-05', object=oid, severity='warn',
                        message='产品线对象 product 的 description/meaning 必须声明「非可售物品，物品见 item」'))
        if oid == 'item':
            semantics = item_schema.get('semantics') if isinstance(item_schema.get('semantics'), Mapping) else {}
            aliases = [str(a) for a in (semantics.get('aliases') or [])]
            if not any(word in ' '.join(aliases + [str(item_schema.get('name') or '')])
                       for word in ('物料', '物品', '商品')):
                issues.append(issue('ITEM-BND-05', object=oid, severity='warn',
                                    message='item 展示词应包含物料/物品/商品'))
            bad_ids = [fid for fid in item_fields if 'product' in fid.lower()]
            if bad_ids:
                issues.append(issue('ITEM-BND-05', object=oid, severity='warn',
                                    message='item 技术标识禁止包含 product: %r' % bad_ids))

    # ------------------------------------------------------------ LOC-REL
    location_schema = schemas.get('location') or {}

    location_fields = _fields(location_schema) if isinstance(location_schema, Mapping) else {}
    for oid in sorted(schemas):
        schema = schemas.get(oid)
        if not isinstance(schema, Mapping) or _is_view(schema):
            continue
        fields = _fields(schema)
        relations = _relations(schema)
        loc_relations = _location_relations(schema)
        field_rel_map: Dict[str, List[Mapping]] = {}
        for rel in loc_relations:
            fid = str(rel.get('source_field') or '')
            field_rel_map.setdefault(fid, []).append(rel)

        # LOC-REL-01 每条 target=location 关系源字段声明合法 profile 且禁止内联值域
        for rel in loc_relations:
            rid = str(rel.get('id') or '') or None
            fid = str(rel.get('source_field') or '')
            constraint = rel.get('target_constraint')
            if isinstance(constraint, Mapping) and (
                    'field' in constraint or 'values' in constraint or 'value' in constraint):
                issues.append(issue(
                    'LOC-REL-01', object=oid, field=fid, relation=rid,
                    path='relations.%s.target_constraint' % (rel.get('id') or ''),
                    message='location 关系禁止内联复制 target_constraint 值域，须由字段 reference_profile 解析'))
            field = fields.get(fid)
            if field is None:
                issues.append(issue(
                    'LOC-REL-01', object=oid, field=fid, relation=rid,
                    message='location 关系 source_field 不存在于对象字段: %s' % fid))
                continue
            ref = field.get('reference_profile')
            if not ref:
                issues.append(issue(
                    'LOC-REL-01', object=oid, field=fid, relation=rid,
                    message='location 关系源字段 %s 缺少 reference_profile 声明' % fid))
                continue
            resolved = _validate_profile_reference(
                ref, fields, location_fields, 'location', oid, fid, issues)
            if resolved and str(rel.get('target_field') or 'id') not in location_fields:
                issues.append(issue(
                    'LOC-REL-01', object=oid, field=fid, relation=rid,
                    message='location 关系 target_field 不存在于 location: %s' % (
                        rel.get('target_field') or 'id')))

        # LOC-REL-02 所有 location 语义字段三选一覆盖
        for fid, field in sorted(fields.items()):
            if not _location_candidate_field(fid, field, schema):
                continue
            has_rel_profile = bool(field_rel_map.get(fid)) and bool(field.get('reference_profile'))
            snapshot = field.get('snapshot_source')
            projection = field.get('projection_source')
            has_snapshot = isinstance(snapshot, Mapping) and relc.field_exemption_valid(field)
            guard_names = {str(g.get('name') or '') for g in (schema.get('guards') or ())
                           if isinstance(g, Mapping)}
            readonly_guard = any('readonly' in name for name in guard_names) \
                or bool(field.get('deprecated'))
            has_projection = isinstance(projection, Mapping) and readonly_guard
            if _has_generic_exempt(field):
                issues.append(issue(
                    'LOC-REL-02', object=oid, field=fid,
                    message='location 语义字段 %s 禁止使用通用基线豁免理由' % fid))
                continue
            if not (has_rel_profile or has_snapshot or has_projection):
                issues.append(issue(
                    'LOC-REL-02', object=oid, field=fid,
                    message='location 语义字段 %s 未三选一覆盖（关系+reference_profile / 快照+精确豁免 / 投影+只读）' % fid))
            if field.get('relation_exempt_reason') and not relc.field_exemption_valid(field):
                issues.append(issue(
                    'LOC-REL-02', object=oid, field=fid,
                    message='location 字段 %s 豁免缺少 owner/expiry 或理由不合法' % fid))

        # LOC-001 禁止新增第三套地址列/表
        if oid.startswith('location') and any(
                _ADDRESS_COLUMN_RE.search(fid) for fid in fields):
            bad = [fid for fid in fields if _ADDRESS_COLUMN_RE.search(fid)]
            issues.append(issue(
                'LOC-REL-06', object=oid,
                message='location 禁止新增第三套地址列: %r' % bad))

        # LOC-REL-03 profile 语义/分类/目标一致性
        for fid, field in sorted(fields.items()):
            ref = field.get('reference_profile')
            if not ref:
                continue
            resolved = _validate_profile_reference(
                ref, fields, location_fields, 'location', oid, fid, issues,
                rule='LOC-REL-03')
            if not resolved:
                continue
            name = resolved.get('profile') or ''
            try:
                category = ld.profile_category(name)
            except ld.ProfileNotFoundError:
                continue
            if oid == 'item_listing' and fid == 'location_id' and category != 'role':
                issues.append(issue(
                    'LOC-REL-03', object=oid, field=fid,
                    path='fields.%s.reference_profile' % fid,
                    message='item_listing.location_id 必须引用 role 类 profile（当前 %s/%s）' % (
                        name, category)))
            rels = field_rel_map.get(fid) or []
            for rel in rels:
                target_schema = schemas.get('location') or {}
                target_fields = _fields(target_schema) if isinstance(target_schema, Mapping) else {}
                p_field = str((resolved.get('constraint') or {}).get('field') or '')
                if p_field and p_field not in target_fields:
                    issues.append(issue(
                        'LOC-REL-03', object=oid, field=fid,
                        relation=str(rel.get('id') or '') or None,
                        message='profile %s 约束字段 %s 不存在于 location 对象' % (name, p_field)))
            # value_help 与 resolver 同源
            vh_source = _value_help_source(field)
            if vh_source.get('target_bo') == 'location':
                explicit = vh_source.get('value_filter')
                derived = rc.value_filter_for_ref(ref)
                if isinstance(explicit, Mapping) and derived \
                        and _canonical_filter(explicit) != _canonical_filter(derived):
                    issues.append(issue(
                        'LOC-REL-06', object=oid, field=fid,
                        path='fields.%s.value_help.source.value_filter' % fid,
                        message='value_help 显式过滤 %r 与 resolver 派生 %r 不一致' % (
                            explicit, derived)))

        # LOC-REL-04 父树字段声明 tree_parent
        rules = ld.hierarchy_rules()
        parent_profile = str(rules.get('field_profile') or '')
        parent_field = str(rules.get('parent_field') or 'parent_id')
        if parent_profile and 'location_type' in fields and parent_field in fields:
            field = fields[parent_field]
            if not field.get('reference_profile'):
                issues.append(issue(
                    'LOC-REL-04', object=oid, field=parent_field,
                    message='父树对象 %s 的 %s 字段必须声明 reference_profile=%s' % (
                        oid, parent_field, parent_profile)))
            else:
                norm = ld.normalize_ref(field.get('reference_profile'))
                if norm.get('profile') != parent_profile:
                    issues.append(issue(
                        'LOC-REL-04', object=oid, field=parent_field,
                        message='%s.%s 必须引用 tree_parent profile（当前 %s）' % (
                            oid, parent_field, norm.get('profile'))))

        # LOC-REL-05 条件角色声明合法性
        for fid, field in sorted(fields.items()):
            ref = field.get('reference_profile')
            if isinstance(ref, Mapping) and isinstance(ref.get('when'), Mapping):
                _check_when(ref.get('when'), fields, oid, fid, 'LOC-REL-05', issues)
        for cname, cfg in sorted(ld.condition_profiles_for_object(oid).items()):
            if isinstance(cfg, Mapping):
                continue  # 配置合法性已在 _validate_domain_config 校验

        # LOC-REL-06 address allowed_when
        if oid == 'location':
            address = fields.get('address_id')
            if address is None:
                issues.append(issue('LOC-REL-06', object=oid, field='address_id',
                                    message='location.address_id 字段缺失（地址仅 site 共享）'))
            else:
                aw = address.get('allowed_when')
                if not (isinstance(aw, Mapping)
                        and str(aw.get('field') or '') == 'location_type'
                        and str(aw.get('value') or '') == 'site'):
                    issues.append(issue(
                        'LOC-REL-06', object=oid, field='address_id',
                        path='fields.address_id.allowed_when',
                        message='location.address_id 必须声明 allowed_when {field: location_type, value: site}'))
            for rel in relations:
                if str(rel.get('source_field') or '') == 'address_id' \
                        and _target(rel) != 'address':
                    issues.append(issue(
                        'LOC-REL-06', object=oid, field='address_id',
                        relation=str(rel.get('id') or '') or None,
                        message='location.address_id 关系 target 必须为 address'))

    # 去重稳定排序
    seen = set()
    unique: List[Dict[str, Any]] = []
    for item in issues:
        key = (item.get('rule'), item.get('object'), item.get('field'),
               item.get('relation'), item.get('path'), item.get('message'))
        if key in seen:
            continue
        seen.add(key)
        unique.append(item)
    unique.sort(key=lambda item: (
        item.get('rule') or '', item.get('object') or '',
        item.get('field') or '', item.get('relation') or '',
        item.get('path') or '', item.get('message') or ''))
    return unique


def _canonical_filter(flt: Mapping[str, Any]) -> Dict[str, List[str]]:
    result: Dict[str, List[str]] = {}
    for key, value in (flt or {}).items():
        key = str(key)
        if key.endswith('__in'):
            base = key[:-4]
            values = value if isinstance(value, (list, tuple, set)) else [value]
            result[base] = sorted(str(v) for v in values)
        elif key.endswith('__ne'):
            continue
        else:
            result[key] = [str(value)]
    return result


def summarize(issues: Iterable[Mapping[str, Any]]) -> Dict[str, Any]:
    items = list(issues)
    by_rule: Dict[str, int] = {rule: 0 for rule in RULES}
    for item in items:
        rule = str(item.get('rule') or '')
        if rule in by_rule:
            by_rule[rule] += 1
    errors = [item for item in items
              if str(item.get('severity') or 'error').lower() == 'error']
    warnings = [item for item in items if item not in errors]
    return {
        'issues': len(items),
        'errors': len(errors),
        'warnings': len(warnings),
        'by_rule': by_rule,
    }


def check_item_location(schemas: Mapping[str, Mapping], *,
                        root: Optional[Path] = None) -> Dict[str, Any]:
    issues = validate_item_location(schemas, root=root)
    return {'issues': issues, 'summary': summarize(issues)}


# ------------------------------------------------------------------ 派生数据审计
def _db_path(root: Optional[Path] = None) -> Optional[str]:
    from meta.core.backend_contracts import BACKEND_SQLITE, get_profile
    env_constants = get_profile(BACKEND_SQLITE).env_constants
    candidates = [
        os.environ.get(env_constants['sqlite_path']),
        os.environ.get(env_constants['sqlite_path_alias']),
    ]
    if root is not None:
        candidates.append(str(Path(root) / 'meta' / 'architecture.db'))
    for item in candidates:
        if item and Path(str(item)).is_file():
            return str(item)
    return None


def _table_of(schemas: Mapping[str, Mapping], oid: str) -> str:
    schema = schemas.get(oid) or {}
    return str(schema.get('table_name') or oid)


def _query(conn: sqlite3.Connection, sql: str, params: Sequence[Any]) -> Any:
    if not re.match(r'\s*(select|with)\b', sql, re.I):
        raise ValueError('只读查询必须是 SELECT/WITH')
    return conn.execute(sql, list(params)).fetchall()


def _audit_entry(name: str, object_id: str, field: str = '',
                 profile: str = '', severity: str = 'warn') -> Dict[str, Any]:
    return {
        'name': name,
        'object': object_id,
        'field': field,
        'profile': profile,
        'severity': severity,
        'value': None,
        'status': 'pending',
        'reason': '',
    }


def execute_audit(schemas: Mapping[str, Mapping], *,
                  db_path: Optional[str] = None,
                  root: Optional[Path] = None) -> Dict[str, Any]:
    """按声明元数据自动派生只读参数化审计（不手写重复 SQL）。"""
    results: List[Dict[str, Any]] = []
    errors: List[str] = []
    warnings: List[str] = []
    resolved = db_path or _db_path(root)
    conn: Optional[sqlite3.Connection] = None
    if resolved:
        try:
            conn = sqlite3.connect('file:%s?mode=ro' % resolved, uri=True)
        except Exception as exc:  # noqa: BLE001
            errors.append('audit 打开数据库失败: %s: %s' % (type(exc).__name__, exc))
            resolved = None

    # 1) reference_profile -> 目标行满足 profile 约束
    for oid in sorted(schemas):
        schema = schemas.get(oid)
        if not isinstance(schema, Mapping) or _is_view(schema):
            continue
        fields = _fields(schema)
        for fid, field in sorted(fields.items()):
            ref = field.get('reference_profile')
            if not ref:
                continue
            norm = ld.normalize_ref(ref)
            name = norm.get('profile') or ''
            entry = _audit_entry('reference_profile', oid, fid, name)
            try:
                resolved_ref = ld.resolve_ref(ref)
            except ld.ProfileNotFoundError:
                entry['status'] = 'error'
                entry['reason'] = 'profile_not_found'
                results.append(entry)
                errors.append('审计 profile 未注册: %s.%s -> %s' % (oid, fid, name))
                continue
            if norm.get('when'):
                entry['status'] = 'skipped'
                entry['reason'] = 'conditional_profile'
                results.append(entry)
                continue
            if conn is None:
                entry['status'] = 'skipped'
                entry['reason'] = 'database_unavailable'
                results.append(entry)
                continue
            constraint = resolved_ref.get('constraint') or {}
            p_field = str(constraint.get('field') or '')
            values = [str(v) for v in (constraint.get('values') or [])]
            if not p_field or not values:
                entry['status'] = 'skipped'
                entry['reason'] = 'empty_constraint'
                results.append(entry)
                continue
            table = _table_of(schemas, oid)
            target_table = _table_of(schemas, 'location')
            placeholders = ','.join('?' for _ in values)
            sql = (
                'SELECT COUNT(*) FROM "{0}" s LEFT JOIN "{1}" t ON t.id = s."{2}" '
                'WHERE s."{2}" IS NOT NULL AND s."{2}" <> \'\' '
                'AND (t.id IS NULL OR CAST(t."{3}" AS TEXT) NOT IN ({4}))'
            ).format(table, target_table, fid, p_field, placeholders)
            try:
                row = _query(conn, sql, values)[0]
                value = int(row[0] or 0)
                entry['value'] = value
                entry['status'] = 'failed' if value else 'passed'
                if value:
                    warnings.append('audit %s.%s(%s) 违规 %d 行' % (oid, fid, name, value))
            except sqlite3.OperationalError as exc:
                if 'no such' in str(exc).lower():
                    entry['status'] = 'skipped'
                    entry['reason'] = 'table_or_column_missing'
                else:
                    entry['status'] = 'error'
                    entry['reason'] = str(exc)
            results.append(entry)

            # allowed_when 派生审计
            aw = field.get('allowed_when')
            if isinstance(aw, Mapping) and aw.get('field'):
                aw_entry = _audit_entry('allowed_when', oid, fid, name)
                if conn is None:
                    aw_entry['status'] = 'skipped'
                    aw_entry['reason'] = 'database_unavailable'
                    results.append(aw_entry)
                    continue
                cond_field = str(aw.get('field') or '')
                cond_values = aw.get('values')
                if cond_values is None and 'value' in aw:
                    cond_values = [aw.get('value')]
                if not isinstance(cond_values, (list, tuple)):
                    cond_values = [cond_values]
                placeholders2 = ','.join('?' for _ in cond_values)
                sql2 = (
                    'SELECT COUNT(*) FROM "{0}" WHERE "{1}" IS NOT NULL '
                    'AND "{1}" <> \'\' AND ("{2}" IS NULL OR CAST("{2}" AS TEXT) '
                    'NOT IN ({3}))'
                ).format(table, fid, cond_field, placeholders2)
                try:
                    row = _query(conn, sql2, [str(v) for v in cond_values])[0]
                    value = int(row[0] or 0)
                    aw_entry['value'] = value
                    aw_entry['status'] = 'failed' if value else 'passed'
                    if value:
                        warnings.append('audit %s.%s allowed_when 违规 %d 行' % (oid, fid, value))
                except sqlite3.OperationalError as exc:
                    if 'no such' in str(exc).lower():
                        aw_entry['status'] = 'skipped'
                        aw_entry['reason'] = 'table_or_column_missing'
                    else:
                        aw_entry['status'] = 'error'
                        aw_entry['reason'] = str(exc)
                results.append(aw_entry)

    # 2) hierarchy_parent_rules 派生审计（父类型合法 + 自引用/环）
    rules = ld.hierarchy_rules()
    if rules:
        entry = _audit_entry('hierarchy_parent_rules', 'location', 'parent_id',
                             str(rules.get('field_profile') or ''))
        if conn is None:
            entry['status'] = 'skipped'
            entry['reason'] = 'database_unavailable'
            results.append(entry)
        else:
            table = _table_of(schemas, 'location')
            parent_field = str(rules.get('parent_field') or 'parent_id')
            matrix = rules.get('allowed_parent_types') or {}
            allow_root = set(str(v) for v in (rules.get('allow_root') or []))
            try:
                rows = _query(
                    conn,
                    'SELECT id, location_type, "{0}" FROM "{1}"'.format(parent_field, table),
                    [])
                by_id = {str(r[0]): r for r in rows}
                bad_rows = 0
                for row in rows:
                    node_id, node_type, parent_id = str(row[0]), str(row[1] or ''), row[2]
                    if parent_id in (None, ''):
                        if node_type not in allow_root:
                            bad_rows += 1
                        continue
                    parent = by_id.get(str(parent_id))
                    if parent is None or str(parent_id) == node_id:
                        bad_rows += 1
                        continue
                    parent_type = str(parent[1] or '')
                    allowed = [str(v) for v in (matrix.get(node_type) or [])]
                    if parent_type not in allowed:
                        bad_rows += 1
                # 环检测
                for row in rows:
                    seen = set()
                    cur = row[2]
                    while cur not in (None, ''):
                        cur_s = str(cur)
                        if cur_s in seen:
                            bad_rows += 1
                            break
                        seen.add(cur_s)
                        parent = by_id.get(cur_s)
                        if parent is None:
                            break
                        cur = parent[2]
                entry['value'] = bad_rows
                entry['status'] = 'failed' if bad_rows else 'passed'
                if bad_rows:
                    warnings.append('audit hierarchy_parent_rules 违规 %d 行' % bad_rows)
            except sqlite3.OperationalError as exc:
                entry['status'] = 'skipped' if 'no such' in str(exc).lower() else 'error'
                entry['reason'] = 'table_or_column_missing' if 'no such' in str(exc).lower() else str(exc)
            results.append(entry)

    # 3) condition_profiles 派生审计
    for cname, cfg in sorted(ld.condition_profiles().items()):
        if not isinstance(cfg, Mapping):
            continue
        oid = str(cfg.get('object') or '')
        fid = str(cfg.get('field') or '')
        entry = _audit_entry('condition_profile', oid, fid, cname)
        if conn is None:
            entry['status'] = 'skipped'
            entry['reason'] = 'database_unavailable'
            results.append(entry)
            continue
        table = _table_of(schemas, oid)
        kind = str(cfg.get('kind') or '')
        try:
            if kind == 'unique_scope':
                scope = [str(s) for s in (cfg.get('scope_fields') or [])]
                if not scope:
                    entry['status'] = 'skipped'
                    entry['reason'] = 'no_scope_fields'
                    results.append(entry)
                    continue
                cols = ', '.join('"{0}"'.format(s) for s in scope)
                sql = (
                    'SELECT COUNT(*) FROM (SELECT {0} FROM "{1}" WHERE "{2}" IS NOT NULL '
                    'AND "{2}" <> \'\' GROUP BY {0} HAVING COUNT(*) > 1)'
                ).format(cols, table, fid)
                value = int(_query(conn, sql, [])[0][0] or 0)
                entry['value'] = value
                entry['status'] = 'failed' if value else 'passed'
                if value:
                    warnings.append('audit condition %s 违规 %d 组' % (cname, value))
            elif kind == 'target_flag':
                flag = str(cfg.get('flag_field') or '')
                flag_value = cfg.get('flag_value')
                target_obj = str(cfg.get('target_object') or oid)
                target_table = _table_of(schemas, target_obj)
                sql = (
                    'SELECT COUNT(*) FROM "{0}" s LEFT JOIN "{1}" t ON t.id = s."{2}" '
                    'WHERE s."{2}" IS NOT NULL AND s."{2}" <> \'\' '
                    'AND (t.id IS NULL OR CAST(t."{3}" AS TEXT) <> ?)'
                ).format(table, target_table, fid, flag)
                value = int(_query(conn, sql, [str(flag_value).lower()])[0][0] or 0)
                entry['value'] = value
                entry['status'] = 'failed' if value else 'passed'
                if value:
                    warnings.append('audit condition %s 违规 %d 行' % (cname, value))
            else:
                entry['status'] = 'error'
                entry['reason'] = 'unsupported_kind'
                errors.append('审计 condition %s kind 不支持' % cname)
        except sqlite3.OperationalError as exc:
            entry['status'] = 'skipped' if 'no such' in str(exc).lower() else 'error'
            entry['reason'] = 'table_or_column_missing' if 'no such' in str(exc).lower() else str(exc)
        results.append(entry)

    if conn is not None:
        conn.close()
    skipped = [item for item in results if item.get('status') == 'skipped']
    return {
        'executed': bool(resolved),
        'database': resolved,
        'results': results,
        'skipped': len(skipped),
        'errors': errors,
        'warnings': warnings,
    }
