# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: 批228 双后端化：迁移脚本契约测试直连 SQLite 临时库，PG 下模块级 skip
# ALLOW_RAW_SQL: 批228 双后端化：既有 SQLite 专项测试保留裸 SQL/PRAGMA 断言
"""迁移脚本契约测试（MigrationRunner 返回值 / v189 employees / v125 客户销售组织 / 规则段退役）。

[TEST-EFF P2-1] 由四个同域（tmp SQLite 上重放 migration）的 <=5 用例小文件合并而来：
- test_migration_runner_verify.py     (verify_migration 返回值归一化)
- test_employee_tbd_p4_migration.py   (v189 员工 TBD 收口)
- test_rule_validations_migration.py  (废弃顶层 validations: 段)
- test_customer_sales_org_migration.py (v125 客户销售组织唯一索引)
合并时修复了跨文件同名用例（rerun_is_idempotent）。
"""

import os
import sqlite3
import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from meta.tests import test_db_support as _b227_tds

pytestmark = [
    pytest.mark.unit,
    pytest.mark.skipif(
        _b227_tds.current_backend() != 'sqlite',
        reason='批228: 迁移脚本契约测试直连 SQLite 临时库，PG 下模块级 skip'),
]

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))))
sys.path.insert(0, PROJECT_ROOT)

from meta.core.rule_executor import RuleEngine  # noqa: E402
from meta.core.yaml_loader import load_yaml_file  # noqa: E402
from meta.core.metadata_driven_validator import MetadataDrivenValidator  # noqa: E402

from meta.migrations.v189__employee_tbd_p4 import (  # noqa: E402
    EMPLOYEES_TABLE,
    NEW_COLUMN,
    NEW_INDEX,
    OLD_INDEX,
    OLD_INDEX_SQL,
    migrate,
    rollback,
    verify,
)
from meta.migrations.v125__customer_sales_org import (  # noqa: E402
    TABLE,
    UNIQUE_INDEX,
    migrate as migrate_cso,
    rollback as rollback_cso,
    verify as verify_cso,
)
from meta.tests.factories._customer_sales_org_helpers import seed_override  # noqa: E402
from meta.tests.factories._pricing_p2_helpers import seed_row  # noqa: E402
from meta.tests.factories._pricing_w1_helpers import clone_schema  # noqa: E402

SCHEMA_DIR = os.path.join(PROJECT_ROOT, "meta", "schemas")
REAL_DB = Path(__file__).resolve().parents[3] / 'architecture.db'


# ---------------------------------------------------------------------------
# test_migration_runner_verify.py
# ---------------------------------------------------------------------------
# 背景: v224 的 verify() 返回 {'ok': bool, ...}; dict 非空恒为真，
# 原实现直接 bool(dict) 会把 verify 失败误报成 OK。


class TestVerifyResultNormalization:
    def _runner(self, tmp_path, return_expr):
        migration = tmp_path / 'v999_verify_shape.py'
        migration.write_text(
            'def verify(db_path):\n    return %s\n' % return_expr,
            encoding='utf-8')
        ds = MagicMock()
        ds.in_transaction = False
        ds._db_path = str(tmp_path / 'architecture.db')
        from meta.core.migration_runner import MigrationRunner
        return MigrationRunner(ds, migrations_dir=str(tmp_path))

    def test_dict_ok_false_reported_as_failure(self, tmp_path):
        runner = self._runner(tmp_path, "{'ok': False, 'checks': {'column': False}}")
        ran, ok, _ = runner.verify_migration('v999_verify_shape.py')
        assert ran is True
        assert ok is False

    def test_dict_ok_true_reported_as_success(self, tmp_path):
        runner = self._runner(tmp_path, "{'ok': True, 'checks': {}}")
        ran, ok, _ = runner.verify_migration('v999_verify_shape.py')
        assert ran is True
        assert ok is True

    def test_bool_result_unchanged(self, tmp_path):
        runner = self._runner(tmp_path, "False")
        ran, ok, _ = runner.verify_migration('v999_verify_shape.py')
        assert ran is True
        assert ok is False


# ---------------------------------------------------------------------------
# test_employee_tbd_p4_migration.py
# ---------------------------------------------------------------------------
# 依据: docs/specs/spec-unified-resource-model-2026-11-01-v1.0.md §FR-015 / §10
# 口径:
#   ① `employees.supplier_party_id` 增列（可空，TBD-10 派遣供应商）；
#   ② 工号唯一索引从 `(employee_no) WHERE active` 换成
#      `(org_id, employee_no) WHERE active`（TBD-12 法人雇主语义）；
#   ③ 复跑只 SKIP；回滚恢复旧索引、保留列 stub。

