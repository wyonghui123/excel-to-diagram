# -*- coding: utf-8 -*-
"""
枚举值迁移脚本

将 meta/core/models.py 中定义的枚举类型迁移到数据库表：
- enum_types: 枚举类型元数据
- enum_values: 枚举值实例数据

【重要】新增业务枚举的完整流程（三处必改）：
  1. meta/core/models.py         — 定义 Python Enum 类
  2. 本文件 ENUM_CLASSES          — 注册枚举类
  3. 本文件 ENUM_DIMENSION_CONFIG — 如有维度/中文名/英文名，在此配置
  4. 本文件 ENUM_VALUE_NAME_MAP   — 如有自定义中文名称映射，在此配置
  5. 本文件 ENUM_TYPE_ID_OVERRIDE — 如需自定义枚举类型ID（避免驼峰转下划线冲突）

启动时自动执行: dev.py → server.py → init_enum_services() → migrate_enums()
仅当三处都正确配置，枚举类型才能在「系统管理 > 枚举类型管理」页面显示。
"""

import sys
import os
import json
import hashlib
import logging
from datetime import datetime
from enum import Enum

logger = logging.getLogger(__name__)

script_dir = os.path.dirname(os.path.abspath(__file__))
project_root = os.path.dirname(os.path.dirname(script_dir))
sys.path.insert(0, project_root)

from meta.core.models import (
    FieldType,
    ObjectType,
    FieldStorage,
    FieldSource,
    ActionType,
    ValidationSeverity,
    QueryOperator,
    AggregateType,
    RuleType,
    RuleScope,
    RuleTrigger,
    DataCategory,
    DerivationType,
    DerivationStrategy,
    AnnotationCategory,
    ArchObjectType,
    DimensionKey,
    BusinessRelationType,
    RelationCategory,
    Direction,
    HierarchyScopeType,
    AttachmentCategory,
)
from meta.core.datasource import get_data_source


ENUM_CLASSES = [
    FieldType,
    ObjectType,
    FieldStorage,
    FieldSource,
    ActionType,
    ValidationSeverity,
    QueryOperator,
    AggregateType,
    RuleType,
    RuleScope,
    RuleTrigger,
    DataCategory,
    DerivationType,
    DerivationStrategy,
    AnnotationCategory,
    AttachmentCategory,
    ArchObjectType,
    DimensionKey,
    BusinessRelationType,
    RelationCategory,
    Direction,
    HierarchyScopeType,
]

# 枚举类型ID覆盖映射（避免驼峰转下划线产生冲突）
# key: Enum 类名, value: 自定义 enum_type_id
ENUM_TYPE_ID_OVERRIDE = {
    'BusinessRelationType': 'relation_type',
}

# 带维度定义的枚举配置
# key: enum_type_id, value: { dimension_schema, value_dimensions, value_names }
ENUM_DIMENSION_CONFIG = {
    'relation_type': {
        'category': 'system',
        'mutability': 'extensible',
        'dimension_schema': {
            "dimensions": [
                {
                    "id": "direction",
                    "name": "操作方式",
                    "name_en": "Direction",
                    "values": ["PUSH", "PULL", "BIDIRECTIONAL"],
                    "default": "PUSH",
                    "description": "数据流向的操作方式"
                },
                {
                    "id": "dependency_strength",
                    "name": "依赖强度",
                    "name_en": "Dependency Strength",
                    "values": ["STRONG", "WEAK"],
                    "default": "STRONG",
                    "condition": "business_meaning == 'REFERENCES'",
                    "description": "依赖关系的强度级别"
                }
            ]
        },
        'value_dimensions': {
            'GENERATES': {"direction": ["PUSH", "PULL", "BIDIRECTIONAL"]},
            'UPDATES': {"direction": ["PUSH", "PULL", "BIDIRECTIONAL"]},
            'TRIGGERS': {"direction": ["PUSH", "PULL", "BIDIRECTIONAL"]},
            'REFERENCES': {"dependency_strength": ["STRONG", "WEAK"]},
        },
        'value_names': {
            'GENERATES': '生成',
            'UPDATES': '更新',
            'TRIGGERS': '触发',
            'REFERENCES': '引用',
        },
        'value_names_en': {
            'GENERATES': 'Generates',
            'UPDATES': 'Updates',
            'TRIGGERS': 'Triggers',
            'REFERENCES': 'References',
        },
        'value_descriptions': {
            'GENERATES': '源对象生成目标对象',
            'UPDATES': '源对象更新目标对象',
            'TRIGGERS': '源对象触发目标对象的业务流程',
            'REFERENCES': '源对象引用目标对象',
        },
    },
    # [v0.7 P0.2-1] 附件分类：业务枚举，扩展走枚举管理页（预置值 is_system=1 保护）
    'attachment_category': {
        'category': 'business',
        'mutability': 'extensible',
    },
}


def get_enum_type_name(enum_class: type) -> str:
    """获取枚举类型名称（驼峰转下划线），支持 ENUM_TYPE_ID_OVERRIDE 覆盖"""
    class_name = enum_class.__name__
    if class_name in ENUM_TYPE_ID_OVERRIDE:
        return ENUM_TYPE_ID_OVERRIDE[class_name]
    result = []
    for i, char in enumerate(class_name):
        if char.isupper() and i > 0:
            result.append('_')
        result.append(char.lower())
    return ''.join(result)


