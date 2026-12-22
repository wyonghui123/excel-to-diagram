# -*- coding: utf-8 -*-
"""party account 客户/供应商档案对称契约测试（角色层 C2）

合并自 test_customer_account.py（48 例）+ test_vendor_account.py（58 例）：
两侧共享的结构 / 唯一约束 / 动作码 / 删除保护 / 索引断言按 party 参数化，
共同代码只保留一份；两侧独有断言（客户财务负向、供应商采购负向、跨侧对称性、
前置依赖）原样保留。

删除的真重复（1 例）：
  - test_customer_account.py::TestNoStandaloneMenuButConfigComplete::
    test_still_skip_auto_menu（与 TestActionCodes::test_skip_auto_menu 完全同义）

依据: docs/superpowers/specs/2026-10-06-customer-account-profile-design.md
"""
import os
import sys

import pytest
import yaml

_PROJECT_ROOT = os.path.dirname(os.path.dirname(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
))
sys.path.insert(0, _PROJECT_ROOT)

_META_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
_SCHEMA_DIR = os.path.join(_META_DIR, 'schemas')
_CUSTOMER_YAML_PATH = os.path.join(_SCHEMA_DIR, 'customer_account.yaml')
_VENDOR_YAML_PATH = os.path.join(_SCHEMA_DIR, 'vendor_account.yaml')
_RELATION_YAML_PATH = os.path.join(_SCHEMA_DIR, 'party_relation.yaml')

pytestmark = pytest.mark.unit

_PARTIES = ['customer', 'vendor']

PARTIES = {
    'customer': {
        'schema_id': 'customer_account',
        'display_name': '客户档案',
        'table': 'customer_accounts',
        'api_base': '/api/v1/customer_accounts',
        'yaml': _CUSTOMER_YAML_PATH,
        'unique_index': 'idx_customer_account_relation_unique',
        'type_field': 'customer_type',
        'explicit_fields': {
            'id', 'relation_id', 'name', 'description', 'created_at',
            'tax_classification_id', 'default_payment_term_id',
            'default_incoterm_code', 'default_rate_table_id',
        },
        'explicit_count': 9,
        'loaded_count': 12,
        'name_max_length': None,
        'restrict_on': {
            ('sales_orders', 'customer_account_id'),
            ('sales_orders', 'bill_to_account_id'),
            ('sales_orders', 'payer_account_id'),
            ('territory_account_assignments', 'customer_account_id'),
        },
        'menu_code': 'customer-account-management',
    },
    'vendor': {
        'schema_id': 'vendor_account',
        'display_name': '供应商档案',
        'table': 'vendor_accounts',
        'api_base': '/api/v1/vendor_accounts',
        'yaml': _VENDOR_YAML_PATH,
        'unique_index': 'idx_vendor_account_relation_unique',
        'type_field': 'vendor_type',
        'explicit_fields': {
            'id', 'relation_id', 'name', 'description',
            'tax_classification_id', 'default_payment_term_id', 'created_at',
            # 外部用工 / 工序委外（subcontract T1-T9）
            'supplier_type', 'performance_score', 'default_outsourcing_location_id',
            # 供应商发票匹配口径覆盖（vendor-invoice M3，v408）
            'invoice_match_mode', 'invoice_price_tolerance_override',
            'invoice_qty_tolerance_override',
        },
        'explicit_count': 13,
        'loaded_count': 16,
        'name_max_length': 200,
        'restrict_on': set(),
        'menu_code': 'vendor-account-management',
    },
}


# ────────────────────────────────────────
# 辅助
# ────────────────────────────────────────
def _raw(path=_CUSTOMER_YAML_PATH):
    with open(path, 'r', encoding='utf-8') as f:
        return yaml.safe_load(f)


def _party(party):
    return _raw(PARTIES[party]['yaml'])


def _fields(party):
    """字段 id -> 原始声明 dict"""
    return {f['id']: f for f in (_party(party).get('fields') or [])}


def _field_ids(party):
    return set(_fields(party).keys())


def _ui(party):
    return _party(party)['ui_view_config']


def _list_fields(party):
    return [c['field'] for c in _ui(party)['list']['columns']]


def _form_field_ids(party):
    return [fid for s in _ui(party)['form']['sections']
            for c in (s.get('columns') or []) for fid in c.get('fields', [])]


def _detail_field_ids(party):
    return [fid for fc in _ui(party)['detail']['facets']
            for fid in fc.get('fields', [])]


def _load_loaded_fields(party):
    from meta.core.yaml_loader import load_yaml_file, parse_aspects_yaml
    aspects = parse_aspects_yaml(_SCHEMA_DIR)
    obj = load_yaml_file(PARTIES[party]['yaml'], aspects_defs=aspects)
    return {f.id: f for f in obj.fields}


_PARTY_DB_TEMPLATES = {}


