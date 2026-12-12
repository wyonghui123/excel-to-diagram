# ALLOW_RAW_SQL: write_guard 源文件内联 SQL 均为检查器夹具字符串，不连库执行
# -*- coding: utf-8 -*-
"""平台门禁单测合并版（无 pytestmark）。

覆盖:
- FR-011 平台模块 import 门禁 + NFR-005 三个回滚开关
  （白名单精确 / 前缀 / `from 包 import 子模块` 命中；越界 import 加载期失败；
  真实 apps/ 全部通过；register_apps 启动期拒绝；三开关取值与独立性）
- 响应契约、事务守卫、权限 gate 的 strict / shadow / off 行为
- [P4-6 2026-11-24] 绕过平台层写入检查（repo_audit / raw_sql / raw_write）
- [P4-3 2026-11-23] G6 taxonomy 约束检查（spec-p4 §3）

合并来源: test_platform_boundary.py / test_platform_write_guard.py /
          test_platform_taxonomy.py
"""
import pytest
import yaml
from flask import Flask

from meta.api._response_contract import (
    ResponseContractViolation,
    json_response,
    ok,
)
from meta.core import platform_flags
from meta.core.app_loader import (
    AppManifestError,
    discover_apps,
    load_manifest,
    validate_platform_imports,
)
from meta.core.app_registry import AppRegistrationError, register_apps
from meta.core.bo_framework import TransactionBoundaryError, _check_write_tx_scope
from meta.core.permission_gate import evaluate, evaluate_code
from meta.core.platform_flags import (
    ENV_PERMISSION_GATE,
    ENV_STRICT_CONTRACT,
    ENV_TX_GUARD,
    OFF,
    SHADOW,
    STRICT,
    contract_mode,
    permission_gate_mode,
    tx_guard_mode,
)
from meta.tools import platform_check

FLAGS = (ENV_STRICT_CONTRACT, ENV_TX_GUARD, ENV_PERMISSION_GATE)


# ── 来源 test_platform_boundary.py：FR-011 import 门禁 + NFR-005 回滚开关 ──

def _clear_flags(monkeypatch):
    for name in FLAGS:
        monkeypatch.delenv(name, raising=False)


def _write_app(tmp_path, app_id, *, allowed=None, files=None):
    """造一个最小应用包（app.yaml + 指定源码文件）。"""
    app = {"id": app_id, "name": "边界门禁测试应用", "version": "1.0.0"}
    if allowed is not None:
        app["allowed_platform_modules"] = allowed
    app_dir = tmp_path / app_id
    app_dir.mkdir(parents=True, exist_ok=True)
    (app_dir / "app.yaml").write_text(
        yaml.safe_dump({"app": app}, allow_unicode=True), encoding="utf-8"
    )
    for rel, source in (files or {}).items():
        path = app_dir / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8")
    return app_dir


class TestImportGate:
    """FR-011：allowed_platform_modules 的加载期执行点"""

    def test_allowed_exact_module_passes(self, tmp_path):
        app_dir = _write_app(
            tmp_path, "ok_app", allowed=["meta.core.datasource"],
            files={"blueprints/api.py": "from meta.core.datasource import resolve_data_source\n"},
        )
        assert validate_platform_imports(load_manifest(app_dir)) is None

    def test_allowed_prefix_covers_submodule(self, tmp_path):
        app_dir = _write_app(
            tmp_path, "prefix_app", allowed=["meta.core"],
            files={"helper.py": "import meta.core.bo_framework.engine\n"},
        )
        assert validate_platform_imports(load_manifest(app_dir)) is None

    def test_from_package_import_allowed_when_submodule_declared(self, tmp_path):
        app_dir = _write_app(
            tmp_path, "from_app", allowed=["meta.core.datasource"],
            files={"helper.py": "from meta.core import datasource\n"},
        )
        assert validate_platform_imports(load_manifest(app_dir)) is None

    def test_nested_import_is_scanned(self, tmp_path):
        app_dir = _write_app(
            tmp_path, "nested_app", allowed=["meta.core.datasource"],
            files={"api.py": (
                "def handler():\n"
                "    from meta.core.action_executor import ActionRegistry\n"
                "    return ActionRegistry\n"
            )},
        )
        with pytest.raises(AppManifestError, match="action_executor"):
            validate_platform_imports(load_manifest(app_dir))

    def test_unauthorized_import_raises_with_app_and_module(self, tmp_path):
        app_dir = _write_app(
            tmp_path, "bad_app", allowed=[],
            files={"blueprints/api.py": "import meta.core.bo_framework\n"},
        )
        with pytest.raises(AppManifestError) as exc:
            validate_platform_imports(load_manifest(app_dir))
        message = str(exc.value)
        assert "bad_app" in message
        assert "meta.core.bo_framework" in message
        assert "allowed_platform_modules" in message

    def test_all_real_apps_pass_gate(self):
        manifests = discover_apps()
        assert manifests, "apps/ 目录应至少有一个应用包"
        for manifest in manifests.values():
            validate_platform_imports(manifest)

    def test_register_apps_aborts_on_violation(self, tmp_path):
        _write_app(
            tmp_path, "violating_app", allowed=[],
            files={"helper.py": "from meta.core.models import registry\n"},
        )
        with pytest.raises(AppRegistrationError, match="import 门禁"):
            register_apps(
                Flask("import_gate_probe"),
                app_ids=["violating_app"],
                apps_root=tmp_path,
                register_schemas=False,
            )