def get_enum_type_display_name(enum_class: type) -> str:
    """获取枚举类型显示名称"""
    doc = enum_class.__doc__
    if doc:
        return doc.strip().split('\n')[0].strip()
    return enum_class.__name__


def check_enum_type_exists(ds, enum_type_id: str) -> bool:
    """检查枚举类型是否已存在"""
    sql = "SELECT id FROM enum_types WHERE id = ?"
    result = ds.query(sql, [enum_type_id])
    return len(result) > 0


def check_enum_value_exists(ds, enum_type_id: str, code: str) -> bool:
    """检查枚举值是否已存在"""
    sql = "SELECT id FROM enum_values WHERE enum_type_id = ? AND code = ?"
    result = ds.query(sql, [enum_type_id, code])
    return len(result) > 0


def create_enum_type(ds, enum_type_id: str, name: str, description: str = "",
                     category: str = 'system', mutability: str = 'locked',
                     dimension_schema: dict = None) -> None:
    """创建枚举类型

    [FIX 2026-06-04] updated_at 不再写入：遵循 audit_aspect 设计，
    updated_at 是 virtual 字段（从 audit_logs 实时计算），不应在表里物理存储。
    """
    now = datetime.now().isoformat()
    dimension_schema_str = json.dumps(dimension_schema, ensure_ascii=False) if dimension_schema else None
    sql = """
        INSERT INTO enum_types (id, name, category, mutability, dimension_schema, description, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
    """
    ds.execute(sql, [enum_type_id, name, category, mutability, dimension_schema_str, description, now])
    ds.commit()
    print(f"  [创建枚举类型] {enum_type_id}: {name} (category={category}, mutability={mutability})")


# 枚举值中文名称映射
ENUM_VALUE_NAME_MAP = {
    'annotation_category': {
        'important': '重要',
        'warning': '警告',
        'info': '信息',
        'tip': '提示',
    },
    # [v0.7 P0.2-1] 与 AttachmentCategory 码值一一对应
    'attachment_category': {
        'contract': '合同/协议',
        'invoice_image': '发票影像',
        'delivery_note': '签收/送货单',
        'drawing': '图纸/技术文件',
        'inspection': '质检报告',
        'approval': '审批件',
        'customer_acceptance': '客户接受凭证',
        'other': '其他',
    },
    'arch_object_type': {
        'product': '产品',
        'version': '版本',
        'domain': '领域',
        'sub_domain': '子领域',
        'service_module': '服务模块',
        'business_object': '业务对象',
        'relationship': '关系',
        'annotation': '备注',
    },
    'dimension_key': {
        'default': '默认',
        'language': '语言',
        'region': '地区',
        'country': '国家',
        'currency': '货币',
        'status': '状态',
        'priority': '优先级',
        'category': '类别',
        'type': '类型',
        'phase': '阶段',
        'channel': '渠道',
        'department': '部门',
    },
    'relation_category': {
        'data_flow': '数据流',
        'process_flow': '流程触发',
        'dependency': '依赖引用',
    },
    'relation_type': {
        'GENERATES': '生成',
        'UPDATES': '更新',
        'TRIGGERS': '触发',
        'REFERENCES': '引用',
    },
    'direction': {
        'PUSH': '推',
        'PULL': '拉',
        'BIDIRECTIONAL': '双向',
    },
    'hierarchy_scope_type': {
        'cross_domain': '跨领域',
        'same_domain_cross_subdomain': '同领域跨子领域',
        'same_subdomain_cross_module': '同子领域跨服务模块',
        'same_module': '同服务模块',
    },
}


def get_enum_value_name(enum_type_id: str, code: str, default_name: str) -> str:
    """获取枚举值显示名称，支持中文映射"""
    return ENUM_VALUE_NAME_MAP.get(enum_type_id, {}).get(code, default_name)


def create_enum_value(ds, enum_type_id: str, code: str, name: str, sort_order: int = 0,
                      name_en: str = None, dimensions: dict = None, description: str = None) -> None:
    """创建枚举值"""
    now = datetime.now().isoformat()
    display_name = get_enum_value_name(enum_type_id, code, name)
    dimensions_str = json.dumps(dimensions, ensure_ascii=False) if dimensions else None
    sql = """
        INSERT INTO enum_values
        (enum_type_id, code, name, name_en, dimensions, sort_order, is_active, is_system, created_at)
        VALUES (?, ?, ?, ?, ?, ?, 1, 1, ?)
    """
    # [FIX 2026-06-04] updated_at 不写入（参见 audit_aspect 的 virtual 字段设计）
    ds.execute(sql, [enum_type_id, code, display_name, name_en, dimensions_str, sort_order, now])
    ds.commit()
    print(f"    [创建枚举值] {code}: {display_name}")


# 用户在 user.yaml 内联定义的 status 枚举（value_help.enum_type_id=user_status）
# 让 schema 内联定义落库，使 enumService 按类型名加载可用、枚举管理页可见
USER_STATUS_ENUM_ID = 'user_status'
USER_STATUS_VALUES = [
    ('active', '活跃', 0),
    ('inactive', '未激活', 1),
    ('locked', '已锁定', 2),
]


