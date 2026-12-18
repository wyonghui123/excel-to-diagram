# -*- coding: utf-8 -*-
"""[P0-2] BO 种子完备性自检（L0：纯判定逻辑）

spec-platform-metadata-completeness-2026-11-17 §4.5。

本文件只验证「判定逻辑」：用内存库按需造表/造种子，不依赖真实平台库。
「现有 3 个合同/订单对象在迁移库里 ERROR=0」由
meta/tests/integration/test_schema_migration_drift.py 断言（那里的库是真跑过
全量迁移的）。

ALLOW_RAW_SQL: 本文件是结构定义型测试，需要自建最小表结构来构造缺失场景。
"""
import pytest
from meta.tests import test_db_support as _tds
from meta.tests.test_db_support import _AdapterCompatConnection
import tempfile
from pathlib import Path

def _p2_mem_conn():
    return _AdapterCompatConnection(
        _tds.make_ds(Path(tempfile.mkdtemp(prefix='p2_')), 'mem.db'))

pytestmark = pytest.mark.unit

from meta.core import bo_completeness as bc

_DDL = (
    'CREATE TABLE type_definitions (id INTEGER PRIMARY KEY, scope_bo TEXT, '
    'level TEXT, code TEXT, status TEXT, number_sequence_id INTEGER, '
    'default_type_id INTEGER)',
    'CREATE TABLE number_sequences (id INTEGER PRIMARY KEY, code TEXT, status TEXT)',
    'CREATE TABLE permissions (code TEXT PRIMARY KEY)',
    'CREATE TABLE control_parameter_defs (code TEXT PRIMARY KEY, status TEXT)',
    'CREATE TABLE approval_policies (code TEXT PRIMARY KEY, status TEXT)',
    'CREATE TABLE doc_flow_rule (rule_id TEXT, source_bo TEXT, pool TEXT, '
    'status TEXT)',
)


@pytest.fixture()
def conn():
    connection = _p2_mem_conn()
    for ddl in _DDL:
        connection.execute(ddl)
    yield connection
    connection.close()


def _seed_purchase_contract(conn):
    conn.execute("INSERT INTO number_sequences (id, code, status) "
                 "VALUES (1, 'PC', 'active')")
    conn.execute("INSERT INTO type_definitions (id, scope_bo, level, code, status, "
                 "number_sequence_id, default_type_id) "
                 "VALUES (10, 'purchase_contract', 'header', 'PC', 'active', 1, 20)")
    conn.execute("INSERT INTO type_definitions (id, scope_bo, level, code, status) "
                 "VALUES (20, 'purchase_contract', 'line', 'PCL_STD', 'active')")
    conn.execute("INSERT INTO type_definitions (id, scope_bo, level, code, status) "
                 "VALUES (21, 'purchase_contract', 'line', 'PCL_SVC', 'active')")
    for code in ('purchase_contract:approve', 'purchase_contract:reject'):
        conn.execute('INSERT INTO permissions (code) VALUES (?)', (code,))
    for code in ('pc_approval_threshold', 'pc_over_release_mode'):
        conn.execute("INSERT INTO control_parameter_defs (code, status) "
                     "VALUES (?, 'active')", (code,))
    conn.execute("INSERT INTO approval_policies (code, status) "
                 "VALUES ('PC_APPROVAL_DEFAULT', 'active')")
    conn.execute("INSERT INTO doc_flow_rule (rule_id, source_bo, pool, status) "
                 "VALUES ('purchase_contract_line_release', "
                 "'purchase_contract_line', 'purchase_contract', 'active')")
    conn.commit()