class TestPlatformFlags:
    """NFR-005：三个开关的取值与默认值"""

    def test_defaults(self, monkeypatch):
        _clear_flags(monkeypatch)
        assert contract_mode() == SHADOW
        assert tx_guard_mode() == SHADOW
        assert permission_gate_mode() == STRICT

    def test_each_switch_parses_strict_and_off(self, monkeypatch):
        pairs = (
            (ENV_STRICT_CONTRACT, contract_mode),
            (ENV_TX_GUARD, tx_guard_mode),
            (ENV_PERMISSION_GATE, permission_gate_mode),
        )
        for name, getter in pairs:
            _clear_flags(monkeypatch)
            monkeypatch.setenv(name, "1")
            assert getter() == STRICT
            monkeypatch.setenv(name, "0")
            assert getter() == OFF

    def test_invalid_value_falls_back_to_default(self):
        assert platform_flags.parse_mode("bogus", SHADOW, "X") == SHADOW
        assert platform_flags.parse_mode("", STRICT, "X") == STRICT

    def test_switches_are_independent(self, monkeypatch):
        _clear_flags(monkeypatch)
        monkeypatch.setenv(ENV_STRICT_CONTRACT, "1")
        assert contract_mode() == STRICT
        assert tx_guard_mode() == SHADOW
        assert permission_gate_mode() == STRICT


class TestContractGuard:
    """PLATFORM_STRICT_CONTRACT"""

    @pytest.fixture
    def app_ctx(self):
        app = Flask("contract_guard_probe")
        with app.app_context():
            yield app

    def test_default_shadow_allows(self, monkeypatch, app_ctx):
        _clear_flags(monkeypatch)
        response, status = json_response({"items": []})
        assert status == 200
        assert response.get_json() == {"items": []}

    def test_strict_rejects_json_response(self, monkeypatch, app_ctx):
        monkeypatch.setenv(ENV_STRICT_CONTRACT, "1")
        with pytest.raises(ResponseContractViolation, match="json_response"):
            json_response({"items": []})

    def test_strict_rejects_list_in_ok(self, monkeypatch, app_ctx):
        monkeypatch.setenv(ENV_STRICT_CONTRACT, "strict")
        with pytest.raises(ResponseContractViolation, match="ok_list"):
            ok([1, 2])

    def test_off_allows_list_in_ok(self, monkeypatch, app_ctx):
        monkeypatch.setenv(ENV_STRICT_CONTRACT, "0")
        response = ok([1, 2])
        assert response.get_json()["data"] == [1, 2]


class TestTxGuard:
    """PLATFORM_TX_GUARD"""

    class _DS:
        def __init__(self, in_transaction=False):
            self.in_transaction = in_transaction

    def test_default_shadow_does_not_raise(self, monkeypatch):
        _clear_flags(monkeypatch)
        assert _check_write_tx_scope("user", "crud_create", self._DS()) is None
        assert tx_guard_mode() == SHADOW

    def test_strict_raises_when_not_in_transaction(self, monkeypatch):
        monkeypatch.setenv(ENV_TX_GUARD, "1")
        with pytest.raises(TransactionBoundaryError, match="TX-GUARD"):
            _check_write_tx_scope("user", "crud_create", self._DS())

    def test_strict_allows_when_already_in_transaction(self, monkeypatch):
        monkeypatch.setenv(ENV_TX_GUARD, "strict")
        ds = self._DS(in_transaction=True)
        assert _check_write_tx_scope("user", "crud_create", ds) is None
        assert tx_guard_mode() == STRICT
        assert ds.in_transaction is True

    def test_off_never_raises(self, monkeypatch):
        monkeypatch.setenv(ENV_TX_GUARD, "0")
        assert _check_write_tx_scope("user", "crud_create", self._DS()) is None
        assert tx_guard_mode() == OFF


class TestPermissionGate:
    """PLATFORM_PERMISSION_GATE"""

    def test_default_strict_denies(self, monkeypatch):
        _clear_flags(monkeypatch)
        assert evaluate_code({"permissions": []}, "user:read") is False

    def test_shadow_allows(self, monkeypatch):
        monkeypatch.setenv(ENV_PERMISSION_GATE, "shadow")
        assert evaluate_code({"permissions": []}, "user:read") is True
        decision = evaluate(
            {"user_id": 1, "permissions": []}, "no_such_object_2026", "crud_read",
        )
        assert decision.allowed is True

    def test_off_allows(self, monkeypatch):
        monkeypatch.setenv(ENV_PERMISSION_GATE, "0")
        assert evaluate_code({"permissions": []}, "user:read") is True

    def test_granted_user_passes_in_strict_mode(self, monkeypatch):
        _clear_flags(monkeypatch)
        assert evaluate_code({"permissions": ["user:read"]}, "user:read") is True


# ── 来源 test_platform_write_guard.py：绕过平台层写入检查 ──

def _write(root, relative, source):
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source, encoding='utf-8')
    return path