def _prepare_party_db(source, party):
    """建模板库：主对象 + 税务分类；其余 FK 目标建桩表。

    SQLite 允许建表时引用不存在表，但 INSERT 准备阶段会报
    `no such table: main.payment_terms` ⇒ 落库测试先补桩。
    """
    from meta.core.schema_generator import sync_schema_from_meta
    from meta.core.yaml_loader import load_yaml_file, parse_aspects_yaml

    aspects = parse_aspects_yaml(_SCHEMA_DIR)
    obj = load_yaml_file(PARTIES[party]['yaml'], aspects_defs=aspects)
    tax = load_yaml_file(os.path.join(_SCHEMA_DIR, 'tax_classification.yaml'),
                         aspects_defs=aspects)
    sync_schema_from_meta(source, [obj, tax])
    # 除已真实加载的 tax_classification 外，其余关系目标建桩表
    for rel in (_party(party).get('relations') or []):
        target = rel.get('target')
        if target == 'tax_classification':
            continue
        source.execute(f'CREATE TABLE IF NOT EXISTS {target}s (id INTEGER PRIMARY KEY)')


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield


@pytest.fixture(scope='module', autouse=True)
def _party_db_templates(tmp_path_factory):
    """两套落库 schema 只建一次（模板），用例按需复制，避免重复 DDL。"""
    from meta.tests.shared.db_schema import build_sqlite_template

    for party in _PARTIES:
        _PARTY_DB_TEMPLATES[party] = build_sqlite_template(
            tmp_path_factory, 'party_account_{0}_tpl'.format(party),
            lambda source, p=party: _prepare_party_db(source, p))
    try:
        yield
    finally:
        _PARTY_DB_TEMPLATES.clear()


def _make_ds(tmp_path, filename, party):
    """复制模板库到 tmp_path（每个用例仍是独立库）。"""
    from meta.tests.shared.db_schema import copy_sqlite_template

    return copy_sqlite_template(_PARTY_DB_TEMPLATES[party], tmp_path / filename)


# ────────────────────────────────────────
# ① 结构
# ────────────────────────────────────────
@pytest.mark.parametrize('party', _PARTIES)
class TestStructure:
    def test_object_identity(self, party):
        s = PARTIES[party]
        d = _party(party)
        assert d['id'] == s['schema_id']
        assert d['name'] == s['display_name']
        assert d['table_name'] == s['table']
        assert d['aspects'] == ['audit_aspect']

    def test_display_name_field_exists(self, party):
        """display_name_field 指向的字段必须真实存在"""
        assert _party(party)['display_name_field'] == 'name'
        assert 'name' in _field_ids(party)

    def test_field_set_is_exactly_declared_business_fields(self, party):
        """业务字段集必须与声明的显式字段严格一致（不得静默增删）"""
        assert _field_ids(party) == PARTIES[party]['explicit_fields']

    def test_id_field(self, party):
        f = _fields(party)['id']
        assert f['type'] == 'integer'
        assert f['required'] is True
        assert f['unique'] is True

    def test_relation_id_required_unique(self, party):
        """1:1 锚 —— required + unique"""
        f = _fields(party)['relation_id']
        assert f['type'] == 'integer'
        assert f['required'] is True
        assert f['unique'] is True
        assert f['db_column'] == 'relation_id'

    def test_name_required(self, party):
        f = _fields(party)['name']
        assert f['type'] == 'string'
        assert f['required'] is True
        max_length = PARTIES[party]['name_max_length']
        if max_length is not None:
            assert f['max_length'] == max_length

    def test_type_field_removed(self, party):
        """[删除回归锁 2026-10-23] customer_type / vendor_type 已删，不得复活。

        删除依据：与 party_relation.internal_mark 同值域重复（后者为系统派生，正源）、
        零消费者、对标失败（Oracle 是派生结果 / SAP 是配置驱动，我们只拿到壳）、
        且是零消费的必填项。内外展示统一取 internal_mark。
        """
        type_field = PARTIES[party]['type_field']
        assert type_field not in _fields(party)
        assert type_field not in _list_fields(party)
        assert type_field not in _form_field_ids(party)
        assert type_field not in _detail_field_ids(party)

    def test_description_nullable_text(self, party):
        f = _fields(party)['description']
        assert f['type'] == 'text'
        assert f['nullable'] is True

    def test_created_at_is_audit_aspect(self, party):
        f = _fields(party)['created_at']
        assert f['type'] == 'datetime'
        assert f['semantics']['audit_field'] is True


# ────────────────────────────────────────
# ② relation_id 唯一约束
# ────────────────────────────────────────
@pytest.mark.parametrize('party', _PARTIES)
class TestRelationUniqueEnforced:
    def test_schema_declares_unique(self, party):
        """声明层：字段级 unique"""
        assert _fields(party)['relation_id']['unique'] is True

    def test_named_unique_index_exists(self, party):
        """命名唯一索引（双落惯例）"""
        name = PARTIES[party]['unique_index']
        idx = _party(party).get('indexes') or []
        hits = [i for i in idx if i.get('name') == name]
        assert len(hits) == 1, f'缺命名唯一索引 {name}'
        assert hits[0]['unique'] is True
        assert hits[0]['fields'] == ['relation_id']

    def test_unique_enforced_at_db_level(self, party, tmp_path):
        """落库后重复 relation_id 必须被拒（真 DDL 层面，非仅声明）"""
        ds = _make_ds(tmp_path, f'{party}_unique.db', party)
        table = PARTIES[party]['table']
        ds.insert(table, {'relation_id': 1, 'name': 'A'})
        with pytest.raises(Exception):
            ds.insert(table, {'relation_id': 1, 'name': 'B'})

    def test_different_relation_id_allowed(self, party, tmp_path):
        """不同 relation_id 可并存（1:1 不等于全局唯一单行）"""
        ds = _make_ds(tmp_path, f'{party}_multi.db', party)
        table = PARTIES[party]['table']
        for rid in (1, 2, 3):
            ds.insert(table, {'relation_id': rid, 'name': f'P{rid}'})
        rows = ds.query(f'SELECT relation_id FROM {table}')
        assert len(rows) == 3

