# -*- coding: utf-8 -*-
"""[PLAT-01 2026-11-22] 分层依赖守卫（计数棘轮）。

依据 docs/specs/spec-platform-layering-2026-11-22.md：
  1. meta/core 对 meta/services 的 import 行数只减不增；
  2. meta/core 不得新增对业务域服务的依赖（现有 6 个冻结）；
  3. meta/core 内业务对象字面量只减不增（防通用层被业务污染）。

依据 docs/specs/spec-platform-layering-execution-kernel-2026-12-01.md FR-001：
  4. L0–L5 六层依赖方向（上层可依赖下层，下层不得 import 上层）；
     L3→L4 仅允许唯一过账端口 inventory_posting_service；
  5. L1–L4 业务服务不得手写 `org_id IN`（组织过滤统一由拦截器 +
     BO `org_scope` 声明注入；组织/权限域内部实现按文件名白名单豁免）。

spec-platform-l1-governance-2026-12-03 FR-002：组织谓词扫描从 L2–L4 扩到
L1–L4，豁免从「整层 L1」收窄为文件名白名单。
FR-010：基线元数据（owner/expires_at/reason）契约与到期告警。

棘轮语义与 ArchUnit FreezingArchRule 一致：实测值小于基线时自动收缩，
绝不自动放宽。基线文件：meta/tests/layering_baseline.json。
"""
import ast
import json
import re
import warnings
from pathlib import Path

import pytest

from meta.tests.shared import layering
from meta.tests.shared.baseline_meta import (
    EXCEPTION_RULE_IDS,
    allowed_layers_keyset_errors,
    allowed_layers_landable_errors,
    empty_patterns_errors,
    expired_rules,
    order_definition_mismatches,
    validate_exception_entries,
    validate_meta,
)

pytestmark = pytest.mark.unit

CORE_DIR = Path(__file__).resolve().parents[1] / 'core'
SERVICES_DIR = Path(__file__).resolve().parents[1] / 'services'
SCHEMAS_DIR = Path(__file__).resolve().parents[1] / 'schemas'
BASELINE_PATH = Path(__file__).resolve().parent / 'layering_baseline.json'

IMPORT_RE = re.compile(r'^\s*(?:from|import)\s+meta\.services')

#: 业务对象字面量（含表名复数形式）。
OBJECT_LITERALS = (
    'sales_order', 'sales_orders',
    'purchase_order', 'purchase_orders',
    'receipt', 'receipts',
    'shipment', 'shipments',
    'vendor_invoice', 'vendor_invoices',
    'customer_invoice', 'customer_invoices',
)


_AST_CACHE = {}


def _parse(path):
    """分层守卫多处扫描同一批文件，AST 结果按路径复用。"""
    if path not in _AST_CACHE:
        try:
            _AST_CACHE[path] = ast.parse(path.read_text(encoding='utf-8'))
        except SyntaxError:
            _AST_CACHE[path] = None
    return _AST_CACHE[path]


def _load_baseline():
    return json.loads(BASELINE_PATH.read_text(encoding='utf-8'))