def test_repo_audit_flags_insert_without_audit_off(tmp_path):
    _write(tmp_path, 'migrations/v999__demo.py',
           'from meta.core.meta_repository import MetaRepository\n'
           'def run(ds):\n'
           '    MetaRepository(ds, "item").insert({"code": "A"})\n')

    issues = platform_check.collect_repo_audit(tmp_path)

    assert len(issues) == 1
    assert issues[0]['mechanism'] == 'repo_audit'
    assert issues[0]['level'] == platform_check.ERROR
    assert issues[0]['item'] == 'insert'


def test_repo_audit_accepts_audit_false(tmp_path):
    _write(tmp_path, 'migrations/v999__demo.py',
           'from meta.core.meta_repository import MetaRepository\n'
           'def run(ds):\n'
           '    MetaRepository(ds, "item").insert({"code": "A"}, audit=False)\n')

    assert platform_check.collect_repo_audit(tmp_path) == []


def test_repo_audit_flags_receiver_variable(tmp_path):
    _write(tmp_path, 'migrations/v999__demo.py',
           'from meta.core.meta_repository import MetaRepository\n'
           'def run(ds):\n'
           '    repo = MetaRepository(ds, "item")\n'
           '    repo.update_allowed(1, {"code": "B"})\n')

    issues = platform_check.collect_repo_audit(tmp_path)

    assert [issue['item'] for issue in issues] == ['update_allowed']


def test_raw_sql_flags_service_write_without_platform_call(tmp_path):
    _write(tmp_path, 'services/demo_service.py',
           'def write(ds):\n'
           '    ds.execute("UPDATE demo_items SET code = ? WHERE id = ?", ["A", 1])\n')

    issues = platform_check.collect_raw_sql(tmp_path)

    assert len(issues) == 1
    assert issues[0]['mechanism'] == 'raw_sql'
    assert issues[0]['bo'] == 'demo_service'
    assert issues[0]['item'] == 'write'


def test_raw_sql_skips_function_using_apply_state(tmp_path):
    _write(tmp_path, 'services/demo_service.py',
           'from meta.core.state_action import apply_state\n'
           'def approve(ds, record_id):\n'
           '    ds.execute("UPDATE demo_items SET note = ? WHERE id = ?", ["x", record_id])\n'
           '    apply_state(ds, "demo", "demo_items", "submit", record_id)\n')

    assert platform_check.collect_raw_sql(tmp_path) == []


def test_raw_sql_ignores_select_only(tmp_path):
    _write(tmp_path, 'services/demo_service.py',
           'def load(ds):\n'
           '    return ds.query("SELECT * FROM demo_items WHERE id = ?", [1])\n')

    assert platform_check.collect_raw_sql(tmp_path) == []


def test_raw_sql_skips_audit_service(tmp_path):
    _write(tmp_path, 'services/audit_service.py',
           'def log(ds):\n'
           '    ds.execute("INSERT INTO audit_logs (action) VALUES (?)", ["x"])\n')

    assert platform_check.collect_raw_sql(tmp_path) == []


# ── [G-E] raw_write：禁自带 _now / _inserted_id、禁手写单据状态 UPDATE ──


def test_raw_write_flags_local_now(tmp_path):
    _write(tmp_path, 'services/demo_service.py',
           'def _now():\n    return "2026-01-01 00:00:00"\n')

    issues = platform_check.collect_raw_write(tmp_path)

    assert [(issue['mechanism'], issue['item']) for issue in issues] == [
        ('raw_write', '_now')]
    assert issues[0]['level'] == platform_check.ERROR


def test_raw_write_flags_inserted_id(tmp_path):
    _write(tmp_path, 'services/demo_service.py',
           'def _inserted_id(cursor):\n    return cursor.lastrowid\n')

    assert [issue['item'] for issue in
            platform_check.collect_raw_write(tmp_path)] == ['_inserted_id']


def test_raw_write_flags_time_helpers(tmp_path):
    """时间源只有 coercion 一处；_now_iso / _today 等别名副本同样阻断。"""
    _write(tmp_path, 'services/demo_service.py',
           'def _now_iso():\n    return "2026-01-01T00:00:00"\n'
           'def _today():\n    return "2026-01-01"\n')

    issues = platform_check.collect_raw_write(tmp_path)

    assert [issue['item'] for issue in issues] == ['_now_iso', '_today']
    assert platform_check.TIME_HELPERS['_now_iso'] == 'now_iso'
    assert 'meta.core.coercion' in issues[0]['fix_hint']


def test_raw_write_flags_document_status_update(tmp_path):
    _write(tmp_path, 'services/demo_service.py',
           'def close(ds):\n'
           '    ds.execute("UPDATE demo_docs SET status = ? WHERE id = ?", ["closed", 1])\n')

    issues = platform_check.collect_raw_write(tmp_path)

    assert [issue['item'] for issue in issues] == ['close']
    assert 'demo_docs' in issues[0]['message']


def test_raw_write_allows_non_document_status_update(tmp_path):
    _write(tmp_path, 'services/demo_service.py',
           'def touch(ds):\n'
           '    ds.execute("UPDATE tasks SET status = ? WHERE id = ?", ["done", 1])\n')

    assert platform_check.collect_raw_write(tmp_path) == []