# ────────────────────────────────────────
# ③ 动作码
# ────────────────────────────────────────
@pytest.mark.parametrize('party', _PARTIES)
class TestActionCodes:
    def test_five_explicit_actions(self, party):
        actions = _party(party).get('actions') or []
        assert len(actions) == 5, f'应为 5 个显式动作，实际 {len(actions)}'

    def test_action_ids(self, party):
        sid = PARTIES[party]['schema_id']
        ids = {a['id'] for a in (_party(party).get('actions') or [])}
        assert ids == {
            f'{sid}_create', f'{sid}_read',
            f'{sid}_update', f'{sid}_delete',
            f'{sid}_list',
        }

    def test_action_types(self, party):
        sid = PARTIES[party]['schema_id']
        types = {a['id']: a['type'] for a in (_party(party).get('actions') or [])}
        assert types[f'{sid}_create'] == 'create'
        assert types[f'{sid}_read'] == 'read'
        assert types[f'{sid}_update'] == 'update'
        assert types[f'{sid}_delete'] == 'delete'
        assert types[f'{sid}_list'] == 'list'

    def test_action_paths(self, party):
        sid = PARTIES[party]['schema_id']
        api_base = PARTIES[party]['api_base']
        by_id = {a['id']: a for a in (_party(party).get('actions') or [])}
        assert by_id[f'{sid}_create']['path'] == api_base
        assert by_id[f'{sid}_list']['path'] == api_base
        for rid in (f'{sid}_read', f'{sid}_update', f'{sid}_delete'):
            assert by_id[rid]['path'] == f'{api_base}/{{id}}'

    def test_skip_auto_menu(self, party):
        """角色层档案不自动挂菜单（照 person_profile 先例）"""
        assert _ui(party)['skip_auto_menu'] is True

    def test_import_export_auto_crud_disabled(self, party):
        assert _party(party)['import_export']['auto_crud'] is False


# ────────────────────────────────────────
# 3b. [分区落点 2026-10-22] 不作独立菜单, ui_view_config 齐备（客户侧）
# ────────────────────────────────────────
class TestCustomerNoStandaloneMenuButConfigComplete:
    """档案从独立菜单收进 party_relation 详情页分区（方案 A）

    背景：2026-10-11 曾按用户拍板开过独立菜单 customer-account-management，
    2026-10-22 按方案 A 下架 —— 档案挂 party_relation 之上 1:1，是关系侧属性
    而非与 party 并列的主体实体（party_relation 自己已于 2026-10-17 同款下架）。

    但下架菜单不等于可以没有 UI 配置：本次同时补齐 list/form/detail，
    修掉两处真实缺陷：
      ① 裸 ID 列 —— 此前只写 skip_auto_menu，未声明 list.columns ⇒ /ui-config
         走 config_builder 兜底推导（按 ui.visible 收全部字段），把技术主键 id、
         created_at、审计字段全渲染成列，用户看到的就是一列裸 id。
      ② 编辑态空白 —— DetailPage 编辑态走 form.sections，此前既无 form 也无
         detail ⇒ 新建/编辑抽屉零字段。
    """

    def test_not_in_init_menu_declarations(self):
        """init_menu_permissions.py 不得再声明该独立菜单"""
        init_path = os.path.join(_META_DIR, 'scripts', 'init_menu_permissions.py')
        with open(init_path, 'r', encoding='utf-8') as f:
            src = f.read()
        assert "'menu_code': 'customer-account-management'" not in src
        assert '/customer-account' not in src

    def test_list_columns_declared(self):
        assert _list_fields('customer') == ['name', 'description', 'created_at']

    def test_list_columns_exclude_technical_id(self):
        """裸 ID 缺陷的回归锁：技术主键不得进列集合"""
        assert 'id' not in _list_fields('customer')

    def test_list_columns_exclude_relation_id(self):
        """relation_id 恒等于父 id（1:1 明细面）⇒ 冗余列，不进列集合"""
        assert 'relation_id' not in _list_fields('customer')

    def test_form_sections_declared(self):
        """编辑态空白缺陷的回归锁：form.sections 必须存在且含 name"""
        assert 'name' in _form_field_ids('customer')

    def test_form_excludes_relation_id(self):
        """relation_id 由分区入口预绑，用户无从选择 ⇒ 不进表单"""
        assert 'relation_id' not in _form_field_ids('customer')

    def test_detail_facets_declared(self):
        """只读态走 detail.facets（此前两态皆无 ⇒ 抽屉空）"""
        assert 'name' in _detail_field_ids('customer')

    def test_create_action_permission_is_two_segment(self):
        """权限码取 permissions 表实际值（双段式 {bo}:{bo}_{action}）"""
        actions = _raw()['ui_view_config']['list']['actions']
        create = next(a for a in actions if a['id'] == 'create')
        assert create['permission'] == 'customer_account:create'