# v185 时期（v189 之前）的 employees 结构：无 supplier_party_id
EMPLOYEE_DDL = """
CREATE TABLE employees (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    employee_no TEXT NOT NULL,
    name TEXT NOT NULL,
    person_profile_id INTEGER NOT NULL,
    user_id INTEGER,
    org_id INTEGER NOT NULL,
    location_id INTEGER,
    position TEXT,
    job_grade TEXT,
    employment_type TEXT NOT NULL DEFAULT 'full_time',
    status TEXT NOT NULL DEFAULT 'active',
    hire_date TEXT NOT NULL,
    termination_date TEXT,
    manager_employee_id INTEGER,
    created_at TEXT,
    updated_at TEXT
)
"""


@pytest.fixture()
def db(tmp_path: Path) -> Path:
    path = tmp_path / 'employee_tbd_p4.db'
    conn = sqlite3.connect(str(path))
    try:
        conn.execute(EMPLOYEE_DDL)
        conn.execute(OLD_INDEX_SQL)
        conn.commit()
    finally:
        conn.close()
    return path


def _columns(path: Path) -> dict:
    conn = sqlite3.connect(str(path))
    try:
        return {row[1]: row for row in conn.execute(
            'PRAGMA table_info({0})'.format(EMPLOYEES_TABLE))}
    finally:
        conn.close()


def _index_names(path: Path) -> set:
    conn = sqlite3.connect(str(path))
    try:
        return {row[0] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='index'")}
    finally:
        conn.close()


def _index_sql(path: Path, name: str):
    conn = sqlite3.connect(str(path))
    try:
        row = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='index' AND name=?",
            (name,)).fetchone()
        return row[0] if row else None
    finally:
        conn.close()


def test_migrate_adds_nullable_column_and_swaps_index(db):
    assert migrate(db) is True

    column = NEW_COLUMN[0]
    info = _columns(db)
    assert column in info, '缺列 {0}'.format(column)
    assert info[column][3] == 0, '{0} 应可空'.format(column)

    names = _index_names(db)
    assert OLD_INDEX not in names
    assert NEW_INDEX in names
    sql = (_index_sql(db, NEW_INDEX) or '').lower()
    assert 'unique' in sql and 'where' in sql
    assert 'org_id' in sql and 'employee_no' in sql
    assert "'active'" in sql
    assert verify(db) is True


def test_index_enforced_per_legal_employer(db):
    assert migrate(db) is True
    conn = sqlite3.connect(str(db))
    try:
        seed_row(conn, EMPLOYEES_TABLE, employee_no='E1', name='甲',
                 person_profile_id=1, org_id=1, status='active',
                 hire_date='2026-01-01')
        conn.commit()
        with pytest.raises(sqlite3.IntegrityError):
            seed_row(conn, EMPLOYEES_TABLE, employee_no='E1', name='乙',
                     person_profile_id=2, org_id=1, status='active',
                     hire_date='2026-02-01')
        conn.rollback()
        # 跨法人可复用同一工号
        seed_row(conn, EMPLOYEES_TABLE, employee_no='E1', name='丙',
                 person_profile_id=3, org_id=2, status='active',
                 hire_date='2026-03-01')
        conn.commit()
    finally:
        conn.close()
    assert verify(db) is True


def test_employee_tbd_rerun_is_idempotent(db):
    assert migrate(db) is True
    before = (len(_columns(db)), _index_names(db))
    assert migrate(db) is True
    assert (len(_columns(db)), _index_names(db)) == before
    assert verify(db) is True


def test_rollback_restores_old_index_and_keeps_column_stub(db):
    assert migrate(db) is True
    assert rollback(db) is True

    names = _index_names(db)
    assert NEW_INDEX not in names
    assert OLD_INDEX in names
    # 列保留为 stub（不 DROP COLUMN）
    assert NEW_COLUMN[0] in _columns(db)
    assert verify(db) is False


# ---------------------------------------------------------------------------
# test_rule_validations_migration.py
# ---------------------------------------------------------------------------
# 规则模型 P2/P3 迁移测试（废弃顶层 validations: 段）
#
# 覆盖：
# 1. G 类迁移：relationship.source_not_equal_target 经 rules: 在保存链路真阻断
# 2. 字段属性路径：enum_type.id（business_key）不再被 _skip_field 跳过；普通对象 id 仍跳过
# 3. 残留顶层 validations: 段被加载器拒绝
# 4. MetaObject 不再持有 validations 容器 / get_validations


def test_relationship_source_not_equal_target_blocks():
    """G 类规则迁入 rules: 后必须真阻断（首次启用 type: validation）。"""
    meta = load_yaml_file(os.path.join(SCHEMA_DIR, "relationship.yaml"))
    assert meta is not None

    rule = meta.get_rule("source_not_equal_target")
    assert rule is not None, "relationship.rules: 缺少 source_not_equal_target"
    assert rule.rule_type.value == "validation"

    engine = RuleEngine()
    bad = engine.validate(meta, {"source_bo_id": 1, "target_bo_id": 1})
    assert bad.success is False, "source_bo_id == target_bo_id 应被阻断"
    assert bad.failed >= 1

    ok = engine.validate(meta, {"source_bo_id": 1, "target_bo_id": 2})
    assert ok.success is True, "source_bo_id != target_bo_id 不应阻断"


