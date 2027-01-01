# -*- coding: utf-8 -*-
"""[MTD 2026-12-23] 主数据目标依赖契约回归测试。

覆盖 spec-masterdata-target-dependency-2026-12-23：
- 统一 resolver 三分类 / 只读派生 / 快照默认策略 / 白名单；
- masterdata_target pack（MD-TARGET-01..05 / MD-DEP-01..03）与基线；
- supplier_qualification category/site 收口与 system_object 声明；
- v682 资质品类迁移映射（QC-<id> / LEGACY-<id> / migration_map.json）；
- P2-3 长期回归：依赖图/治理报告漂移、KNOWN_KEYS↔CONSUMERS 双向完备、location profile 闭合。
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from meta.core import masterdata_target_contract as mtd
from meta.core import yaml_compat
from meta.migrations import v682__qualification_category_seed as v682
from meta.tests.shared import masterdata_target_fixtures as fixtures


@pytest.fixture(autouse=True)
def _relax_tenant_guard(monkeypatch):
    monkeypatch.setenv('TENANT_GUARD_STRICT', '0')
    monkeypatch.delenv('TENANT_REQUIRE_CONTEXT', raising=False)
    # 纯 YAML/契约测试，不访问数据库：参数开关一律回退默认值
    from meta.core import parameter_reader
    monkeypatch.setattr(
        parameter_reader, 'read_parameter',
        lambda data_source, code, default=None, **kw: default)

ROOT = Path(__file__).resolve().parents[3]


def _schemas():
    return mtd.load_schemas(ROOT)


def _config():
    return mtd.load_domain_config(ROOT)


# ── resolver ─────────────────────────────────────────────────────────
def test_classify_target_three_categories():
    schemas = _schemas()
    config = _config()
    assert mtd.classify_target('qualification_category', schemas, config,
                               root=ROOT)['classification'] == 'master_data'
    assert mtd.classify_target('org_legal_entity', schemas, config,
                               root=ROOT)['classification'] == 'system_object'
    assert mtd.classify_target('key_schema', schemas, config,
                               root=ROOT)['classification'] == 'system_object'
    # 交易对象引用的系统对象 / 主数据目标（P2-2 收口）
    for object_id in ('user', 'enum_type'):
        info = mtd.classify_target(object_id, schemas, config, root=ROOT)
        assert info['classification'] == 'system_object', (object_id, info)
        assert info['role'] == 'system_reference', (object_id, info)
    for object_id in ('party_group', 'external_worker', 'work_definition_sequence'):
        info = mtd.classify_target(object_id, schemas, config, root=ROOT)
        assert info['classification'] == 'master_data', (object_id, info)


def test_readonly_derived_from_system_object_role():
    schemas = _schemas()
    assert mtd.is_readonly('org_legal_entity', schemas, root=ROOT) is True
    assert mtd.is_readonly('line_type', schemas, root=ROOT) is True
    # system_reference 且有 write_owner → 非只读
    assert mtd.is_readonly('key_schema', schemas, root=ROOT) is False


def test_snapshot_default_policy_from_single_config():
    config = _config()
    assert mtd.snapshot_default_policy(True, config) == 'on_write'
    assert mtd.snapshot_default_policy(False, config) == 'read_through'


def test_evidence_snapshot_whitelist():
    config = _config()
    rel = {'id': 'supplier_qualification_to_source_process'}
    entry = mtd.is_whitelisted('supplier_qualification', rel,
                               'supplier_lifecycle_process',
                               config=config, root=ROOT)
    assert entry is not None
    assert mtd.is_evidence_snapshot(rel) is False
    assert mtd.is_evidence_snapshot({'reference_kind': 'evidence_snapshot'}) is True


# ── pack 与基线 ──────────────────────────────────────────────────────
def test_pack_ok_with_baselines():
    result = mtd.check_pack(ROOT)
    assert result['ok'] is True, result['summary']
    assert result['summary']['errors'] == 0
    # P2-3 出口：masterdata_target 段基线清零
    assert result['summary']['baselined'] == 0
    for rule in mtd.RULES:
        assert rule in result['summary']['by_rule']


def test_system_object_issues_clean_on_repo_schemas():
    assert mtd.system_object_issues(_schemas()) == []
    assert mtd.classification_exclusivity_issues(
        _schemas(), root=ROOT) == []


def test_generated_graph_and_report_no_drift():
    ok, problems = mtd.check_generated(ROOT)
    assert ok is True, problems
    assert problems == []
    for rel in (mtd.GRAPH_REL, mtd.REPORT_REL):
        assert (ROOT / rel).is_file(), rel


def test_report_unclassified_targets_zero():
    # 验收指标：未分类目标 = 0（报告口径与 MD-TARGET-01 一致，仅统计主数据引用目标）
    report = json.loads((ROOT / mtd.REPORT_REL).read_text(encoding='utf-8'))
    assert report['unclassified_targets'] == []
    assert report['classification_counts']['unclassified'] == 0
    assert sum(report['classification_counts'].values()) > 0
    assert report['expiring'] == []
    assert report['open_windows'] == []


def test_p2_2_external_worker_and_resource_relation():
    schemas = _schemas()
    config = _config()
    resource = schemas['resource']
    rels = {r['id']: r for r in resource.get('relations') or []}
    rel = rels['resource_to_external_worker']
    assert rel['source_field'] == 'external_worker_id'
    assert rel['target'] == 'external_worker'
    assert mtd.classify_target('external_worker', schemas, config,
                               root=ROOT)['classification'] == 'master_data'
    ew_rels = {r['id']: r for r in schemas['external_worker'].get('relations') or []}
    for rid, target in (('external_worker_to_supplier_party', 'party'),
                        ('external_worker_to_user', 'user')):
        assert ew_rels[rid]['target'] == target
    ew_fields = {f['id']: f for f in schemas['external_worker']['fields']}
    assert ew_fields['engagement_id']['relation_exempt_reason']


def test_declaration_consumers_bidirectional_complete():
    from meta.core.declaration_consumers import (
        orphan_consumer_keys,
        unconsumed_keys,
    )
    from meta.tools import declaration_gate

    assert unconsumed_keys() == {}
    assert orphan_consumer_keys() == []
    assert declaration_gate.collect_consumer_errors() == []


def test_location_profile_closure_no_unknown_or_zombie():
    result = mtd.check_pack(ROOT)
    md05 = [i for i in result['issues'] if i.get('rule_id') == 'MD-TARGET-05']
    assert md05 == [], md05[:5]
    assert result['summary']['by_rule'].get('MD-TARGET-05', 0) == 0


def test_metadata_model_lint_registers_mtd_rules():
    from meta.tools import metadata_model_lint as mml
    assert 'L-M9' in mml.RULES and 'L-M10' in mml.RULES
    assert 'L-M9' in mml.RULE_META and 'L-M10' in mml.RULE_META


# ── supplier_qualification 收口 ───────────────────────────────────────
def test_supplier_qualification_category_site_closed():
    data = yaml_compat.safe_load(
        (ROOT / 'meta/schemas/supplier_qualification.yaml').read_text(encoding='utf-8'))
    fields = {f['id']: f for f in data['fields']}
    for fid in ('category_id', 'site_id', 'superseded_by_id'):
        field = fields[fid]
        for key in ('relation_exempt_reason', 'relation_exempt_owner',
                    'relation_exempt_expiry'):
            assert key not in field, (fid, key)
    # 验收：supplier_qualification 全字段无任何 relation_exempt_*
    for fid, field in fields.items():
        for key in ('relation_exempt_reason', 'relation_exempt_owner',
                    'relation_exempt_expiry'):
            assert key not in field, (fid, key)
    assert fields['site_id']['reference_profile'] == 'supplier_site'
    assert fields['site_id']['semantics']['display']['target_type'] == 'location'

    rels = {r['id']: r for r in data['relations']}
    cat_rel = rels['supplier_qualification_to_category']
    assert cat_rel['target'] == 'qualification_category'
    assert cat_rel['enforcement'] == 'application'
    site_rel = rels['supplier_qualification_to_supplier_site']
    assert site_rel['target'] == 'location'
    assert 'target_constraint' not in site_rel
    sup_rel = rels['supplier_qualification_to_superseded_by']
    assert sup_rel['target'] == 'supplier_qualification'
    assert sup_rel['source_field'] == 'superseded_by_id'
    assert sup_rel['enforcement'] == 'application'
    for rid in ('supplier_qualification_to_source_process',
                'supplier_qualification_to_revoke_process'):
        rel = rels[rid]
        assert rel['reference_kind'] == 'evidence_snapshot'
        assert rel['enforcement'] == 'application'
        assert rel['on_delete'] == 'set_null'

    for fid in ('source_process_id', 'revoked_by_process_id'):
        assert fields[fid].get('readonly') is True
        assert fields[fid].get('nullable') is True


# ── v682 迁移映射 ────────────────────────────────────────────────────
def test_v682_migration_maps_and_writes_migration_map(tmp_path):
    conn = fixtures.make_legacy_qualification_conn(tmp_path)
    try:
        assert v682.migrate_conn(conn) is True
        conn.commit()
        assert v682.verify_conn(conn) is True

        rows = fixtures.read_categories(conn)
        # scope_map groups（1, 2）∪ supplier_qualification 合法 id（2, 3）
        for cid in (1, 2, 3):
            assert cid in rows
            assert rows[cid][0] == 'QC-%s' % cid
            assert rows[cid][1] == '资质品类 %s' % cid
            assert rows[cid][2] == 'active'
        # 非正整数 id 建 LEGACY 并进入 parity 清单
        legacy_codes = {code for code, _, _ in rows.values()
                        if code.startswith('LEGACY-')}
        assert 'LEGACY-0' in legacy_codes

        v682.write_migration_map(conn, tmp_path)
        payload = json.loads(
            (tmp_path / v682.MIGRATION_MAP_FILENAME).read_text(encoding='utf-8'))
        assert payload['object'] == 'qualification_category'
        assert {item['old_id'] for item in payload['mapping']} == {1, 2, 3}
        assert any(item['code'] == 'LEGACY-0'
                   for item in payload['legacy_parity_pending_cleanup'])

        # 幂等重跑
        assert v682.migrate_conn(conn) is True
        conn.commit()
        assert fixtures.count_categories(conn) == 4

        assert v682.rollback_conn(conn) is True
        assert fixtures.has_category_table(conn) is False
    finally:
        conn.close()