def _seed_from_declaration(conn, bo):
    """按 BO_SEED_REQUIREMENTS 自身造种子，验证声明内部自洽。

    仅用于无 doc_flow 规则的 BO（规则/池需额外信息，见 _seed_purchase_contract）。
    """
    req = bc.BO_SEED_REQUIREMENTS[bo]
    seq_code = req.get('numbering')
    seq_id = None
    if seq_code:
        cur = conn.execute("INSERT INTO number_sequences (code, status) "
                           "VALUES (?, 'active')", (seq_code,))
        seq_id = cur.lastrowid
    ids = {}
    for level, code in req['types']:
        cur = conn.execute(
            "INSERT INTO type_definitions (scope_bo, level, code, status) "
            "VALUES (?, ?, ?, 'active')", (bo, level, code))
        ids[(level, code)] = cur.lastrowid
    first_line = next((ids[(level, code)] for level, code in req['types']
                       if level == 'line'), None)
    for level, code in req['types']:
        if level != 'header':
            continue
        conn.execute('UPDATE type_definitions SET number_sequence_id=?, '
                     'default_type_id=? WHERE id=?',
                     (seq_id, first_line, ids[(level, code)]))
    for code in req['permissions']:
        conn.execute('INSERT INTO permissions (code) VALUES (?)', (code,))
    for code in req.get('control_parameters') or []:
        conn.execute("INSERT INTO control_parameter_defs (code, status) "
                     "VALUES (?, 'active')", (code,))
    if req.get('approval_policy'):
        conn.execute("INSERT INTO approval_policies (code, status) "
                     "VALUES (?, 'active')", (req['approval_policy'],))
    sources = req.get('doc_flow_source_bo') or []
    source_bo = sources[0] if sources else bo + '_line'
    pool = bc.get_pools(source_bo) or source_bo
    if isinstance(pool, (tuple, list)):
        pool = pool[0]
    for rule_id in req.get('doc_flow_rules') or []:
        conn.execute("INSERT INTO doc_flow_rule (rule_id, source_bo, pool, status) "
                     "VALUES (?, ?, ?, 'active')", (rule_id, source_bo, pool))
    conn.commit()


def _errors(issues):
    return [i for i in issues if i.level == bc.ERROR]


def test_healthy_bo_has_no_issues(conn):
    _seed_purchase_contract(conn)
    issues = bc.check('purchase_contract', ds=conn)
    assert issues == [], bc.format_issues(issues)


def test_purchase_order_declaration_is_self_consistent(conn):
    """声明本身的编号/默认行类型必须能自洽（漏改一边会在这里失败）。"""
    _seed_from_declaration(conn, 'purchase_order')
    errors = _errors(bc.check('purchase_order', ds=conn))
    assert not errors, bc.format_issues(errors)


def test_missing_type_is_error(conn):
    _seed_purchase_contract(conn)
    conn.execute("DELETE FROM type_definitions WHERE code='PCL_SVC'")
    conn.commit()

    issues = bc.check('purchase_contract', ds=conn)
    hits = [i for i in _errors(issues) if 'PCL_SVC' in i.item]
    assert hits, bc.format_issues(issues)
    assert 'type_definitions' in hits[0].fix_hint


def test_numbering_not_bound_is_error(conn):
    _seed_purchase_contract(conn)
    conn.execute('UPDATE type_definitions SET number_sequence_id=NULL WHERE id=10')
    conn.commit()

    hits = [i for i in _errors(bc.check('purchase_contract', ds=conn))
            if i.item == 'numbering']
    assert hits and '未挂接' in hits[0].message


def test_default_type_must_be_line(conn):
    _seed_purchase_contract(conn)
    conn.execute('UPDATE type_definitions SET default_type_id=10 WHERE id=10')
    conn.commit()

    hits = [i for i in _errors(bc.check('purchase_contract', ds=conn))
            if i.item == 'default_type']
    assert hits and '不是本 BO 的有效行类型' in hits[0].message


def test_unregistered_pool_is_error(conn):
    _seed_purchase_contract(conn)
    conn.execute("UPDATE doc_flow_rule SET pool='foo' WHERE "
                 "rule_id='purchase_contract_line_release'")
    conn.commit()

    hits = [i for i in _errors(bc.check('purchase_contract', ds=conn))
            if i.item == 'doc_flow.pool']
    assert hits and 'foo' in hits[0].message


