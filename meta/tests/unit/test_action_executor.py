import pytest

pytestmark = pytest.mark.integration

# -*- coding: utf-8 -*-
"""
ActionExecutor 集成测试

测试 ActionExecutor, AuditLogger, 层级路径自动计算
"""

import sys
import os
import pytest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))))

from meta.core.action_executor import ActionExecutor, AuditLogger, ActionResult
from meta.tests.shared.db_schema import create_audit_logs
from meta.core.datasource import DataSource, DataSourceType
from meta.core.sql_adapters import SQLiteAdapter
from meta.core.rule_executor import RuleEngine
from meta.core.table_name_validator import register_table_name
from meta.core.models import (
    MetaObject, MetaField, MetaRelation, MetaAction, MetaIndex,
    MetaValidation, MetaComputation,
    FieldType, RelationType, ActionType, RuleType, RuleTrigger, ValidationSeverity
)
from meta.core.models_annotations import SemanticAnnotation
from meta.tests import test_db_support as _tds


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield


@pytest.fixture(scope='function')
def ds(tmp_path_factory):
    """创建测试数据源"""
    data_source = _tds.new_compat_conn()
    # v3.13+ :memory: 不支持，改用临时文件
    db_path = tmp_path_factory.mktemp("test_executor") / "test.db"
    data_source.connect(path=str(db_path))
    # 创建 audit_logs 表（所有测试都需要）
    create_audit_logs(data_source)
    return data_source


@pytest.fixture(scope='function')
def executor_setup(ds):
    """设置ActionExecutor"""
    parent, child = create_test_objects()
    setup_database(ds, parent, child)
    rule_engine = RuleEngine(ds)
    executor = ActionExecutor(ds, rule_engine, audit_enabled=True)
    executor.set_audit_user(user_id=1, user_name="测试用户", ip_address="127.0.0.1")
    return ds, executor, parent


@pytest.fixture(scope='function')
def parent_id(executor_setup):
    """创建测试数据并返回ID"""
    ds, executor, parent = executor_setup
    result = executor.execute(parent, "crud_create", {
        "name": "测试父对象",
        "description": "描述",
        "created_by": "测试用户",
    })
    return result.last_insert_id


def create_test_objects():
    """创建测试对象"""
    parent = MetaObject(
        id="parent",
        name="父对象",
        table_name="parents",
        fields=[
            MetaField(id="id", name="ID", field_type=FieldType.INTEGER, db_column="id", required=True, unique=True),
            MetaField(id="name", name="名称", field_type=FieldType.STRING, db_column="name", required=True),
            MetaField(id="description", name="描述", field_type=FieldType.TEXT, db_column="description"),
            MetaField(id="created_at", name="创建时间", field_type=FieldType.DATETIME, db_column="created_at"),
            MetaField(id="updated_at", name="更新时间", field_type=FieldType.DATETIME, db_column="updated_at"),
            MetaField(id="created_by", name="创建人", field_type=FieldType.STRING, db_column="created_by"),
            MetaField(id="updated_by", name="更新人", field_type=FieldType.STRING, db_column="updated_by"),
        ],
        actions=[
            MetaAction(id="crud_create", name="创建", action_type=ActionType.CRUD, method="POST", path="/api/parents"),
            MetaAction(id="crud_read", name="查询", action_type=ActionType.CRUD, method="GET", path="/api/parents/{id}"),
            MetaAction(id="crud_update", name="更新", action_type=ActionType.CRUD, method="PUT", path="/api/parents/{id}"),
            MetaAction(id="crud_delete", name="删除", action_type=ActionType.CRUD, method="DELETE", path="/api/parents/{id}"),
        ]
    )
    
    child = MetaObject(
        id="child",
        name="子对象",
        table_name="children",
        parent_object="parent",
        fields=[
            MetaField(id="id", name="ID", field_type=FieldType.INTEGER, db_column="id", required=True, unique=True),
            MetaField(id="parent_id", name="父对象ID", field_type=FieldType.INTEGER, db_column="parent_id", required=True),
            MetaField(id="name", name="名称", field_type=FieldType.STRING, db_column="name", required=True),
            MetaField(id="hierarchy_path", name="层级路径", field_type=FieldType.STRING, db_column="hierarchy_path", computed=True, is_hierarchy_path=True, hierarchy_separator="/"),
            MetaField(id="hierarchy_depth", name="层级深度", field_type=FieldType.INTEGER, db_column="hierarchy_depth", computed=True),
            MetaField(id="created_at", name="创建时间", field_type=FieldType.DATETIME, db_column="created_at"),
            MetaField(id="updated_at", name="更新时间", field_type=FieldType.DATETIME, db_column="updated_at"),
            MetaField(id="created_by", name="创建人", field_type=FieldType.STRING, db_column="created_by"),
            MetaField(id="updated_by", name="更新人", field_type=FieldType.STRING, db_column="updated_by"),
        ],
        relations=[
            MetaRelation(
                id="rel1",
                name="关联父对象",
                relation_type=RelationType.PARENT_CHILD,
                target_object="parent",
                cardinality="N:1"
            )
        ],
        actions=[
            MetaAction(id="crud_create", name="创建", action_type=ActionType.CRUD, method="POST", path="/api/children"),
            MetaAction(id="crud_update", name="更新", action_type=ActionType.CRUD, method="PUT", path="/api/children/{id}"),
            MetaAction(id="crud_delete", name="删除", action_type=ActionType.CRUD, method="DELETE", path="/api/children/{id}"),
        ]
    )
    
    return parent, child


