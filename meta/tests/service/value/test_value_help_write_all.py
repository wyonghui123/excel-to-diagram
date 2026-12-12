# -*- coding: utf-8 -*-
"""value_help 写入层校验 — 合并自 write_guard 与 write_validation（2026-12-08）

本文件由两个同域测试文件机械合并而成，涵盖写入层两道校验：
1. `test_value_help_write_guard.py`（批量写入口拦截，C3 / P2-2 验收）：
   - `ManageService.batch_create` / `batch_update` 在落库前逐行校验 value_help：
     all_or_none=True 任一行非法 ⇒ 整批拒绝，`errors` 带 `第 N 行` 定位，
     且 executor 一次都不被调用（不落库）；
     all_or_none=False 非法行被跳过并计入 failed，合法行照常写入。
   - P2-2 验收：`sales_order.salesperson_id` 的判据来自 YAML（SSOT），
     停用的销售员应被拒。
2. `test_value_help_write_validation.py`（读写两侧同一判据）：
   - 校验开关走 `get_validation_flag`，查询键走 `source.value_field`，
     条件走 `source.value_filter`，与读侧共用 `parse_value_filter_conditions`。

判据只在字段的 value_help 上声明一次；本文件同时断言「下拉里能选到的 =
保存时能接受的」这一等价关系。
"""

import os
import sys

# conftest 的 raw SQL 门禁会整文件跳过（建表/播种需要 DDL+DML）；
# 按仓库既有惯例在导入期打开 escape hatch。
os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
)))
sys.path.insert(0, PROJECT_ROOT)

from meta.core.action_executor import ActionResult
from meta.core.models import FieldType, MetaField, MetaObject, registry
from meta.core.models_value_help import (
    ValueHelpBehavior,
    ValueHelpConfig,
    ValueHelpSource,
)
from meta.core.sql_adapters import SQLiteAdapter
from meta.core.table_name_validator import register_table_name
from meta.core.value_help_accessor import (
    parse_value_filter_conditions,
    validate_value_helps,
)
from meta.core.yaml_loader import load_yaml_file
from meta.services.manage_service import ManageService

_SCHEMA_DIR = os.path.join(PROJECT_ROOT, 'meta', 'schemas')

TARGET_BO = 't10_wh_guard_uom'
GUARD_BO = 't10_wh_guard_item'


# ---------------------------------------------------------------- fake infra

class _FakeCursor:
    def __init__(self, row):
        self._row = row

    def fetchone(self):
        return self._row


class _NullTransaction:
    def __enter__(self):
        return None

    def __exit__(self, exc_type, exc, tb):
        return False


class _FakeDataSource:
    """固定 count 的假数据源。

    - count 给定时：任何查询都返回该 count；
    - valid_values 给定时：按查询参数首个值判断是否命中（用于构造 mixed 行）。
    """

    def __init__(self, count=0, valid_values=None):
        self.count = count
        self.valid_values = valid_values
        self.calls = []

    def execute(self, sql, params=None):
        self.calls.append((sql, list(params or [])))
        if self.valid_values is not None:
            first = (params or [None])[0]
            return _FakeCursor((1 if first in self.valid_values else 0,))
        return _FakeCursor((self.count,))

    def transaction(self):
        return _NullTransaction()


class _RecordingExecutor:
    """记录 execute 调用，默认成功。"""

    def __init__(self):
        self.calls = []

    def execute(self, meta_obj, action, data, skip_rules=False):
        self.calls.append((meta_obj.id, action, dict(data), skip_rules))
        return ActionResult(success=True)


def _make_service(ds, executor):
    """绕过 RuleEngine/ActionExecutor 构造（会触碰审计库），只注入被测依赖。"""
    service = ManageService.__new__(ManageService)
    service.data_source = ds
    service.executor = executor
    service.notification_service = None
    return service


# ---------------------------------------------------------------- fixtures

def _make_target_obj():
    return MetaObject(
        id=TARGET_BO,
        name='候选集',
        table_name=TARGET_BO,
        fields=[
            MetaField(id='id', name='ID', field_type=FieldType.INTEGER, db_column='id'),
            MetaField(id='code', name='编码', field_type=FieldType.STRING, db_column='code'),
            MetaField(id='status', name='状态', field_type=FieldType.STRING, db_column='status'),
        ],
    )