def test_missing_control_parameter_is_error(conn):
    _seed_purchase_contract(conn)
    conn.execute("DELETE FROM control_parameter_defs WHERE code='pc_over_release_mode'")
    conn.commit()

    hits = [i for i in _errors(bc.check('purchase_contract', ds=conn))
            if 'pc_over_release_mode' in i.item]
    assert hits


def test_missing_approval_policy_is_warn_only(conn):
    _seed_purchase_contract(conn)
    conn.execute("DELETE FROM approval_policies")
    conn.commit()

    issues = bc.check('purchase_contract', ds=conn)
    assert not _errors(issues), bc.format_issues(issues)
    assert [i for i in issues
            if i.level == bc.WARN and i.item == 'approval_policy.PC_APPROVAL_DEFAULT']


def test_unregistered_bo_with_seeds_warns(conn):
    _seed_purchase_contract(conn)
    conn.execute("INSERT INTO type_definitions (id, scope_bo, level, code, status) "
                 "VALUES (30, 'mystery_bo', 'line', 'X', 'active')")
    conn.commit()

    hits = [i for i in bc.check_all(ds=conn)
            if i.level == bc.WARN and i.bo == 'mystery_bo'
            and i.item == 'registration']
    assert hits


def test_active_exemption_downgrades_to_warn(conn, monkeypatch):
    _seed_purchase_contract(conn)
    conn.execute("DELETE FROM type_definitions WHERE code='PCL_SVC'")
    conn.commit()
    monkeypatch.setitem(
        bc.EXEMPTIONS, 'purchase_contract',
        ('临时豁免', 'pm', '验收期临时豁免', 'PM', '2999-01-01'))

    issues = bc.check('purchase_contract', ds=conn)
    assert not _errors(issues), bc.format_issues(issues)
    assert [i for i in issues if 'PCL_SVC' in i.item and '[豁免]' in i.message]


def test_expired_exemption_keeps_error(conn, monkeypatch):
    _seed_purchase_contract(conn)
    conn.execute("DELETE FROM type_definitions WHERE code='PCL_SVC'")
    conn.commit()
    monkeypatch.setitem(
        bc.EXEMPTIONS, 'purchase_contract',
        ('临时豁免', 'pm', '验收期临时豁免', 'PM', '2000-01-01'))

    issues = bc.check('purchase_contract', ds=conn)
    assert [i for i in issues if i.level == bc.ERROR and 'PCL_SVC' in i.item]
    assert [i for i in issues if i.level == bc.ERROR and i.item == 'exemption']


def test_exemption_without_owner_is_rejected(conn, monkeypatch):
    _seed_purchase_contract(conn)
    monkeypatch.setitem(bc.EXEMPTIONS, 'purchase_contract', ('无主豁免', '', '2999-01-01'))

    hits = [i for i in bc.check('purchase_contract', ds=conn)
            if i.level == bc.ERROR and i.item == 'exemption']
    assert hits and 'owner' in hits[0].message


def test_all_registered_declarations_are_self_consistent(conn):
    """每个已登记 BO 的声明都能在最小种子上自洽（防登记写错）。"""
    for bo in bc.BO_SEED_REQUIREMENTS:
        _seed_from_declaration(conn, bo)
    # org_scope 依赖真实 YAML/表字段，内存库不造表，故此处不覆盖。
    errors = [i for i in _errors(bc.check_all(ds=conn, include_seeds=False))
              if not i.item.startswith('org_scope')]
    assert not errors, bc.format_issues(errors)