def setup_database(ds, parent, child):
    """初始化数据库表"""
    register_table_name(parent.table_name)
    register_table_name(child.table_name)
    
    generator_sql = """
    CREATE TABLE IF NOT EXISTS parents (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL,
        description TEXT,
        created_at TEXT,
        updated_at TEXT,
        created_by TEXT,
        updated_by TEXT
    )
    """
    ds.execute(generator_sql)
    
    child_sql = """
    CREATE TABLE IF NOT EXISTS children (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        parent_id INTEGER NOT NULL,
        name TEXT NOT NULL,
        hierarchy_path TEXT,
        hierarchy_depth INTEGER DEFAULT 0,
        created_at TEXT,
        updated_at TEXT,
        created_by TEXT,
        updated_by TEXT,
        FOREIGN KEY (parent_id) REFERENCES parents(id)
    )
    """
    ds.execute(child_sql)
    
    create_audit_logs(ds)


def test_audit_logger(tmp_path):
    print("\n=== 测试 AuditLogger ===")
    
    ds = _tds.new_compat_conn()
    # v3.13+ :memory: 不支持，改用临时文件
    db_path = tmp_path / "test_audit.db"
    ds.connect(path=str(db_path))
    
    create_audit_logs(ds)
    
    logger = AuditLogger(ds, enabled=True)
    logger.set_user(user_id=1, user_name="测试用户", ip_address="127.0.0.1")
    
    result = logger.log_create("test_obj", 1, {"name": "测试"})
    assert result == True
    
    result = logger.log_update("test_obj", 1, {"name": "旧值"}, {"name": "新值"})
    assert result == True
    
    result = logger.log_delete("test_obj", 1, {"name": "测试"})
    assert result == True
    
    rows = ds.query("SELECT COUNT(*) as cnt FROM audit_logs")
    assert rows[0]["cnt"] >= 3, "应该有至少 3 条审计日志"
    
    print("  审计日志数量: {0}".format(rows[0]["cnt"]))
    print("[PASS] AuditLogger 测试通过")


def test_action_executor_create(tmp_path):
    """测试 ActionExecutor CRUD Create - 使用 fixture 设置"""
    print("\n=== 测试 ActionExecutor CRUD Create ===")
    
    ds = _tds.new_compat_conn()
    # v3.13+ :memory: 不支持，改用临时文件
    db_path = tmp_path / "test_executor_create.db"
    ds.connect(path=str(db_path))
    parent, child = create_test_objects()
    setup_database(ds, parent, child)
    
    rule_engine = RuleEngine(ds)
    executor = ActionExecutor(ds, rule_engine, audit_enabled=True)
    executor.set_audit_user(user_id=1, user_name="测试用户", ip_address="127.0.0.1")
    
    result = executor.execute(parent, "crud_create", {
        "name": "测试父对象",
        "description": "描述",
        "created_by": "测试用户",
    })
    
    assert result.success, "创建应该成功: {0}".format(result.message)
    assert result.last_insert_id is not None
    assert result.last_insert_id > 0
    
    print("  创建结果: {0}".format(result.message))
    print("  ID: {0}".format(result.last_insert_id))
    
    row = ds.find_by_id(parent.table_name, result.last_insert_id)
    assert row is not None
    assert row["name"] == "测试父对象"
    
    print("[PASS] ActionExecutor CRUD Create 测试通过")


