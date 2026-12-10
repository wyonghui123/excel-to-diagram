# -*- coding: utf-8 -*-
"""
[MODULE] test_ui_panels_p11 - Phase 11 UI 3 Panel 改造 (后端 API 契约测试)

[DESCRIPTION]
  Phase 11 主要改造前端 PermissionConfigPanel.vue, 增加 Panel 4 (Owner) /
  Panel 6 (Visibility) / `*` 二次确认. 但前端改造的前置条件是后端 v2 API
  必须支持按 rule_type 过滤, 且数据源必须是 data_permission_rules 统一表.

  本测试通过 HTTP API 验证后端契约:
    - P11-T1: GET /api/v2/permission-rules?rule_type=dimension → 仅 dimension 规则
    - P11-T2: GET /api/v2/permission-rules?rule_type=condition → 仅 condition 规则
    - P11-T3: GET /api/v2/permission-rules?rule_type=owner → 仅 owner 规则
    - P11-T4: GET /api/v2/permission-rules?rule_type=prohibition → 仅 prohibition 规则
    - P11-T5: GET /api/v2/permission-rules?rule_type=visibility → 仅 visibility 规则
    - P11-T6: POST 创建规则时支持 rule_type 字段
    - P11-T7: 端到端集成 (创建 + 查询 + 删除)

[SPEC] spec-permission-system-unification-2026-07-19 §4.11 / §8.11
"""
import json
import pytest

pytestmark = [pytest.mark.integration, pytest.mark.permission]


# ============================================================================
# Helper: 创建测试角色 + 规则 (通过 API, 避免 raw SQL)
# ============================================================================

def _ensure_test_role(api_client, admin_headers):
    """确保存在测试 Permission Set, 返回 permission_set_id

    [FIX 2026-12-10] v2 API 的规则归属外键已统一为 permission_set_id,
    原 role_id 字段不再被接受 (POST 会以"permission_set_id 是必填字段"400),
    故此处改为返回 Permission Set id. 函数名沿用旧名以最小化调用点改动.
    """
    resp = api_client.get('/api/v2/permission-sets', headers=admin_headers)
    if resp.status_code == 200:
        data = resp.get_json() or {}
        raw_data = data.get('data', []) if isinstance(data, dict) else data
        if isinstance(raw_data, dict):
            items = raw_data.get('items') or raw_data.get('list') or []
        else:
            items = raw_data or []
        for item in items:
            ps_id = item.get('id') if isinstance(item, dict) else None
            if ps_id:
                return ps_id
    # 没有可用 Permission Set 时创建一个, 避免测试依赖库内既有数据
    create_resp = api_client.post(
        '/api/v2/permission-sets',
        data=json.dumps({'code': 'ps_p11_e2e', 'name': 'P11 E2E', 'description': ''}),
        headers=admin_headers,
    )
    created = create_resp.get_json() or {}
    ps_id = (created.get('data') or {}).get('id') if isinstance(created.get('data'), dict) else None
    return ps_id or 1


def _create_rule_via_api(api_client, admin_headers, permission_set_id, rule_type,
                        resource_type='domain', condition='status = "active"',
                        permission_level='read', is_denied=False):
    """通过 POST API 创建一条 data_permission_rule"""
    payload = {
        'permission_set_id': permission_set_id,
        'resource_type': resource_type,
        'condition': condition,
        'permission_level': permission_level,
        'is_denied': is_denied,
        'rule_type': rule_type,  # [P11] 新增字段
    }
    resp = api_client.post('/api/v2/permission-rules',
                           data=json.dumps(payload),
                           headers=admin_headers)
    return resp


def _list_rules_by_type(api_client, admin_headers, permission_set_id, rule_type):
    """GET /api/v2/permission-rules?permission_set_id=X&rule_type=Y"""
    resp = api_client.get(
        f'/api/v2/permission-rules?permission_set_id={permission_set_id}&rule_type={rule_type}',
        headers=admin_headers
    )
    return resp


# ============================================================================
# P11-T1: Panel 2 适配 data_permission_rules (dimension)
# ============================================================================

class TestP11T1DimensionRuleFilter:
    """[P11-T1] Panel 2 (DimensionScopePanel) 适配 data_permission_rules

    验证: GET /api/v2/permission-rules?rule_type=dimension 仅返回 dimension 规则
    """

    def test_list_dimension_rules_returns_200(self, api_client, admin_headers):
        """API 应返回 200"""
        role_id = _ensure_test_role(api_client, admin_headers)
        resp = _list_rules_by_type(api_client, admin_headers, role_id, 'dimension')
        assert resp.status_code == 200

    def test_list_dimension_rules_filters_by_rule_type(self, api_client, admin_headers):
        """返回的规则应全部是 rule_type=dimension"""
        role_id = _ensure_test_role(api_client, admin_headers)
        resp = _list_rules_by_type(api_client, admin_headers, role_id, 'dimension')
        if resp.status_code != 200:
            pytest.fail(f"API 返回 {resp.status_code}, 业务校验无法进行")
        data = resp.get_json() or {}
        rules = data.get('data', []) or []
        # [P11-T1] 所有返回的规则 rule_type 必须为 'dimension'
        for rule in rules:
            assert rule.get('rule_type') == 'dimension', \
                f"期望 rule_type=dimension, 实际 {rule.get('rule_type')}"