# ────────────────────────────────────────
# ④ 删除保护
# ────────────────────────────────────────
@pytest.mark.parametrize('party', _PARTIES)
class TestDeletionPolicy:
    def test_restrict_mode(self, party):
        dp = _party(party)['deletion_policy']
        assert dp['mode'] == 'restrict'

    def test_restrict_on_declared(self, party):
        """restrict_on 结构保留；条目集合必须与真实入向引用一致

        客户侧：波次 0 起被销售订单三处引用（售达/收票/付款）
                + 销售区域域 territory_account_assignments。
        供应商侧：当前零引用方（S19）⇒ 空但字段必须存在。
        """
        dp = _party(party)['deletion_policy']
        assert 'restrict_on' in dp
        pairs = {(r['table'], r['foreign_key']) for r in dp['restrict_on']}
        assert pairs == PARTIES[party]['restrict_on']


class TestVendorAuditPolicy:
    def test_audit_exclude_only_machinery(self):
        audit = _raw(_VENDOR_YAML_PATH)['audit']
        assert 'exclude' not in audit['create']
        assert set(audit['update']['exclude']) == {'id', 'created_at', 'updated_at'}
        assert set(audit['delete']['exclude']) == {'id', 'created_at', 'updated_at'}


# ────────────────────────────────────────
# ⑨ 索引口径
# ────────────────────────────────────────
@pytest.mark.parametrize('party', _PARTIES)
class TestIndexes:
    def test_only_relation_id_index(self, party):
        """不建二级索引（无查询场景，避免孤例）"""
        idx = _party(party).get('indexes') or []
        assert len(idx) == 1
        assert idx[0]['fields'] == ['relation_id']

    def test_no_secondary_index(self, party):
        names = {i.get('name') for i in (_party(party).get('indexes') or [])}
        assert names == {PARTIES[party]['unique_index']}
        assert not any('type' in (n or '') for n in names)

# ────────────────────────────────────────
# ⑤⑥⑦⑧ 客户侧负向锁定：不该有的字段确实没有
# ────────────────────────────────────────
class TestCustomerNoFinancialFields:
    """D3 锁定：商务条款字段随 D1「会计处置」挂起，本期全不建"""

    FORBIDDEN = {
        'credit_rating', 'risk_code', 'credit_limit', 'credit_checking',
        'tolerance', 'standard_terms', 'override_terms', 'payment_terms',
        'discount_terms', 'discount_grace_days', 'payment_grace_days',
        'interest_charges', 'interest_period_days', 'interest_rate',
        'dunning_letters', 'dunning_cycle', 'send_statements',
        'statement_cycle_id', 'percent_collectable', 'autocash_hierarchy_id',
        'account_status', 'profile_class_id', 'credit_balance_statements',
        'credit_hold', 'collector_id', 'tax_printing_option',
    }

    def test_no_credit_or_terms_fields(self):
        fids = _field_ids('customer')
        assert not (fids & self.FORBIDDEN), (
            f'不得含财务语义字段，实际多出：{fids & self.FORBIDDEN}')

    def test_no_amount_fields(self):
        """信用额度等金额须独立表（Oracle HZ_CUST_PROFILE_AMTS_F）⇒ 本对象不得有"""
        fids = _field_ids('customer')
        for bad in ('credit_limit', 'overall_credit_limit', 'trx_credit_limit',
                    'min_dunning_amount', 'max_interest_charge'):
            assert bad not in fids


class TestCustomerNoEffectiveDates:
    """D2 锁定：不建生效期（平台零对象有该机制 ⇒ TBD-14）"""

    def test_no_effective_date_fields(self):
        fids = _field_ids('customer')
        for bad in ('effective_start_date', 'effective_end_date',
                    'effective_from', 'effective_to', 'valid_from', 'valid_to',
                    'start_date', 'end_date'):
            assert bad not in fids, f'不得含生效期字段：{bad}'

    def test_no_profile_class_reference(self):
        """Oracle PROFILE_CLASS_ID（可配置默认值来源）本期不做"""
        assert 'profile_class_id' not in _field_ids('customer')


class TestCustomerNoStatusField:
    """D4 锁定：不建 status（与 party_relation.internal_mark 重叠 + 无生效期则启停无意义）"""

    def test_no_status_field(self):
        assert 'status' not in _field_ids('customer')

    def test_no_lifecycle_rules(self):
        """不建 activate / deactivate 生命周期规则（无 status 可驱动）"""
        assert not (_raw().get('rules') or []), '不该有状态转换规则'