def test_action_executor_read(executor_setup, parent_id):
    """测试 ActionExecutor CRUD Read"""
    print("\n=== 测试 ActionExecutor CRUD Read ===")
    
    ds, executor, parent = executor_setup
    
    parent_obj = MetaObject(
        id="parent",
        name="父对象",
        table_name="parents",
        fields=[
            MetaField(id="id", name="ID", field_type=FieldType.INTEGER, db_column="id", required=True, unique=True),
            MetaField(id="name", name="名称", field_type=FieldType.STRING, db_column="name", required=True),
            MetaField(id="description", name="描述", field_type=FieldType.TEXT, db_column="description"),
        ],
        actions=[
            MetaAction(id="crud_read", name="查询", action_type=ActionType.CRUD, method="GET", path="/api/parents/{id}"),
        ]
    )
    
    result = executor.execute(parent_obj, "crud_read", {"id": parent_id})
    
    assert result.success, "读取应该成功"
    assert result.data is not None
    assert result.data.get("name") == "测试父对象"
    
    print("  读取结果: {0}".format(result.data))
    print("[PASS] ActionExecutor CRUD Read 测试通过")


def test_action_executor_update(executor_setup, parent_id):
    """测试 ActionExecutor CRUD Update"""
    print("\n=== 测试 ActionExecutor CRUD Update ===")
    
    ds, executor, parent = executor_setup
    
    parent_obj = MetaObject(
        id="parent",
        name="父对象",
        table_name="parents",
        fields=[
            MetaField(id="id", name="ID", field_type=FieldType.INTEGER, db_column="id", required=True, unique=True),
            MetaField(id="name", name="名称", field_type=FieldType.STRING, db_column="name", required=True),
            MetaField(id="description", name="描述", field_type=FieldType.TEXT, db_column="description"),
            MetaField(id="updated_at", name="更新时间", field_type=FieldType.DATETIME, db_column="updated_at"),
            MetaField(id="updated_by", name="更新人", field_type=FieldType.STRING, db_column="updated_by"),
        ],
        actions=[
            MetaAction(id="crud_update", name="更新", action_type=ActionType.CRUD, method="PUT", path="/api/parents/{id}"),
        ]
    )
    
    result = executor.execute(parent_obj, "crud_update", {
        "id": parent_id,
        "name": "更新后的父对象",
        "description": "更新后的描述",
        "updated_by": "测试用户",
    })
    
    assert result.success, "更新应该成功: {0}".format(result.message)
    
    row = ds.find_by_id(parent_obj.table_name, parent_id)
    assert row["name"] == "更新后的父对象"
    assert row["description"] == "更新后的描述"
    
    print("  更新结果: {0}".format(result.message))
    print("[PASS] ActionExecutor CRUD Update 测试通过")


def test_action_executor_delete(executor_setup, parent_id):
    """测试 ActionExecutor CRUD Delete"""
    print("\n=== 测试 ActionExecutor CRUD Delete ===")
    
    ds, executor, parent = executor_setup
    
    parent_obj = MetaObject(
        id="parent",
        name="父对象",
        table_name="parents",
        fields=[
            MetaField(id="id", name="ID", field_type=FieldType.INTEGER, db_column="id", required=True, unique=True),
        ],
        actions=[
            MetaAction(id="crud_delete", name="删除", action_type=ActionType.CRUD, method="DELETE", path="/api/parents/{id}"),
        ]
    )
    
    result = executor.execute(parent_obj, "crud_delete", {"id": parent_id})
    
    assert result.success, "删除应该成功: {0}".format(result.message)
    
    row = ds.find_by_id(parent_obj.table_name, parent_id)
    assert row is None, "记录应该已被删除"
    
    print("  删除结果: {0}".format(result.message))
    print("[PASS] ActionExecutor CRUD Delete 测试通过")