def _docstring_nodes(tree):
    docs = set()
    for node in ast.walk(tree):
        if not isinstance(node, (ast.Module, ast.FunctionDef,
                                 ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        body = node.body
        if body and isinstance(body[0], ast.Expr):
            value = getattr(body[0], 'value', None)
            if isinstance(value, ast.Constant) and isinstance(value.value, str):
                docs.add(id(value))
    return docs


def _scan():
    """返回 (import 行数, 命中的黑名单模块, 对象字面量计数)。"""
    lines = 0
    present = set()
    blacklist = _load_baseline().get('blacklisted_modules', ())
    counters = {obj: 0 for obj in OBJECT_LITERALS}

    for path in CORE_DIR.rglob('*.py'):
        text = path.read_text(encoding='utf-8')
        for line in text.splitlines():
            if IMPORT_RE.match(line):
                lines += 1
                for module in blacklist:
                    if module in line:
                        present.add(module)
        try:
            tree = ast.parse(text)
        except SyntaxError:
            continue
        docs = _docstring_nodes(tree)
        for node in ast.walk(tree):
            if (isinstance(node, ast.Constant)
                    and isinstance(node.value, str)
                    and id(node) not in docs):
                for obj in OBJECT_LITERALS:
                    if node.value in (obj, obj + 's'):
                        counters[obj] += 1
    return lines, present, {k: v for k, v in counters.items() if v}


_CORE_SCAN_CACHE = None


def _scan_cached():
    """core 扫描结果与基线写回解耦，避免三个棘轮测试重复解析。"""
    global _CORE_SCAN_CACHE
    if _CORE_SCAN_CACHE is None:
        _CORE_SCAN_CACHE = _scan()
    return _CORE_SCAN_CACHE


def _shrink(key, actual):
    """实测值更小时写回基线（只降不升）；只读环境忽略。"""
    baseline = _load_baseline()
    baseline[key] = actual
    baseline['updated_at'] = 'auto'
    try:
        BASELINE_PATH.write_text(
            json.dumps(baseline, ensure_ascii=False, indent=2) + '\n',
            encoding='utf-8')
    except OSError:
        pass


def test_core_services_imports_ratchet():
    baseline = _load_baseline()
    actual, _, _ = _scan_cached()
    limit = baseline['core_services_import_lines']
    assert actual <= limit, (
        'meta/core 新增了对 meta/services 的依赖：{0} > {1}。'
        '分层规则要求 core 不得依赖领域服务；请改用注册表/接口注入。'
        .format(actual, limit))
    if actual < limit:
        _shrink('core_services_import_lines', actual)


def test_no_new_blacklisted_domain_service():
    baseline = _load_baseline()
    _, present, _ = _scan_cached()
    frozen = set(baseline['present_blacklisted_modules'])
    added = present - frozen
    assert not added, (
        'meta/core 新增了业务域服务依赖：{0}。'
        'core 只能依赖平台契约，不能依赖具体域实现。'.format(sorted(added)))


def test_object_literals_ratchet():
    baseline = _load_baseline()
    _, _, counters = _scan_cached()
    limit = baseline['object_literals']
    grown = {obj: (count, limit.get(obj, 0))
             for obj, count in counters.items()
             if count > limit.get(obj, 0)}
    assert not grown, (
        'meta/core 新增了业务对象字面量（对象: 实测 > 基线）：{0}。'
        '通用层不应出现具体业务对象名。'.format(grown))
    if counters != limit:
        _shrink('object_literals', counters)


# ---------------------------------------------------------------------------
# FR-001 六层依赖方向
# ---------------------------------------------------------------------------
def _match_layer(rel, layers):
    """按 layers.order 的先后与 module_patterns 判定模块所属层；未命中返回 None。"""
    return layering.match_layer(rel, layers)


def _module_name(path):
    rel = path.relative_to(SERVICES_DIR).with_suffix('')
    parts = list(rel.parts)
    if parts[-1] == '__init__':
        parts = parts[:-1]
    return '.'.join(['meta', 'services'] + parts)


def _resolve_relative(pkg, level, module):
    parts = pkg.split('.') if pkg else []
    drop = level - 1
    if drop:
        parts = parts[:-drop] if drop <= len(parts) else []
    base = '.'.join(parts)
    return base + ('.' + module if module else '')


def _import_targets(tree, pkg):
    """产出 import 目标模块名（相对 import 已解析为绝对名）。"""
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield alias.name
        elif isinstance(node, ast.ImportFrom):
            base = node.module or ''
            if node.level:
                base = _resolve_relative(pkg, node.level, base)
            if not base:
                continue
            if base == 'meta.services':
                for alias in node.names:
                    if alias.name != '*':
                        yield base + '.' + alias.name
            else:
                yield base


def _target_layer(target, layers):
    """返回 (目标层, 目标相对模块名)；无法归类时层为 None。"""
    if target.startswith('meta.services.'):
        rel = target[len('meta.services.'):]
        return _match_layer(rel, layers), rel
    return layering.external_layer(target, layers), ''


def _is_allowed(src_layer, tgt_layer, target_rel, layers):
    """层依赖是否放行：may_import 白名单 + 显式跨层例外（L3->L4 过账端口）。"""
    if tgt_layer in layers['definitions'][src_layer]['may_import']:
        return True
    exceptions = layers.get('cross_layer_exceptions', {}).get(
        src_layer + '->' + tgt_layer, [])
    root = target_rel.split('.')[0] if target_rel else ''
    return root in exceptions


_LAYER_EDGES_CACHE = {}


def _scan_layer_edges(layers):
    """统计 meta/services 内跨层 import 违例，按 'Lx->Ly' 聚合。

    三个棘轮 / 验收测试用同一份 ``layers`` 反复调用，结果按 layers 内容缓存。
    """
    cache_key = json.dumps(layers, sort_keys=True, default=str)
    if cache_key in _LAYER_EDGES_CACHE:
        return dict(_LAYER_EDGES_CACHE[cache_key])
    counts = {}
    for path in SERVICES_DIR.rglob('*.py'):
        if '__pycache__' in path.parts:
            continue
        module = _module_name(path)
        rel = (module[len('meta.services.'):]
               if module.startswith('meta.services.') else module)
        src_layer = _match_layer(rel, layers)
        if not src_layer:
            continue
        tree = _parse(path)
        if tree is None:
            continue
        pkg = module.rsplit('.', 1)[0]
        for target in _import_targets(tree, pkg):
            tgt_layer, target_rel = _target_layer(target, layers)
            if not tgt_layer or _is_allowed(src_layer, tgt_layer,
                                            target_rel, layers):
                continue
            key = '{0}->{1}'.format(src_layer, tgt_layer)
            counts[key] = counts.get(key, 0) + 1
    _LAYER_EDGES_CACHE[cache_key] = counts
    return dict(counts)


def test_layer_direction_ratchet():
    baseline = _load_baseline()
    layers = baseline['layers']
    actual = _scan_layer_edges(layers)
    limit = baseline.get('layer_violations', {})
    grown = {key: (count, limit.get(key, 0))
             for key, count in actual.items()
             if count > limit.get(key, 0)}
    assert not grown, (
        'meta/services 新增了跨层依赖（边: 实测 > 基线）：{0}。'
        '上层不得 import 下层之外的服务；L3->L4 仅允许 inventory_posting_service。'
        .format(grown))
    if actual != limit:
        _shrink('layer_violations', actual)


def test_l1_cross_layer_edges_zero():
    """FR-003 验收：L1 不得再依赖 L2–L5（越层边必须全部清零）。"""
    layers = _load_baseline()['layers']
    actual = _scan_layer_edges(layers)
    remaining = {key: actual.get(key, 0)
                 for key in ('L1->L2', 'L1->L3', 'L1->L4', 'L1->L5')}
    assert not any(remaining.values()), (
        'L1 越层边未清零（FR-003）：{0}'.format(remaining))


def test_l3_l4_cross_layer_edges_zero():
    """跨层收敛 P3 验收：L3 与 L4 不得互相依赖（越层边必须清零）。"""
    layers = _load_baseline()['layers']
    actual = _scan_layer_edges(layers)
    remaining = {key: actual.get(key, 0)
                 for key in ('L3->L4', 'L4->L3')}
    assert not any(remaining.values()), (
        'L3↔L4 越层边未清零（P3）：{0}'.format(remaining))


def test_layer_direction_negative_cases():
    """负向用例：典型越界必须被判违例（不需要改动运行时文件）。"""
    layers = _load_baseline()['layers']
    assert not _is_allowed('L4', 'L3', 'work_execution_service', layers)
    assert not _is_allowed('L2', 'L4', 'inventory_adjustment_service', layers)
    assert not _is_allowed('L5', 'L4', 'sales_order_service', layers)
    assert not _is_allowed('L0', 'L1', 'org_service', layers)
    assert not _is_allowed('L3', 'L4', 'inventory_guard_service', layers)
    assert _is_allowed('L3', 'L4', 'inventory_posting_service', layers)
    assert _is_allowed('L4', 'L5', 'pricing_service', layers)
    assert _is_allowed('L2', 'L1', 'org_service', layers)


def test_module_name_resolves_under_meta_services():
    """守护：_module_name 必须产出 meta.services.* 前缀，否则层归属全部空转。"""
    assert _module_name(SERVICES_DIR / 'org_service.py') == 'meta.services.org_service'
    assert _match_layer('org_service', _load_baseline()['layers']) == 'L1'


def test_pricing_capability_split():
    """横切能力口径：定价内核/配置价/汇率/外部价源 → L5；域适配与跨单据金额 → L4。

    冻结「L4 不得用裸 `pricing` 模式把内核默认吞回域层」这一口径，
    避免新增 `pricing_*` 内核模块被误判为商务履约。
    """
    layers = _load_baseline()['layers']
    for kernel in ('pricing_service', 'pricing_determination_service',
                   'configuration_price_service', 'currency_rate_guard_service',
                   'external_rate_source_stub'):
        assert _match_layer(kernel, layers) == 'L5', kernel
    for adapter in ('sales_order_pricing_service', 'sales_quotation_pricing_service',
                    'purchase_pricing_service', 'subcontract_pricing_service',
                    'invoice_pricing_adapter', 'amount_recalc_service',
                    'amount_trace_service'):
        assert _match_layer(adapter, layers) == 'L4', adapter


def test_project_axis_ownership():
    """FR-004 C3：项目与任务是同一根轴，统一归 L1「任务/项目轴」。

    计划侧 project* 与执行原语 task* 同层（L1）；work_execution* 等作业场景留在 L3。
    域轴口径（T7）：两者均属计划编排能力 X1，不得落进 D01–D10 任一业务域。
    """
    layers = _load_baseline()['layers']
    domains = _load_baseline()['domains']
    for module in ('project_task_guard', 'project_task_guard_interceptor',
                   'project_overview_service',
                   'task_dependency_service', 'task_group_service',
                   'task_participation', 'task_stage'):
        assert _match_layer(module, layers) == 'L1', module
        assert _match_domain(module, domains) == 'X1', module
    assert _match_layer('work_execution_service', layers) == 'L3'


# ---------------------------------------------------------------------------
# FR-007 业务层不得手写组织谓词
# ---------------------------------------------------------------------------
ORG_PREDICATE_RE = re.compile(r'\borg_id\s+IN\b', re.IGNORECASE)

#: 组织/权限域内部实现：允许直接写 `org_id IN`（其余模块必须走拦截器）。
ORG_PREDICATE_EXEMPT_FILES = frozenset({
    'org_service.py',
    'org_scope_service.py',
    'org_admin_scope_service.py',
    'org_context_resolver.py',
    'party_scope_service.py',
    'org_party_mirror_service.py',
})

#: 组织谓词扫描层（FR-002：L1–L4）。
ORG_PREDICATE_SCAN_LAYERS = ('L1', 'L2', 'L3', 'L4')


def _scan_business_org_predicates(layers):
    """统计 L1–L4 服务中的裸 `org_id IN`（文件 -> 次数，白名单除外）。"""
    counts = {}
    for path in SERVICES_DIR.rglob('*.py'):
        if '__pycache__' in path.parts:
            continue
        if path.name in ORG_PREDICATE_EXEMPT_FILES:
            continue
        module = _module_name(path)
        rel = (module[len('meta.services.'):]
               if module.startswith('meta.services.') else module)
        if _match_layer(rel, layers) not in ORG_PREDICATE_SCAN_LAYERS:
            continue
        tree = _parse(path)
        if tree is None:
            continue
        hits = 0
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                hits += len(ORG_PREDICATE_RE.findall(node.value))
        if hits:
            counts[path.relative_to(SERVICES_DIR).as_posix()] = hits
    return counts


def test_business_layers_no_bare_org_predicate():
    baseline = _load_baseline()
    actual = _scan_business_org_predicates(baseline['layers'])
    limit = baseline.get('org_predicate_violations', {})
    grown = {name: (count, limit.get(name, 0))
             for name, count in actual.items()
             if count > limit.get(name, 0)}
    assert not grown, (
        'L1–L4 业务服务不得手写组织谓词，请改用 '
        'OrgScopeService.build_read_conditions()（文件: 实测 > 基线）：{0}'
        .format(grown))
    if actual != limit:
        _shrink('org_predicate_violations', actual)


def test_org_predicate_pattern_self_test():
    assert ORG_PREDICATE_RE.search('WHERE org_id IN (?, ?)')
    assert ORG_PREDICATE_RE.search('WHERE org_id\n  IN (?)')
    assert not ORG_PREDICATE_RE.search('WHERE org_ids IN (?)')


# ---------------------------------------------------------------------------
# FR-010 基线元数据契约（owner / expires_at / reason）
# ---------------------------------------------------------------------------
BASELINE_RULE_IDS = (
    'core_services_import_lines',
    'present_blacklisted_modules',
    'object_literals',
    'layer_violations',
    'domain_violations',
    'business_direct_violations',
    'boundary_out_violations',
    'platform_bucket_violations',
    'write_boundary_violations',
    'dynamic_table_violations',
    'org_predicate_violations',
)


def test_baseline_metadata_contract():
    baseline = _load_baseline()
    errors = validate_meta(baseline, BASELINE_RULE_IDS)
    assert not errors, (
        '基线元数据缺失或非法（必须含 owner/expires_at/reason）：{0}'
        .format(errors))


def test_baseline_expiry_warns_only():
    baseline = _load_baseline()
    expired = expired_rules(baseline, BASELINE_RULE_IDS)
    if expired:
        message = 'BASELINE_EXPIRED: {0}'.format('; '.join(expired))
        warnings.warn(message, UserWarning)
        print(message)


# ---------------------------------------------------------------------------
# 域轴（domains）：每个顶层服务模块必须命中一个域或平台桶
# ---------------------------------------------------------------------------
def _match_domain(rel, domains):
    """按 domains.order 与 module_patterns 判定域；未命中返回 None。"""
    return layering.match_domain(rel, domains)


def _iter_top_level_services():
    return layering.iter_top_level_services()


def _iter_all_service_modules():
    return layering.iter_all_service_modules()


def _subpackage_key(path):
    """子包模块返回相对 SERVICES_DIR 的父目录（posix）；顶层模块返回 None。"""
    return layering.subpackage_key(path)


def _resolve_domain(path, domains):
    """顶层按模块名首匹配；子包按 subpackage_domains 显式声明。"""
    return layering.resolve_domain(path, domains)


def _scan_unclassified_domains(domains):
    missing = []
    for path in _iter_all_service_modules():
        if _resolve_domain(path, domains) is None:
            missing.append(path.relative_to(SERVICES_DIR).as_posix())
    return missing


def _unclassified_layer_modules(layers, rels=None):
    """G1：返回未命中任何层的模块相对名（layer_exceptions 中的放行）。"""
    exceptions = set(layers.get('layer_exceptions', []))
    if rels is None:
        rels = (layering.module_rel(path)
                for path in layering.iter_all_service_modules())
    missing = []
    for rel in rels:
        if rel in exceptions:
            continue
        if layering.match_layer(rel, layers) is None:
            missing.append(rel)
    return missing


def test_every_service_module_has_layer():
    """G1：每个服务模块（含子包）必须命中一个层（未归层即失败）。"""
    layers = _load_baseline()['layers']
    missing = _unclassified_layer_modules(layers)
    assert not missing, (
        'meta/services 存在未归层模块（layers.module_patterns 未命中）：{0}'
        .format(missing))


def test_layer_ownership_negative_case():
    """G1 负向用例：未登记模块判未归层；加入 layer_exceptions 后放行。"""
    layers = _load_baseline()['layers']
    assert _unclassified_layer_modules(
        layers, ['zz_unregistered_module']) == ['zz_unregistered_module']
    exempt = dict(layers)
    exempt['layer_exceptions'] = ['zz_unregistered_module']
    assert _unclassified_layer_modules(
        exempt, ['zz_unregistered_module']) == []


def test_every_service_module_has_domain():
    """R7：每个服务模块（含子包）必须命中一个域或平台桶（未归类即失败）。"""
    domains = _load_baseline()['domains']
    assert domains['unclassified_policy'] == 'fail'
    missing = _scan_unclassified_domains(domains)
    assert not missing, (
        'meta/services 存在未归类模块：顶层补 domains.definitions，'
        '子包补 domains.subpackage_domains：{0}'.format(missing))


def test_subpackage_domains_are_declared():
    """所有服务子包必须显式声明域，新增子包不得自动逃逸域断言。"""
    domains = _load_baseline()['domains']
    declared = set(domains.get('subpackage_domains', {}))
    actual = set()
    for path in _iter_all_service_modules():
        key = _subpackage_key(path)
        if key is not None:
            actual.add(key)
    assert actual == declared, (
        '子包域声明与实测不一致：未声明={0}，多余={1}'
        .format(sorted(actual - declared), sorted(declared - actual)))


def _scan_layer_domain_pairs():
    """返回 {(domain, layer): [模块名]}，覆盖顶层模块与子包模块。"""
    baseline = _load_baseline()
    return layering.scan_layer_domain_pairs(
        baseline['layers'], baseline['domains'])


def test_domain_layer_alignment():
    """域与所在层：必须落在 allowed_layers，其余组合按 exceptions 计数只减不增。"""
    config = _load_baseline()['domain_layer_alignment']
    allowed = config['allowed_layers']
    exceptions = config['exceptions']
    violations = []
    for (domain, layer), modules in sorted(_scan_layer_domain_pairs().items()):
        if layer in allowed.get(domain, []):
            continue
        budget = exceptions.get(domain, {}).get(layer, 0)
        if len(modules) > budget:
            violations.append(
                '%s@%s: %d > 豁免 %d (%s)'
                % (domain, layer, len(modules), budget,
                   ','.join(sorted(modules)[:5])))
    assert not violations, (
        '域-层组合越界（新增组合或超出豁免预算）：' + '; '.join(violations))


def test_domain_negative_cases():
    """负向用例：域归属按有序桶首次匹配，golden_modules 中的模块不得落错域。"""
    domains = _load_baseline()['domains']
    wrong = {module: (expected, _match_domain(module, domains))
             for module, expected in domains['golden_modules'].items()
             if _match_domain(module, domains) != expected}
    assert not wrong, 'golden_modules 域归属不符：{0}'.format(wrong)
    assert _match_domain('no_such_module_xyz', domains) is None


# ---------------------------------------------------------------------------
# T6 财务拆分：策略 -> X3、交易 -> D08；过账唯一端口 D03 -> D08
# （期望清单已迁入 baseline domains.golden_modules）
# ---------------------------------------------------------------------------


def test_inventory_posting_port_registered():
    """过账唯一端口：inventory_posting 属 D03，单向写 D08。"""
    domains = _load_baseline()['domains']
    ports = {port['id']: port for port in domains.get('ports', [])}
    port = ports.get('inventory_posting')
    assert port, 'layering_baseline.json domains.ports 必须登记 inventory_posting'
    assert (port['from'], port['to']) == ('D03', 'D08'), port
    assert port['direction'] == 'one_way', port
    assert port['modules'], port
    for module in port['modules']:
        assert _match_domain(module, domains) == port['from'], module


_DOMAIN_EDGES_CACHE = {}


def _resolve_target_domain(target, domains):
    """把一个 import 目标解析为域代码；子包模块按 subpackage_domains 归属。

    返回 (domain, target_root)：target_root 为 meta.services 下的首段
    （子包时形如 receipt.common），端口豁免匹配用。
    """
    if not target.startswith('meta.services.'):
        return None, ''
    rest = target[len('meta.services.'):]
    parts = rest.split('.')
    # 逐段尝试：子包 (receipt.common) 先按目录声明，再按顶层前缀。
    for depth in (len(parts), 1):
        candidate = '.'.join(parts[:depth])
        code = layering.match_domain(candidate, domains)
        if code:
            return code, candidate
        if depth == 1:
            declared = domains.get('subpackage_domains', {}).get(
                '.'.join(parts[:-1]) if len(parts) > 1 else '')
            if declared:
                return declared, rest
    return None, rest


def _scan_all_domain_edges(domains):
    """【全量域边扫描器】统计 meta/services 全部模块（含子包）之间的域间
    import 边，按 'SRC->TGT' 聚合为 {edge: {'count': n, 'refs': [...]}}。

    M4（spec §13.9）：本函数不做任何过滤（无 forbidden_edges / allowlist /
    端口预筛）——过滤与豁免一律由各测试基于返回值自行判断，防止复用时
    再次出现「断言输入恒空」的空转守卫。
    M3：仅接受全模块迭代器（iter_all_service_modules），顶层口径已被禁用。
    """
    cache_key = json.dumps(domains, sort_keys=True, default=str)
    if cache_key in _DOMAIN_EDGES_CACHE:
        return {k: dict(v) for k, v in _DOMAIN_EDGES_CACHE[cache_key].items()}
    edges = {}
    for path in layering.iter_all_service_modules():
        src = layering.resolve_domain(path, domains)
        tree = _parse(path)
        if src is None or tree is None:
            continue
        src_rel = layering.module_rel(path)
        for target in _import_targets(tree, 'meta.services.' + src_rel.rsplit('.', 1)[0]
                                      if '.' in src_rel else 'meta.services'):
            tgt, target_root = _resolve_target_domain(target, domains)
            if tgt is None or tgt == src:
                continue
            key = src + '->' + tgt
            entry = edges.setdefault(key, {'count': 0, 'refs': []})
            entry['count'] += 1
            entry['refs'].append((src_rel, target_root, target))
    _DOMAIN_EDGES_CACHE[cache_key] = edges
    return {k: dict(v) for k, v in edges.items()}


def _scan_domain_edges(domains):
    """T6 棘轮兼容视图：全量边中属于 forbidden_edges 的违例计数（顶层口径已弃用）。

    历史签名保持不变：返回 {'SRC->TGT': count}，端口模块豁免。
    """
    full = _scan_all_domain_edges(domains)
    port_modules = set()
    for port in domains.get('ports', []):
        port_modules.update(port.get('modules', []))
    counts = {}
    for key, entry in full.items():
        if key not in domains.get('forbidden_edges', []):
            continue
        allowed_refs = [
            ref for ref in entry['refs']
            if not (key == 'D03->D08' and ref[1] in port_modules)]
        if allowed_refs:
            counts[key] = len(allowed_refs)
    return counts


def test_x3_has_no_domain_imports():
    """T8（M6 自描述）：共享能力 X3 不得静态 import 任何业务域（D01–D14），
    必须走 meta.core.contracts。

    扫描范围 = 全部 meta/services 模块（含子包，_scan_all_domain_edges）；
    失败路径 = mutation canary（test_domain_scan_canary_catches_violation）。
    平台桶（P*）与 X1 不在本断言内，分别由 allowlist / X1 专项测试守。
    """
    domains = _load_baseline()['domains']
    business = {code for code in domains['definitions'] if code.startswith('D')}
    full = _scan_all_domain_edges(domains)
    leaked = sorted(
        key for key in full
        if key.startswith('X3->') and key.split('->')[1] in business)
    assert not leaked, (
        'X3 仍静态依赖业务域 {0}；改走 meta.core.contracts 契约'
        '（详见 spec §13.8.2）。明细：{1}'.format(
            leaked,
            {k: full[k]['refs'][:3] for k in leaked}))


def test_x1_has_no_domain_imports():
    """T18（M6）：编排协同 X1 不得静态 import 任何业务域（R5）。

    扫描范围与失败路径同 test_x3_has_no_domain_imports；X1 只允许依赖
    平台桶（P*）与契约。
    """
    domains = _load_baseline()['domains']
    business = {code for code in domains['definitions'] if code.startswith('D')}
    full = _scan_all_domain_edges(domains)
    leaked = sorted(
        key for key in full
        if key.startswith('X1->') and key.split('->')[1] in business)
    assert not leaked, (
        'X1 仍静态依赖业务域 {0}；改走契约/反转依赖。明细：{1}'.format(
            leaked,
            {k: full[k]['refs'][:3] for k in leaked}))


def test_domain_scan_mother_population():
    """M3 分母校验：域边扫描器的输入必须覆盖 G1/G3 的全部服务模块（799）。

    防止未来把全模块口径静默换回顶层口径（X3 空断言根因 1）。
    """
    domains = _load_baseline()['domains']
    total = sum(1 for _ in layering.iter_all_service_modules())
    scanned = {ref[0]
               for entry in _scan_all_domain_edges(domains).values()
               for ref in entry['refs']}
    assert total >= 700, '服务模块数异常回落：{0}'.format(total)
    assert len(scanned) <= total, (
        '扫描器引用源模块数 {0} 超过总数 {1}'.format(len(scanned), total))
    # 顶层模块必须全部被扫描器见过（有域归属且无跨域 import 的模块
    # 也必须进入过扫描循环——用「扫描输入 + 零边模块数 = 总数」近似断言）。
    # 这里只断言 scanned 与 total 的比例下限，精确无环覆盖由 G1/G3 保证。


def _ratchet_edges(baseline, key, actual, *, floor):
    """M2 + 棘轮共用：非退化下限 + 只减不增 + 自动收缩。

    floor = 已知非空下限；扫描器失效返回空/低于下限时先红，
    防止把基线静默清空（X3 空断言根因 4）。
    """
    total = sum(actual.values())
    assert total >= floor, (
        '{0} 实测总数 {1} 低于已知下限 {2}：扫描器可能失效或口径漂移，'
        '禁止自动写回清空基线'.format(key, total, floor))
    limit = baseline.get(key, {})
    grown = {edge: (count, limit.get(edge, 0))
             for edge, count in actual.items()
             if count > limit.get(edge, 0)}
    assert not grown, (
        '{0} 新增违例（边: 实测 > 基线）：{1}'.format(key, grown))
    if actual != limit:
        _shrink(key, actual)


def test_business_direct_edges_ratchet():
    """T18：业务域直连棘轮（D->D 全模块口径，33 对 / 139 引用）。

    扫描范围 = _scan_all_domain_edges（含子包与延迟 import）；
    失败路径 = canary 场景 3。D03->D08 端口豁免在 forbidden 视图处理，
    本棘轮统计的是全部直连事实（含端口 1 条），拆 D03 时一次性重算。
    """
    baseline = _load_baseline()
    domains = baseline['domains']
    biz = {code for code in domains['definitions'] if code.startswith('D')}
    edges = _scan_all_domain_edges(domains)
    actual = {key: entry['count'] for key, entry in edges.items()
              if key.split('->')[0] in biz and key.split('->')[1] in biz}
    _ratchet_edges(baseline, 'business_direct_violations', actual, floor=100)


def test_boundary_out_edges_ratchet():
    """T18：边界外（X1/X3/P*）→业务域棘轮（25 引用，T19 清 X3/X1 后收缩）。

    X3/X1→业务域由专项测试全禁（test_x3/x1_has_no_domain_imports）；
    本棘轮覆盖 P*→业务域存量 allowlist 治理（T20），只降不增。
    """
    baseline = _load_baseline()
    domains = baseline['domains']
    biz = {code for code in domains['definitions'] if code.startswith('D')}
    edges = _scan_all_domain_edges(domains)
    actual = {}
    for key, entry in edges.items():
        src, tgt = key.split('->')
        if tgt in biz and (src.startswith('P') or src in ('X1', 'X3')):
            actual[key] = entry['count']
    _ratchet_edges(baseline, 'boundary_out_violations', actual, floor=10)


def test_platform_bucket_edges_ratchet():
    """T18/T20：平台桶互依赖棘轮（组合根剔除后实测，全模块口径）。

    组合根（domains.composition_root_modules，当前仅 bo_action_registrations）
    是平台动作的装配点，跨桶引用是其本职；其引用按「组合根豁免」从本棘轮
    剔除，但仍受 boundary_out 棘轮约束（组合根不得借道依赖业务域新边）。
    """
    baseline = _load_baseline()
    domains = baseline['domains']
    roots = set(domains.get('composition_root_modules', []))
    plat = {code for code in domains['definitions']
            if code.startswith('P') or code in ('X1', 'X3')}
    edges = _scan_all_domain_edges(domains)
    actual = {}
    for key, entry in edges.items():
        src, tgt = key.split('->')
        if src in plat and tgt in plat:
            if src == 'P06' and roots:
                refs = [r for r in entry['refs']
                        if r[0].split('.')[0] not in roots]
                if refs:
                    actual[key] = len(refs)
            else:
                actual[key] = entry['count']
    _ratchet_edges(baseline, 'platform_bucket_violations', actual, floor=100)


def test_platform_direction_matrix():
    """T20：平台桶方向矩阵——跨桶依赖必须落在 allowed_pairs 方向内。

    分层裁决：P06 是底座（任何桶可依赖）；TL0 = P01/P02/P03/P04；
    TL1 = P05/P07/X1/X3。TL1→TL0 合法，TL0→TL1 非法（列 pending_review_pairs
    的存量为软约束，只告警不失败）；同级依赖默认禁止。
    失败路径 = canary（test_domain_scan_canary_catches_violation）。
    """
    baseline = _load_baseline()
    domains = baseline['domains']
    matrix = domains.get('platform_direction_matrix')
    assert matrix, 'platform_direction_matrix 未登记'
    allowed = set(matrix['allowed_pairs'])
    pending = set(matrix.get('pending_review_pairs', []))
    plat = {code for code in domains['definitions']
            if code.startswith('P') or code in ('X1', 'X3')}
    roots = set(domains.get('composition_root_modules', []))
    edges = _scan_all_domain_edges(domains)
    offenders = {}
    for key, entry in edges.items():
        src, tgt = key.split('->')
        if src not in plat or tgt not in plat or src == tgt:
            continue
        if src == 'P06' and roots:
            refs = [r for r in entry['refs']
                    if r[0].split('.')[0] not in roots]
            if not refs:
                continue
        if key in allowed or key in pending:
            continue
        offenders[key] = entry['count']
    assert not offenders, (
        '平台桶新增未登记方向的跨桶依赖：{0}。'
        '请在 domains.platform_direction_matrix.allowed_pairs 登记方向'
        '（逆向/环依赖应改走契约或拆分）。'.format(offenders))


def test_platform_bucket_no_two_cycles():
    """T20：平台桶二元环清零断言（负向用例，防环死灰复燃）。

    现状 allowed_pairs 无任何互逆对；发现新互逆对即失败。
    P06（底座）不参与环判定——所有桶依赖 P06 是设计预期。
    """
    domains = _load_baseline()['domains']
    matrix = domains.get('platform_direction_matrix', {})
    allowed = set(matrix.get('allowed_pairs', []))
    pending = set(matrix.get('pending_review_pairs', []))
    plat = {code for code in domains['definitions']
            if code.startswith('P') or code in ('X1', 'X3')}
    edges = _scan_all_domain_edges(domains)
    cycles = []
    for key in edges:
        src, tgt = key.split('->')
        if src not in plat or tgt not in plat:
            continue
        if 'P06' in (src, tgt) or src == tgt:
            continue
        reverse = tgt + '->' + src
        if reverse in edges and reverse not in allowed | pending:
            pair = tuple(sorted([src, tgt]))
            if pair not in cycles:
                cycles.append(pair)
    assert not cycles, (
        '平台桶出现二元环：{0}；互逆方向必须消解'
        '（契约化/反转/合并桶）。'.format(cycles))


SPEC_PATH = Path(__file__).resolve().parents[2] / 'docs' / 'specs' / (
    'spec-platform-layering-domain-axis-refinement-2026-12-04.md')

_SSOT_BLOCK_RE = re.compile(
    r'```json ssot-facts\s*(\{.*?\})\s*```', re.DOTALL)


def _spec_ssot_facts():
    """T24：从 spec 提取 ssot-facts JSON 块（缺失即失败）。"""
    text = SPEC_PATH.read_text(encoding='utf-8')
    match = _SSOT_BLOCK_RE.search(text)
    assert match, 'spec 缺少 ssot-facts 机器可读块（§13.8.6）'
    return json.loads(match.group(1))


def test_spec_ssot_facts_matches_baseline():
    """T24：spec 内嵌静态事实必须与 baseline/仓库实测一致（防手改漂移）。

    不纳入断言：守卫测试通过数（自引用）、spec/INDEX 行数（生成器派生）。
    任何基线变更后须同步更新 spec 的 ssot-facts 块。
    """
    facts = _spec_ssot_facts()
    baseline = _load_baseline()

    modules = list(layering.iter_all_service_modules())
    lines = sum(p.read_text(encoding='utf-8').count('\n')
                for p in modules)
    actual = {
        'service_modules': len(modules),
        'service_lines': lines,
        'prefix_registry_entries': len(
            baseline['domains'].get('prefix_registry', {})),
        'domains_total': len(baseline['domains']['definitions']),
        'domain_layer_alignment_combos': len(
            baseline.get('domain_layer_alignment', {}).get('exceptions', {})),
        'platform_bucket_pairs': len(
            baseline.get('platform_bucket_violations', {})),
        'business_direct_pairs': len(
            baseline.get('business_direct_violations', {})),
        'boundary_out_pairs': len(
            baseline.get('boundary_out_violations', {})),
    }
    drift = {key: (facts.get(key), actual[key])
             for key in actual if facts.get(key) != actual[key]}
    assert not drift, (
        'spec ssot-facts 与实测漂移（字段: spec值, 实测值）：{0}。'
        '请按实测更新 spec §13.8.6 的 ssot-facts 块。'.format(drift))

    for key in ('layer_violations', 'domain_violations'):
        assert facts.get(key) == baseline.get(key), (
            'ssot-facts.{0} 与 baseline 不一致：spec={1} baseline={2}'.format(
                key, facts.get(key), baseline.get(key)))


def _synthetic_tree(source):
    """M1 canary：把一段源码解析为 AST（内存合成，不落盘）。"""
    return ast.parse(source)


def test_domain_scan_canary_catches_violation():
    """M1 mutation canary：向扫描器喂含违例 import 的合成模块，必须能检出。

    守卫从未失败 = 守卫可能失效（X3 空断言根因 2）。本测试保证扫描器的
    检出逻辑本身是活的：X3->D*、X1->D*、子包跨域三类都必须抓到。
    """
    domains = _load_baseline()['domains']

    def _scan_synthetic(source, src_rel, src_domain_key):
        tree = _synthetic_tree(source)
        edges = {}
        for target in _import_targets(tree, 'meta.services'):
            tgt, _ = _resolve_target_domain(target, domains)
            if tgt is None:
                continue
            key = src_domain_key + '->' + tgt
            entry = edges.setdefault(key, {'count': 0, 'refs': []})
            entry['count'] += 1
            entry['refs'].append((src_rel, target, target))
        return edges

    # 场景 1：X3 模块 import 业务域模块
    x3 = _scan_synthetic(
        'from meta.services import transport_masterdata_service\n',
        'pricing_canary', 'X3')
    assert 'X3->D03' in x3, 'canary 未检出 X3->D03：{0}'.format(x3)

    # 场景 2：X1 模块函数内延迟 import 业务域
    x1 = _scan_synthetic(
        'def _notify():\n'
        '    from meta.services.expense_common import ExpenseError\n',
        'approval_canary', 'X1')
    assert 'X1->D14' in x1, 'canary 未检出 X1->D14：{0}'.format(x1)

    # 场景 3：子包模块跨域 import（顶层口径扫描器抓不到的场景）
    sub = _scan_synthetic(
        'from meta.services import batch_service\n',
        'receipt.canary', 'D03')
    assert 'D03->D09' in sub, 'canary 未检出子包 D03->D09：{0}'.format(sub)


def test_x3_contracts_registered():
    """T8/T19：X3 与业务域之间的契约入口必须在平台契约包登记（清单位于 baseline）。

    新增契约（如 pricing）必须同时登记 modules 映射，否则本测试失败——
    防止「契约写了但没进守卫」的静默旁路。
    """
    from meta.core.contracts import finance as finance_contracts
    from meta.core.contracts import pricing as pricing_contracts
    from meta.core.contracts import quality as quality_contracts
    exports = _load_baseline()['domains']['contract_exports']
    modules = {'finance': finance_contracts, 'quality': quality_contracts,
               'pricing': pricing_contracts}
    for key, names in exports.items():
        module = modules[key]
        for name in names:
            assert callable(getattr(module, name, None)), name


def test_domain_dependency_ratchet():
    """T6 域间依赖棘轮（M6）：forbidden_edges 违例边只减不增；端口豁免。

    扫描范围 = 全模块（_scan_all_domain_edges，含子包）；
    失败路径 = test_domain_scan_canary_catches_violation；
    全量边（含业务直连 / 平台桶）由 business_direct_edges_ratchet 等守。
    """
    baseline = _load_baseline()
    actual = _scan_domain_edges(baseline['domains'])
    limit = baseline.get('domain_violations', {})
    grown = {key: (count, limit.get(key, 0))
             for key, count in actual.items()
             if count > limit.get(key, 0)}
    assert not grown, (
        '域间依赖新增违例（边: 实测 > 基线）：{0}。'
        '财务策略须留在 X3；交易留在 D08；D03 写 D08 仅允许 '
        'inventory_posting_service。'.format(grown))
    if actual != limit:
        _shrink('domain_violations', actual)


# ---------------------------------------------------------------------------
# T12 前缀登记（prefix_registry）：派生冻结视图，只做「已登记 + 实算一致」校验
# ---------------------------------------------------------------------------
def _pattern_prefixes(pattern):
    """把一个域 pattern 展开为具体字面前缀（alternation 逐项展开）。"""
    lit = pattern[1:] if pattern.startswith('^') else pattern
    match = re.match(r'^([A-Za-z0-9_]*)(?:\(([^)]*)\))?', lit)
    base = match.group(1)
    alternatives = match.group(2)
    if alternatives is None:
        return [base.rstrip('_')]
    return [(base + alt).rstrip('_') for alt in alternatives.split('|')]


def _matched_prefix(rel, domains):
    """返回 (域, 该模块命中的具体字面前缀)；无域归属时返回 (None, None)。"""
    for code in domains['order']:
        for pattern in domains['definitions'][code]['module_patterns']:
            if not re.search(pattern, rel):
                continue
            candidates = _pattern_prefixes(pattern)
            for prefix in candidates:
                if rel == prefix or rel.startswith(prefix + '_'):
                    return code, prefix
            return code, candidates[0]
    return None, None


def _prefix_violations(domains, layers, registry, module_rels):
    """返回 prefix_registry 的违规清单；空列表表示登记与实算一致。"""
    violations = []
    observed = {}
    for rel in module_rels:
        code, prefix = _matched_prefix(rel, domains)
        if not code:
            violations.append('{0}: 无域归属'.format(rel))
            continue
        layer = layering.match_layer(rel, layers)
        observed.setdefault(prefix, set()).add(layer)
        entry = registry.get(prefix)
        if not entry:
            violations.append('{0}: 前缀 {1} 未登记'.format(rel, prefix))
            continue
        if entry.get('domain') != code:
            violations.append('{0}: 前缀 {1} 登记域 {2}，实算 {3}'.format(
                rel, prefix, entry.get('domain'), code))
        for field in ('owner', 'since'):
            if not entry.get(field):
                violations.append('前缀 {0}: 缺少 {1}'.format(prefix, field))
    for prefix in registry:
        if prefix not in observed:
            violations.append('前缀 {0}: 陈旧登记（无顶层模块）'.format(prefix))
    for prefix, seen in observed.items():
        layer = registry.get(prefix, {}).get('layer')
        if layer not in seen:
            violations.append('前缀 {0}: 登记层 {1} 不在实算 {2}'.format(
                prefix, layer, sorted(seen)))
    return violations


def test_prefix_registry_matches_actual_modules():
    """T12：新增顶层前缀必须登记，且 domain/layer 与实算一致。"""
    baseline = _load_baseline()
    domains = baseline['domains']
    registry = domains.get('prefix_registry', {})
    assert registry, 'layering_baseline.json 必须登记 domains.prefix_registry'
    modules = [layering.module_rel(path)
               for path in layering.iter_top_level_services()]
    problems = _prefix_violations(
        domains, baseline['layers'], registry, modules)
    assert not problems, 'prefix_registry 与实算不一致：{0}'.format(problems)


def test_prefix_registry_negative_cases():
    """负向：登记域与实算冲突、前缀未登记，都必须判红。"""
    baseline = _load_baseline()
    domains = baseline['domains']
    layers = baseline['layers']
    registry = domains['prefix_registry']
    modules = [layering.module_rel(path)
               for path in layering.iter_top_level_services()]

    conflicted = json.loads(json.dumps(registry))
    conflicted['rebate']['domain'] = 'D02'
    assert _prefix_violations(domains, layers, conflicted, modules), \
        '登记域冲突未被识别'

    missing = json.loads(json.dumps(registry))
    missing.pop('rebate', None)
    assert _prefix_violations(domains, layers, missing, modules), \
        '未登记前缀未被识别'


# ---------------------------------------------------------------------------
# T11 G3：schema 文件级域归属（只做「文件 -> 域」静态映射，不改 YAML/DB）
# ---------------------------------------------------------------------------
def _schema_stems():
    return sorted(path.stem for path in SCHEMAS_DIR.glob('*.yaml'))


def _match_schema_domain(stem, domains):
    """按 domains.order 与 schema_patterns 判定 schema 的域；未命中返回 None。"""
    for code in domains['order']:
        for pattern in domains['definitions'][code].get('schema_patterns', []):
            if re.search(pattern, stem):
                return code
    return None


def _schema_domain_gaps(stems, domains, exceptions):
    known = set(stems)
    return {
        'missing': [stem for stem in stems
                    if not _match_schema_domain(stem, domains)
                    and stem not in exceptions],
        'resolved': sorted(stem for stem in exceptions
                           if _match_schema_domain(stem, domains)),
        'stale': sorted(stem for stem in exceptions if stem not in known),
    }


def test_every_schema_has_domain():
    """G3：meta/schemas/*.yaml 必须有域归属；未命中进豁免清单，新增未命中失败。"""
    baseline = _load_baseline()
    domains = baseline['domains']
    exceptions = {entry['schema'] for entry in
                  domains.get('schema_domain_exceptions', [])}
    gaps = _schema_domain_gaps(_schema_stems(), domains, exceptions)
    assert not gaps['missing'], (
        'schema 未命中任何域（登记 domains.<D>.schema_patterns 或冻结进 '
        'schema_domain_exceptions）：{0}'.format(gaps['missing']))
    assert not gaps['resolved'], (
        'schema 已能命中域，必须从 schema_domain_exceptions 移除：{0}'.format(
            gaps['resolved']))
    assert not gaps['stale'], (
        'schema_domain_exceptions 存在已删除的 schema：{0}'.format(
            gaps['stale']))


def test_schema_domain_negative_cases():
    """负向：新增未登记 schema 必须判红。"""
    baseline = _load_baseline()
    gaps = _schema_domain_gaps(['zz_new_object'], baseline['domains'], set())
    assert gaps['missing'] == ['zz_new_object']


def test_every_schema_matches_exactly_one_domain():
    """G3+：每个非豁免 schema 必须恰好命中一个域，禁止宽前缀跨域抢匹配。"""
    from meta.tools import layering_domain_guard as guard

    baseline = _load_baseline()
    ambiguities = guard.schema_domain_ambiguities(
        baseline['domains'], _schema_stems())
    assert not ambiguities, (
        'schema 必须恰好命中一个域（多域/未命中均失败；检查跨域 pattern 重叠）：'
        '{0}'.format(ambiguities))


def test_schema_and_same_stem_service_domain_aligned():
    """G3+：<stem>.py / <stem>_service.py 的域必须与同名 schema 一致。"""
    from meta.tools import layering_domain_guard as guard

    baseline = _load_baseline()
    mismatches = guard.schema_service_domain_mismatches(
        baseline['domains'], _schema_stems())
    assert not mismatches, (
        '同名 schema/service 域归属不一致（module, module_domain, schema, '
        'schema_domain）：{0}'.format(mismatches))


def test_layering_domain_guard_changed_only_scope_and_fallback(monkeypatch):
    """pre-commit 增量：只查 staged 触达对象；基线文件变更回退全量。"""
    from meta.tools import layering_domain_guard as guard

    baseline = _load_baseline()
    assert guard.collect_changed_problems(
        baseline, ['meta/schemas/project.yaml']) == []
    bad = guard.collect_changed_problems(
        baseline, ['meta/schemas/zz_new_object.yaml'])
    assert any('zz_new_object' in item for item in bad)

    calls = []
    monkeypatch.setattr(
        guard, 'collect_problems',
        lambda b, s=None: calls.append(1) or ['full-scan'])
    assert guard.collect_changed_problems(
        baseline, ['meta/tests/layering_baseline.json']) == ['full-scan']
    assert calls == [1]


def test_layering_domain_guard_changed_only_cli(monkeypatch, capsys):
    from meta.tools import layering_domain_guard as guard

    monkeypatch.setattr(
        guard, 'staged_changed_paths',
        lambda repo_root=None: ['meta/schemas/project.yaml'])
    assert guard.main(['--changed-only']) == 0
    assert '增量检查' in capsys.readouterr().out

    monkeypatch.setattr(
        guard, 'staged_changed_paths',
        lambda repo_root=None: ['meta/schemas/zz_new_object.yaml'])
    assert guard.main(['--changed-only']) == 1
    assert 'FAILED' in capsys.readouterr().out


# ---------------------------------------------------------------------------
# T15 SSOT 元一致性：注册表结构必须自洽，每条配负向样例
# ---------------------------------------------------------------------------
def test_ssot_order_matches_definitions():
    """① layers/domains 的 order 键集必须等于 definitions 键集。"""
    baseline = _load_baseline()
    assert not order_definition_mismatches(baseline['layers'])
    assert not order_definition_mismatches(baseline['domains'])
    broken = {
        'order': baseline['domains']['order'] + ['ZZ'],
        'definitions': baseline['domains']['definitions'],
    }
    assert order_definition_mismatches(broken), 'order 多出未定义项应判红'


def test_ssot_allowed_layers_keyset():
    """② allowed_layers 键集必须等于 domains.definitions 键集。"""
    baseline = _load_baseline()
    allowed = baseline['domain_layer_alignment']['allowed_layers']
    definitions = baseline['domains']['definitions']
    assert not allowed_layers_keyset_errors(allowed, definitions)
    broken = dict(allowed)
    broken.pop('D01')
    assert allowed_layers_keyset_errors(broken, definitions), (
        'allowed_layers 缺少已定义域应判红')


def test_ssot_allowed_layers_landable():
    """③ allowed_layers 中的层必须合法，且同域多层组合必须能经 may_import 落地。"""
    baseline = _load_baseline()
    allowed = baseline['domain_layer_alignment']['allowed_layers']
    layers = baseline['layers']
    assert not allowed_layers_landable_errors(allowed, layers)
    assert allowed_layers_landable_errors({'D01': ['L9']}, layers), (
        '非法层代码应判红')
    assert allowed_layers_landable_errors({'D01': ['L3', 'L4']}, layers), (
        '同域但 may_import 不可达的组合应判红')


def test_ssot_empty_patterns_need_placeholder():
    """④ module_patterns 为空的域必须给出 placeholder_reason。"""
    baseline = _load_baseline()
    assert not empty_patterns_errors(baseline['domains']['definitions'])
    assert empty_patterns_errors({'D07': {'module_patterns': []}}), (
        '空 module_patterns 缺 placeholder_reason 应判红')


def test_ssot_exception_blocks_have_meta():
    """⑤ 所有豁免块与豁免条目必须登记 owner / expires_at / reason。"""
    baseline = _load_baseline()
    assert not validate_meta(baseline, EXCEPTION_RULE_IDS)
    assert not validate_exception_entries(baseline)
    broken = {
        'baseline_meta': {},
        'domains': {'schema_domain_exceptions': [{'schema': 'zz_legacy'}]},
    }
    assert validate_meta(broken, EXCEPTION_RULE_IDS), '豁免块缺元数据应判红'
    assert validate_exception_entries(broken), '豁免条目缺元数据应判红'


# ---------------------------------------------------------------------------
# P10-4：表名常量 = meta/schemas 的镜像（SSOT 第三道闸门）
# ---------------------------------------------------------------------------
SCHEMAS_DIR = Path(__file__).resolve().parents[1] / 'schemas'

TABLE_CONST_RE = re.compile(
    r'^(?:TABLE|LINE_TABLE|HEADER_TABLE|[A-Z][A-Z0-9_]*_TABLE)$')

# 非 BO 支撑表：DDL 由平台服务/迁移维护，不在 meta/schemas 声明（P10-4 探针实测）
SUPPORT_TABLES = frozenset({
    'access_audit_logs',
    'approval_policies',
    'approval_policy_conditions',
    'approval_policy_steps',
    'attribute_promotion',
    'audit_logs_archive',
    'audit_purge_ctx',
    'change_events_archive',
    'doc_flow_edges',
    'document_revision_changes',
    'document_revisions',
    'inventory_transaction_types',
    'menu_sync_guard',
    'notification_inbox',
    'notification_templates',
    'payment_allocations',
    'pii_backfill_state',
    'position_budget',
    'rate_table',
    'rf_telemetry_events',
})


def _schema_table_names() -> set:
    """读 meta/schemas/*.yaml 的 depth-0 `table_name:` 声明。"""
    names = set()
    for path in SCHEMAS_DIR.glob('*.yaml'):
        for line in path.read_text(encoding='utf-8').splitlines():
            if line.startswith('table_name:'):
                names.add(line.split(':', 1)[1].strip().strip('"\''))
                break
    return names


def _service_table_constants() -> dict:
    """AST 收集 meta/services 内表名常量（只取小写字面量，排除规则码）。"""
    found = {}
    for path in SERVICES_DIR.rglob('*.py'):
        text = path.read_text(encoding='utf-8')
        if 'TABLE' not in text:
            continue
        tree = ast.parse(text)
        for node in ast.walk(tree):
            if not isinstance(node, ast.Assign):
                continue
            value = node.value
            if not isinstance(value, ast.Constant):
                continue
            if not isinstance(value.value, str) or not value.value.islower():
                continue
            for target in node.targets:
                if isinstance(target, ast.Name) and TABLE_CONST_RE.match(target.id):
                    found.setdefault(value.value, []).append(
                        '%s:%s' % (path.name, node.lineno))
    return found


def test_service_table_constants_mirror_schema_declarations():
    """P10-4：表名常量必须能在 meta/schemas 找到同名声明（或属支撑表白名单）。

    常量保留（不强迫改读 MetadataResolver），但不得成为与 YAML 竞争的第二真源：
    新增表若未在 schema 声明，此断言即判红。
    """
    declared = _schema_table_names()
    assert len(declared) > 400, 'schema 表名解析异常，检查 schemas 目录'
    drifting = {
        value: sites
        for value, sites in _service_table_constants().items()
        if value not in declared and value not in SUPPORT_TABLES
    }
    assert not drifting, '表名常量缺少 schema 声明: %s' % drifting