def seed_user_status(ds) -> tuple:
    """注册 user.status 枚举类型及其值（幂等）。

    值来源: meta/schemas/user.yaml 的 status 字段内联 enum_values。
    """
    type_created = 0
    value_created = 0
    if not check_enum_type_exists(ds, USER_STATUS_ENUM_ID):
        create_enum_type(ds, USER_STATUS_ENUM_ID,
                         name='用户状态',
                         description='用户账号状态（来自 user.yaml 内联定义）')
        type_created = 1
    for code, name, sort_order in USER_STATUS_VALUES:
        if not check_enum_value_exists(ds, USER_STATUS_ENUM_ID, code):
            create_enum_value(ds, USER_STATUS_ENUM_ID, code, name, sort_order=sort_order)
            value_created += 1
    return type_created, value_created


# ── [F3 2026-10-20] 往来关系角色轴字典化（party_relation.role）──
# 值来源: meta/schemas/party_relation.yaml 的 role 字段内联 enum_values。
# 与 user_status 同构：内联 enum_values 作静态回退（保列表列配色），
#   字典作动态真源（枚举管理页可自助新增 → 角色轴可扩张，无需改 schema + 重启）。
# mutability=extensible: 可加不可改预置（预置值由 is_system=1 兜底保护，
#   见 EnumProtectionInterceptor 的 AND 严格矩阵：is_system=1 在任何 mutability 下都禁改/删）。
PARTY_RELATION_ROLE_ENUM_ID = 'party_relation_role'
PARTY_RELATION_ROLE_VALUES = [
    ('customer', '客户', 0),
    ('vendor', '供应商', 1),
]


# ── [2026-10-27 D 项] 舍入方式字典（rounding_mode）──
# 值来源: 5 处舍入字段的内联 enum_values 统一后的集合
#   （allocation_rule.rounding / allocation_result.rounding / rate_type.rounding /
#    pricing_period.rounding / tax_code.rounding）。
# 【单一真源】本字典是「舍入方向」的唯一动态真源；5 处 YAML 的内联 enum_values
#   仅为静态回退（保列表列配色），二者必须逐值一致 —— 由
#   meta/tests/test_rounding_unification.py 断言锁死。
# 【mutability=locked】8 值（4 旧兼容 none/round/ceil/floor + 4 规范新增
#   half_up/half_even/toward_zero/away_from_zero）；锁死是为了防止
#   管理员在字典侧新增取值、而 5 处 YAML 未同步 ⇒ 取值域分叉（违反 NFR-001）。
#   新增取整方式走正常发版：改字典 + 改 5 处 YAML。
# 【精度不在本字典】精度（位数）唯一真源 = currency.decimal_places；
#   本字典只管方向。两者分工见
#   docs/superpowers/specs/2026-10-27-sales-order-business-type-and-rounding-spec.md FR-010。
ROUNDING_MODE_ENUM_ID = 'rounding_mode'
ROUNDING_MODE_VALUES = [
    ('none', '不取整', 0),
    ('round', '四舍五入', 1),
    ('ceil', '向上取整', 2),
    ('floor', '向下取整', 3),
    ('half_up', '四舍五入（half-up）', 4),
    ('half_even', '银行家舍入（half-even）', 5),
    ('toward_zero', '向零截断', 6),
    ('away_from_zero', '远离零进位', 7),
]


def seed_rounding_mode(ds) -> tuple:
    """注册 rounding_mode 枚举类型及其值（幂等）。

    值来源: 5 处舍入字段的内联 enum_values（统一后的 8 值集合）。
    category=system（平台级语义）+ mutability=locked（防取值域分叉）。
    """
    type_created = 0
    value_created = 0
    if not check_enum_type_exists(ds, ROUNDING_MODE_ENUM_ID):
        create_enum_type(ds, ROUNDING_MODE_ENUM_ID,
                         name='舍入方式',
                         description='舍入/取整方向唯一真源（精度取 currency.decimal_places）',
                         category='system', mutability='locked')
        type_created = 1
    for code, name, sort_order in ROUNDING_MODE_VALUES:
        if not check_enum_value_exists(ds, ROUNDING_MODE_ENUM_ID, code):
            create_enum_value(ds, ROUNDING_MODE_ENUM_ID, code, name, sort_order=sort_order)
            value_created += 1
    return type_created, value_created


def seed_party_relation_role(ds) -> tuple:
    """注册 party_relation.role 枚举类型及其值（幂等）。

    值来源: meta/schemas/party_relation.yaml 的 role 字段内联 enum_values。
    category=system（角色轴为平台级语义）+ mutability=extensible（可扩张角色）。
    """
    type_created = 0
    value_created = 0
    if not check_enum_type_exists(ds, PARTY_RELATION_ROLE_ENUM_ID):
        create_enum_type(ds, PARTY_RELATION_ROLE_ENUM_ID,
                         name='往来关系角色',
                         description='往来关系角色（来自 party_relation.yaml 内联定义）',
                         category='system', mutability='extensible')
        type_created = 1
    for code, name, sort_order in PARTY_RELATION_ROLE_VALUES:
        if not check_enum_value_exists(ds, PARTY_RELATION_ROLE_ENUM_ID, code):
            create_enum_value(ds, PARTY_RELATION_ROLE_ENUM_ID, code, name, sort_order=sort_order)
            value_created += 1
    return type_created, value_created


# ── [F3 2026-10-20] 往来单位组适用范围字典（party_group.role_scope）──
# 值来源: meta/schemas/party_group.yaml 的 role_scope 字段内联 enum_values。
# 依赖登记（不技术强制）: 其 customer / vendor 取值必须是 party_relation_role 的**子集**；
#   both 为分组侧专有值，不进入角色轴 ⇒ 不可与 party_relation_role 合并。
PARTY_GROUP_ROLE_SCOPE_ENUM_ID = 'party_group_role_scope'
PARTY_GROUP_ROLE_SCOPE_VALUES = [
    ('customer', '客户', 0),
    ('vendor', '供应商', 1),
    ('both', '通用', 2),
]


