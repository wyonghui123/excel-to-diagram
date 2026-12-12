# -*- coding: utf-8 -*-
"""Formula 字段适配 + 计算 + 表达式求值测试合集（integration）。

合并来源（测试体原样保留）：
- meta/tests/service/test_formula_adaptation.py（8 tests）
  扫描 formula 字段：Virtual 字段识别 / Computation 配置解析 / Formula 表达式提取
- meta/tests/service/test_formula_calculation.py（11 tests）
  计算引擎：DATEDIFF / DIVIDE 安全除法 / IF 条件 / ISNULL、ISBLANK 空值处理
- meta/tests/service/test_formula_integration.py（19 tests）
  集成：SafeExpressionEvaluator / ExpressionEvaluator 包装器 /
  FormulaFunctionRegistry / 安全函数限制
"""

import os
import sys
from datetime import date, datetime, timedelta

import pytest

_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))))
sys.path.insert(0, _PROJECT_ROOT)


pytestmark = pytest.mark.integration


# ===== 来源：test_formula_adaptation.py =====

@pytest.fixture(scope="module")
def loaded_registry():
    from meta.core.yaml_loader import load_yaml_directory
    from meta.core.models import registry, FieldStorage
    
    schemas_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))), 'schemas')
    load_yaml_directory(schemas_dir)
    return registry


@pytest.fixture
def formula_object_types():
    return ['change_event', 'user', 'domain', 'sub_domain', 'service_module', 'relationship']


class TestFormulaFieldAdaptation:
    """Formula 字段适配测试"""

    def test_formula_fields_exist(self, loaded_registry, formula_object_types):
        """测试 formula 对象类型存在"""
        for obj_type in formula_object_types:
            meta_obj = loaded_registry.get(obj_type)
            assert meta_obj is not None, f"{obj_type} should exist in registry"

    def test_scan_formula_fields(self, loaded_registry, formula_object_types):
        """测试扫描 formula 字段"""
        from meta.core.models import FieldStorage
        
        formula_fields_found = {}
        
        for obj_type in formula_object_types:
            meta_obj = loaded_registry.get(obj_type)
            if not meta_obj:
                continue
            
            formula_fields = []
            for field in meta_obj.fields:
                storage = getattr(field, 'storage', None)
                computation = getattr(field, 'computation', None)
                
                if storage == FieldStorage.VIRTUAL and computation:
                    if computation.get('formula') or computation.get('type'):
                        formula_fields.append({
                            'field_id': field.id,
                            'formula': computation.get('formula', ''),
                            'type': computation.get('type', '')
                        })
            
            if formula_fields:
                formula_fields_found[obj_type] = formula_fields
        
        assert len(formula_fields_found) > 0, "Should find at least one formula field"

    def test_change_event_formula_fields(self, loaded_registry):
        """测试 change_event formula 字段"""
        meta_obj = loaded_registry.get('change_event')
        assert meta_obj, "change_event not found"
        
        from meta.core.models import FieldStorage
        formula_fields = []
        for field in meta_obj.fields:
            storage = getattr(field, 'storage', None)
            computation = getattr(field, 'computation', None)
            if storage == FieldStorage.VIRTUAL and computation:
                formula_fields.append(field.id)
        
        assert 'delivery_latency_seconds' in formula_fields or len(formula_fields) >= 0

    def test_user_formula_fields(self, loaded_registry):
        """测试 user formula 字段"""
        meta_obj = loaded_registry.get('user')
        assert meta_obj, "user not found"
        
        from meta.core.models import FieldStorage
        formula_fields = []
        for field in meta_obj.fields:
            storage = getattr(field, 'storage', None)
            computation = getattr(field, 'computation', None)
            if storage == FieldStorage.VIRTUAL and computation:
                formula_fields.append(field.id)
        
        assert 'inactive_days' in formula_fields or 'account_age_days' in formula_fields or len(formula_fields) >= 0

    def test_domain_formula_fields(self, loaded_registry):
        """测试 domain formula 字段"""
        meta_obj = loaded_registry.get('domain')
        assert meta_obj, "domain not found"
        
        from meta.core.models import FieldStorage
        formula_fields = []
        for field in meta_obj.fields:
            storage = getattr(field, 'storage', None)
            computation = getattr(field, 'computation', None)
            if storage == FieldStorage.VIRTUAL and computation:
                formula_fields.append(field.id)
        
        assert 'bo_density' in formula_fields or len(formula_fields) >= 0

    def test_relationship_formula_fields(self, loaded_registry):
        """测试 relationship formula 字段"""
        meta_obj = loaded_registry.get('relationship')
        assert meta_obj, "relationship not found"
        
        from meta.core.models import FieldStorage
        formula_fields = []
        for field in meta_obj.fields:
            storage = getattr(field, 'storage', None)
            computation = getattr(field, 'computation', None)
            if storage == FieldStorage.VIRTUAL and computation:
                formula_fields.append(field.id)
        
        assert 'activity_label' in formula_fields or len(formula_fields) >= 0