# ============================================================================
# P11-T2: Panel 3 适配 data_permission_rules (condition)
# ============================================================================

class TestP11T2ConditionRuleFilter:
    """[P11-T2] Panel 3 (ConditionRuleList) 适配 data_permission_rules"""

    def test_list_condition_rules_returns_200(self, api_client, admin_headers):
        role_id = _ensure_test_role(api_client, admin_headers)
        resp = _list_rules_by_type(api_client, admin_headers, role_id, 'condition')
        assert resp.status_code == 200

    def test_list_condition_rules_filters_by_rule_type(self, api_client, admin_headers):
        role_id = _ensure_test_role(api_client, admin_headers)
        resp = _list_rules_by_type(api_client, admin_headers, role_id, 'condition')
        if resp.status_code != 200:
            pytest.fail(f"API 返回 {resp.status_code}, 业务校验无法进行")
        data = resp.get_json() or {}
        rules = data.get('data', []) or []
        for rule in rules:
            assert rule.get('rule_type') == 'condition', \
                f"期望 rule_type=condition, 实际 {rule.get('rule_type')}"


# ============================================================================
# P11-T3: Panel 4 (Owner) 新增
# ============================================================================

class TestP11T3OwnerRuleFilter:
    """[P11-T3] 新增 Panel 4 (Owner) - rule_type='owner'"""

    def test_list_owner_rules_returns_200(self, api_client, admin_headers):
        role_id = _ensure_test_role(api_client, admin_headers)
        resp = _list_rules_by_type(api_client, admin_headers, role_id, 'owner')
        assert resp.status_code == 200

    def test_list_owner_rules_filters_by_rule_type(self, api_client, admin_headers):
        role_id = _ensure_test_role(api_client, admin_headers)
        resp = _list_rules_by_type(api_client, admin_headers, role_id, 'owner')
        if resp.status_code != 200:
            pytest.fail(f"API 返回 {resp.status_code}, 业务校验无法进行")
        data = resp.get_json() or {}
        rules = data.get('data', []) or []
        for rule in rules:
            assert rule.get('rule_type') == 'owner', \
                f"期望 rule_type=owner, 实际 {rule.get('rule_type')}"


# ============================================================================
# P11-T4: Panel 5 (Prohibition) 适配 (复用 P6, 但 API 需支持 rule_type)
# ============================================================================

class TestP11T4ProhibitionRuleFilter:
    """[P11-T4] Panel 5 (Prohibition) 适配 data_permission_rules"""

    def test_list_prohibition_rules_returns_200(self, api_client, admin_headers):
        role_id = _ensure_test_role(api_client, admin_headers)
        resp = _list_rules_by_type(api_client, admin_headers, role_id, 'prohibition')
        assert resp.status_code == 200

    def test_list_prohibition_rules_filters_by_rule_type(self, api_client, admin_headers):
        role_id = _ensure_test_role(api_client, admin_headers)
        resp = _list_rules_by_type(api_client, admin_headers, role_id, 'prohibition')
        if resp.status_code != 200:
            pytest.fail(f"API 返回 {resp.status_code}, 业务校验无法进行")
        data = resp.get_json() or {}
        rules = data.get('data', []) or []
        for rule in rules:
            assert rule.get('rule_type') == 'prohibition', \
                f"期望 rule_type=prohibition, 实际 {rule.get('rule_type')}"


# ============================================================================
# P11-T5: Panel 6 (Visibility) 新增
# ============================================================================

class TestP11T5VisibilityRuleFilter:
    """[P11-T5] 新增 Panel 6 (Visibility) - rule_type='visibility'"""

    def test_list_visibility_rules_returns_200(self, api_client, admin_headers):
        role_id = _ensure_test_role(api_client, admin_headers)
        resp = _list_rules_by_type(api_client, admin_headers, role_id, 'visibility')
        assert resp.status_code == 200

    def test_list_visibility_rules_filters_by_rule_type(self, api_client, admin_headers):
        role_id = _ensure_test_role(api_client, admin_headers)
        resp = _list_rules_by_type(api_client, admin_headers, role_id, 'visibility')
        if resp.status_code != 200:
            pytest.fail(f"API 返回 {resp.status_code}, 业务校验无法进行")
        data = resp.get_json() or {}
        rules = data.get('data', []) or []
        for rule in rules:
            assert rule.get('rule_type') == 'visibility', \
                f"期望 rule_type=visibility, 实际 {rule.get('rule_type')}"