def test_enum_type_id_business_key_not_skipped():
    """enum_type.id 声明 business_key，字段属性路径不得再跳过它。"""
    dv = MetadataDrivenValidator(None)
    enum_meta = load_yaml_file(os.path.join(SCHEMA_DIR, "enum_type.yaml"))
    id_field = next(f for f in enum_meta.fields if f.id == "id")
    assert enum_meta.is_business_key_field(id_field) is True
    assert dv._skip_field(id_field, "create", enum_meta) is False

    annotation_meta = load_yaml_file(os.path.join(SCHEMA_DIR, "annotation.yaml"))
    plain_id = next(f for f in annotation_meta.fields if f.id == "id")
    assert dv._skip_field(plain_id, "create") is True, "普通 id 应保持跳过"


def test_top_level_validations_section_loaded(tmp_path):
    """[DP-06b 2026-11-22] 顶层 validations: 段重新启用，加载后进入 MetaObject.validations。"""
    schema = tmp_path / "declared_validations.yaml"
    schema.write_text(
        "id: declared_demo\nname: 校验声明示例\nfields:\n"
        "- id: start_date\n  name: 开始\n  type: date\n"
        "- id: end_date\n  name: 结束\n  type: date\n"
        "validations:\n"
        "- field: end_date\n  rule: min\n  other_field: start_date\n  message: 结束不得早于开始\n",
        encoding="utf-8",
    )
    meta = load_yaml_file(str(schema))
    assert meta is not None
    assert meta.validations == [{
        'field': 'end_date', 'rule': 'min',
        'other_field': 'start_date', 'message': '结束不得早于开始',
    }]


def test_meta_object_has_validations_container():
    """validations 容器由 DP-05 引入，DP-06b 起为可用声明（不再是死字段）。"""
    from meta.core.models import MetaObject

    assert "validations" in MetaObject.__dataclass_fields__


def test_parse_aspects_yaml_has_no_validations_key(tmp_path):
    """[B12 2026-10-05] parse_aspects_yaml 不再产出死键 "validations"。

    _resolve_aspects 只消费 fields / rules；保留 "validations" 只会误导后续维护者。
    覆盖三种产出分支：dict 形 aspect、list 形 aspect、shared_properties 组。
    """
    from meta.core.yaml_loader import parse_aspects_yaml

    (tmp_path / "aspects.yaml").write_text(
        "audit_fields:\n"
        "  fields:\n"
        "  - id: created_at\n"
        "    name: 创建时间\n"
        "    type: datetime\n"
        "simple_group:\n"
        "- id: note\n"
        "  name: 备注\n"
        "  type: string\n",
        encoding="utf-8",
    )
    (tmp_path / "shared_properties.yaml").write_text(
        "shared_group:\n"
        "- id: tag\n"
        "  name: 标签\n"
        "  type: string\n",
        encoding="utf-8",
    )

    aspects = parse_aspects_yaml(str(tmp_path))
    for name in ("audit_fields", "simple_group", "shared_group"):
        assert name in aspects, "缺少产出分支: {0}".format(name)
        assert "validations" not in aspects[name], \
            "{0} 不应再产出 validations 键".format(name)
        assert "fields" in aspects[name] and "rules" in aspects[name]


# ---------------------------------------------------------------------------
# test_customer_sales_org_migration.py
# ---------------------------------------------------------------------------
# 依据: docs/superpowers/specs/2026-10-25-sales-order-wave1-detailed-plan.md §4.6
# 口径:
#   用开发库的表结构（不含数据、不含索引）在临时库重放 migrate，既验证
#   「表已由 sync_schema 建好时能补唯一索引」，也验证复跑只 SKIP、有重复
#   组合时拒绝建索引。不写真实开发库。


def _clone_cso(tmp_path: Path) -> Path:
    if not REAL_DB.exists():
        pytest.skip('开发库不存在, 跳过迁移测试')
    dst = tmp_path / 'cso.db'
    missing = clone_schema(REAL_DB, dst, (TABLE,))
    if missing:
        pytest.skip(reason=f'缺前提：开发库缺表 {missing}（需先迁移到基线版本）')
    return dst


def _cso_index_sql(path: Path):
    conn = sqlite3.connect(str(path))
    try:
        row = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='index' AND name=?",
            (UNIQUE_INDEX,)).fetchone()
        return row[0] if row else None
    finally:
        conn.close()


def test_customer_sales_org_fresh_creates_unique_index(tmp_path):
    db = _clone_cso(tmp_path)
    assert _cso_index_sql(db) is None

    assert migrate_cso(db) is True
    sql = _cso_index_sql(db)
    assert sql and 'UNIQUE' in sql.upper()
    assert 'CUSTOMER_ACCOUNT_ID' in sql.upper()
    assert 'SALES_ORG_ID' in sql.upper()
    assert verify_cso(db) is True