def test_raw_write_accepts_repository_now(tmp_path):
    _write(tmp_path, 'services/demo_service.py',
           'from meta.core.meta_repository import MetaRepository\n'
           'def stamp():\n'
           '    return MetaRepository.now()\n')

    assert platform_check.collect_raw_write(tmp_path) == []


# ── [P2] inline_time：内联时间格式表达式应收敛到 coercion 时间源 ──


def test_inline_time_flags_now_strftime(tmp_path):
    _write(tmp_path, 'services/demo_service.py',
           'from datetime import datetime\n'
           'def stamp():\n'
           "    return datetime.now().strftime('%Y-%m-%d %H:%M:%S')\n")

    issues = platform_check.collect_inline_time(tmp_path)

    assert [(issue['mechanism'], issue['item']) for issue in issues] == [
        ('inline_time', 'now_str@L3')]
    assert issues[0]['level'] == platform_check.ERROR
    assert 'meta.core.coercion.now_str' in issues[0]['fix_hint']


def test_inline_time_flags_today_strftime(tmp_path):
    _write(tmp_path, 'services/demo_service.py',
           'from datetime import date\n'
           'def today_text():\n'
           '    return date.today().strftime("%Y-%m-%d")\n')

    assert [issue['item'] for issue in
            platform_check.collect_inline_time(tmp_path)] == ['today_str@L3']


def test_inline_time_flags_iso_seconds(tmp_path):
    _write(tmp_path, 'api/demo_api.py',
           'from datetime import datetime\n'
           'def stamp():\n'
           "    return datetime.now().isoformat(timespec='seconds')\n")

    assert [issue['item'] for issue in
            platform_check.collect_inline_time(tmp_path)] == ['now_iso@L3']


def test_inline_time_ignores_other_formats(tmp_path):
    """微秒 ISO、%Y%m%d 等与 coercion 不等价的格式不在闸门判定范围。"""
    _write(tmp_path, 'services/demo_service.py',
           'from datetime import datetime, date\n'
           'def stamps():\n'
           "    return (datetime.now().strftime('%Y-%m-%d'),\n"
           '            datetime.now().isoformat(),\n'
           "            date.today().strftime('%Y%m%d'))\n")

    assert platform_check.collect_inline_time(tmp_path) == []


def test_inline_time_real_tree_is_clean():
    assert platform_check.collect_inline_time() == []


# ── [P3] value_copy：值归一私有副本（与 coercion 实现逐字同体） ──

_COERCION_AS_JSON = (
    'import json\n'
    'def as_json(text, default=None):\n'
    "    if text is None or text == '':\n"
    '        return default\n'
    '    try:\n'
    '        return json.loads(text)\n'
    '    except (TypeError, ValueError):\n'
    '        return default\n'
)


def test_value_copy_flags_json_duplicate(tmp_path):
    _write(tmp_path, 'core/coercion.py', _COERCION_AS_JSON)
    _write(tmp_path, 'services/demo_service.py',
           'import json\n'
           'def _load_json(text, fallback):\n'
           "    if text is None or text == '':\n"
           '        return fallback\n'
           '    try:\n'
           '        return json.loads(text)\n'
           '    except (TypeError, ValueError):\n'
           '        return fallback\n')

    issues = platform_check.collect_value_copy(tmp_path)

    assert [(issue['mechanism'], issue['item']) for issue in issues] == [
        ('value_copy', '_load_json@L2')]
    assert issues[0]['level'] == platform_check.ERROR
    assert 'meta.core.coercion.as_json' in issues[0]['fix_hint']


def test_value_copy_ignores_divergent_body(tmp_path):
    """多一个分支 / 异常类型不同的近似副本语义可能不同，本闸门不判定。"""
    _write(tmp_path, 'core/coercion.py', _COERCION_AS_JSON)
    _write(tmp_path, 'services/demo_service.py',
           'import json\n'
           'def _load_json(text, fallback):\n'
           '    if isinstance(text, dict):\n'
           '        return text\n'
           "    if text is None or text == '':\n"
           '        return fallback\n'
           '    try:\n'
           '        return json.loads(text)\n'
           '    except (TypeError, ValueError):\n'
           '        return fallback\n')

    assert platform_check.collect_value_copy(tmp_path) == []


def test_value_copy_ignores_coercion_itself(tmp_path):
    _write(tmp_path, 'core/coercion.py', _COERCION_AS_JSON)
    assert platform_check.collect_value_copy(tmp_path) == []


def test_value_copy_real_tree_is_clean():
    assert platform_check.collect_value_copy() == []


# ── [P1] tolerance：服务层写死容差常量（应走 meta.core.tolerance.epsilon） ──

def test_tolerance_flags_float_literal(tmp_path):
    _write(tmp_path, 'services/demo_service.py',
           'EPSILON = 1e-09\n')

    issues = platform_check.collect_tolerance_const(tmp_path)

    assert [(issue['mechanism'], issue['item']) for issue in issues] == [
        ('tolerance', 'EPSILON@L1')]
    assert issues[0]['level'] == platform_check.ERROR
    assert 'meta.core.tolerance.epsilon' in issues[0]['fix_hint']


def test_tolerance_flags_decimal_literal(tmp_path):
    _write(tmp_path, 'services/demo_service.py',
           "from decimal import Decimal\n"
           "_AMOUNT_TOLERANCE = Decimal('0.01')\n")

    issues = platform_check.collect_tolerance_const(tmp_path)

    assert [issue['item'] for issue in issues] == ['_AMOUNT_TOLERANCE@L2']