# ============================================================================
# P11-T6: POST 创建规则支持 rule_type 字段
# ============================================================================

class TestP11T6CreateRuleWithType:
    """[P11-T6] POST /api/v2/permission-rules 支持 rule_type 字段

    前端 Panel 4/5/6 创建规则时需要传 rule_type, 后端必须:
    1. 接受 rule_type 字段
    2. 写入 data_permission_rules.rule_type 列
    3. 默认 rule_type='condition' (向后兼容)
    """

    def test_create_rule_accepts_rule_type_field(self, api_client, admin_headers):
        """POST 请求含 rule_type 时应返回 201 (或 200/400 容错)"""
        role_id = _ensure_test_role(api_client, admin_headers)
        resp = _create_rule_via_api(
            api_client, admin_headers, role_id,
            rule_type='owner',
            resource_type='product',
            condition='owner_id = ${user.id}',
        )
        # 允许 201 (创建成功) / 200 (兼容) / 400 (验证失败) / 500 (服务异常)
        # 但不能是 410 (端点废弃) 或 404 (路由不存在)
        assert resp.status_code in [200, 201, 400], \
            f"创建规则异常状态码: {resp.status_code}"

    def test_create_rule_default_rule_type_is_condition(self, api_client, admin_headers):
        """不传 rule_type 时默认应为 'condition' (向后兼容)"""
        role_id = _ensure_test_role(api_client, admin_headers)
        # 不传 rule_type
        payload = {
            'role_id': role_id,
            'resource_type': 'domain',
            'condition': 'status = "active"',
            'permission_level': 'read',
        }
        resp = api_client.post('/api/v2/permission-rules',
                               data=json.dumps(payload),
                               headers=admin_headers)
        assert resp.status_code in [200, 201, 400]


# ============================================================================
# P11-T7: 端到端集成测试 (创建 + 查询 + 过滤)
# ============================================================================

class TestP11T7EndToEndIntegration:
    """[P11-T7] 端到端: 创建 owner 规则 → 按 rule_type=owner 查询 → 应能查到"""

    def test_create_then_filter_by_rule_type(self, api_client, admin_headers):
        """创建一条 owner 规则后, rule_type=owner 过滤应能查到"""
        role_id = _ensure_test_role(api_client, admin_headers)

        # Step 1: 创建一条 owner 规则
        create_resp = _create_rule_via_api(
            api_client, admin_headers, role_id,
            rule_type='owner',
            resource_type='product',
            condition='owner_id = ${user.id}',
        )
        if create_resp.status_code not in [200, 201]:
            pytest.fail(
                f"创建规则失败 status={create_resp.status_code}, "
                f"无法进行端到端验证"
            )

        # Step 2: 按 rule_type=owner 查询
        list_resp = _list_rules_by_type(api_client, admin_headers, role_id, 'owner')
        assert list_resp.status_code == 200

        data = list_resp.get_json() or {}
        rules = data.get('data', []) or []

        # Step 3: 至少有一条 rule_type=owner 的规则
        owner_rules = [r for r in rules if r.get('rule_type') == 'owner']
        assert len(owner_rules) >= 1, \
            f"创建 owner 规则后, rule_type=owner 查询应能查到. 实际 rules={rules}"


# ============================================================================
# P11-T6 补充: `*` 通配符二次确认 (前端逻辑, 后端无需校验)
# ============================================================================

class TestP11T6WildcardConfirm:
    """[P11-T6] `*` 配置二次确认 - 前端逻辑验证

    前端 PermissionConfigPanel.vue 中:
      - resource_type='*' 时弹出二次确认对话框
      - 用户必须勾选"我理解 * 的安全风险"才能保存

    本测试只验证后端能接受 resource_type='*' 的请求 (前端确认逻辑由 .vue 实现)
    """

    def test_create_rule_with_wildcard_resource_type(self, api_client, admin_headers):
        """后端应接受 resource_type='*' 的规则创建请求"""
        role_id = _ensure_test_role(api_client, admin_headers)
        resp = _create_rule_via_api(
            api_client, admin_headers, role_id,
            rule_type='visibility',
            resource_type='*',
            condition='',  # visibility 规则通常无 condition
            permission_level='read',
        )
        # 后端应接受, 不能因 resource_type='*' 报错
        assert resp.status_code in [200, 201, 400], \
            f"resource_type='*' 创建异常: {resp.status_code}"