def _make_guard_obj():
    vh = ValueHelpConfig(
        source=ValueHelpSource(
            type='bo',
            target_bo=TARGET_BO,
            value_field='code',
            value_filter={'status': 'active'},
        ),
        behavior=ValueHelpBehavior(validation=True),
    )
    return MetaObject(
        id=GUARD_BO,
        name='批量写校验对象',
        table_name=GUARD_BO,
        fields=[
            MetaField(id='id', name='ID', field_type=FieldType.INTEGER, db_column='id'),
            MetaField(
                id='uom_code',
                name='计量单位',
                field_type=FieldType.STRING,
                db_column='uom_code',
                value_help=vh,
            ),
        ],
    )


@pytest.fixture(scope='module', autouse=True)
def register_test_objects():
    registry.register(_make_target_obj())
    registry.register(_make_guard_obj())
    yield


@pytest.fixture
def salesperson_registered():
    """P2-2 用例需要 target_bo=salesperson 可解析；用最小对象并复原注册表。"""
    previous = registry.get('salesperson')
    registry.register(MetaObject(
        id='salesperson',
        name='销售员',
        table_name='salesperson',
        fields=[
            MetaField(id='id', name='ID', field_type=FieldType.INTEGER, db_column='id'),
            MetaField(id='status', name='状态', field_type=FieldType.STRING, db_column='status'),
            MetaField(id='name', name='姓名', field_type=FieldType.STRING, db_column='name'),
        ],
    ))
    yield
    if previous is not None:
        registry.register(previous)
    else:
        registry.unregister('salesperson')


# ---------------------------------------------------------------- batch_create

class TestBatchCreateValueHelpGuard:

    def test_all_or_none_rejects_whole_batch_and_writes_nothing(self):
        ds = _FakeDataSource(count=0)
        executor = _RecordingExecutor()
        service = _make_service(ds, executor)

        result = service.batch_create(
            GUARD_BO,
            [{'id': 1, 'uom_code': 'BAD-1'}, {'id': 2, 'uom_code': 'BAD-2'}],
            all_or_none=True,
        )

        assert result.success_count == 0
        assert result.failed_count == 2
        assert executor.calls == [], '整批拒绝时不得调用 executor（不落库）'
        assert result.errors[0].startswith('第 1 行:')
        assert result.errors[1].startswith('第 2 行:')

    def test_all_or_none_passes_when_values_exist(self):
        ds = _FakeDataSource(count=1)
        executor = _RecordingExecutor()
        service = _make_service(ds, executor)

        result = service.batch_create(
            GUARD_BO,
            [{'id': 1, 'uom_code': 'GOOD-1'}, {'id': 2, 'uom_code': 'GOOD-2'}],
            all_or_none=True,
        )

        assert result.failed_count == 0
        assert result.success_count == 2
        assert [c[1] for c in executor.calls] == ['crud_create', 'crud_create']

    def test_non_all_or_none_skips_invalid_rows(self):
        ds = _FakeDataSource(valid_values={'GOOD-2'})
        executor = _RecordingExecutor()
        service = _make_service(ds, executor)

        result = service.batch_create(
            GUARD_BO,
            [{'id': 1, 'uom_code': 'BAD-1'}, {'id': 2, 'uom_code': 'GOOD-2'}],
            all_or_none=False,
        )

        assert result.success_count == 1
        assert result.failed_count == 1
        assert result.errors[0].startswith('第 1 行:')
        assert len(executor.calls) == 1
        assert executor.calls[0][2]['uom_code'] == 'GOOD-2'


# ---------------------------------------------------------------- batch_update

class TestBatchUpdateValueHelpGuard:

    def test_all_or_none_rejects_and_writes_nothing(self):
        ds = _FakeDataSource(count=0)
        executor = _RecordingExecutor()
        service = _make_service(ds, executor)

        result = service.batch_update(
            GUARD_BO,
            [{'id': 1, 'uom_code': 'BAD-1'}],
            all_or_none=True,
        )

        assert result.success_count == 0
        assert result.failed_count == 1
        assert executor.calls == [], '整批拒绝时不得调用 executor（不落库）'
        assert result.errors[0].startswith('第 1 行:')

    def test_non_all_or_none_skips_invalid_rows(self):
        ds = _FakeDataSource(valid_values={'GOOD-2'})
        executor = _RecordingExecutor()
        service = _make_service(ds, executor)

        result = service.batch_update(
            GUARD_BO,
            [{'id': 1, 'uom_code': 'BAD-1'}, {'id': 2, 'uom_code': 'GOOD-2'}],
            all_or_none=False,
        )

        assert result.success_count == 1
        assert result.failed_count == 1
        assert result.errors[0].startswith('第 1 行:')
        assert [c[1] for c in executor.calls] == ['crud_update']
        assert executor.calls[0][2]['id'] == 2


# ---------------------------------------------------------------- P2-2 验收