def seed_party_group_role_scope(ds) -> tuple:
    """注册 party_group.role_scope 枚举类型及其值（幂等）。

    值来源: meta/schemas/party_group.yaml 的 role_scope 字段内联 enum_values。
    与 party_relation_role **独立**（both 为分组侧专有值，见上方依赖登记）。
    """
    type_created = 0
    value_created = 0
    if not check_enum_type_exists(ds, PARTY_GROUP_ROLE_SCOPE_ENUM_ID):
        create_enum_type(ds, PARTY_GROUP_ROLE_SCOPE_ENUM_ID,
                         name='往来单位组适用范围',
                         description='往来单位组适用范围（来自 party_group.yaml 内联定义）',
                         category='system', mutability='extensible')
        type_created = 1
    for code, name, sort_order in PARTY_GROUP_ROLE_SCOPE_VALUES:
        if not check_enum_value_exists(ds, PARTY_GROUP_ROLE_SCOPE_ENUM_ID, code):
            create_enum_value(ds, PARTY_GROUP_ROLE_SCOPE_ENUM_ID, code, name, sort_order=sort_order)
            value_created += 1
    return type_created, value_created


# ── [2026-12-05] 供应商生命周期阶段字典（party_relation.lifecycle_stage）──
# 值来源: meta/schemas/party_relation.yaml 的 lifecycle_stage 字段内联 enum_values。
# 七态由状态机迁移（rules/transitions）定义，取值集合不可自助扩张；
# 新增阶段必须同批补迁移规则 ⇒ mutability=locked。
PARTY_LIFECYCLE_STAGE_ENUM_ID = 'party_lifecycle_stage'
PARTY_LIFECYCLE_STAGE_VALUES = [
    ('registered', '已登记', 0),
    ('prospective', '潜在', 1),
    ('temporary', '临时', 2),
    ('qualified', '合格', 3),
    ('suspended', '已暂停', 4),
    ('blacklisted', '黑名单', 5),
    ('exited', '已退出', 6),
]


def seed_party_lifecycle_stage(ds) -> tuple:
    """注册 party_relation.lifecycle_stage 枚举类型及其值（幂等）。

    值来源: meta/schemas/party_relation.yaml 的 lifecycle_stage 字段内联 enum_values。
    category=system + mutability=locked（阶段集合由状态机定义，不可自助扩张）。
    存量行同步 sort_order，保证插入 temporary 后显示顺序仍为生命周期顺序。
    """
    type_created = 0
    value_created = 0
    if not check_enum_type_exists(ds, PARTY_LIFECYCLE_STAGE_ENUM_ID):
        create_enum_type(ds, PARTY_LIFECYCLE_STAGE_ENUM_ID,
                         name='供应商生命周期阶段',
                         description='供应商生命周期阶段（来自 party_relation.yaml 内联定义）',
                         category='system', mutability='locked')
        type_created = 1
    for code, name, sort_order in PARTY_LIFECYCLE_STAGE_VALUES:
        if not check_enum_value_exists(ds, PARTY_LIFECYCLE_STAGE_ENUM_ID, code):
            create_enum_value(ds, PARTY_LIFECYCLE_STAGE_ENUM_ID, code, name, sort_order=sort_order)
            value_created += 1
        else:
            ds.execute(
                'UPDATE enum_values SET sort_order = ? '
                'WHERE enum_type_id = ? AND code = ?',
                [sort_order, PARTY_LIFECYCLE_STAGE_ENUM_ID, code])
    ds.commit()
    return type_created, value_created