def test_tolerance_ignores_derived_constant(tmp_path):
    """已改由 epsilon 派生 → 不再是字面量，不判定。"""
    _write(tmp_path, 'services/demo_service.py',
           "from meta.core.tolerance import epsilon\n"
           "EPSILON = epsilon('amount', 4, half=False)\n")

    assert platform_check.collect_tolerance_const(tmp_path) == []


def test_tolerance_ignores_business_threshold(tmp_path):
    """业务阈值（非容差档）不判定，避免误报。"""
    _write(tmp_path, 'services/demo_service.py',
           'MAX_RATIO_TOLERANCE = 0.2\n'
           'EPSILON = 0.5\n')

    assert platform_check.collect_tolerance_const(tmp_path) == []


def test_tolerance_ignores_unrelated_name(tmp_path):
    _write(tmp_path, 'services/demo_service.py',
           'PRECISION = 1e-09\n')

    assert platform_check.collect_tolerance_const(tmp_path) == []


def test_tolerance_real_tree_is_clean():
    """存量条目全部在 TOLERANCE_ALLOWLIST 内（只减不增）。"""
    assert platform_check.collect_tolerance_const() == []


# ── [P2] decimal_copy：数值归一私有副本（应走 meta.core.coercion.as_decimal） ──

def test_decimal_copy_flags_zero_fallback(tmp_path):
    _write(tmp_path, 'services/demo_service.py',
           'from decimal import Decimal, InvalidOperation\n'
           'def _dec(value):\n'
           '    if value is None or value == "":\n'
           '        return Decimal("0")\n'
           '    try:\n'
           '        return Decimal(str(value))\n'
           '    except (InvalidOperation, ValueError):\n'
           '        return Decimal("0")\n')

    issues = platform_check.collect_decimal_copy(tmp_path)

    assert [(issue['mechanism'], issue['item']) for issue in issues] == [
        ('decimal_copy', '_dec@L2')]
    assert issues[0]['level'] == platform_check.ERROR
    assert 'meta.core.coercion.as_decimal' in issues[0]['fix_hint']


def test_decimal_copy_flags_none_fallback(tmp_path):
    _write(tmp_path, 'core/demo_helper.py',
           'from decimal import Decimal, InvalidOperation\n'
           'def _to_decimal(value):\n'
           '    if not value:\n'
           '        return None\n'
           '    try:\n'
           '        return Decimal(str(value))\n'
           '    except (InvalidOperation, ValueError):\n'
           '        return None\n')

    issues = platform_check.collect_decimal_copy(tmp_path)

    assert [issue['item'] for issue in issues] == ['_to_decimal@L2']


def test_decimal_copy_ignores_strict_guard(tmp_path):
    """转换失败即抛业务错误的守卫不是「吞掉」，错误信封由 P4 收敛。"""
    _write(tmp_path, 'services/demo_service.py',
           'from decimal import Decimal, InvalidOperation\n'
           'def _dec(value):\n'
           '    try:\n'
           '        return Decimal(str(value))\n'
           '    except (InvalidOperation, ValueError) as exc:\n'
           '        raise ValueError("数量必须是数字") from exc\n')

    assert platform_check.collect_decimal_copy(tmp_path) == []


def test_decimal_copy_ignores_non_numeric_helper(tmp_path):
    _write(tmp_path, 'services/demo_service.py',
           'def _num(value):\n'
           '    try:\n'
           '        return int(value)\n'
           '    except (TypeError, ValueError):\n'
           '        return None\n')

    assert platform_check.collect_decimal_copy(tmp_path) == []


def test_decimal_copy_ignores_fallback_returning_value(tmp_path):
    """`return default` 形式的副本语义取决于调用方，不在「吞掉」判定范围。"""
    _write(tmp_path, 'services/demo_service.py',
           'from decimal import Decimal, InvalidOperation\n'
           'def _dec(value, default):\n'
           '    try:\n'
           '        return Decimal(str(value))\n'
           '    except (InvalidOperation, ValueError):\n'
           '        return default\n')

    assert platform_check.collect_decimal_copy(tmp_path) == []


def test_decimal_copy_honours_allowlist(tmp_path, monkeypatch):
    monkeypatch.setattr(platform_check, 'DECIMAL_COPY_ALLOWLIST',
                        frozenset({'services/demo_service.py:_dec'}))
    _write(tmp_path, 'services/demo_service.py',
           'from decimal import Decimal, InvalidOperation\n'
           'def _dec(value):\n'
           '    try:\n'
           '        return Decimal(str(value))\n'
           '    except (InvalidOperation, ValueError):\n'
           '        return Decimal("0")\n')

    assert platform_check.collect_decimal_copy(tmp_path) == []


def test_decimal_copy_real_tree_is_clean():
    """存量条目全部在 DECIMAL_COPY_ALLOWLIST 内（只减不增）。"""
    assert platform_check.collect_decimal_copy() == []


# ── [P4] numeric_guard：数值解析失败必须抛域错误（应走 guard_support.as_decimal_or_raise） ──