def test_action_executor_audit_log(ds):
    """测试 ActionExecutor 审计日志"""
    print("\n=== 测试 ActionExecutor 审计日志 ===")
    
    logger = AuditLogger(ds, enabled=True)
    logger.set_user(user_id=1, user_name="测试用户", ip_address="127.0.0.1")
    
    logger.log_create("test_obj", 1, {"name": "测试创建"})
    logger.log_update("test_obj", 1, {"name": "旧值"}, {"name": "新值"})
    logger.log_delete("test_obj", 1, {"name": "测试删除"})
    
    rows = ds.query("SELECT * FROM audit_logs ORDER BY id")
    
    print("  审计日志数量: {0}".format(len(rows)))
    for row in rows:
        print("    {0}: {1} (object_type={2}, object_id={3})".format(
            row["action"], row.get("field_name", ""), row["object_type"], row["object_id"]
        ))
    
    assert len(rows) >= 3, "应该有至少 3 条审计日志 (create, update, delete)"
    
    print("[PASS] ActionExecutor 审计日志测试通过")


class TestReadonlyAlwaysOnCreate:
    """[P0-8a B1] 创建口剥离 readonly_always，豁免 parent_key / context_field。"""

    @staticmethod
    def _field(field_id, *, default=None, readonly=False, parent_key=False,
               context_field=False, field_type=FieldType.STRING):
        return MetaField(
            id=field_id, name=field_id, field_type=field_type, db_column=field_id,
            default=default,
            semantics=SemanticAnnotation(
                readonly_always=readonly,
                parent_key=parent_key,
                context_field=context_field,
            ),
        )

    def test_create_strips_projection_fields(self, executor_setup):
        """投影/派生只读字段丢弃调用方传值，保留 YAML 默认值。"""
        _, executor, _ = executor_setup
        fields = [
            self._field('name'),
            self._field('lifecycle_status', default='DRAFT', readonly=True),
            self._field('card_seq', default=1, readonly=True, field_type=FieldType.INTEGER),
            self._field('low_value_flag', default=False, readonly=True, field_type=FieldType.BOOLEAN),
            self._field('location_id', readonly=True, field_type=FieldType.INTEGER),
        ]
        data = executor._prepare_data(fields, {
            'name': 'EQ-1',
            'lifecycle_status': 'IN_SERVICE',
            'card_seq': 99,
            'low_value_flag': True,
            'location_id': 123,
        }, for_create=True)

        assert data['name'] == 'EQ-1'
        assert data['lifecycle_status'] == 'DRAFT'
        assert data['card_seq'] == 1
        assert data['low_value_flag'] is False
        assert 'location_id' not in data

    def test_create_keeps_parent_key_and_context_field(self, executor_setup):
        """结构父键（parent_key / context_field）创建期仍接受调用方传值。"""
        _, executor, _ = executor_setup
        fields = [
            self._field('version_id', readonly=True, parent_key=True,
                        context_field=True, field_type=FieldType.INTEGER),
        ]
        data = executor._prepare_data(fields, {'version_id': 7}, for_create=True)
        assert data['version_id'] == 7

    def test_update_still_strips_readonly(self, executor_setup):
        """更新口行为不变：只读字段一律剔除。"""
        _, executor, _ = executor_setup
        fields = [
            self._field('name'),
            self._field('lifecycle_status', readonly=True),
        ]
        data = executor._prepare_data(fields, {
            'name': 'EQ-1',
            'lifecycle_status': 'IN_SERVICE',
        }, for_update=True)
        assert data['name'] == 'EQ-1'
        assert 'lifecycle_status' not in data