# ── [2026-12-05] 供应商生命周期 P1 内联枚举（资质类型/资质/黑名单/准入单）──
# 值来源: 各自 schema YAML 字段内联 enum_values；集合由业务状态机定义 ⇒ locked。
SUPPLIER_P1_ENUMS = [
    ('supplier_qualification_type_status', '供应商资质类型状态',
     'supplier_qualification_type.yaml',
     [('active', '启用', 0), ('inactive', '停用', 1)]),
    ('supplier_certificate_status', '供应商资质有效状态',
     'supplier_certificate.yaml',
     [('valid', '有效', 0), ('expiring', '即将到期', 1), ('expired', '已过期', 2)]),
    ('supplier_blacklist_scope', '供应商黑名单适用范围',
     'supplier_blacklist.yaml',
     [('group', '集团', 0), ('legal_entity', '法人', 1)]),
    ('supplier_blacklist_status', '供应商黑名单状态',
     'supplier_blacklist.yaml',
     [('active', '生效中', 0), ('released', '已解除', 1), ('expired', '已到期', 2)]),
    ('supplier_onboarding_type', '供应商准入类型',
     'supplier_onboarding.yaml',
     [('initial', '首次准入', 0), ('change', '变更准入', 1), ('readmit', '再准入', 2)]),
    ('supplier_onboarding_status', '供应商准入单状态',
     'supplier_onboarding.yaml',
     [('draft', '草稿', 0), ('submitted', '已提交', 1),
      ('approved', '已通过', 2), ('rejected', '已驳回', 3)]),
    # ── [2026-12-05] P2-04 供应商地点（薄绑定）──
    ('vendor_site_type', '供应商地点用途',
     'vendor_site.yaml',
     [('factory', '工厂', 0), ('warehouse', '仓库', 1),
      ('office', '办公', 2), ('receiving', '收货点', 3)]),
    ('vendor_site_status', '供应商地点状态',
     'vendor_site.yaml',
     [('active', '启用', 0), ('inactive', '停用', 1)]),
    # ── [2026-12-05] 供应商分类与品类（P0）──
    ('supplier_category_type', '采购品类类型',
     'supplier_category.yaml',
     [('direct', '直接物料', 0), ('indirect', '间接采购', 1),
      ('service', '服务', 2), ('capex', '资本支出', 3)]),
    ('vendor_category_status', '供应商品类授权状态',
     'vendor_category.yaml',
     [('pending', '待审批', 0), ('approved', '已批准', 1),
      ('suspended', '已挂起', 2), ('expired', '已到期', 3),
      ('revoked', '已撤销', 4), ('rejected', '已拒绝', 5)]),
    ('vendor_category_source', '供应商品类授权来源',
     'vendor_category.yaml',
     [('manual', '人工录入', 0), ('sourcing', '寻源结果', 1),
      ('qualification', '资质准入', 2), ('temporary_grant', '临时授权', 3),
      ('import', '导入', 4)]),
    ('supplier_category_status', '采购品类状态',
     'supplier_category.yaml',
     [('active', '启用', 0), ('inactive', '停用', 1)]),
    ('supplier_type', '供应商类型',
     'vendor_account.yaml',
     [('manufacturer', '制造商', 0), ('trader', '贸易商', 1),
      ('agent', '代理商', 2), ('service_provider', '服务商', 3),
      ('individual', '个人', 4)]),
    ('vendor_category_decision', '供应商品类授权判定',
     'vendor_category_authorization_event.yaml',
     [('allow', '允许', 0), ('deny', '拒绝', 1)]),
    ('vendor_category_gate_mode', '供应商品类闸门模式',
     'vendor_category_authorization_event.yaml',
     [('off', '关闭', 0), ('warn', '告警', 1), ('enforce', '强制', 2)]),
]


def seed_supplier_p1_enum(ds, enum_id: str, name: str, source: str,
                          values: list) -> tuple:
    """注册单个 P1 供应商内联枚举类型及其值（幂等）。"""
    type_created = 0
    value_created = 0
    if not check_enum_type_exists(ds, enum_id):
        create_enum_type(ds, enum_id,
                         name=name,
                         description='{0}（来自 {1} 内联定义）'.format(name, source),
                         category='system', mutability='locked')
        type_created = 1
    for code, value_name, sort_order in values:
        if not check_enum_value_exists(ds, enum_id, code):
            create_enum_value(ds, enum_id, code, value_name, sort_order=sort_order)
            value_created += 1
    return type_created, value_created


def _resolve_category_mutability(enum_class: type, dim_config: dict) -> tuple:
    """推导枚举类型的 (category, mutability)。

    抽成函数是为了让「声明哈希」与「实际迁移」共用同一份推导逻辑，
    避免两处漂移导致守卫错误命中。
    """
    # AnnotationCategory 和 DimensionKey 作为业务枚举，可编辑
    if enum_class.__name__ in ('AnnotationCategory', 'DimensionKey'):
        return 'business', 'fullEditable'
    if dim_config:
        return dim_config.get('category', 'system'), dim_config.get('mutability', 'locked')
    return 'system', 'locked'


def migrate_enum_class(ds, enum_class: type) -> tuple:
    """迁移单个枚举类，返回 (类型创建数, 值创建数)"""
    enum_type_id = get_enum_type_name(enum_class)
    display_name = get_enum_type_display_name(enum_class)

    dim_config = ENUM_DIMENSION_CONFIG.get(enum_type_id, {})

    category, mutability = _resolve_category_mutability(enum_class, dim_config)

    type_created = 0
    value_created = 0

    dimension_schema = dim_config.get('dimension_schema')

    if not check_enum_type_exists(ds, enum_type_id):
        create_enum_type(ds, enum_type_id, display_name, display_name, category, mutability, dimension_schema)
        type_created = 1
    else:
        update_enum_type_category(ds, enum_type_id, category, mutability)
        if dim_config:
            update_enum_type_name(ds, enum_type_id, display_name)
        if dimension_schema:
            update_enum_type_dimension_schema(ds, enum_type_id, dimension_schema)
        print(f"  [枚举类型已存在] {enum_type_id}")

    members = list(enum_class)
    value_dimensions = dim_config.get('value_dimensions', {})
    value_names = dim_config.get('value_names', {})
    value_names_en = dim_config.get('value_names_en', {})
    value_descriptions = dim_config.get('value_descriptions', {})

    for idx, member in enumerate(members):
        code = member.value
        name = value_names.get(code) or member.name
        display_name = get_enum_value_name(enum_type_id, code, name)
        name_en = value_names_en.get(code)
        dimensions = value_dimensions.get(code)
        description = value_descriptions.get(code, '')

        if not check_enum_value_exists(ds, enum_type_id, code):
            create_enum_value(ds, enum_type_id, code, name, sort_order=idx,
                              name_en=name_en, dimensions=dimensions, description=description)
            value_created += 1
        else:
            update_enum_value_name(ds, enum_type_id, code, display_name)
            if dimensions:
                update_enum_value_dimensions(ds, enum_type_id, code, dimensions)
            if name_en:
                update_enum_value_name_en(ds, enum_type_id, code, name_en)
            if description:
                update_enum_value_description(ds, enum_type_id, code, description)
            print(f"    [枚举值已存在] {code}: {display_name}")

    return type_created, value_created