class TestSalesOrderSalespersonValueHelp:
    """salesperson_id 的判据只声明在 YAML；这里断言声明本身 + 执行效果。"""

    @staticmethod
    def _load_sales_order():
        return load_yaml_file(os.path.join(_SCHEMA_DIR, 'sales_order.yaml'))

    @staticmethod
    def _salesperson_field(meta_obj):
        return next(f for f in meta_obj.fields if f.id == 'salesperson_id')

    def test_yaml_declares_active_only_strict_judge(self):
        field = self._salesperson_field(self._load_sales_order())
        vh = field.value_help
        assert vh is not None
        assert vh.source.target_bo == 'salesperson'
        assert vh.source.value_field == 'id'
        assert vh.source.value_filter == {'status': 'active'}
        assert vh.behavior is not None and vh.behavior.validation is True
        assert vh.behavior.binding_strength == 'strict'

    def test_inactive_salesperson_rejected_by_yaml_judge(self, salesperson_registered):
        ds = _FakeDataSource(count=0)

        errors = validate_value_helps(
            ds, self._load_sales_order(), {'salesperson_id': 999}
        )

        assert len(errors) == 1
        assert '999' in errors[0]

    def test_active_salesperson_accepted(self, salesperson_registered):
        ds = _FakeDataSource(count=1)

        errors = validate_value_helps(
            ds, self._load_sales_order(), {'salesperson_id': 999}
        )

        assert errors == []


# ================================================================ 合并自 test_value_help_write_validation.py
# ---- 常量（TARGET_BO 与 write_guard 同名但语义不同，追加侧改名 TARGET_BO_VALIDATION） ----

TARGET_BO_VALIDATION = "t10_vh_uom"
ITEM_BO = "t10_vh_item"

# 候选集：id / code / status 三列，覆盖 active / inactive / frozen / closed / NULL / cancelled
UOM_ROWS = [
    (1, "UOM-1", "active"),
    (2, "UOM-2", "inactive"),
    (3, "UOM-3", "frozen"),
    (4, "UOM-4", "closed"),
    (5, "UOM-5", None),
    (6, "UOM-6", "cancelled"),
]


# ---- Fixtures ----

@pytest.fixture(scope="module")
def ds(tmp_path_factory):
    data_source = SQLiteAdapter()
    db_path = tmp_path_factory.mktemp("test_value_help_validation") / "test.db"
    data_source.connect(path=str(db_path))

    data_source.execute("""
        CREATE TABLE IF NOT EXISTS t10_vh_uom (
            id INTEGER PRIMARY KEY,
            code TEXT,
            status TEXT
        )
    """)
    register_table_name(TARGET_BO_VALIDATION)

    target_obj = MetaObject(
        id=TARGET_BO_VALIDATION,
        name="值帮助候选集",
        table_name=TARGET_BO_VALIDATION,
        fields=[
            MetaField(id="id", name="ID", field_type=FieldType.INTEGER, db_column="id"),
            MetaField(id="code", name="编码", field_type=FieldType.STRING, db_column="code"),
            MetaField(id="status", name="状态", field_type=FieldType.STRING, db_column="status"),
        ],
    )
    registry.register(target_obj)

    yield data_source
    data_source.disconnect()


@pytest.fixture(autouse=True)
def reset_rows(ds):
    ds.execute("DELETE FROM t10_vh_uom")
    for row in UOM_ROWS:
        ds.execute(
            "INSERT INTO t10_vh_uom (id, code, status) VALUES (?, ?, ?)",
            row,
        )


@pytest.fixture(scope="module")
def service(ds):
    return ManageService(ds)


# ---- Helpers ----

def _make_vh(
    value_field="code",
    value_filter=None,
    behavior_validation=True,
    legacy_validation=None,
    validation_message="",
):
    """构造 value_help 声明。

    behavior_validation=None → 不声明 behavior（走旧版顶层 validation 兼容位）
    """
    source = ValueHelpSource(
        type="bo",
        target_bo=TARGET_BO_VALIDATION,
        value_field=value_field,
        value_filter=value_filter or {},
    )
    behavior = (
        ValueHelpBehavior(validation=behavior_validation)
        if behavior_validation is not None
        else None
    )
    vh = ValueHelpConfig(
        source=source,
        behavior=behavior,
        validation_message=validation_message,
    )
    if legacy_validation is not None:
        vh.validation = legacy_validation
    return vh


def _make_item_obj(value_help):
    return MetaObject(
        id=ITEM_BO,
        name="值帮助写校验对象",
        table_name=ITEM_BO,
        fields=[
            MetaField(id="id", name="ID", field_type=FieldType.INTEGER, db_column="id"),
            MetaField(
                id="uom_code",
                name="计量单位",
                field_type=FieldType.STRING,
                db_column="uom_code",
                value_help=value_help,
            ),
        ],
    )


