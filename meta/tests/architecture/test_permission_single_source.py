# -*- coding: utf-8 -*-
"""权限事实单一解析架构禁令（P0-2b / 契约 C13）。

测试入口（唯一）::

    python d:\\filework\\test.py --file meta/tests/architecture/test_permission_single_source.py

扫描 ``meta/**/*.py``（排除 ``meta/tests`` / ``meta/migrations``）中的授权表引用，
命中 ``user_permission_sets`` / ``org_permission_sets`` / ``org_members`` 即失败。
白名单每项必须写明理由与到期日，到期未收敛即测试失败，防止「永久豁免」。
"""
import os
import re
from datetime import date

_META_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

_TABLE_PATTERN = re.compile(
    r'\b(?:user_permission_sets|org_permission_sets|org_members)\b'
)

_EXCLUDED_DIRS = {'__pycache__', 'tests', 'migrations'}

# 规格 §11.7 指定的收敛后唯一入口 / 只读作业
_REQUIRED_WHITELIST = {
    'meta/core/permission_grant_resolver.py': ('唯一授权解析入口', '2027-06-30'),
    'meta/core/org_scope.py': ('组织祖先链唯一实现', '2027-06-30'),
    'meta/services/org_service.py': ('组织服务，M2-2 后成员写收敛', '2027-06-30'),
    'meta/api/user_api.py': ('人员接口，M2-2 后成员写收敛', '2027-03-31'),
    'meta/services/org_membership_projection_service.py': ('M2-1 后唯一成员写者', '2027-06-30'),
    'meta/jobs/permission_resolver_shadow.py': ('只读影子比对作业', '2027-03-31'),
    'meta/jobs/membership_reconcile.py': ('只读成员对账作业', '2027-03-31'),
}

#: P0 存量实现（P0-2a 改造前快照，只减不增；G0 切 new 后必须清零）
_BASELINE_REASON = '存量授权实现，P0-2a legacy 分支 / 服务收敛后删除'
_BASELINE_EXPIRES_ON = '2027-03-31'

_BASELINE_FILES = {
    'meta/api/audit_api.py',
    'meta/api/auth_api.py',
    'meta/api/bo/common.py',
    'meta/api/bo/helpers.py',
    'meta/api/bo/permissions.py',
    'meta/api/diagnostics_api.py',
    'meta/api/manage_api.py',
    'meta/api/management_dimension_api.py',
    'meta/api/menu_permission_api.py',
    'meta/api/org_api.py',
    'meta/api/permission_dimension_api.py',
    'meta/api/permission_set_dimension_scope_api.py',
    'meta/api/special_routes_api.py',
    'meta/api/stats_api.py',
    'meta/core/action_executor.py',
    'meta/core/actor_directory.py',
    'meta/core/intent_resolver.py',
    'meta/core/interceptors/data_permission_interceptor.py',
    'meta/core/interceptors/write_scope_interceptor.py',
    'meta/core/model_utils.py',
    'meta/core/notification_rule_evaluator.py',
    'meta/core/runtime_dimension_resolver.py',
    'meta/core/table_name_validator.py',
    'meta/core/task_assignee_resolver.py',
    'meta/core/tenancy.py',
    'meta/core/tenant_tables_generated.py',
    'meta/scripts/init_auth.py',
    'meta/scripts/init_auth_tables.py',
    'meta/scripts/migrate_system_admin.py',
    'meta/scripts/migrate_v1_cleanup.py',
    'meta/scripts/test_condition_permission.py',
    'meta/services/auth_provider.py',
    'meta/services/computation_service.py',
    'meta/services/condition_permission_service.py',
    'meta/services/data_permission_service.py',
    'meta/services/external_worker_account_service.py',
    'meta/services/import_export/permission_filter_mixin.py',
    'meta/services/menu_permission_service.py',
    'meta/services/org_admin_scope_service.py',
    'meta/services/org_scope_service.py',
    'meta/services/permission_audit_service.py',
    'meta/services/permission_bundle_service.py',
    'meta/services/permission_resolver.py',
    'meta/services/permission_service.py',
    'meta/services/permission_set_service.py',
    'meta/services/query/computed_subqueries.py',
    'meta/services/query_service.py',
    'meta/services/user_authenticate.py',
    'meta/tools/ref_graph.py',
}

_ALLOWED = dict(_REQUIRED_WHITELIST)
_ALLOWED.update({path: (_BASELINE_REASON, _BASELINE_EXPIRES_ON) for path in _BASELINE_FILES})


def _iter_python_files():
    for dirpath, dirnames, filenames in os.walk(_META_ROOT):
        dirnames[:] = [name for name in dirnames if name not in _EXCLUDED_DIRS]
        for filename in filenames:
            if filename.endswith('.py'):
                yield os.path.join(dirpath, filename)


def _rel(path: str) -> str:
    return os.path.relpath(path, os.path.dirname(_META_ROOT)).replace(os.sep, '/')


def _find_offenders():
    offenders = {}
    for path in _iter_python_files():
        try:
            with open(path, encoding='utf-8') as handle:
                content = handle.read()
        except (OSError, UnicodeDecodeError):
            continue
        matches = sorted(set(_TABLE_PATTERN.findall(content)))
        if matches:
            offenders[_rel(path)] = matches
    return offenders


def test_no_unregistered_permission_source_access():
    offenders = _find_offenders()
    unregistered = sorted(set(offenders) - set(_ALLOWED))
    assert not unregistered, (
        '发现未登记的授权表直连，必须改走 meta/core/permission_grant_resolver.py：'
        + ', '.join(unregistered)
    )


def test_whitelist_entries_have_expiry_not_passed():
    today = date.today()
    expired = []
    for path, (reason, expires_on) in _ALLOWED.items():
        assert reason, f'白名单缺少理由: {path}'
        if date.fromisoformat(expires_on) < today:
            expired.append(f'{path} (到期 {expires_on})')
    assert not expired, '白名单已过期，必须先收敛或重新签认：' + ', '.join(expired)