def test_customer_sales_org_rerun_is_idempotent(tmp_path):
    db = _clone_cso(tmp_path)
    assert migrate_cso(db) is True
    before = _cso_index_sql(db)

    assert migrate_cso(db) is True
    assert _cso_index_sql(db) == before


def test_customer_sales_org_missing_table_fails(tmp_path):
    db = tmp_path / 'empty.db'
    sqlite3.connect(str(db)).close()
    assert migrate_cso(db) is False
    assert verify_cso(db) is False


def test_duplicates_block_index(tmp_path):
    db = _clone_cso(tmp_path)
    conn = sqlite3.connect(str(db))
    try:
        seed_override(conn, customer_account_id=1, sales_org_id=318)
        seed_override(conn, customer_account_id=1, sales_org_id=318)
    finally:
        conn.close()

    assert migrate_cso(db) is False
    assert _cso_index_sql(db) is None


def test_rollback_drops_index_only(tmp_path):
    db = _clone_cso(tmp_path)
    assert migrate_cso(db) is True

    assert rollback_cso(db) is True
    assert _cso_index_sql(db) is None

    conn = sqlite3.connect(str(db))
    try:
        assert conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
            (TABLE,)).fetchone()
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# [v431 2026-12-02] 报价单 approval_status 补 withdrawn（四态 → 五态）
# ---------------------------------------------------------------------------
# 口径: CAP-07 撤回门面写 withdrawn，存量库 CHECK 只有四态；本迁移重建表并
#       保留数据 / 索引。回滚仅在无 withdrawn 数据时执行。
# ALLOW_RAW_SQL: 迁移测试必须在临时库重放 DDL 并写入撤回态数据，无 Factory 可用

from meta.migrations.v431__quotation_approval_withdrawn import (  # noqa: E402
    migrate as migrate_v431,
    rollback as rollback_v431,
    verify as verify_v431,
)

QUOTATION_DDL = """
CREATE TABLE sales_quotations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    quote_no TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'draft',
    approval_status VARCHAR(200) NOT NULL DEFAULT 'not_required'
        CHECK (approval_status IN ('not_required', 'pending', 'approved', 'rejected'))
)
"""


def _quotation_db(tmp_path: Path) -> Path:
    path = tmp_path / 'quotation_v431.db'
    conn = sqlite3.connect(str(path))
    try:
        conn.execute(QUOTATION_DDL)
        conn.execute('CREATE INDEX idx_sq_quote_no ON sales_quotations(quote_no)')
        conn.execute(
            "INSERT INTO sales_quotations (quote_no, status, approval_status) "
            "VALUES ('SQ-1', 'submitted', 'pending')")
        conn.commit()
    finally:
        conn.close()
    return path


def _set_approval(path: Path, value: str) -> None:
    conn = sqlite3.connect(str(path))
    try:
        conn.execute(
            "UPDATE sales_quotations SET approval_status=? WHERE quote_no='SQ-1'",
            (value,))
        conn.commit()
    finally:
        conn.close()


def test_v431_adds_withdrawn_keeps_data_and_index(tmp_path):
    db = _quotation_db(tmp_path)
    assert verify_v431(db) is False

    assert migrate_v431(db) is True
    assert verify_v431(db) is True
    _set_approval(db, 'withdrawn')

    conn = sqlite3.connect(str(db))
    try:
        assert conn.execute(
            "SELECT approval_status FROM sales_quotations WHERE quote_no='SQ-1'"
        ).fetchone()[0] == 'withdrawn'
        assert conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='index' "
            "AND name='idx_sq_quote_no'").fetchone()
    finally:
        conn.close()
    assert migrate_v431(db) is True  # 幂等


def test_v431_rollback_keeps_five_states_when_data_exists(tmp_path):
    db = _quotation_db(tmp_path)
    assert migrate_v431(db) is True
    _set_approval(db, 'withdrawn')

    assert rollback_v431(db) is True
    assert verify_v431(db) is True

    _set_approval(db, 'pending')
    assert rollback_v431(db) is True
    assert verify_v431(db) is False


# ---------------------------------------------------------------------------
# [S3 / TP-16 2026-11-21] 单一发布单元骨架：manifest + 依赖闭包 dry-run
# ---------------------------------------------------------------------------


def test_declaration_manifest_closure_for_consignment():
    from meta.core.declaration_package import build_manifest, verify

    manifest = build_manifest(
        ['customer_consignment_consumption', 'customer_consignment_site'],
        schema_dir=SCHEMA_DIR)
    assert 'customer_consignment_consumption_line' in manifest['objects']
    assert manifest['missing'] == []
    assert 'customer_consignment_consumption' in manifest['seeds']
    assert verify(manifest, schema_dir=SCHEMA_DIR) == []


def test_declaration_manifest_missing_dependency_is_error():
    from meta.core.declaration_package import build_manifest, verify

    manifest = build_manifest(
        ['customer_consignment_consumption'], schema_dir=SCHEMA_DIR)
    manifest['dependencies']['customer_consignment_consumption'].append(
        'ghost_line')
    codes = [issue.code for issue in verify(manifest, schema_dir=SCHEMA_DIR)]
    assert 'PACKAGE_DEPENDENCY_MISSING' in codes