def test_numeric_guard_flags_self_built_raise(tmp_path):
    _write(tmp_path, 'services/demo_service.py',
           'from decimal import Decimal, InvalidOperation\n'
           'def _dec(value):\n'
           '    try:\n'
           '        return Decimal(str(value))\n'
           '    except (InvalidOperation, ValueError):\n'
           '        raise ValueError("数量必须是数字")\n')

    issues = platform_check.collect_numeric_guard(tmp_path)

    assert [(issue['mechanism'], issue['item']) for issue in issues] == [
        ('numeric_guard', '_dec@L2')]
    assert issues[0]['level'] == platform_check.ERROR
    assert 'meta.core.guard_support.as_decimal_or_raise' in issues[0]['fix_hint']


def test_numeric_guard_ignores_swallow(tmp_path):
    """吞掉非法值属于 decimal_copy 的判定范围，不重复报。"""
    _write(tmp_path, 'services/demo_service.py',
           'from decimal import Decimal, InvalidOperation\n'
           'def _dec(value):\n'
           '    try:\n'
           '        return Decimal(str(value))\n'
           '    except (InvalidOperation, ValueError):\n'
           '        return Decimal("0")\n')

    assert platform_check.collect_numeric_guard(tmp_path) == []


def test_numeric_guard_ignores_reference_module(tmp_path):
    """唯一实现自身不判定（否则闸门永远报自己）。"""
    _write(tmp_path, 'core/guard_support.py',
           'from decimal import Decimal, InvalidOperation\n'
           'def as_decimal(value, default):\n'
           '    try:\n'
           '        return Decimal(str(value))\n'
           '    except (InvalidOperation, ValueError) as exc:\n'
           '        raise ValueError("不是合法数值") from exc\n')

    assert platform_check.collect_numeric_guard(tmp_path) == []


def test_numeric_guard_honours_allowlist(tmp_path, monkeypatch):
    monkeypatch.setattr(platform_check, 'NUMERIC_GUARD_ALLOWLIST',
                        frozenset({'services/demo_service.py:_dec'}))
    _write(tmp_path, 'services/demo_service.py',
           'from decimal import Decimal, InvalidOperation\n'
           'def _dec(value):\n'
           '    try:\n'
           '        return Decimal(str(value))\n'
           '    except (InvalidOperation, ValueError):\n'
           '        raise ValueError("数量必须是数字")\n')

    assert platform_check.collect_numeric_guard(tmp_path) == []


def test_numeric_guard_real_tree_is_clean():
    """存量已全部迁移；保留项在 NUMERIC_GUARD_ALLOWLIST 内（只减不增）。"""
    assert platform_check.collect_numeric_guard() == []


# ── [P5] numeric_guard 形态 B：解析结果先落局部变量、except 分支再抛错 ──

def test_numeric_guard_flags_form_b_invalid_operation(tmp_path):
    _write(tmp_path, 'services/demo_service.py',
           'from decimal import Decimal, InvalidOperation\n'
           'def _qty(value):\n'
           '    try:\n'
           '        qty = Decimal(str(value))\n'
           '    except InvalidOperation:\n'
           '        raise ValueError("数量必须是数字")\n'
           '    return qty\n')

    issues = platform_check.collect_numeric_guard(tmp_path)

    assert [(issue['mechanism'], issue['item']) for issue in issues] == [
        ('numeric_guard', '_qty@L2')]


def test_numeric_guard_flags_form_b_domain_raise(tmp_path):
    """except 分支直接 `raise XxxError(...)`（不要求捕获 InvalidOperation）。"""
    _write(tmp_path, 'services/demo_service.py',
           'from decimal import Decimal, InvalidOperation\n'
           'def _qty(value):\n'
           '    try:\n'
           '        qty = Decimal(str(value))\n'
           '    except Exception:\n'
           '        raise ValueError("数量必须是数字")\n'
           '    return qty\n')

    assert [issue['item'] for issue in
            platform_check.collect_numeric_guard(tmp_path)] == ['_qty@L2']


def test_numeric_guard_form_b_requires_decimal_import(tmp_path):
    """模块未 import InvalidOperation / decimal 时不启用形态 B（抑制误报）。"""
    _write(tmp_path, 'services/demo_service.py',
           'from decimal import Decimal\n'
           'def _qty(value):\n'
           '    try:\n'
           '        qty = Decimal(str(value))\n'
           '    except Exception:\n'
           '        raise ValueError("数量必须是数字")\n'
           '    return qty\n')

    assert platform_check.collect_numeric_guard(tmp_path) == []


def test_numeric_guard_form_b_ignores_constant_decimal(tmp_path):
    """try 体内只有 `Decimal(0)` 常量构造，不算解析入参。"""
    _write(tmp_path, 'services/demo_service.py',
           'from decimal import Decimal, InvalidOperation\n'
           'def _limit(value):\n'
           '    try:\n'
           '        return Decimal(0) if value else value\n'
           '    except InvalidOperation:\n'
           '        raise ValueError("非法")\n')

    assert platform_check.collect_numeric_guard(tmp_path) == []