class TestCustomerNoSiteUseFields:
    """D3 锁定：不建用途（site_use）字段 —— 四家一致判定为交易域"""

    def test_no_site_use_fields(self):
        fids = _field_ids('customer')
        for bad in ('site_use_id', 'cust_acct_site_id', 'site_id',
                    'account_site_id', 'usage', 'usage_type', 'purpose'):
            assert bad not in fids, f'不得含用途/site_use 字段：{bad}'

    def test_no_bill_ship_sold_flags(self):
        """SAP VBPA / PeopleSoft 三张选择页的用途角色，本期不做"""
        fids = _field_ids('customer')
        for bad in ('bill_to_flag', 'ship_to_flag', 'sold_to_flag',
                    'primary_flag', 'bill_to_party_id', 'ship_to_party_id'):
            assert bad not in fids

    def test_no_le_org_id_field(self):
        """法人粒度由 party_relation.le_org_id 承载，档案不重复落列"""
        assert 'le_org_id' not in _field_ids('customer')

    def test_only_tax_payment_term_and_rate_table_relations(self):
        """波次 0 新增两条引用关系（税务分类 / 默认付款条件）；
        价目表账户默认（17786842）追加 rate_table 一条。

        本对象仍不建用途类（site_use）声明式关系。
        """
        rels = _raw().get('relations') or []
        assert {r['id'] for r in rels} == {
            'customer_account_to_tax_classification',
            'customer_account_to_payment_term',
            'customer_account_to_rate_table',
            'customer_account_to_party_relation',
        }
        for bad in ('site_use', 'bill_to', 'ship_to', 'sold_to'):
            assert not any(bad in r['id'] for r in rels), bad


# ────────────────────────────────────────
# ⑩ 客户侧命名裁定留痕
# ────────────────────────────────────────
class TestCustomerNamingDecision:
    def test_named_customer_account_not_profile(self):
        """命名裁定（PM 2026-10-06）：取 customer_account，避 ProfileConfig 撞车"""
        d = _raw()
        assert d['id'] == 'customer_account'
        assert d['table_name'] == 'customer_accounts'
        # 表名不得是 customer_profiles（那是 v1.0 被否决的方案）
        assert 'profile' not in d['table_name']

    def test_no_profile_config_collision(self):
        """不得引入 customer_profile（与平台 ProfileConfig 权限档案概念撞车）"""
        fids = _field_ids('customer')
        assert 'profile_id' not in fids
        assert 'profile' not in fids

    def test_audit_no_pii_exclude_needed(self):
        """商务参照数据非 PII ⇒ audit 三模式不设 exclude（照 currency 口径）"""
        audit = _raw()['audit']
        assert 'exclude' not in audit['create']
        # update / delete 只排除 id + 时间戳
        assert set(audit['update']['exclude']) == {'id', 'created_at', 'updated_at'}

    def test_supplier_side_not_built(self):
        """供应商侧留第二步（PM 拍板）⇒ 不得出现 vendor 字段"""
        fids = _field_ids('customer')
        for bad in ('vendor_id', 'vendor_relation_id', 'supplier_id'):
            assert bad not in fids

    def test_directory_registration_no_side_effects(self):
        """目录级加载：显式 9 字段 + audit_aspect 展开净增 3 字段

        实测（v1.2 纠错）：audit_aspect 展开 4 个字段 ——
          updated_at (VIRTUAL，不落列) · created_by · updated_by · created_at
        其中 created_at 与本对象显式声明的同 id ⇒ 去重后净增 3 个 ⇒ 9 + 3 = 12。
        （aspect 字段清单见 aspects.yaml: audit_aspect.fields 共 5 项，
          本对象显式声明 created_at 覆盖其中 1 项）
        """
        from meta.core.yaml_loader import FieldStorage, load_yaml_file, parse_aspects_yaml
        aspects = parse_aspects_yaml(_SCHEMA_DIR)
        obj = load_yaml_file(_CUSTOMER_YAML_PATH, aspects_defs=aspects)
        assert obj is not None
        loaded = {f.id for f in obj.fields}
        assert {
            'id', 'relation_id', 'name', 'description',
            'created_at', 'tax_classification_id',
            'default_payment_term_id', 'default_incoterm_code',
        } <= loaded, f'显式字段缺失：{loaded}'

        by_id = {f.id: f for f in obj.fields}
        # aspect 展开的 updated_at 是 virtual —— INSERT 不得写它（region 教训）
        assert by_id['updated_at'].storage == FieldStorage.VIRTUAL, (
            'updated_at 应为 virtual（不落物理列）')
        # aspect 展开的 actor 字段
        assert 'created_by' in loaded and 'updated_by' in loaded, (
            f'audit_aspect 应展开 created_by / updated_by，实际：{loaded}')
        # 总数 = 9 显式 + 3 净增
        assert len(obj.fields) == 12, f'实际展开 {len(obj.fields)} 个字段'

    def test_updated_at_not_writable(self, tmp_path):
        """updated_at 为 virtual ⇒ INSERT 不得写该列（region / person_profile 同教训）"""
        ds = _make_ds(tmp_path, 'customer_va.db', 'customer')

        raw = ds.get_table_columns('customer_accounts')
        # 实现返回 Dict[str, Dict]；若被包装成别的形态则退回直接查 PRAGMA
        cols = set(raw.keys()) if isinstance(raw, dict) else {str(c) for c in raw}
        assert 'updated_at' not in cols, (
            f'updated_at 为 virtual，不应落物理列；实际列：{sorted(cols)}')
        assert 'created_at' in cols, 'created_at 应落物理列'
        assert 'relation_id' in cols and 'name' in cols

        # 实际写入：不得写 updated_at
        ds.insert('customer_accounts', {'relation_id': 1, 'name': 'X'})
        rows = ds.query('SELECT created_at FROM customer_accounts')
        assert rows, 'INSERT 应成功且 created_at 自动填充'