def _setup_person_duplicate_db(ds):
    """[P0-4 §3.6] 建人前置查重所需的最小表结构。"""
    ds.execute("""CREATE TABLE IF NOT EXISTS parties (
        id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT, name TEXT,
        party_type TEXT, status TEXT)""")
    ds.execute("""CREATE TABLE IF NOT EXISTS person_profiles (
        id INTEGER PRIMARY KEY AUTOINCREMENT, party_id INTEGER, email TEXT)""")
    ds.execute("""CREATE TABLE IF NOT EXISTS person_identifications (
        id INTEGER PRIMARY KEY AUTOINCREMENT, person_id INTEGER,
        id_type TEXT, id_number_hash TEXT)""")
    ds.execute("""CREATE TABLE IF NOT EXISTS employees (
        id INTEGER PRIMARY KEY AUTOINCREMENT, person_profile_id INTEGER)""")
    ds.execute("""CREATE TABLE IF NOT EXISTS external_workers (
        id INTEGER PRIMARY KEY AUTOINCREMENT, person_id INTEGER,
        birth_date TEXT, name TEXT)""")
    ds.insert('parties', {'id': 100, 'code': 'P100', 'name': '张三',
                          'party_type': 'person', 'status': 'active'})
    ds.insert('parties', {'id': 200, 'code': 'P200', 'name': '张三重复',
                          'party_type': 'person', 'status': 'active'})
    ds.insert('person_identifications', {'person_id': 100, 'id_type': 'passport',
                                         'id_number_hash': 'HASH-A'})
    ds.insert('person_identifications', {'person_id': 200, 'id_type': 'passport',
                                         'id_number_hash': 'HASH-A'})
    register_table_name('parties')
    register_table_name('person_profiles')
    register_table_name('person_identifications')
    register_table_name('employees')
    register_table_name('external_workers')


def _external_worker_object():
    return MetaObject(
        id="external_worker",
        name="外部人员",
        table_name="external_workers",
        fields=[
            MetaField(id="id", name="ID", field_type=FieldType.INTEGER,
                      db_column="id", required=True, unique=True),
            MetaField(id="person_id", name="人员", field_type=FieldType.INTEGER,
                      db_column="person_id", required=True),
            MetaField(id="name", name="姓名", field_type=FieldType.STRING,
                      db_column="name", required=True),
        ],
        actions=[
            MetaAction(id="crud_create", name="创建", action_type=ActionType.CRUD,
                       method="POST", path="/api/external_workers"),
        ],
    )


def test_create_blocks_duplicate_person_identity(tmp_path):
    """[P0-4 §3.6] 同证件已挂到其它 party 时，建外部人员被阻断。"""
    ds = _tds.new_compat_conn()
    ds.connect(path=str(tmp_path / "person_dup.db"))
    create_audit_logs(ds)
    _setup_person_duplicate_db(ds)
    executor = ActionExecutor(ds, RuleEngine(ds), audit_enabled=True)

    from meta.services.employee_compliance_service import (
        check_create_person_duplicate,
    )
    assert len(ds.query("SELECT id FROM person_identifications")) == 2
    assert len(ds.query("SELECT id FROM parties")) == 2
    assert check_create_person_duplicate(
        ds, 'external_worker', {'person_id': 200}) is not None

    result = executor.execute(_external_worker_object(), "crud_create",
                              {"person_id": 200, "name": "张三重复"})

    assert not result.success
    assert result.error == "PERSON_IDENTITY_DUPLICATE"
    assert ds.query("SELECT COUNT(*) AS c FROM external_workers")[0]["c"] == 0


def test_create_allows_unique_person_identity(tmp_path):
    """[P0-4 §3.6] 无重复证件时正常创建。"""
    ds = _tds.new_compat_conn()
    ds.connect(path=str(tmp_path / "person_ok.db"))
    create_audit_logs(ds)
    _setup_person_duplicate_db(ds)
    ds.insert('parties', {'id': 300, 'code': 'P300', 'name': '王五',
                          'party_type': 'person', 'status': 'active'})
    executor = ActionExecutor(ds, RuleEngine(ds), audit_enabled=True)

    result = executor.execute(_external_worker_object(), "crud_create",
                              {"person_id": 300, "name": "王五"})

    assert result.success, result.message
    assert ds.query("SELECT COUNT(*) AS c FROM external_workers")[0]["c"] == 1