def test_numeric_guard_form_b_ignores_swallow(tmp_path):
    """except 分支只兜底不抛错 → 归 decimal_copy 判定，不重复报。"""
    _write(tmp_path, 'services/demo_service.py',
           'from decimal import Decimal, InvalidOperation\n'
           'def _qty(value, default):\n'
           '    try:\n'
           '        qty = Decimal(str(value))\n'
           '    except InvalidOperation:\n'
           '        return default\n'
           '    return qty\n')

    assert platform_check.collect_numeric_guard(tmp_path) == []


# ── 来源 test_platform_taxonomy.py：G6 taxonomy 约束检查（spec-p4 §3） ──

def _doc(object_id, category=None, **extra):
    data = {'id': object_id}
    if category is not None:
        data['semantics'] = {'category': category}
    data.update(extra)
    return data


def _run(monkeypatch, documents):
    monkeypatch.setattr(platform_check, '_schema_documents', lambda: documents)
    return platform_check.collect_taxonomy()


def test_classified_document_with_valid_states_passes(monkeypatch):
    documents = [_doc('ok_master', 'core_entity',
                      fields=[{'id': 'status', 'enum_values': [
                          {'value': 'active'}, {'value': 'inactive'}]}])]

    assert _run(monkeypatch, documents) == []


def test_missing_category_is_error(monkeypatch):
    issues = _run(monkeypatch, [_doc('no_category')])

    assert [issue['item'] for issue in issues] == ['category']
    assert issues[0]['level'] == platform_check.ERROR


def test_unknown_category_is_error(monkeypatch):
    issues = _run(monkeypatch, [_doc('weird', 'not_a_category')])

    assert issues and issues[0]['item'] == 'category'


def test_master_data_with_extra_state_is_error(monkeypatch):
    documents = [_doc('bad_master', 'core_entity',
                      fields=[{'id': 'status', 'enum_values': [
                          {'value': 'active'}, {'value': 'draft'}]}])]

    issues = _run(monkeypatch, documents)

    assert [issue['item'] for issue in issues] == ['status_enum']
    assert 'draft' in issues[0]['message']


def test_document_line_with_transitions_is_error(monkeypatch):
    documents = [_doc('bad_line', 'business_document_line',
                      transitions=[{'action': 'submit', 'from': ['draft'],
                                    'to': 'submitted'}])]

    items = {issue['item'] for issue in _run(monkeypatch, documents)}
    assert 'transitions' in items


def test_config_flow_and_effects_are_enforced(monkeypatch):
    documents = [_doc('bad_config', 'business_config',
                      transitions=[{'action': 'archive', 'from': ['published'],
                                    'to': 'draft'}])]

    items = {issue['item'] for issue in _run(monkeypatch, documents)}
    assert 'allowed_flows' in items
    assert 'transitions.archive.effects' in items


def test_document_rules_require_document_and_transitions(monkeypatch):
    documents = [_doc('bad_doc', 'business_document',
                      rules=[{'id': 'r1', 'type': 'state_transition',
                              'from_states': ['draft'], 'to_state': 'submitted'}])]

    items = {issue['item'] for issue in _run(monkeypatch, documents)}
    assert 'document' in items


# ── [P6 2026-12-12] 表名副本 / 租户谓词副本 / 错误类导入 / fallback 漂移（spec-p6 §4.1） ──

def test_table_name_copy_flags_generic_alias(tmp_path):
    """`_table_name(entity, fallback)` 逐字复制 MetadataResolver.table_name 的语义。"""
    _write(tmp_path, 'services/demo_service.py',
           'from meta.core.metadata_resolver import MetadataResolver\n'
           'def _table_name(entity, fallback):\n'
           '    return MetadataResolver.get_table_name(entity) or fallback\n')

    issues = platform_check.collect_table_name_copy(tmp_path)

    assert [(issue['mechanism'], issue['item']) for issue in issues] == [
        ('table_name_copy', '_table_name@L2')]
    assert issues[0]['level'] == platform_check.ERROR
    assert 'MetadataResolver.table_name' in issues[0]['fix_hint']


def test_table_name_copy_ignores_fixed_entity_wrapper(tmp_path):
    """只有一个实参的定点包装（`_table() -> table_name('goods', ...)`）不算通用副本。"""
    _write(tmp_path, 'services/demo_service.py',
           'from meta.core.metadata_resolver import MetadataResolver\n'
           'def _table():\n'
           '    return MetadataResolver.table_name("goods", "bo_goods")\n')

    assert platform_check.collect_table_name_copy(tmp_path) == []


def test_table_name_copy_real_tree_is_clean():
    """存量在 TABLE_NAME_COPY_ALLOWLIST 内（B1 迁移后清空）。"""
    assert platform_check.collect_table_name_copy() == []


def test_tenant_scope_copy_flags_guard_wrapper(tmp_path):
    _write(tmp_path, 'services/demo_service.py',
           'from meta.core.tenant_sql_guard import apply_tenant_scope\n'
           'class Demo:\n'
           '    def _tenant_scope(self, table, sql, params):\n'
           '        return apply_tenant_scope(sql, params, table)\n')

    issues = platform_check.collect_tenant_scope_copy(tmp_path)

    assert [issue['item'] for issue in issues] == ['_tenant_scope@L3']
    assert issues[0]['level'] == platform_check.ERROR
    assert 'apply_tenant_scope' in issues[0]['fix_hint']