# ────────────────────────────────────────
# 供应商侧：权限域隔离
# ────────────────────────────────────────
class TestVendorPermissions:
    def test_permissions_isolated_from_customer(self):
        """权限码与客户侧完全隔离（独立权限域，D-V1 核心）"""
        perms = {a['permission'] for a in (_raw(_VENDOR_YAML_PATH).get('actions') or [])}
        assert all(p.startswith('vendor_account:') for p in perms)
        assert not any(p.startswith('customer_account:') for p in perms)


# ────────────────────────────────────────
# ⑤ 与 customer_account 的对称性（供应商侧核心）
# ────────────────────────────────────────
class TestSymmetryWithCustomerAccount:
    """供应商侧与客户侧「核心字段严格对称 + 差异点显式锁定」

    核心字段（id/relation_id/name/description/tax_classification_id/
    default_payment_term_id/created_at 及 audit_aspect 展开）两侧一致。
    差异点必须显式断言，防止静默漂移：
      - 客户侧独有：default_incoterm_code / default_rate_table_id
      - 供应商侧独有：外部用工（supplier_type / performance_score /
        default_outsourcing_location_id）+ 发票匹配覆盖（invoice_match_mode /
        invoice_price_tolerance_override / invoice_qty_tolerance_override）
    """

    _VENDOR_ONLY_FIELDS = {
        'supplier_type', 'performance_score', 'default_outsourcing_location_id',
        'invoice_match_mode', 'invoice_price_tolerance_override',
        'invoice_qty_tolerance_override',
    }
    _CUSTOMER_ONLY_FIELDS = {'default_incoterm_code', 'default_rate_table_id'}

    def test_field_id_mapping(self):
        """核心字段对称，两侧独有字段集必须与锁定集合一致"""
        v = {fid.replace('vendor_', '') for fid in _field_ids('vendor')}
        c = {fid.replace('customer_', '')
             for fid in {f['id'] for f in (_raw(_CUSTOMER_YAML_PATH).get('fields') or [])}}
        # 客户核心字段（去掉客户侧独有）必须全部仍在供应商侧
        assert (c - self._CUSTOMER_ONLY_FIELDS) <= v, \
            f'客户核心字段在供应商侧缺失：{(c - self._CUSTOMER_ONLY_FIELDS) - v}'
        assert v - c == self._VENDOR_ONLY_FIELDS, \
            f'供应商侧独有字段意外变化：{v - c}'
        assert c - v == self._CUSTOMER_ONLY_FIELDS, \
            f'客户侧独有字段意外变化：{c - v}'

    def test_field_count_explicit(self):
        """显式字段数：供应商 13（7 基础 + 3 外部用工 + 3 发票匹配）；
        客户 9（6 + 3 商务默认）"""
        vc = _raw(_CUSTOMER_YAML_PATH)
        assert len(_raw(_VENDOR_YAML_PATH)['fields']) == 13
        assert len(vc['fields']) == 9

    def test_same_index_count_and_uniqueness(self):
        vc = _raw(_CUSTOMER_YAML_PATH)
        vi = _raw(_VENDOR_YAML_PATH)['indexes']
        ci = vc['indexes']
        assert len(vi) == len(ci) == 1
        assert vi[0]['fields'] == ci[0]['fields'] == ['relation_id']
        assert vi[0]['unique'] is True and ci[0]['unique'] is True

    def test_deletion_policy_shape(self):
        v = _raw(_VENDOR_YAML_PATH)['deletion_policy']
        c = _raw(_CUSTOMER_YAML_PATH)['deletion_policy']
        assert v['mode'] == c['mode'] == 'restrict'
        # 供应商档案当前零引用方（S19：restrict_on 留空但结构保留）
        assert v['restrict_on'] == []
        # 客户侧已有 4 条入向引用（销售订单 3 角色 + 客户区域分配）
        assert len(c['restrict_on']) == 4

    def test_same_action_shape(self):
        va = {a['type'] for a in (_raw(_VENDOR_YAML_PATH).get('actions') or [])}
        ca = {a['type'] for a in
              (_raw(_CUSTOMER_YAML_PATH).get('actions') or [])}
        assert va == ca
        assert len(va) == 5

    def test_both_skip_auto_menu(self):
        assert _raw(_VENDOR_YAML_PATH)['ui_view_config']['skip_auto_menu'] is True
        assert _raw(_CUSTOMER_YAML_PATH)['ui_view_config']['skip_auto_menu'] is True

    def test_same_ui_view_config_shape(self):
        """[分区落点 2026-10-22] 两侧 UI 核心配置对称；客户侧多 child_sections（组织级差异）"""
        v = _raw(_VENDOR_YAML_PATH)['ui_view_config']
        c = _raw(_CUSTOMER_YAML_PATH)['ui_view_config']
        assert set(v) == {'skip_auto_menu', 'list', 'form', 'detail'}
        assert set(c) == {'skip_auto_menu', 'list', 'form', 'detail',
                          'child_sections'}
        # 列集合对称：供应侧对客户侧做前缀替换后比对（两侧同为name/description/created_at）
        assert [x['field'].replace('vendor_', 'customer_')
                for x in v['list']['columns']] == \
            [x['field'] for x in c['list']['columns']]

    def test_list_columns_exclude_technical_id_and_relation_id(self):
        """裸 ID 缺陷 + relation_id 冗余列的回归锁（两侧同时）"""
        for path in (_VENDOR_YAML_PATH, _CUSTOMER_YAML_PATH):
            fields = [x['field']
                      for x in _raw(path)['ui_view_config']['list']['columns']]
            assert 'id' not in fields, path
            assert 'relation_id' not in fields, path

    def test_form_and_detail_declared_both_sides(self):
        """编辑态空白缺陷的回归锁（两侧同时）"""
        for path in (_VENDOR_YAML_PATH, _CUSTOMER_YAML_PATH):
            cfg = _raw(path)['ui_view_config']
            form_ids = [fid for s in cfg['form']['sections']
                        for c in (s.get('columns') or [])
                        for fid in c.get('fields', [])]
            detail_ids = [fid for fc in cfg['detail']['facets']
                          for fid in fc.get('fields', [])]
            assert 'name' in form_ids, path
            assert 'name' in detail_ids, path
            assert 'relation_id' not in form_ids, path

    def test_neither_side_in_init_menu_declarations(self):
        """两条独立菜单均已从 init_menu_permissions.py 移除"""
        init_path = os.path.join(_META_DIR, 'scripts', 'init_menu_permissions.py')
        with open(init_path, 'r', encoding='utf-8') as f:
            src = f.read()
        assert "'menu_code': 'vendor-account-management'" not in src
        assert "'menu_code': 'customer-account-management'" not in src

    def test_customer_side_has_no_vendor_fields(self):
        """反向锁定：客户侧不得被本次改动污染"""
        cf = {f['id'] for f in (_raw(_CUSTOMER_YAML_PATH).get('fields') or [])}
        for bad in ('vendor_id', 'vendor_relation_id', 'supplier_id'):
            assert bad not in cf

    def test_loaded_field_count(self):
        """目录级加载：显式字段 + audit_aspect 展开净增 3
        供应商 13 + 3 = 16；客户 9 + 3 = 12
        （[2026-10-23] 删 customer_type / vendor_type 后各减 1）"""
        from meta.core.yaml_loader import load_yaml_file, parse_aspects_yaml
        aspects = parse_aspects_yaml(_SCHEMA_DIR)
        vo = load_yaml_file(_VENDOR_YAML_PATH, aspects_defs=aspects)
        co = load_yaml_file(_CUSTOMER_YAML_PATH, aspects_defs=aspects)
        assert len(vo.fields) == 16
        assert len(co.fields) == 12