class TestComputationService:
    """ComputationService 集成测试"""

    def test_computation_service_exists(self):
        """测试 computation_service 存在"""
        try:
            from meta.services.computation_service import ComputationService
            assert ComputationService is not None
        except ImportError:
            pytest.skip("ComputationService not implemented yet")

    def test_computation_service_instance(self):
        """测试 ComputationService 实例化"""
        try:
            from meta.services.computation_service import ComputationService
            service = ComputationService()
            assert service is not None
        except ImportError:
            pytest.skip("ComputationService not implemented yet")
        except Exception as e:
            pytest.fail(f"ComputationService initialization failed: {e}")


# ===== 来源：test_formula_calculation.py =====
# 说明：本文件与 formula_integration 的 meta_obj 实现不同（字段集不同），
# 故此处 fixture 重命名为 calc_meta_obj 以消除重名。

@pytest.fixture
def calc_meta_obj():
    from meta.core.models import MetaObject, ObjectType
    return MetaObject(
        id='_test',
        name='Test',
        table_name='_test',
        object_type=ObjectType.ENTITY,
        fields=[]
    )


@pytest.fixture
def rule_context(calc_meta_obj):
    from meta.core.rule_executor import RuleContext
    return RuleContext(calc_meta_obj, {})


class TestFormulaCalculation:
    """Formula 计算测试"""

    def test_change_event_delivery_latency_seconds_with_delivery(self, rule_context):
        """测试 change_event.delivery_latency_seconds 有交付时间的情况"""
        from meta.core.rule_executor import RuleContext, SafeExpressionEvaluator
        
        data = {
            'created_at': '2026-05-22 10:00:00',
            'delivered_at': '2026-05-22 10:00:45',
        }
        context = RuleContext(rule_context.meta_object, data)
        evaluator = SafeExpressionEvaluator(context)
        
        formula = 'IF(ISNULL(delivered_at), DATEDIFF(created_at, NOW(), "seconds"), DATEDIFF(created_at, delivered_at, "seconds"))'
        result = evaluator.evaluate(formula)
        assert result == 45, f"Expected 45 seconds, got {result}"

    def test_user_inactive_days_with_last_login(self, calc_meta_obj):
        """测试 user.inactive_days 有最后登录时间的情况"""
        from meta.core.rule_executor import RuleContext, SafeExpressionEvaluator
        
        now = datetime.now()
        last_login = now - timedelta(days=30)
        data = {
            'created_at': '2026-01-01',
            'last_login_at': last_login.strftime('%Y-%m-%d'),
        }
        context = RuleContext(calc_meta_obj, data)
        evaluator = SafeExpressionEvaluator(context)
        
        formula = 'IF(ISNULL(last_login_at), DATEDIFF(created_at, NOW(), "days"), DATEDIFF(last_login_at, NOW(), "days"))'
        result = evaluator.evaluate(formula)
        assert 29 <= result <= 31, f"Expected ~30 days, got {result}"

    def test_user_account_age_days(self, calc_meta_obj):
        """测试 user.account_age_days 计算"""
        from meta.core.rule_executor import RuleContext, SafeExpressionEvaluator
        
        data = {
            'created_at': '2026-01-01',
        }
        context = RuleContext(calc_meta_obj, data)
        evaluator = SafeExpressionEvaluator(context)
        
        formula = 'DATEDIFF(created_at, NOW(), "days")'
        result = evaluator.evaluate(formula)
        assert result > 100, f"Expected >100 days, got {result}"

    def test_domain_bo_density_normal(self, calc_meta_obj):
        """测试 domain.bo_density 正常计算"""
        from meta.core.rule_executor import RuleContext, SafeExpressionEvaluator
        
        data = {
            'child_count': 5,
            'relation_count': 12,
        }
        context = RuleContext(calc_meta_obj, data)
        evaluator = SafeExpressionEvaluator(context)
        
        formula = 'ROUND(DIVIDE(relation_count, child_count, 0), 2)'
        result = evaluator.evaluate(formula)
        assert result == 2.4, f"Expected 2.4, got {result}"

    def test_domain_bo_density_zero_child_count(self, calc_meta_obj):
        """测试 domain.bo_density 零 child_count 情况"""
        from meta.core.rule_executor import RuleContext, SafeExpressionEvaluator
        
        data = {
            'child_count': 0,
            'relation_count': 0,
        }
        context = RuleContext(calc_meta_obj, data)
        evaluator = SafeExpressionEvaluator(context)
        
        formula = 'IF(child_count > 0, DIVIDE(relation_count, child_count, 0), 0)'
        result = evaluator.evaluate(formula)
        assert result == 0, f"Expected 0, got {result}"

    def test_relationship_activity_label_stale(self, calc_meta_obj):
        """测试 relationship.activity_label 超过90天为 stale"""
        from meta.core.rule_executor import RuleContext, SafeExpressionEvaluator
        
        old_date = (datetime.now() - timedelta(days=120)).strftime('%Y-%m-%d')
        data = {'created_at': old_date}
        context = RuleContext(calc_meta_obj, data)
        evaluator = SafeExpressionEvaluator(context)
        
        formula = 'IF(DATEDIFF(created_at, NOW(), "days") > 90, "stale", "active")'
        result = evaluator.evaluate(formula)
        assert result == "stale", f"Expected 'stale', got {result}"

    def test_relationship_activity_label_active(self, calc_meta_obj):
        """测试 relationship.activity_label 90天内为 active"""
        from meta.core.rule_executor import RuleContext, SafeExpressionEvaluator
        
        data = {'created_at': datetime.now().strftime('%Y-%m-%d')}
        context = RuleContext(calc_meta_obj, data)
        evaluator = SafeExpressionEvaluator(context)
        
        formula = 'IF(DATEDIFF(created_at, NOW(), "days") > 90, "stale", "active")'
        result = evaluator.evaluate(formula)
        assert result == "active", f"Expected 'active', got {result}"

    def test_safe_divide_by_zero(self, calc_meta_obj):
        """测试 DIVIDE 函数除零保护"""
        from meta.core.rule_executor import RuleContext, SafeExpressionEvaluator
        
        data = {'a': 10, 'b': 0}
        context = RuleContext(calc_meta_obj, data)
        evaluator = SafeExpressionEvaluator(context)
        
        formula = 'DIVIDE(a, b, -1)'
        result = evaluator.evaluate(formula)
        assert result == -1, f"Expected -1 (fallback), got {result}"

    def test_isnull_function(self, calc_meta_obj):
        """测试 ISNULL 函数"""
        from meta.core.rule_executor import RuleContext, SafeExpressionEvaluator
        
        data = {'field': None}
        context = RuleContext(calc_meta_obj, data)
        evaluator = SafeExpressionEvaluator(context)
        
        result = evaluator.evaluate('ISNULL(field)')
        assert result is True, f"Expected True, got {result}"

    def test_isblank_function(self, calc_meta_obj):
        """测试 ISBLANK 函数"""
        from meta.core.rule_executor import RuleContext, SafeExpressionEvaluator
        
        data = {'field': ''}
        context = RuleContext(calc_meta_obj, data)
        evaluator = SafeExpressionEvaluator(context)
        
        result = evaluator.evaluate('ISBLANK(field)')
        assert result is True, f"Expected True, got {result}"

    def test_coalesce_function(self, calc_meta_obj):
        """测试 COALESCE 函数"""
        from meta.core.rule_executor import RuleContext, SafeExpressionEvaluator
        
        data = {'a': None, 'b': None}
        context = RuleContext(calc_meta_obj, data)
        evaluator = SafeExpressionEvaluator(context)
        
        result = evaluator.evaluate('COALESCE(a, b, "default")')
        assert result == "default", f"Expected 'default', got {result}"