def test_numbering_undeclared_warns(conn):
    """numbering 键缺失 → WARN（区分「忘了」与「显式不适用」）。"""
    _seed_purchase_contract(conn)
    req = dict(bc.BO_SEED_REQUIREMENTS['purchase_contract'])
    req.pop('numbering')
    issues = bc._check_numbering(conn, 'purchase_contract', req)
    assert [i for i in issues
            if i.level == bc.WARN and i.item == 'numbering.undeclared']


def test_numbering_none_skips_silently(conn):
    """numbering: None → 显式不适用，不报任何问题。"""
    assert bc._check_numbering(
        conn, 'project', bc.BO_SEED_REQUIREMENTS['project']) == []


def test_header_only_bo_skips_default_type(conn, monkeypatch):
    """只有头类型、没有行类型的 BO 不校验默认行类型。"""
    monkeypatch.setitem(bc.BO_SEED_REQUIREMENTS, 'demo_header_only', {
        'types': [('header', 'DEMO_STD')],
        'numbering': None,
        'permissions': ['demo_header_only:read'],
        'doc_flow_rules': [],
        'doc_flow_source_bo': [],
        'control_parameters': [],
    })
    _seed_from_declaration(conn, 'demo_header_only')
    issues = bc.check('demo_header_only', ds=conn)
    assert not [i for i in issues if i.item == 'default_type'], \
        bc.format_issues(issues)
    assert not _errors(issues), bc.format_issues(issues)


def test_strict_level_promotes_unregistered(conn):
    """--strict 语义：未登记 BO 由 WARN 升 ERROR。"""
    _seed_purchase_contract(conn)
    conn.execute("INSERT INTO type_definitions (scope_bo, level, code, status) "
                 "VALUES ('mystery_bo', 'line', 'X', 'active')")
    conn.commit()

    assert [i for i in bc.check_all(ds=conn, include_seeds=False)
            if i.bo == 'mystery_bo' and i.level == bc.WARN]
    assert [i for i in bc.check_all(ds=conn, unregistered_level=bc.ERROR,
                                    include_seeds=False)
            if i.bo == 'mystery_bo' and i.level == bc.ERROR]


def test_exemption_visible_for_unregistered_bo(conn, monkeypatch):
    """豁免对象不报 registration，但豁免本身要可见（WARN）。"""
    _seed_purchase_contract(conn)
    conn.execute("INSERT INTO type_definitions (scope_bo, level, code, status) "
                 "VALUES ('mystery_bo', 'header', 'X', 'active')")
    conn.commit()
    monkeypatch.setitem(bc.EXEMPTIONS, 'mystery_bo',
                        ('骨架对象', 'pm', '骨架对象先保留', 'PM', '2999-01-01'))

    issues = bc.check_all(ds=conn, include_seeds=False)
    assert not [i for i in issues
                if i.bo == 'mystery_bo' and i.item == 'registration']
    assert [i for i in issues
            if i.bo == 'mystery_bo' and i.level == bc.WARN
            and i.item == 'exemption']


def test_format_issues_is_readable():
    text = bc.format_issues([
        bc.Issue(level=bc.ERROR, bo='demo', item='types.header.X',
                 message='缺少头类型行', fix_hint='INSERT ...')])
    assert text.startswith('[ERROR] demo.types.header.X')
    assert 'INSERT' in text


# ─────────────────────────────────────────────────────────────────────────────
# [P4-3 R3-3] 种子要求配置元数据化
# ─────────────────────────────────────────────────────────────────────────────

def _write_config(tmp_path, text):
    path = tmp_path / 'bo_seed_requirements.yaml'
    path.write_text(text, encoding='utf-8')
    return path


def test_shipped_config_matches_legacy_registry():
    """随仓库发布的配置必须能加载，且保持存量声明值。"""
    assert bc.CONFIG_PATH.exists()
    assert not bc.CONFIG_ISSUES
    assert bc.BO_SEED_REQUIREMENTS['purchase_contract']['numbering'] == 'PC'
    assert bc.BO_SEED_REQUIREMENTS['project']['numbering'] is None
    assert 'fulfillment_order' in bc.EXEMPTIONS