def _validate(service, vh, value):
    obj = _make_item_obj(vh)
    return service._validate_value_helps(obj, {"id": 100, "uom_code": value})


# ---- 声明解析（辅助函数单测） ----

class TestParseValueFilterConditions:
    """value_filter 后缀 → 操作符 的唯一解释点"""

    def test_suffix_operators(self):
        conditions = parse_value_filter_conditions({
            "a__in": "x,y",
            "b__notin": "m,n",
            "c__like": "%foo%",
            "d__gte": 10,
            "e__lte": 20,
        })
        assert ("a", "in", ["x", "y"]) in conditions
        assert ("b", "not_in", ["m", "n"]) in conditions
        assert ("c", "like", "%foo%") in conditions
        assert ("d", "ge", 10) in conditions
        assert ("e", "le", 20) in conditions

    def test_plain_key_is_eq_and_none_is_is_null(self):
        conditions = parse_value_filter_conditions({"status": "active", "deleted_at": None})
        assert ("status", "eq", "active") in conditions
        assert ("deleted_at", "is_null", None) in conditions

    def test_list_value_for_in(self):
        conditions = parse_value_filter_conditions({"status__in": ["active", "frozen"]})
        assert conditions == [("status", "in", ["active", "frozen"])]


# ---- 写侧校验：按 value_field + value_filter 查询 ----

class TestValueHelpWriteValidation:

    def test_active_value_accepted(self, service):
        vh = _make_vh(value_filter={"status": "active"})
        assert _validate(service, vh, "UOM-1") == []

    def test_inactive_value_rejected_by_filter(self, service):
        vh = _make_vh(value_filter={"status": "active"})
        errors = _validate(service, vh, "UOM-2")
        assert len(errors) == 1
        assert "UOM-2" in errors[0]

    def test_queries_value_field_not_id(self, service):
        """候选集收窄到 status=active，只剩 id=1/code=UOM-1 一行。

        FK 存的是 code（非 id）：传 id 命中的值 '2' 不应被接受，
        传 code 命中的值 'UOM-1' 才应被接受 —— 证明按 value_field 查。
        """
        vh = _make_vh(value_field="code", value_filter={"status": "active"})
        assert _validate(service, vh, "UOM-1") == []
        assert len(_validate(service, vh, "2")) == 1

    def test_in_filter(self, service):
        vh = _make_vh(value_filter={"status__in": "active,frozen"})
        assert _validate(service, vh, "UOM-1") == []
        assert _validate(service, vh, "UOM-3") == []
        assert len(_validate(service, vh, "UOM-2")) == 1
        assert len(_validate(service, vh, "UOM-4")) == 1

    def test_not_in_filter(self, service):
        vh = _make_vh(value_filter={"status__notin": "closed,cancelled"})
        assert _validate(service, vh, "UOM-1") == []
        assert _validate(service, vh, "UOM-3") == []
        assert len(_validate(service, vh, "UOM-4")) == 1
        assert len(_validate(service, vh, "UOM-6")) == 1

    def test_is_null_filter(self, service):
        vh = _make_vh(value_filter={"status": None})
        assert _validate(service, vh, "UOM-5") == []
        assert len(_validate(service, vh, "UOM-1")) == 1

    def test_validation_message_used(self, service):
        vh = _make_vh(
            value_filter={"status": "active"},
            validation_message="该计量单位已停用，不能选择",
        )
        errors = _validate(service, vh, "UOM-2")
        assert errors == ["该计量单位已停用，不能选择"]

    def test_legacy_top_level_validation_still_works(self, service):
        """未声明 behavior 时，回落旧版顶层 validation=True（兼容位）"""
        vh = _make_vh(
            value_filter={"status": "active"},
            behavior_validation=None,
            legacy_validation=True,
        )
        assert len(_validate(service, vh, "UOM-2")) == 1

    def test_both_switches_off_skips_validation(self, service):
        vh = _make_vh(
            value_filter={"status": "active"},
            behavior_validation=False,
            legacy_validation=False,
        )
        assert _validate(service, vh, "UOM-2") == []

    def test_empty_value_skipped(self, service):
        vh = _make_vh(value_filter={"status": "active"})
        obj = _make_item_obj(vh)
        assert service._validate_value_helps(obj, {"id": 100, "uom_code": ""}) == []
        assert service._validate_value_helps(obj, {"id": 100, "uom_code": None}) == []