def update_enum_type_category(ds, enum_type_id: str, category: str, mutability: str) -> None:
    """更新枚举类型的 category 和 mutability

    [FIX 2026-06-04] 不再写 updated_at：virtual 字段由 audit_aspect 从 audit_logs 计算。
    """
    sql = """
        UPDATE enum_types SET category = ?, mutability = ?
        WHERE id = ?
    """
    ds.execute(sql, [category, mutability, enum_type_id])
    ds.commit()
    print(f"  [更新枚举类型] {enum_type_id}: category={category}, mutability={mutability}")


def update_enum_type_name(ds, enum_type_id: str, name: str) -> None:
    """更新枚举类型的显示名称（updated_at 由 audit_aspect 接管）"""
    sql = """
        UPDATE enum_types SET name = ?
        WHERE id = ?
    """
    ds.execute(sql, [name, enum_type_id])
    ds.commit()


def update_enum_value_name(ds, enum_type_id: str, code: str, name: str) -> None:
    """更新枚举值的名称（updated_at 由 audit_aspect 接管）"""
    sql = """
        UPDATE enum_values SET name = ?
        WHERE enum_type_id = ? AND code = ?
    """
    ds.execute(sql, [name, enum_type_id, code])
    ds.commit()


def update_enum_type_dimension_schema(ds, enum_type_id: str, dimension_schema: dict) -> None:
    """更新枚举类型的维度定义（updated_at 由 audit_aspect 接管）"""
    dimension_schema_str = json.dumps(dimension_schema, ensure_ascii=False)
    sql = """
        UPDATE enum_types SET dimension_schema = ?
        WHERE id = ?
    """
    ds.execute(sql, [dimension_schema_str, enum_type_id])
    ds.commit()


def update_enum_value_dimensions(ds, enum_type_id: str, code: str, dimensions: dict) -> None:
    """更新枚举值的维度值（updated_at 由 audit_aspect 接管）"""
    dimensions_str = json.dumps(dimensions, ensure_ascii=False)
    sql = """
        UPDATE enum_values SET dimensions = ?
        WHERE enum_type_id = ? AND code = ?
    """
    ds.execute(sql, [dimensions_str, enum_type_id, code])
    ds.commit()


def update_enum_value_name_en(ds, enum_type_id: str, code: str, name_en: str) -> None:
    """更新枚举值的英文名称（updated_at 由 audit_aspect 接管）"""
    sql = """
        UPDATE enum_values SET name_en = ?
        WHERE enum_type_id = ? AND code = ?
    """
    ds.execute(sql, [name_en, enum_type_id, code])
    ds.commit()


def update_enum_value_description(ds, enum_type_id: str, code: str, description: str) -> None:
    """更新枚举值的描述（占位，当前表无 description 列）"""
    pass


# 需要清理的旧枚举值（不在当前 ENUM_CLASSES 和 ENUM_DIMENSION_CONFIG 中）
_ORPHAN_ENUM_VALUES = [
    ('relation_type', 'parent_child'),
    ('relation_type', 'reference'),
    ('relation_type', 'many_to_many'),
    ('relation_type', 'composition'),
]


def cleanup_orphan_enum_values(ds) -> int:
    """清理不再属于任何枚举类的孤立枚举值，返回删除数量"""
    removed = 0
    for enum_type_id, code in _ORPHAN_ENUM_VALUES:
        ds.execute("DELETE FROM enum_values WHERE enum_type_id = ? AND code = ?",
                   [enum_type_id, code])
        ds.commit()
        removed += 1
        print(f"  [清理孤立值] {enum_type_id}.{code}")
    return removed


# ─── [TEST-EFF P1-2] 声明哈希守卫 ────────────────────────────────────────────
# 启动链路 init_enum_services() 每次 create_app() 都整轮 migrate_enums()：逐类型
# /逐值 SELECT 判存在 + 逐行 INSERT/UPDATE（每行独立 commit），实测单进程约 1.1s。
# 与 schema_sync_guard / menu_sync_guard 同一范式：
#   1. 哈希覆盖「迁移的完整声明结果」（枚举类成员 + 类型/值/维度配置 + 中文名映射
#      + 内联 seed 值 + 孤立值清理清单），声明不变 ⇒ 哈希不变（非版本号比对）；
#   2. 守卫记录写在同一目标 DB 的 enum_sync_guard 表；
#   3. 命中前提 = 哈希一致 **且** 期望的枚举类型/值全部存在（两次查询），否则回落
#      全量迁移以保留自愈能力；
#   4. 全量迁移抛异常时不写守卫 ⇒ 下次启动重试。
# 维护约定：迁移的写入语义变化（新增 UPDATE 项等）时 _ENUM_DECLARATION_VERSION +1。
_ENUM_DECLARATION_VERSION = 1
_GUARD_TABLE = 'enum_sync_guard'
_GUARD_KEY = 'declaration'