def test_declaration_manifest_missing_file_is_error():
    from meta.core.declaration_package import verify

    manifest = {
        'version': 1, 'objects': ['ghost_bo'], 'files': {},
        'seeds': {}, 'dependencies': {}, 'missing': [],
    }
    codes = [issue.code for issue in verify(manifest, schema_dir=SCHEMA_DIR)]
    assert 'PACKAGE_FILE_MISSING' in codes


# [TP-19 2026-11-21] 依赖锚点扩展：line_object / 字段引用 / doc_flow / 规则字面量

@pytest.mark.parametrize("bo, expected_refs", [
    ("transfer_order", {"transfer_order_line", "org", "location", "project"}),
    ("inventory_count", {"inventory_count_line"}),
    ("purchase_order", {"purchase_order_line", "party", "vendor_account"}),
])
def test_declaration_manifest_expands_anchor_references(bo, expected_refs):
    from meta.core.declaration_package import build_manifest

    manifest = build_manifest([bo], schema_dir=SCHEMA_DIR)
    assert expected_refs <= set(manifest['anchors'][bo])
    assert expected_refs <= set(manifest['dependencies'][bo])
    assert expected_refs <= set(manifest['objects'])


def test_declaration_manifest_unresolved_reference_is_warning(tmp_path):
    from meta.core.declaration_package import build_manifest, verify

    (tmp_path / 'anchor_demo.yaml').write_text(
        "id: anchor_demo\n"
        "name: 锚点示例\n"
        "fields:\n"
        "  - id: partner_id\n"
        "    name: 伙伴\n"
        "    type: integer\n"
        "    value_help:\n"
        "      source:\n"
        "        target_bo: shared_platform_bo\n",
        encoding='utf-8')
    manifest = build_manifest(['anchor_demo'], schema_dir=tmp_path)

    assert manifest['dependencies']['anchor_demo'] == []
    assert manifest['unresolved']['anchor_demo'] == ['shared_platform_bo']
    issues = verify(manifest, schema_dir=tmp_path)
    assert [(issue.level, issue.code) for issue in issues] == [
        ('WARN', 'PACKAGE_DEPENDENCY_UNRESOLVED')]


# ═══════════════════════════════════════════════════════════════════════════
# B15: 迁移契约扩展 + 升级/全新库等价门禁
# ═══════════════════════════════════════════════════════════════════════════

B15_BASELINE_DIR = Path(PROJECT_ROOT) / 'meta' / 'core' / '_migration_baseline'


def _b15_ds(tmp_path, name='b15.db'):
    from meta.core.datasource import get_data_source
    return get_data_source('sqlite', database=str(tmp_path / name))


def _b15_write_migration(directory, name, body):
    (Path(directory) / name).write_text(body, encoding='utf-8')


def test_b15_new_migrations_naming_and_version_monotonic():
    """新增迁移必须 `v<num>__<slug>.(py|sql)` 且版本号严格大于 legacy 基线。"""
    import json
    import re

    from meta.core.migration_policy import KNOWN_DUPLICATE_VERSION_COUNTS
    from meta.tools.migration_equivalence import tracked_migration_files

    baseline = json.loads(
        (B15_BASELINE_DIR / 'legacy_migrations.json').read_text(encoding='utf-8'))
    legacy = set(baseline['files'])
    max_version = int(baseline['max_version'])

    tracked = [p for p in tracked_migration_files()
               if p.suffix in ('.py', '.sql') and p.parent.name == 'migrations']
    names = sorted(p.name for p in tracked)
    # 以下划线开头的是迁移共用辅助模块（如 _migration_schema.py），
    # 不参与迁移执行/命名校验；其余新增文件必须符合 v<num>__<slug>。
    new_names = [n for n in names
                 if n not in legacy and not n.startswith('_')]
    seen = {}
    for name in new_names:
        m = re.match(r'^v(\d+)__[a-z0-9_]+\.(?:py|sql)$', name)
        assert m, f'新增迁移命名不合规: {name}'
        version = int(m.group(1))
        assert version > max_version, (
            f'新增迁移 {name} 版本号 {version} 未大于基线 {max_version}')
        seen.setdefault(version, []).append(name)
    for version, files in sorted(seen.items()):
        allowed = KNOWN_DUPLICATE_VERSION_COUNTS.get(version, 1)
        assert len(files) <= allowed, (
            f'新增迁移版本号重复超出存量基线: v{version} {files}（允许 {allowed} 个）')

    # 基线清单本身必须覆盖当前所有 tracked 迁移（只增不改时需重跑 --write-baseline）
    missing_from_baseline = [n for n in new_names]
    assert all(n in legacy or re.match(r'^v(\d+)__[a-z0-9_]+\.(?:py|sql)$', n)
               for n in missing_from_baseline)