# ────────────────────────────────────────
# ⑥⑦ 供应商侧负向：采购/财务字段不得越界
# ────────────────────────────────────────
class TestNoProcurementFinancialFields:
    """SAP LFM1 / LFB1 / LFBK + Oracle POZ 的采购与财务字段本期全不做"""

    SAP_LFM1_FIELDS = {
        'waers', 'ekorg', 'ekgrp', 'lfabc', 'sperm', 'loevm', 'verkf',
        'incoterms', 'lgpro', 'gr_we', 'rekl', 'zterm', 'wafs', 'nettx',
    }

    ORACLE_POZ_FIELDS = {
        'terms_id', 'tolerance_id', 'services_tolerance_id', 'retainage_rate',
        'bank_charge_bearer', 'pay_site_flag', 'purchasing_site_flag',
        'primary_pay_site_flag', 'rfq_only_site_flag', 'pcard_site_flag',
        'exempt_cert_flag', 'pay_on_code', 'match_option', 'allow_unordered_receipts_flag',
        'allow_substitute_receipts_flag', 'country_of_origin_code',
    }

    FIN_FIELDS = {
        'bank_account', 'bank_name', 'iban', 'swift', 'payment_terms',
        'cash_discount_terms', 'reconciliation_account', 'posted_payment_block',
        'withholding_tax', 'gst_number', 'tax_number', 'pan_number',
    }

    def test_no_sap_lfm1_fields(self):
        fids = {f.lower() for f in _field_ids('vendor')}
        assert not (fids & self.SAP_LFM1_FIELDS)

    def test_no_oracle_poz_fields(self):
        fids = {f.lower() for f in _field_ids('vendor')}
        assert not (fids & self.ORACLE_POZ_FIELDS)

    def test_no_financial_fields(self):
        fids = {f.lower() for f in _field_ids('vendor')}
        assert not (fids & self.FIN_FIELDS)

    def test_no_purchasing_org_grouping_axis(self):
        """SAP LFM1.EKORG(采购组织) / EKGRP(采购组) / KFKOR(采购组织范围) 不做"""
        fids = _field_ids('vendor')
        for bad in ('ekorg', 'ekgrp', 'purchasing_org', 'purchasing_group',
                    'bu_id', 'procurement_bu'):
            assert bad not in fids

    def test_no_po_currency_field(self):
        """SAP LFM1.WAERS（采购订单币种）不做 —— 需币种+汇率前置（TBD-1）"""
        assert 'currency' not in _field_ids('vendor')
        assert 'order_currency' not in _field_ids('vendor')
        assert 'waers' not in _field_ids('vendor')

    def test_no_bank_fields(self):
        """SAP LFBK 银行数据独立表 —— 本期不做"""
        fids = _field_ids('vendor')
        for bad in ('bank_details', 'bank_account', 'bank_name', 'iban', 'swift_code'):
            assert bad not in fids

    def test_no_retainage_or_tolerance(self):
        """Oracle RETAINAGE_RATE / TOLERANCE_ID 不做"""
        fids = _field_ids('vendor')
        for bad in ('retainage_rate', 'tolerance_id', 'services_tolerance_id'):
            assert bad not in fids