def test_tenant_scope_copy_ignores_query_wrapper(tmp_path):
    """守卫 + 查询执行合一的包装不属于「只包装守卫」的副本。"""
    _write(tmp_path, 'services/demo_service.py',
           'from meta.core.tenant_sql_guard import apply_tenant_scope\n'
           'class Demo:\n'
           '    def _tenant_scoped_query(self, table, sql, params):\n'
           '        sql, params = apply_tenant_scope(sql, params, table)\n'
           '        return self.ds.query(sql, params)\n')

    assert platform_check.collect_tenant_scope_copy(tmp_path) == []


def test_tenant_scope_copy_ignores_self_built_where(tmp_path):
    """自拼 WHERE 的变体走 P7（补 L0 原语后再收口），本闸门不重复报。"""
    _write(tmp_path, 'services/demo_service.py',
           'class Demo:\n'
           '    def _tenant_scoped_exists(self, table, row_id):\n'
           '        sql = "SELECT 1 FROM " + table + " WHERE id=? AND tenant_id=?"\n'
           '        return self.ds.query(sql, (row_id, self.tenant_id))\n')

    assert platform_check.collect_tenant_scope_copy(tmp_path) == []


def test_tenant_scope_copy_real_tree_is_clean():
    """存量在 TENANT_SCOPE_COPY_ALLOWLIST 内（B1 迁移后清空）。"""
    assert platform_check.collect_tenant_scope_copy() == []


def test_error_import_flags_l0_error_from_service(tmp_path):
    """错误类已在 L0 定义，却仍从服务模块导入 → 导入路径没跟着下沉。"""
    _write(tmp_path, 'core/demo_errors.py',
           'class DemoError(ValueError):\n'
           '    pass\n')
    _write(tmp_path, 'services/owner_service.py',
           'from meta.core.demo_errors import DemoError\n')
    _write(tmp_path, 'services/user_service.py',
           'from meta.services.owner_service import DemoError\n')

    issues = platform_check.collect_error_import(tmp_path)

    assert [issue['item'] for issue in issues] == [
        'DemoError->meta.services.owner_service@L1']
    assert issues[0]['level'] == platform_check.ERROR


def test_error_import_ignores_undelivered_error(tmp_path):
    """错误类尚未下沉（core 无定义）属 P7，不判定，避免全树误报。"""
    _write(tmp_path, 'services/owner_service.py',
           'class OtherError(ValueError):\n'
           '    pass\n')
    _write(tmp_path, 'services/user_service.py',
           'from meta.services.owner_service import OtherError\n')

    assert platform_check.collect_error_import(tmp_path) == []


def test_error_import_real_tree_is_clean():
    """存量在 ERROR_IMPORT_ALLOWLIST 内（B2 迁移后清空）。"""
    assert platform_check.collect_error_import() == []


def test_table_name_fallback_errors_on_drift(tmp_path, monkeypatch):
    """调用点字面量与 YAML 声明不一致 → ERROR（代码里藏着过期表名）。"""
    from meta.core.metadata_resolver import MetadataResolver

    monkeypatch.setattr(MetadataResolver, 'get_table_name',
                        classmethod(lambda cls, entity: 'bo_goods'))
    _write(tmp_path, 'services/demo_service.py',
           'from meta.core.metadata_resolver import MetadataResolver\n'
           'def load(ds):\n'
           '    return MetadataResolver.table_name("goods", "goods_old")\n')

    issues = platform_check.collect_table_name_fallback(tmp_path)

    assert [issue['mechanism'] for issue in issues] == ['table_name_fallback']
    assert issues[0]['level'] == platform_check.ERROR
    assert 'goods_old' in issues[0]['message']


def test_table_name_fallback_errors_on_redundant_literal_in_function(
        tmp_path, monkeypatch):
    """声明已存在，函数内仍带同名兜底 → ERROR（运行期应单参 fail-fast）。"""
    from meta.core.metadata_resolver import MetadataResolver

    monkeypatch.setattr(MetadataResolver, 'get_table_name',
                        classmethod(lambda cls, entity: 'bo_goods'))
    _write(tmp_path, 'services/demo_service.py',
           'from meta.core.metadata_resolver import MetadataResolver\n'
           'def load(ds):\n'
           '    return MetadataResolver.table_name("goods", "bo_goods")\n')

    issues = platform_check.collect_table_name_fallback(tmp_path)

    assert [issue['level'] for issue in issues] == [platform_check.ERROR]
    assert 'bo_goods' in issues[0]['message']


def test_table_name_fallback_silent_for_allowlisted_module_constant(
        tmp_path, monkeypatch):
    """模块级常量（导入期求值）在文件登记后不告警。"""
    from meta.core.metadata_resolver import MetadataResolver

    monkeypatch.setattr(MetadataResolver, 'get_table_name',
                        classmethod(lambda cls, entity: 'bo_goods'))
    monkeypatch.setattr(platform_check, 'TABLE_NAME_FALLBACK_MODULE_ALLOWLIST',
                        frozenset({'services/demo_service.py'}))
    _write(tmp_path, 'services/demo_service.py',
           'from meta.core.metadata_resolver import MetadataResolver\n'
           'GOODS_TABLE = MetadataResolver.table_name("goods", "bo_goods")\n')

    assert platform_check.collect_table_name_fallback(tmp_path) == []