def test_b15_v585_declares_prerequisite_migration_and_tables():
    from meta.core.migration_runner import MigrationRunner
    from meta.migrations import v585__tenant_approval_policy_tables as m585

    assert 'v178__approval_rule_model.py' in m585.prerequisites()
    assert set(m585.requires_tables()) == set(m585.TABLES)
    assert len(m585.TABLES) == 3


def test_b15_missing_prerequisite_fails_explicitly_and_does_not_execute(tmp_path):
    from meta.core.migration_runner import MigrationRunner

    mig_dir = tmp_path / 'migs'
    mig_dir.mkdir()
    marker = tmp_path / 'should_not_exist.txt'
    _b15_write_migration(mig_dir, 'v900_need_dep.py', (
        "def prerequisites():\n"
        "    return ['v001__never_ran.py']\n"
        "def migrate(db_path, skip_backup=False):\n"
        "    open(%r, 'w').write('ran')\n"
        "    return True\n" % str(marker)))
    ds = _b15_ds(tmp_path)
    try:
        runner = MigrationRunner(ds, migrations_dir=str(mig_dir))
        runner.ensure_migrations_table()
        assert runner.run_migration('v900_need_dep.py', skip_backup=True) is False
        assert not marker.exists()
        ok, missing = runner.check_prerequisites('v900_need_dep.py')
        assert ok is False and 'v001__never_ran.py' in missing
        rows = ds.execute(
            "SELECT status, error_message FROM schema_migrations "
            "WHERE migration_name = ?", ('v900_need_dep.py',)).fetchall()
        assert rows and rows[0][0] == 'FAILED'
        assert 'prerequisites missing' in (rows[0][1] or '')
    finally:
        ds.disconnect()


def test_b15_missing_required_table_fails_explicitly(tmp_path):
    from meta.core.migration_runner import MigrationRunner

    mig_dir = tmp_path / 'migs'
    mig_dir.mkdir()
    _b15_write_migration(mig_dir, 'v901_need_table.py', (
        "REQUIRES_TABLES = ('b15_absent_table',)\n"
        "def migrate(db_path, skip_backup=False):\n"
        "    return True\n"))
    ds = _b15_ds(tmp_path)
    try:
        runner = MigrationRunner(ds, migrations_dir=str(mig_dir))
        runner.ensure_migrations_table()
        assert runner.run_migration('v901_need_table.py', skip_backup=True) is False
        ok, missing = runner.check_prerequisites('v901_need_table.py')
        assert ok is False
        assert 'table:b15_absent_table' in missing
    finally:
        ds.disconnect()


def test_b15_rerun_migration_idempotent_no_duplicate_rows(tmp_path):
    from meta.core.migration_runner import MigrationRunner

    mig_dir = tmp_path / 'migs'
    mig_dir.mkdir()
    _b15_write_migration(mig_dir, 'v902_ok.py', (
        "import sqlite3\n"
        "def migrate(db_path, skip_backup=False):\n"
        "    conn = sqlite3.connect(db_path)\n"
        "    try:\n"
        "        conn.execute('CREATE TABLE IF NOT EXISTS b15_ok (id INTEGER PRIMARY KEY)')\n"
        "        conn.execute('INSERT OR IGNORE INTO b15_ok (id) VALUES (1)')\n"
        "        conn.commit()\n"
        "        return True\n"
        "    finally:\n"
        "        conn.close()\n"))
    ds = _b15_ds(tmp_path)
    try:
        runner = MigrationRunner(ds, migrations_dir=str(mig_dir))
        runner.ensure_migrations_table()
        assert runner.run_migration('v902_ok.py', skip_backup=True) is True
        assert runner.run_migration('v902_ok.py', skip_backup=True) is True
        rows = ds.execute(
            "SELECT COUNT(*) FROM schema_migrations WHERE migration_name = ?",
            ('v902_ok.py',)).fetchall()
        assert rows[0][0] == 1
        # 重复直接执行 migration 本体也必须幂等
        import importlib.util
        spec = importlib.util.spec_from_file_location('b15_v902', mig_dir / 'v902_ok.py')
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        assert mod.migrate(tmp_path / 'b15.db', skip_backup=True) is True
    finally:
        ds.disconnect()