def test_missing_config_raises(tmp_path):
    with pytest.raises(RuntimeError):
        bc._load_requirements(tmp_path / 'nope.yaml')


def test_unknown_top_level_key_raises(tmp_path):
    path = _write_config(tmp_path, 'requirements: {}\nbogus: 1\n')
    with pytest.raises(RuntimeError):
        bc._load_requirements(path)


def test_unknown_requirement_key_reported(tmp_path):
    path = _write_config(tmp_path, (
        'requirements:\n'
        '  demo:\n'
        '    types: [[header, DEMO_STD]]\n'
        '    permissions_typo: [demo:read]\n'))
    reqs, _, issues = bc._load_requirements(path)
    assert reqs['demo']['types'] == [('header', 'DEMO_STD')]
    assert ('demo', 'permissions_typo') in issues


def test_numbering_derived_when_omitted(tmp_path, monkeypatch):
    monkeypatch.setattr(bc, '_derive_numbering', lambda bo: 'SEQ_' + bo)
    path = _write_config(tmp_path, (
        'requirements:\n  demo:\n    types: [[header, DEMO_STD]]\n'))
    reqs, _, _ = bc._load_requirements(path)
    assert reqs['demo']['numbering'] == 'SEQ_demo'


def test_numbering_explicit_null_skips_derivation(tmp_path, monkeypatch):
    def _boom(bo):
        raise AssertionError('显式 null 不应触发派生')

    monkeypatch.setattr(bc, '_derive_numbering', _boom)
    path = _write_config(tmp_path, (
        'requirements:\n'
        '  demo:\n'
        '    types: [[header, DEMO_STD]]\n'
        '    numbering: null\n'))
    reqs, _, _ = bc._load_requirements(path)
    assert 'numbering' in reqs['demo']
    assert reqs['demo']['numbering'] is None


def test_exemptions_loaded_as_tuple(tmp_path):
    path = _write_config(tmp_path, (
        'exemptions:\n'
        '  demo:\n'
        '    reason: 骨架\n'
        '    owner: pm\n'
        '    justification: 功能未交付\n'
        '    approved_by: PM\n'
        '    expire_date: 2099-01-01\n'))
    _, exemptions, _ = bc._load_requirements(path)
    assert exemptions['demo'] == ('骨架', 'pm', '功能未交付', 'PM', '2099-01-01')


def test_exemption_missing_field_raises(tmp_path):
    path = _write_config(tmp_path, (
        'exemptions:\n'
        '  demo:\n'
        '    reason: 骨架\n'
        '    owner: pm\n'))
    with pytest.raises(RuntimeError):
        bc._load_requirements(path)


def test_numbering_accepts_sequence_code(conn):
    """派生口径（序列 code）也要能通过：头类型绑定该序列即可。"""
    conn.execute("INSERT INTO number_sequences (id, code, status) "
                 "VALUES (7, 'SQ', 'active')")
    conn.execute(
        'INSERT INTO type_definitions (id, scope_bo, level, code, status, '
        "number_sequence_id) VALUES (70, 'sales_quotation', 'header', "
        "'SQ_STD', 'active', 7)")
    conn.commit()

    assert bc._check_numbering(
        conn, 'sales_quotation', {'numbering': 'SQ'}) == []


def test_numbering_sequence_code_without_binding_is_error(conn):
    conn.execute("INSERT INTO number_sequences (id, code, status) "
                 "VALUES (7, 'SQ', 'active')")
    conn.execute(
        'INSERT INTO type_definitions (id, scope_bo, level, code, status) '
        "VALUES (70, 'sales_quotation', 'header', 'SQ_STD', 'active')")
    conn.commit()

    hits = [i for i in bc._check_numbering(
        conn, 'sales_quotation', {'numbering': 'SQ'}) if i.level == bc.ERROR]
    assert hits and '未挂接' in hits[0].message