def _enum_declaration_fingerprint() -> tuple:
    """返回 (declaration_hash, expected_types, expected_values)。

    expected_types: 期望的 enum_type_id 集合
    expected_values: 期望的 (enum_type_id, code) 集合
    """
    hasher = hashlib.sha256()
    hasher.update(f"enum-sync-v{_ENUM_DECLARATION_VERSION}\n".encode('utf-8'))
    for label, value in (
        ('override', ENUM_TYPE_ID_OVERRIDE),
        ('dimension', ENUM_DIMENSION_CONFIG),
        ('value_names', ENUM_VALUE_NAME_MAP),
        ('orphans', _ORPHAN_ENUM_VALUES),
    ):
        hasher.update(
            (f"{label}:" + json.dumps(value, sort_keys=True, ensure_ascii=False) + "\n")
            .encode('utf-8'))

    expected_types = set()
    expected_values = set()

    def _add(enum_type_id, display_name, category, mutability, pairs):
        expected_types.add(enum_type_id)
        hasher.update(
            f"type|{enum_type_id}|{display_name}|{category}|{mutability}\n".encode('utf-8'))
        for code, name in pairs:
            expected_values.add((enum_type_id, code))
            hasher.update(f"value|{enum_type_id}.{code}|{name}\n".encode('utf-8'))

    for enum_class in ENUM_CLASSES:
        enum_type_id = get_enum_type_name(enum_class)
        dim_config = ENUM_DIMENSION_CONFIG.get(enum_type_id, {})
        category, mutability = _resolve_category_mutability(enum_class, dim_config)
        value_names = dim_config.get('value_names', {})
        pairs = []
        for member in enum_class:
            name = value_names.get(member.value) or member.name
            pairs.append((member.value,
                          get_enum_value_name(enum_type_id, member.value, name)))
        _add(enum_type_id, get_enum_type_display_name(enum_class),
             category, mutability, pairs)

    # 内联 seed（user_status / party_relation_role / party_group_role_scope /
    # rounding_mode）：display/category/mutability 仅创建期使用，不参与存量行语义
    for enum_type_id, values in (
        (USER_STATUS_ENUM_ID, USER_STATUS_VALUES),
        (PARTY_RELATION_ROLE_ENUM_ID, PARTY_RELATION_ROLE_VALUES),
        (PARTY_GROUP_ROLE_SCOPE_ENUM_ID, PARTY_GROUP_ROLE_SCOPE_VALUES),
        (PARTY_LIFECYCLE_STAGE_ENUM_ID, PARTY_LIFECYCLE_STAGE_VALUES),
        (ROUNDING_MODE_ENUM_ID, ROUNDING_MODE_VALUES),
    ):
        pairs = [(code, get_enum_value_name(enum_type_id, code, name))
                 for code, name, _ in values]
        _add(enum_type_id, '', '', '', pairs)

    # [2026-12-05] 供应商生命周期 P1 内联枚举（资质/黑名单/准入单）
    for enum_type_id, _name, _src, values in SUPPLIER_P1_ENUMS:
        pairs = [(code, get_enum_value_name(enum_type_id, code, name))
                 for code, name, _ in values]
        _add(enum_type_id, '', '', '', pairs)

    return hasher.hexdigest(), expected_types, expected_values


def _row_field(row, index: int, key: str):
    """兼容 tuple / sqlite3.Row / dict 三种行形式。"""
    return row[index] if isinstance(row, (tuple, list)) else row[key]


def _lookup_guard(ds) -> str:
    try:
        cursor = ds.execute(
            f"SELECT declaration_hash FROM {_GUARD_TABLE} WHERE guard_key = ?",
            [_GUARD_KEY])
        row = cursor.fetchone() if cursor is not None else None
        if row is None:
            return ''
        return _row_field(row, 0, 'declaration_hash') or ''
    except Exception:
        return ''


def _guard_hit(ds, declaration_hash: str, expected_types: set, expected_values: set) -> bool:
    try:
        ds.execute(
            f"CREATE TABLE IF NOT EXISTS {_GUARD_TABLE} ("
            "guard_key VARCHAR(40) PRIMARY KEY,"
            "declaration_hash VARCHAR(64) NOT NULL,"
            "applied_at DATETIME)")
        ds.commit()
        if _lookup_guard(ds) != declaration_hash:
            return False

        cursor = ds.execute("SELECT id FROM enum_types")
        actual_types = {
            _row_field(r, 0, 'id')
            for r in (cursor.fetchall() if cursor is not None else [])
        }
        cursor = ds.execute("SELECT enum_type_id, code FROM enum_values")
        actual_values = {
            (_row_field(r, 0, 'enum_type_id'), _row_field(r, 1, 'code'))
            for r in (cursor.fetchall() if cursor is not None else [])
        }
        missing_types = expected_types - actual_types
        missing_values = expected_values - actual_values
        if missing_types or missing_values:
            logger.info(
                "[EnumGuard] 声明未变但缺失枚举类型 %d 个 / 值 %d 个，回落全量迁移: %s",
                len(missing_types), len(missing_values),
                sorted(missing_types)[:5] or sorted(missing_values)[:5])
            return False
        return True
    except Exception as e:
        logger.warning("[EnumGuard] 守卫检查失败，回落全量迁移: %s", e)
        return False


def _write_guard(ds, declaration_hash: str) -> None:
    ds.execute(
        f"CREATE TABLE IF NOT EXISTS {_GUARD_TABLE} ("
        "guard_key VARCHAR(40) PRIMARY KEY,"
        "declaration_hash VARCHAR(64) NOT NULL,"
        "applied_at DATETIME)")
    ds.execute(
        f"INSERT OR REPLACE INTO {_GUARD_TABLE} "
        "(guard_key, declaration_hash, applied_at) VALUES (?, ?, ?)",
        [_GUARD_KEY, declaration_hash,
         datetime.now().isoformat(timespec='seconds')])
    ds.commit()