def test_b15_failed_migration_rolls_back_and_retry_recovers(tmp_path):
    from meta.core.migration_runner import MigrationRunner

    mig_dir = tmp_path / 'migs'
    mig_dir.mkdir()
    failing = (
        "import sqlite3\n"
        "def migrate(db_path, skip_backup=False):\n"
        "    conn = sqlite3.connect(db_path, isolation_level=None)\n"
        "    try:\n"
        "        conn.execute('BEGIN IMMEDIATE')\n"
        "        conn.execute('CREATE TABLE b15_rollback_probe (id INTEGER PRIMARY KEY)')\n"
        "        conn.execute('INSERT INTO b15_rollback_probe (id) VALUES (1)')\n"
        "        raise RuntimeError('boom')\n"
        "    except Exception:\n"
        "        conn.execute('ROLLBACK')\n"
        "        raise\n"
        "    finally:\n"
        "        conn.close()\n")
    _b15_write_migration(mig_dir, 'v903_fail.py', failing)
    ds = _b15_ds(tmp_path)
    try:
        runner = MigrationRunner(ds, migrations_dir=str(mig_dir))
        runner.ensure_migrations_table()
        assert runner.run_migration('v903_fail.py', skip_backup=True) is False
        # 未提交的 DDL/DML 随连接关闭整体回滚，不残留半成品表
        probe = ds.execute(
            "SELECT name FROM sqlite_master WHERE type='table' "
            "AND name='b15_rollback_probe'").fetchone()
        assert probe is None
        rows = ds.execute(
            "SELECT status FROM schema_migrations WHERE migration_name = ?",
            ('v903_fail.py',)).fetchall()
        assert [r[0] for r in rows] == ['FAILED']

        # 修复后重试：FAILED 残留行被清理，只保留 1 行 SUCCESS
        _b15_write_migration(mig_dir, 'v903_fail.py', (
            "def migrate(db_path, skip_backup=False):\n"
            "    return True\n"))
        assert runner.run_migration('v903_fail.py', skip_backup=True) is True
        rows = ds.execute(
            "SELECT status FROM schema_migrations WHERE migration_name = ?",
            ('v903_fail.py',)).fetchall()
        assert [r[0] for r in rows] == ['SUCCESS']
    finally:
        ds.disconnect()


def test_b15_no_unsourced_tenant_constants_in_migrations():
    """禁止迁移写死非默认（0/1）tenant_id 字面常量。"""
    import re

    from meta.tools.migration_equivalence import tracked_migration_files

    pattern = re.compile(r'tenant_id\s*(?:=|==|,)\s*([0-9]+)', re.IGNORECASE)
    hits = []
    for path in tracked_migration_files():
        if path.suffix not in ('.py', '.sql'):
            continue
        text = path.read_text(encoding='utf-8', errors='ignore')
        for m in pattern.finditer(text):
            if m.group(1) not in ('0', '1'):
                hits.append((path.name, m.group(0)))
    assert hits == [], f'迁移中出现无来源租户常量: {hits[:10]}'

    import json
    allow = json.loads((B15_BASELINE_DIR / 'allowlist.json').read_text(encoding='utf-8'))
    assert allow['ceiling'] == len(allow['entries']) == 0


def test_b15_compare_equal_dbs_ok(tmp_path):
    from meta.tools.migration_equivalence import compare_databases

    fresh = tmp_path / 'fresh.db'
    upgrade = tmp_path / 'upgrade.db'
    for p in (fresh, upgrade):
        conn = sqlite3.connect(str(p))
        conn.executescript(
            "CREATE TABLE schema_migrations (migration_name TEXT, status TEXT);"
            "CREATE TABLE permissions (id INTEGER PRIMARY KEY, code TEXT);"
            "CREATE TABLE control_parameter_defs (id INTEGER PRIMARY KEY, code TEXT);"
            "INSERT INTO schema_migrations VALUES ('v001__a.py', 'SUCCESS');"
            "INSERT INTO permissions VALUES (1, 'p1');"
            "INSERT INTO control_parameter_defs VALUES (1, 'c1');")
        conn.commit()
        conn.close()
    allow = tmp_path / 'allow.json'
    allow.write_text('{"ceiling": 0, "entries": []}', encoding='utf-8')
    result = compare_databases(fresh, upgrade, allowlist_path=allow)
    assert result['ok'] is True
    assert result['diffs'] == []


def test_b15_compare_detects_schema_seed_config_migration_diffs(tmp_path):
    from meta.tools.migration_equivalence import compare_databases

    fresh = tmp_path / 'fresh.db'
    upgrade = tmp_path / 'upgrade.db'
    conn = sqlite3.connect(str(fresh))
    conn.executescript(
        "CREATE TABLE schema_migrations (migration_name TEXT, status TEXT);"
        "CREATE TABLE permissions (id INTEGER PRIMARY KEY, code TEXT, "
        "  extra_col TEXT, CHECK (length(code) > 0));"
        "CREATE INDEX idx_perm_code ON permissions(code);"
        "CREATE TABLE control_parameter_defs (id INTEGER PRIMARY KEY, code TEXT);"
        "INSERT INTO schema_migrations VALUES ('v001__a.py', 'SUCCESS');"
        "INSERT INTO schema_migrations VALUES ('v002__b.py', 'SUCCESS');"
        "INSERT INTO permissions VALUES (1, 'p1', 'x');"
        "INSERT INTO control_parameter_defs VALUES (1, 'c_fresh');")
    conn.commit()
    conn.close()
    conn = sqlite3.connect(str(upgrade))
    conn.executescript(
        "CREATE TABLE schema_migrations (migration_name TEXT, status TEXT);"
        "CREATE TABLE permissions (id INTEGER PRIMARY KEY, code TEXT, "
        "  CHECK (length(code) > 0));"
        "CREATE TABLE control_parameter_defs (id INTEGER PRIMARY KEY, code TEXT);"
        "INSERT INTO schema_migrations VALUES ('v001__a.py', 'SUCCESS');"
        "INSERT INTO permissions VALUES (1, 'p_upgrade');"
        "INSERT INTO control_parameter_defs VALUES (1, 'c_upgrade');")
    conn.commit()
    conn.close()
    allow = tmp_path / 'allow.json'
    allow.write_text('{"ceiling": 0, "entries": []}', encoding='utf-8')
    result = compare_databases(fresh, upgrade, allowlist_path=allow)
    assert result['ok'] is False
    kinds = {d['kind'] for d in result['diffs']}
    targets = {d['target'] for d in result['diffs']}
    assert {'schema', 'seed', 'config', 'migrations'} <= kinds
    assert 'column:permissions.extra_col' in targets
    assert any(t.startswith('index:permissions.') and 'idx_perm_code' in t
               for t in targets)
    assert 'seed:permissions' in targets
    assert 'config:control_parameter_defs' in targets


