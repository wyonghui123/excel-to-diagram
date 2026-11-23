# -*- coding: utf-8 -*-
"""[P4-6 2026-11-24] 绕过平台层写入检查（repo_audit / raw_sql）。

本文件内联的 SQL 字符串是检查器夹具源码，不连库执行；
按 conftest 约定以文件级声明放行：ALLOW_RAW_SQL。
"""
from meta.tools import platform_check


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
