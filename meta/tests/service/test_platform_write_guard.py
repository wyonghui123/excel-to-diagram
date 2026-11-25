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