def _resolve_db_path(db_path: str = None) -> str:
    if db_path is None:
        script_dir = os.path.dirname(os.path.abspath(__file__))
        project_root = os.path.dirname(os.path.dirname(script_dir))
        db_path = os.path.join(project_root, 'meta', 'architecture.db')
    return db_path


def _run_migration(ds, db_path: str) -> dict:
    """全量迁移（无守卫），返回统计信息。"""
    total_types_created = 0
    total_values_created = 0
    total_values_removed = 0

    for enum_class in ENUM_CLASSES:
        print(f"\n处理枚举类: {enum_class.__name__}")
        print("-" * 40)
        type_count, value_count = migrate_enum_class(ds, enum_class)
        total_types_created += type_count
        total_values_created += value_count

    # [B] user.yaml 内联枚举 user_status 落库
    print(f"\n处理枚举: {USER_STATUS_ENUM_ID}（来自 user.yaml 内联定义）")
    print("-" * 40)
    us_type, us_value = seed_user_status(ds)
    total_types_created += us_type
    total_values_created += us_value

    # [C] [F3 2026-10-20] party_relation.role / party_group.role_scope 内联枚举落库
    for _enum_id, _seed, _src in (
        (PARTY_RELATION_ROLE_ENUM_ID, seed_party_relation_role, 'party_relation.yaml'),
        (PARTY_GROUP_ROLE_SCOPE_ENUM_ID, seed_party_group_role_scope, 'party_group.yaml'),
        (PARTY_LIFECYCLE_STAGE_ENUM_ID, seed_party_lifecycle_stage, 'party_relation.yaml'),
    ):
        print(f"\n处理枚举: {_enum_id}（来自 {_src} 内联定义）")
        print("-" * 40)
        _t, _v = _seed(ds)
        total_types_created += _t
        total_values_created += _v

    # [E] [2026-12-05] 供应商生命周期 P1 内联枚举落库
    for _enum_id, _name, _src, _values in SUPPLIER_P1_ENUMS:
        print(f"\n处理枚举: {_enum_id}（来自 {_src} 内联定义）")
        print("-" * 40)
        _t, _v = seed_supplier_p1_enum(ds, _enum_id, _name, _src, _values)
        total_types_created += _t
        total_values_created += _v

    # [D] [2026-10-27] rounding_mode 舍入方式字典落库（5 处舍入字段的唯一动态真源）
    print(f"\n处理枚举: {ROUNDING_MODE_ENUM_ID}（舍入方式统一字典）")
    print("-" * 40)
    _t, _v = seed_rounding_mode(ds)
    total_types_created += _t
    total_values_created += _v

    removed = cleanup_orphan_enum_values(ds)
    total_values_removed += removed

    print("\n" + "=" * 60)
    print(f"迁移完成!")
    print(f"  - 枚举类型创建: {total_types_created}")
    print(f"  - 枚举值创建: {total_values_created}")
    print(f"  - 孤立枚举值清理: {total_values_removed}")

    return {
        "types_created": total_types_created,
        "values_created": total_values_created,
        "db_path": db_path,
    }


def migrate_enums(db_path: str = None) -> dict:
    """
    迁移所有枚举类型到数据库（全量，无条件执行）

    Args:
        db_path: 数据库路径，默认为 meta/architecture.db

    Returns:
        迁移统计信息
    """
    db_path = _resolve_db_path(db_path)
    print(f"开始迁移枚举值到数据库: {db_path}")
    print("=" * 60)
    ds = get_data_source("sqlite", database=db_path)
    return _run_migration(ds, db_path)


def guarded_migrate_enums(db_path: str = None) -> dict:
    """带声明哈希守卫的 migrate_enums（启动路径专用，TEST-EFF P1-2）。

    命中守卫时直接返回 skipped=True 的统计（与"迁移完成、无新增"同构）。
    """
    db_path = _resolve_db_path(db_path)
    ds = get_data_source("sqlite", database=db_path)
    try:
        declaration_hash, expected_types, expected_values = _enum_declaration_fingerprint()
    except Exception as e:
        logger.warning("[EnumGuard] 指纹计算失败，回落全量迁移: %s", e)
        print(f"开始迁移枚举值到数据库: {db_path}")
        print("=" * 60)
        return _run_migration(ds, db_path)

    if _guard_hit(ds, declaration_hash, expected_types, expected_values):
        logger.info(
            "[EnumGuard] 声明未变且枚举齐全，跳过 migrate_enums（%d 类型 / %d 值）",
            len(expected_types), len(expected_values))
        return {
            "types_created": 0,
            "values_created": 0,
            "db_path": db_path,
            "skipped": True,
        }

    print(f"开始迁移枚举值到数据库: {db_path}")
    print("=" * 60)
    result = _run_migration(ds, db_path)
    try:
        _write_guard(ds, declaration_hash)
    except Exception as e:
        logger.warning("[EnumGuard] 守卫写入失败（下次将重跑全量）: %s", e)
    return result


if __name__ == '__main__':
    import argparse
    
    parser = argparse.ArgumentParser(description='迁移枚举值到数据库')
    parser.add_argument('--db', dest='db_path', help='数据库路径')
    
    args = parser.parse_args()
    migrate_enums(args.db_path)