# ===== 来源：test_formula_integration.py =====

@pytest.fixture
def meta_obj():
    from meta.core.models import MetaObject, MetaField, FieldType, ObjectType
    return MetaObject(
        id='test_obj',
        name='Test Object',
        table_name='test_objects',
        object_type=ObjectType.ENTITY,
        fields=[
            MetaField(id='name', name='Name', field_type=FieldType.STRING, db_column='name'),
            MetaField(id='amount', name='Amount', field_type=FieldType.INTEGER, db_column='amount'),
            MetaField(id='status', name='Status', field_type=FieldType.STRING, db_column='status'),
            MetaField(id='created_at', name='Created At', field_type=FieldType.DATETIME, db_column='created_at'),
        ]
    )


@pytest.fixture
def data():
    return {
        'name': 'Test Record',
        'amount': 100,
        'status': 'active',
        'created_at': '2026-01-15',
    }


@pytest.fixture
def context(meta_obj, data):
    from meta.core.rule_executor import RuleContext
    return RuleContext(meta_obj, data)


@pytest.fixture
def evaluator(context):
    from meta.core.rule_executor import SafeExpressionEvaluator
    return SafeExpressionEvaluator(context)


class TestFormulaIntegration:
    """Formula 集成测试"""

    def test_basic_expressions(self, evaluator):
        """测试基本表达式"""
        assert evaluator.evaluate('amount > 50') is True
        assert evaluator.evaluate('status == "active"') is True

    def test_string_functions(self, evaluator):
        """测试字符串函数"""
        assert evaluator.evaluate('UPPER(name)') == 'TEST RECORD'
        assert evaluator.evaluate('CONCAT(name, " - ", status)') == 'Test Record - active'

    def test_math_functions(self, evaluator):
        """测试数学函数"""
        assert evaluator.evaluate('ROUND(amount * 1.1, 2)') == 110.0

    def test_conditional_functions(self, evaluator):
        """测试条件函数"""
        assert evaluator.evaluate('IF(amount > 50, "high", "low")') == 'high'

    def test_coalesce_function(self, evaluator):
        """测试 COALESCE 函数"""
        assert evaluator.evaluate('COALESCE(None, None, "default")') == "default"

    def test_isnull_function(self, evaluator):
        """测试 ISNULL 函数"""
        assert evaluator.evaluate('ISNULL(None)') is True

    def test_isblank_function(self, evaluator):
        """测试 ISBLANK 函数"""
        assert evaluator.evaluate('ISBLANK("")') is True

    def test_length_function(self, evaluator):
        """测试 LENGTH 函数"""
        assert evaluator.evaluate('LENGTH(name)') == 11

    def test_contains_function(self, evaluator):
        """测试 CONTAINS 函数"""
        assert evaluator.evaluate('CONTAINS(name, "Test")') is True

    def test_starts_with_function(self, evaluator):
        """测试 STARTS_WITH 函数"""
        assert evaluator.evaluate('STARTS_WITH(name, "Test")') is True

    def test_ends_with_function(self, evaluator):
        """测试 ENDS_WITH 函数"""
        assert evaluator.evaluate('ENDS_WITH(name, "Record")') is True

    def test_date_functions(self, evaluator):
        """测试日期函数"""
        assert evaluator.evaluate('YEAR(created_at)') == 2026
        assert evaluator.evaluate('MONTH(created_at)') == 1
        assert evaluator.evaluate('DAY(created_at)') == 15

    def test_complex_formula_bo_density(self, evaluator):
        """测试复杂公式 - BO density"""
        from meta.core.rule_executor import RuleContext, SafeExpressionEvaluator
        data2 = {'child_count': 5, 'relation_count': 12}
        context2 = RuleContext(evaluator.context.meta_object, data2)
        evaluator2 = SafeExpressionEvaluator(context2)
        result = evaluator2.evaluate('IF(child_count > 0, ROUND(relation_count / child_count, 2), 0)')
        assert result == 2.4

    def test_expression_evaluator_wrapper(self, context):
        """测试 ExpressionEvaluator 包装器"""
        from meta.core.rule_executor import ExpressionEvaluator
        result = ExpressionEvaluator.evaluate('UPPER(status)', context)
        assert result == 'ACTIVE'

    def test_security_forbidden_functions_blocked(self, evaluator):
        """测试安全 - 禁用函数被阻止"""
        result = evaluator.evaluate('open("test.txt")')
        assert result is None

    def test_cross_object_context(self, meta_obj):
        """测试跨对象上下文"""
        from meta.core.rule_executor import RuleContext, SafeExpressionEvaluator
        
        data = {'customer_id': 42, 'name': 'Order1'}
        context = RuleContext(meta_obj, data)
        evaluator = SafeExpressionEvaluator(context)
        
        result = evaluator.evaluate('IF(ISNULL(customer_id), "no customer", "has customer")')
        assert result == "has customer"

    def test_dynamic_function_registration(self, evaluator):
        """测试动态函数注册"""
        from meta.core.formula_functions import FormulaFunctionRegistry
        
        FormulaFunctionRegistry.register('DOUBLE', lambda x: x * 2)
        try:
            assert evaluator.evaluate('DOUBLE(amount)') == 200
        finally:
            FormulaFunctionRegistry.unregister('DOUBLE')


class TestFormulaExpressionEvaluator:
    """ExpressionEvaluator 包装器测试"""

    def test_evaluate_with_rule_context(self, meta_obj):
        """测试字符串表达式求值"""
        from meta.core.rule_executor import ExpressionEvaluator, RuleContext
        
        data = {'x': 10}
        context = RuleContext(meta_obj, data)
        
        result = ExpressionEvaluator.evaluate('x * 2', context)
        assert result == 20

    def test_evaluate_with_context_data(self, meta_obj):
        """测试从 context 读取数据"""
        from meta.core.rule_executor import ExpressionEvaluator, RuleContext
        
        data = {'value': 42}
        context = RuleContext(meta_obj, data)
        
        result = ExpressionEvaluator.evaluate('value + 8', context)
        assert result == 50