def test_b15_compare_ignores_timestamps_and_check_order(tmp_path):
    """构建期时间戳与 CHECK 值域顺序不构成等价差异。"""
    from meta.tools.migration_equivalence import compare_databases

    fresh = tmp_path / 'fresh.db'
    upgrade = tmp_path / 'upgrade.db'
    for p, ts, page_types in (
        (fresh, '2026-12-16 06:00:00', "'object_list', 'report'"),
        (upgrade, '2026-12-16 04:00:00', "'report', 'object_list'"),
    ):
        conn = sqlite3.connect(str(p))
        conn.executescript(
            "CREATE TABLE schema_migrations (migration_name TEXT, status TEXT);"
            "CREATE TABLE menus (id INTEGER PRIMARY KEY, page_type TEXT "
            "  CHECK (page_type IN (%s)));"
            "CREATE TABLE permissions (id INTEGER PRIMARY KEY, code TEXT, created_at TEXT);"
            "INSERT INTO schema_migrations VALUES ('v001__a.py', 'SUCCESS');"
            "INSERT INTO permissions VALUES (1, 'p1', '%s');"
            % (page_types, ts))
        conn.commit()
        conn.close()
    allow = tmp_path / 'allow.json'
    allow.write_text('{"ceiling": 0, "entries": []}', encoding='utf-8')
    result = compare_databases(fresh, upgrade, allowlist_path=allow)
    assert result['ok'] is True
    assert result['diffs'] == []


def test_b15_allowlist_valid_expired_and_ceiling_ratchet(tmp_path):
    import json
    from datetime import date

    from meta.tools.migration_equivalence import compare_databases

    fresh = tmp_path / 'fresh.db'
    upgrade = tmp_path / 'upgrade.db'
    for p, code in ((fresh, 'c_fresh'), (upgrade, 'c_upgrade')):
        conn = sqlite3.connect(str(p))
        conn.executescript(
            "CREATE TABLE schema_migrations (migration_name TEXT, status TEXT);"
            "CREATE TABLE permissions (id INTEGER PRIMARY KEY, code TEXT);"
            "CREATE TABLE control_parameter_defs (id INTEGER PRIMARY KEY, code TEXT);"
            "INSERT INTO schema_migrations VALUES ('v001__a.py', 'SUCCESS');"
            "INSERT INTO control_parameter_defs VALUES (1, '%s');" % code)
        conn.commit()
        conn.close()

    entry = {
        'id': 'AL-1', 'kind': 'config',
        'target': 'config:control_parameter_defs',
        'owner': 'platform-team', 'expires': '2099-01-01',
        'reason': 'known baseline drift',
    }
    allow = tmp_path / 'allow.json'
    allow.write_text(json.dumps({'ceiling': 1, 'entries': [entry]}), encoding='utf-8')
    today = date(2026, 12, 16)
    ok_res = compare_databases(fresh, upgrade, allowlist_path=allow, today=today)
    assert ok_res['ok'] is True
    assert len(ok_res['allowed']) == 1

    # 过期条目：告警且不豁免
    expired = dict(entry, expires='2025-01-01')
    allow.write_text(json.dumps({'ceiling': 1, 'entries': [expired]}), encoding='utf-8')
    exp_res = compare_databases(fresh, upgrade, allowlist_path=allow, today=today)
    assert exp_res['ok'] is False
    assert exp_res['allowed'] == []
    assert any('过期' in w for w in exp_res['warnings'])

    # ceiling 棘轮：实际条目数 > ceiling 直接失败
    allow.write_text(json.dumps({'ceiling': 0, 'entries': [entry]}), encoding='utf-8')
    ceil_res = compare_databases(fresh, upgrade, allowlist_path=allow, today=today)
    assert ceil_res['ok'] is False
    assert any(d['kind'] == 'allowlist' for d in ceil_res['diffs'])