def _setup_worker_condition_db(ds):
    """[P1 §11.2] 工作条件变更触发分类复核所需的最小表结构。"""
    ds.execute("""CREATE TABLE IF NOT EXISTS external_workers (
        id INTEGER PRIMARY KEY AUTOINCREMENT, tenant_id INTEGER DEFAULT 1,
        person_id INTEGER, name TEXT, worker_category TEXT,
        engagement_id INTEGER, work_location_id INTEGER,
        start_date TEXT, end_date TEXT, status TEXT)""")
    ds.insert('external_workers', {
        'id': 1, 'tenant_id': 1, 'person_id': 100, 'name': '张三',
        'worker_category': 'contractor', 'engagement_id': 10,
        'work_location_id': 20, 'start_date': '2026-01-01',
        'end_date': '2026-12-31', 'status': 'active',
    })
    register_table_name('external_workers')


def _external_worker_update_object():
    return MetaObject(
        id="external_worker",
        name="外部人员",
        table_name="external_workers",
        fields=[
            MetaField(id="id", name="ID", field_type=FieldType.INTEGER,
                      db_column="id", required=True, unique=True),
            MetaField(id="name", name="姓名", field_type=FieldType.STRING,
                      db_column="name"),
            MetaField(id="worker_category", name="用工类别",
                      field_type=FieldType.STRING, db_column="worker_category"),
            MetaField(id="engagement_id", name="用工单",
                      field_type=FieldType.INTEGER, db_column="engagement_id"),
        ],
        actions=[
            MetaAction(id="crud_update", name="更新", action_type=ActionType.CRUD,
                       method="PUT", path="/api/external_workers/{id}"),
        ],
    )


def test_update_work_condition_triggers_classification_review(
        tmp_path, monkeypatch):
    """[P1 §11.2] 工作条件字段变化 → 自动生成分类复核待办。"""
    from meta.services import external_worker_classification_service as svc

    calls = []
    monkeypatch.setattr(
        svc, 'handle_work_condition_change',
        lambda data_source, **kwargs: calls.append(kwargs) or {'requested': 1})

    ds = _tds.new_compat_conn()
    ds.connect(path=str(tmp_path / "worker_review.db"))
    create_audit_logs(ds)
    _setup_worker_condition_db(ds)
    executor = ActionExecutor(ds, RuleEngine(ds), audit_enabled=True)
    obj = _external_worker_update_object()

    result = executor.execute(obj, "crud_update", {
        "id": 1, "worker_category": "employee"})

    assert result.success, result.message
    assert len(calls) == 1
    assert calls[0]['external_worker_id'] == 1
    assert calls[0]['changed_fields'] == ['worker_category']
    assert calls[0]['requested_by'] == 'system'


def test_update_without_condition_change_skips_review(tmp_path, monkeypatch):
    """[P1 §11.2] 非工作条件字段变化不触发复核。"""
    from meta.services import external_worker_classification_service as svc

    calls = []
    monkeypatch.setattr(
        svc, 'handle_work_condition_change',
        lambda data_source, **kwargs: calls.append(kwargs) or {'requested': 1})

    ds = _tds.new_compat_conn()
    ds.connect(path=str(tmp_path / "worker_no_review.db"))
    create_audit_logs(ds)
    _setup_worker_condition_db(ds)
    executor = ActionExecutor(ds, RuleEngine(ds), audit_enabled=True)

    result = executor.execute(_external_worker_update_object(), "crud_update", {
        "id": 1, "name": "张三改名"})

    assert result.success, result.message
    assert calls == []


def run_all_tests():
    print("=" * 60)
    print("ActionExecutor 集成测试")
    print("=" * 60)
    
    test_audit_logger()
    
    ds, executor, parent_id = test_action_executor_create()
    test_action_executor_read(ds, executor, parent_id)
    test_action_executor_update(ds, executor, parent_id)
    test_action_executor_delete(ds, executor, parent_id)
    test_action_executor_audit_log(ds)
    
    print("\n" + "=" * 60)
    print("所有测试通过！")
    print("=" * 60)


if __name__ == "__main__":
    run_all_tests()