class TestNoSiteLevelFields:
    """Oracle supplier_site 粒度 = VENDOR_ID + PARTY_SITE_ID + PRC_BU_ID ⇒ 本期不做 site 级"""

    def test_no_site_id_fields(self):
        fids = _field_ids('vendor')
        for bad in ('party_site_id', 'site_id', 'vendor_site_id',
                    'site_use_id', 'vendor_site_code', 'prc_bu_id'):
            assert bad not in fids

    def test_no_site_purpose_flags(self):
        """Oracle site purposes = Purchasing / Pay / Procurement Card / Primary Pay / Sourcing Only"""
        fids = _field_ids('vendor')
        for bad in ('purchasing_site_flag', 'pay_site_flag',
                    'primary_pay_site_flag', 'rfq_only_site_flag', 'pcard_site_flag'):
            assert bad not in fids

    def test_no_site_assignments(self):
        """Oracle site assignments（client BU 分配）不做"""
        assert 'site_assignments' not in _field_ids('vendor')
        assert 'client_bu_id' not in _field_ids('vendor')

    def test_only_tax_and_outsourcing_location_relations(self):
        """[税务分类挂点 + 委外地点] 供应商仅两条引用关系；不做 site 级/商务默认关联"""
        rels = _raw(_VENDOR_YAML_PATH).get('relations') or []
        assert [r['id'] for r in rels] == [
            'vendor_account_to_tax_classification',
            'vendor_account_to_default_outsourcing_location',
            'vendor_account_to_party_relation',
        ]
        assert rels[0]['target'] == 'tax_classification'
        assert rels[0]['source_field'] == 'tax_classification_id'
        assert rels[1]['target'] == 'location'
        assert rels[1]['source_field'] == 'default_outsourcing_location_id'
        assert rels[2]['target'] == 'party_relation'
        assert rels[2]['source_field'] == 'relation_id'
        assert rels[2]['enforcement'] == 'application'

    def test_no_le_org_id_field(self):
        """法人粒度由 party_relation.le_org_id 承载，不重复落列"""
        assert 'le_org_id' not in _field_ids('vendor')


class TestNoEffectiveDatesAndStatus:
    def test_no_effective_date_fields(self):
        fids = _field_ids('vendor')
        for bad in ('effective_start_date', 'effective_end_date',
                    'effective_sequence', 'effective_from', 'effective_to',
                    'valid_from', 'valid_to', 'inactive_date'):
            assert bad not in fids, f'不得含生效期字段：{bad}'

    def test_no_status_field(self):
        assert 'status' not in _field_ids('vendor')

    def test_no_lifecycle_rules(self):
        assert not (_raw(_VENDOR_YAML_PATH).get('rules') or [])

    def test_no_qualification_fields(self):
        """Oracle site 有 Qualifications 页（资质评估）—— 不做"""
        fids = _field_ids('vendor')
        for bad in ('qualification', 'qualifications', 'assessment_id'):
            assert bad not in fids


# ────────────────────────────────────────
# ⑩ 供应商侧前置依赖 + 加载
# ────────────────────────────────────────
class TestPrerequisites:
    def test_party_relation_role_has_vendor(self):
        """前置：party_relation.role 值域必须已含 vendor（否则本对象锚点无意义）"""
        rel = _raw(_RELATION_YAML_PATH)
        role = {f['id']: f for f in (rel.get('fields') or [])}['role']
        assert 'vendor' in {e['value'] for e in role['enum_values']}

    def test_party_relation_unique_key_includes_le_org_id(self):
        """前置：relation 唯一键含 le_org_id ⇒ 一法人一 relation ⇒ 一法人一档案"""
        rel = _raw(_RELATION_YAML_PATH)
        rel_ids = {f['id'] for f in (rel.get('fields') or [])}
        assert 'le_org_id' in rel_ids

    def test_loaded_updated_at_is_virtual(self):
        """audit_aspect 展开的 updated_at 为 VIRTUAL（不落物理列）"""
        loaded = _load_loaded_fields('vendor')
        assert 'updated_at' in loaded
        assert str(loaded['updated_at'].storage).endswith('VIRTUAL')

    def test_loaded_has_no_site_fields(self):
        """加载后（aspect 展开完）仍无 site 级字段"""
        loaded = set(_load_loaded_fields('vendor').keys())
        for bad in ('party_site_id', 'vendor_site_id', 'prc_bu_id'):
            assert bad not in loaded

    def test_insert_works_and_created_at_autofill(self, tmp_path):
        ds = _make_ds(tmp_path, 'vendor_ins.db', 'vendor')

        raw = ds.get_table_columns('vendor_accounts')
        cols = set(raw.keys()) if isinstance(raw, dict) else {str(c) for c in raw}
        assert 'updated_at' not in cols, 'updated_at 为 virtual，不应落列'
        assert 'created_at' in cols

        ds.insert('vendor_accounts', {
            'relation_id': 1, 'name': '供应商甲',
        })
        rows = ds.query('SELECT relation_id, name, created_at FROM vendor_accounts')
        assert len(rows) == 1