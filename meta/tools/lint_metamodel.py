# -*- coding: utf-8 -*-
"""元模型声明 lint（Spec §3.5 A-01-2）。

当前实现 R-MM-01（关联语义扩展）：

- `--relations`：五枚举校验 + R2/R3/hierarchy 判据
  - `semantics.kind` / `associations[].kind` 必须 ∈
    {association, hierarchy, reference, master_detail, derived}（R1：缺省 = association）
  - R2：`kind: master_detail` 必须显式声明 `deletability.condition`，且不能是 `'true'`
  - R3：`kind: derived` 必须 `analytical_model.enabled=true`
  - `hierarchy` 判据：`key_template.enabled=true`

- `--actions`：动作元模型结构校验（R-MM-02）
  - 必需键 `id` / `name`；6 组可选声明（object_types / params /
    preconditions / effects / emits / audit）逐项校验
  - R5：`effects[].type` ∈ {transition, set, create, link, notify}；
    transition 必须带 `field` + `to`
  - R6：`emits` 必须在事件注册表内（apps/*/app.yaml 的 events.publish）
  - R8：`preconditions.role_any` ⊆ permission_sets.code（SEED_ROLES 为唯一真源）

- `--permissions`：关系感知授权声明校验（R-MM-04 R16 / A-04-4）
  - `authorization.inherit_mode` ∈ {none, endpoint_union, explicit}（R19 缺省 endpoint_union）
  - R16：`inherit_mode: explicit` 必须有对应 `relation_code` 声明，且该
    `relation_code` 能在静态 permission_rule 声明中找到
    （`resource_type: relationship:<relation_code>`）

- `--doc-flow`：正/逆/调整同构声明校验（R-MM-05）
  - `document:` 段：`state_field` 必填；声明的 number/business_date/
    state/document_type 字段须可解析（含切面注入字段）；`posting_state`
    须为本对象已声明状态 code；`line_object` 须存在且带 `line_parent_field`，
    `line_sequence_field` 仅声明时校验
  - 覆盖度：统计已声明 `document:` 段的事实单据数与 `doc_effect.reversal` 声明数
  - `doc_effect.reversal` 声明合法：from_states / to_state /
    idempotent_states / order / write_audit_fields /
    create_document.primitive（∈ DOC_CREATORS）
  - `REVERSAL_PROFILES` 每档 mode ∈ VALID_MODES、commitment ∈
    VALID_COMMITMENTS、edges[] 必须有 rule_id / source_bo
  - 闸 2-2 双向闭包：档位 → 对象须声明逆向能力（含显式委派）；
    对象声明 `reversal: true` → 必须有档位，或登记在
    `ORCHESTRATOR_ONLY_REVERSAL` 白名单（仅编排器声明驱动），白名单不得过期
  - R20：`reversal_orchestrator.py` 不含按单据类型字面量的分支
  - R21：冲销/补偿实现面（`reversal_primitives` / `reversal_orchestrator`）不得
    UPDATE 原单数量列（白名单仅补偿原语）；其余 `meta/` 命中降级为报告，
    存量并入 `R21_LEGACY_BASELINE`（只减不增）

- `--field-policies`：状态 × 字段矩阵声明校验（R-MM-03 R10/R13/A-03-1）

- `--capabilities`：能力维度单层承运校验（R24 受控枚举 / R28 跨层重复声明）

- `--numbering`：取号声明单源校验（§11.1）
  - `document.numbering` 仅在 `document.number_field` 非空时被解析，
    否则声明静默失效
  - 顶层 `numbering:` 与 `document.numbering` 不得重复声明同一键；
    存量双写登记在 `NUMBERING_OVERLAP_BASELINE`（只减不增）

退出码：0 = 全部通过；1 = 存在违规（供 CI / 发布门禁使用）。

用法：
    python meta/tools/lint_metamodel.py --relations
    python meta/tools/lint_metamodel.py --actions
    python meta/tools/lint_metamodel.py --permissions
    python meta/tools/lint_metamodel.py --doc-flow
    python meta/tools/lint_metamodel.py --field-policies
    python meta/tools/lint_metamodel.py --capabilities
    python meta/tools/lint_metamodel.py --numbering
    python meta/tools/lint_metamodel.py --all
"""

import argparse
import ast
import json
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# 静音 yaml_loader 的逐文件 Loaded 输出；本工具只读原始 YAML，不装载对象
os.environ.setdefault("TEST_ENTRY", "1")

from meta.core import yaml_compat as yaml  # noqa: E402
from meta.core.models_enums import (  # noqa: E402
    AssociationKind,
    normalize_association_kind,
)
from meta.services.resource_inheritance_engine import (  # noqa: E402
    DEFAULT_INHERIT_MODE,
    INHERIT_MODES,
)

SCHEMAS_DIR = ROOT / "meta" / "schemas"
ACTIONS_PATH = SCHEMAS_DIR / "_standard_actions.yaml"

KNOWN_KINDS = sorted(k.value for k in AssociationKind)

#: R5 受控枚举：动作效果类型
ACTION_EFFECT_TYPES = {"transition", "set", "create", "link", "notify"}
#: 前置条件允许的键
PRECONDITION_KEYS = {"status_in", "role_any", "relation_exists", "expr"}
#: 参数来源允许的取值
PARAM_SOURCES = {"request", "instance", "user"}
#: audit 允许的键
AUDIT_KEYS = {"record", "reason_required"}

#: R-MM-05 `document:` 段必填键（状态唯一真源；其余键随对象形态可选）
DOC_REQUIRED_KEYS = ("state_field",)
#: `document:` 中引用抬头字段的键（必须能在 fields + 切面 fields 中解析）
DOC_HEADER_FIELD_KEYS = (
    "number_field",
    "business_date_field",
    "state_field",
    "document_type_field",
)
#: `document:` 中引用状态 code 的键（必须 ∈ 本对象 states[].code）
DOC_STATE_KEYS = ("posting_state",)
#: `doc_effect.reversal.order` 允许值（编排器缺省 inverted）
REVERSAL_ORDERS = {"declared", "inverted"}
#: R21 扫描范围：meta/ 生产代码（排除 tests）；非冲销实现面的命中仅作报告。
R21_SCAN_ROOT = ROOT / "meta"
#: R21 阻断扫描面：冲销/补偿实现集（「原边不可变」规则的语义边界）。
#: 只有这些文件里的数量列 UPDATE 会判为阻断违规；其余 meta/ 命中降级为报告。
#: 采用显式常量而非档位反查：REVERSAL_PROFILES 只登记边规则，不含 handler 路径。
R21_REVERSAL_IMPL_FILES = frozenset({
    "meta/services/reversal_primitives.py",
    "meta/core/reversal_orchestrator.py",
})
#: R21 白名单：(相对路径, 表名) -> 理由（补偿/逆向原语，不改原单业务数量）
R21_ALLOWLIST = {
    ("meta/services/reversal_primitives.py", "transfer_order_lines"):
        "补偿原语：调拨行发货事实归零供履约投影重算（不改 cancelled 行）",
}
#: R21 存量冻结基线文件（只减不增）；entries 覆盖规则引入前的 6 处非冲销命中。
R21_BASELINE_PATH = SCHEMAS_DIR / ".r21_baseline.json"


def _load_r21_baseline():
    """读取文件化冻结基线 → {(相对路径, 表名): 分类理由}；缺失/损坏视为空。"""
    try:
        raw = json.loads(R21_BASELINE_PATH.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001 - 无基线时全部命中进入报告，不阻断
        return {}
    entries = {}
    for item in raw.get("entries") or ():
        if not isinstance(item, dict):
            continue
        path = str(item.get("path") or "").strip()
        table = str(item.get("table") or "").strip()
        if path and table:
            entries[(path, table)] = str(item.get("reason") or "").strip()
    return entries


#: R21 存量冻结基线（从文件加载，只允许人工审查后缩小）。
R21_LEGACY_BASELINE = _load_r21_baseline()
#: 闸 2-2 反向闭包白名单：声明 reversal: true 但只走 ReversalOrchestrator
#: 声明驱动路径（不经档位分派）的对象。
#: [DTBO-05 2026-12-24] 唯一真源改为治理配置
#: meta/config/domain_tx_bo_governance.yaml `reversal.orchestrator_only`
#: （带审批字段）；本常量由配置派生，保留同名供既有测试/lint 读取。
def _load_orchestrator_only() -> dict:
    path = ROOT / "meta" / "config" / "domain_tx_bo_governance.yaml"
    if not path.exists():
        return {}
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except Exception:  # noqa: BLE001
        return {}
    block = (raw.get("reversal") or {}) if isinstance(raw, dict) else {}
    entries = block.get("orchestrator_only") if isinstance(block, dict) else []
    result = {}
    for entry in entries or []:
        if isinstance(entry, dict) and entry.get("object"):
            result[str(entry["object"])] = str(entry.get("reason") or "")
    return result


ORCHESTRATOR_ONLY_REVERSAL = _load_orchestrator_only()
#: R21：SET 子句中的数量列特征
R21_QUANTITY_RE = re.compile(r"\b(?:quantity|qty[A-Za-z0-9_]*|[A-Za-z0-9_]+_qty)\b",
                             re.IGNORECASE)
#: R21：UPDATE ... SET ... WHERE（跨字符串字面量拼接，限长避免误吞）
R21_UPDATE_RE = re.compile(
    r"UPDATE\s+([A-Za-z_]\w*)\s+SET\s+([\s\S]{0,800}?)WHERE", re.IGNORECASE)


def _is_enabled(value) -> bool:
    """兼容 `{enabled: true}` 与 dataclass/标量两种写法。"""
    if isinstance(value, dict):
        return bool(value.get("enabled", False))
    return bool(getattr(value, "enabled", False))


def _iter_associations(raw):
    """associations 支持 list / dict 两种写法，统一产出 (name, entry)。"""
    associations = raw.get("associations")
    if isinstance(associations, list):
        for entry in associations:
            if isinstance(entry, dict):
                yield entry.get("name") or "<unnamed>", entry
    elif isinstance(associations, dict):
        for name, entry in associations.items():
            if isinstance(entry, dict):
                yield name, entry


def lint_relations() -> tuple:
    """R-MM-01 关联语义 lint；返回 (违规列表, 扫描文件数)。"""
    violations = []
    scanned = 0

    for path in sorted(SCHEMAS_DIR.glob("*.yaml")):
        try:
            raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        except Exception as exc:  # noqa: BLE001
            violations.append((path.name, "yaml", "无法解析: %s" % exc))
            continue
        if not isinstance(raw, dict) or not raw.get("id"):
            continue

        scanned += 1
        file_label = path.name

        # 1) 聚合根级声明：semantics.kind
        declared = str(((raw.get("semantics") or {}).get("kind")) or "").strip()
        if declared:
            kind = normalize_association_kind(declared)
            if kind is None:
                violations.append(
                    (file_label, "semantics.kind",
                     "未知取值 %r，允许值：%s" % (declared, "/".join(KNOWN_KINDS)))
                )
            elif kind is AssociationKind.MASTER_DETAIL:
                condition = str(((raw.get("deletability") or {}).get("condition")) or "").strip()
                if not condition or condition.lower() == "true":
                    violations.append(
                        (file_label, "semantics.kind",
                         "R2：master_detail 必须声明 deletability.condition，且不能为 'true'")
                    )
            elif kind is AssociationKind.DERIVED:
                if not _is_enabled(raw.get("analytical_model")):
                    violations.append(
                        (file_label, "semantics.kind",
                         "R3：derived 要求 analytical_model.enabled=true")
                    )
            elif kind is AssociationKind.HIERARCHY:
                if not _is_enabled(raw.get("key_template")):
                    violations.append(
                        (file_label, "semantics.kind",
                         "hierarchy 要求 key_template.enabled=true")
                    )

        # 2) 逐条声明：associations[].kind（$associations?kind= 的过滤依据）
        for assoc_name, entry in _iter_associations(raw):
            assoc_declared = str(entry.get("kind") or "").strip()
            if not assoc_declared:
                continue
            if normalize_association_kind(assoc_declared) is None:
                violations.append(
                    (file_label, "associations.%s.kind" % assoc_name,
                     "未知取值 %r，允许值：%s" % (assoc_declared, "/".join(KNOWN_KINDS)))
                )

    return violations, scanned


def _load_standard_actions():
    """读取 _standard_actions.yaml 的动作列表（顶层键 standard_actions）。"""
    raw = yaml.safe_load(ACTIONS_PATH.read_text(encoding="utf-8")) or {}
    actions = raw.get("standard_actions") or raw.get("actions")
    return actions if isinstance(actions, list) else []


def _seed_role_codes():
    """permission_sets.code 的静态真源（避免 lint 直读 DB）。"""
    from meta.scripts.init_auth import SEED_ROLES

    return {code for code, _name, _desc, _is_system in SEED_ROLES}


def _registered_events():
    """静态汇总 apps/*/app.yaml 中 events.publish 声明的事件名。"""
    events = set()
    for path in sorted((ROOT / "apps").glob("*/app.yaml")):
        try:
            raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        except Exception:  # noqa: BLE001
            continue
        block = raw.get("events")
        published = block.get("publish") if isinstance(block, dict) else None
        for item in published or []:
            if isinstance(item, str):
                events.add(item)
            elif isinstance(item, dict) and item.get("name"):
                events.add(str(item["name"]))
    return events


def lint_actions(actions, role_codes=None, registered_events=None) -> list:
    """R-MM-02 动作声明结构校验；返回 [(action_id, field, reason)]。"""
    valid_roles = set(role_codes or ())
    valid_events = set(registered_events or ())
    violations = []

    for action in actions:
        if not isinstance(action, dict):
            violations.append(("<actions>", "?", "动作条目必须是映射"))
            continue

        action_id = str(action.get("id") or "").strip()
        label = action_id or "<unnamed>"
        if not action_id:
            violations.append(("<actions>", "id", "动作必须有非空 id"))
            continue
        if not str(action.get("name") or "").strip():
            violations.append((label, "name", "动作必须有非空 name"))

        object_types = action.get("object_types")
        if object_types is not None and not isinstance(object_types, list):
            violations.append((label, "object_types", "必须是列表"))

        for idx, param in enumerate(action.get("params") or []):
            if not isinstance(param, dict) or not str(param.get("name") or "").strip():
                violations.append((label, "params[%d].name" % idx, "参数必须有非空 name"))
                continue
            source = param.get("source")
            if source and str(source) not in PARAM_SOURCES:
                violations.append((label, "params[%d].source" % idx,
                                   "未知来源 %r，允许值：%s"
                                   % (source, "/".join(sorted(PARAM_SOURCES)))))

        preconditions = action.get("preconditions")
        if preconditions is not None and not isinstance(preconditions, dict):
            violations.append((label, "preconditions", "必须是映射"))
        else:
            for key, value in (preconditions or {}).items():
                if key not in PRECONDITION_KEYS:
                    violations.append((label, "preconditions.%s" % key,
                                       "未知键，允许：%s"
                                       % "/".join(sorted(PRECONDITION_KEYS))))
                elif key == "status_in":
                    if not isinstance(value, list) or not value:
                        violations.append((label, "preconditions.status_in", "必须是非空列表"))
                elif key == "role_any":
                    if not isinstance(value, list) or not value:
                        violations.append((label, "preconditions.role_any", "必须是非空列表"))
                        continue
                    for role in value:
                        if str(role) not in valid_roles:
                            violations.append((label, "preconditions.role_any",
                                               "角色 %r 不在 permission_sets.code 内（%s）"
                                               % (role, "/".join(sorted(valid_roles)))))
                elif key == "relation_exists":
                    if not isinstance(value, dict) or not str(value.get("name") or "").strip():
                        violations.append((label, "preconditions.relation_exists",
                                           "必须声明 name"))
                elif key == "expr" and not str(value or "").strip():
                    violations.append((label, "preconditions.expr", "不能为空"))

        effects = action.get("effects")
        if effects is not None and not isinstance(effects, list):
            violations.append((label, "effects", "必须是列表"))
        else:
            for idx, effect in enumerate(effects or []):
                if not isinstance(effect, dict):
                    violations.append((label, "effects[%d]" % idx, "必须是映射"))
                    continue
                effect_type = str(effect.get("type") or "")
                if effect_type not in ACTION_EFFECT_TYPES:
                    violations.append((label, "effects[%d].type" % idx,
                                       "未知类型 %r，允许值：%s"
                                       % (effect_type, "/".join(sorted(ACTION_EFFECT_TYPES)))))
                elif effect_type == "transition":
                    if not str(effect.get("field") or "").strip():
                        violations.append((label, "effects[%d].field" % idx,
                                           "transition 必须声明 field"))
                    if not str(effect.get("to") or "").strip():
                        violations.append((label, "effects[%d].to" % idx,
                                           "transition 必须声明 to"))

        emits = action.get("emits")
        if emits is not None and not isinstance(emits, list):
            violations.append((label, "emits", "必须是列表"))
        elif emits:
            if not valid_events:
                violations.append((label, "emits",
                                   "R6：apps/*/app.yaml 未注册任何事件（events.publish），无法校验"))
            for name in emits:
                if valid_events and str(name) not in valid_events:
                    violations.append((label, "emits", "事件 %r 未注册" % name))

        audit = action.get("audit")
        if audit is not None:
            if not isinstance(audit, dict):
                violations.append((label, "audit", "必须是映射"))
            else:
                for key in audit:
                    if key not in AUDIT_KEYS:
                        violations.append((label, "audit.%s" % key,
                                           "未知键，允许：%s" % "/".join(sorted(AUDIT_KEYS))))

    return violations


def _load_authorization_declarations():
    """扫描 schema YAML 的 authorization 段（R-MM-04 声明位）"""
    declarations = []
    for path in sorted(SCHEMAS_DIR.glob("*.yaml")):
        try:
            raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        except Exception as e:
            print("[permissions] %s :: load failed — %s" % (path.name, e))
            continue
        auth = raw.get("authorization")
        if not isinstance(auth, dict):
            continue
        relation_codes = []
        for field in raw.get("fields") or []:
            if isinstance(field, dict) and field.get("db_column") == "relation_code":
                relation_codes.extend(field.get("examples") or [])
        declarations.append({
            "file": path.name,
            "inherit_mode": auth.get("inherit_mode"),
            "relation_codes": relation_codes,
        })
    return declarations


def _declared_relation_rule_codes():
    """收集静态 permission_rule 声明里 resource_type=relationship:<code> 的 code"""
    codes = set()
    prefix = "relationship:"

    def _collect(raw):
        rules = raw.get("permission_rules") if isinstance(raw, dict) else None
        if not isinstance(rules, list):
            return
        for rule in rules:
            if not isinstance(rule, dict):
                continue
            resource_type = str(rule.get("resource_type") or "").strip()
            if resource_type.startswith(prefix):
                code = resource_type[len(prefix):].strip()
                if code:
                    codes.add(code)

    for path in sorted(SCHEMAS_DIR.glob("*.yaml")):
        try:
            _collect(yaml.safe_load(path.read_text(encoding="utf-8")) or {})
        except Exception:
            continue
    apps_dir = ROOT / "apps"
    if apps_dir.is_dir():
        for path in sorted(apps_dir.glob("*/app.yaml")):
            try:
                _collect(yaml.safe_load(path.read_text(encoding="utf-8")) or {})
            except Exception:
                continue
    return codes


def lint_permissions(declarations, rule_codes=None) -> list:
    """R-MM-04 R16: inherit_mode 三枚举 + explicit 的 relation_code 声明校验

    Args:
        declarations: [{'file': str, 'inherit_mode': str|None, 'relation_codes': [str]}]
        rule_codes: 静态 permission_rule 声明中出现的 relationship 编码集合

    Returns:
        [(file_label, field, reason)]
    """
    violations = []
    rule_codes = set(rule_codes or ())
    for decl in declarations:
        label = decl.get("file") or "<memory>"
        mode = decl.get("inherit_mode")
        if mode is None:
            continue  # R19: 缺省 endpoint_union，视为合规
        normalized = str(mode).strip().lower()
        if normalized not in INHERIT_MODES:
            violations.append((
                label,
                "authorization.inherit_mode",
                "未知取值 %r，允许：%s"
                % (mode, "/".join(INHERIT_MODES)),
            ))
            continue
        if normalized != "explicit":
            continue
        codes = [str(c).strip() for c in (decl.get("relation_codes") or [])
                 if str(c).strip()]
        if not codes:
            violations.append((
                label,
                "authorization.inherit_mode",
                "R16: explicit 必须有对应 relation_code 声明",
            ))
            continue
        for code in codes:
            if code not in rule_codes:
                violations.append((
                    label,
                    "authorization.relation_code",
                    "R16: %r 无对应 permission_rule 声明 "
                    "(resource_type='relationship:%s')" % (code, code),
                ))
    return violations


def _reversal_constants():
    """R-MM-05 静态真源：档位表 + 创建器注册表（不读 DB）。"""
    from meta.services.reversal_primitives import DOC_CREATORS
    from meta.core.reversal_profiles import (
        REVERSAL_PROFILES,
        VALID_COMMITMENTS,
        VALID_MODES,
    )

    return REVERSAL_PROFILES, VALID_MODES, VALID_COMMITMENTS, set(DOC_CREATORS)


def _orchestrator_string_literals():
    """R20：编排器代码中的字符串常量（排除 docstring）。"""
    path = ROOT / "meta" / "core" / "reversal_orchestrator.py"
    if not path.exists():
        return None
    tree = ast.parse(path.read_text(encoding="utf-8"))
    docstrings = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef,
                             ast.AsyncFunctionDef, ast.ClassDef)):
            body = getattr(node, "body", None) or []
            if (body and isinstance(body[0], ast.Expr)
                    and isinstance(body[0].value, ast.Constant)
                    and isinstance(body[0].value.value, str)):
                docstrings.add(id(body[0].value))
    literals = set()
    for node in ast.walk(tree):
        if (isinstance(node, ast.Constant) and isinstance(node.value, str)
                and id(node) not in docstrings):
            literals.add(node.value)
    return literals


def _lint_reversal_block(label, reversal, doc_creators, reachable_codes=None):
    """`doc_effect.reversal` 声明合法性；返回 violation 列表。"""
    field = "doc_effect.reversal"
    if not isinstance(reversal, dict):
        return [(label, field, "必须是映射")]
    violations = []

    from_states = reversal.get("from_states")
    if (not isinstance(from_states, list) or not from_states
            or not all(str(s).strip() for s in from_states)):
        violations.append((label, field + ".from_states", "必须是非空状态名列表"))
    elif reachable_codes:
        unknown = sorted(str(s) for s in from_states
                         if str(s) not in reachable_codes)
        if unknown:
            violations.append((label, field + ".from_states",
                               "状态 %s 不在本对象状态枚举内（声明了不可达状态）"
                               % "/".join(unknown)))

    if not str(reversal.get("to_state") or "").strip():
        violations.append((label, field + ".to_state", "必须声明目标状态"))

    idempotent = reversal.get("idempotent_states")
    if idempotent is not None and (
            not isinstance(idempotent, list)
            or not all(str(s).strip() for s in idempotent)):
        violations.append((label, field + ".idempotent_states",
                           "必须是状态名列表（可空）"))

    order = reversal.get("order")
    if order is not None and str(order) not in REVERSAL_ORDERS:
        violations.append((label, field + ".order",
                           "未知取值 %r，允许：%s"
                           % (order, "/".join(sorted(REVERSAL_ORDERS)))))

    create_spec = reversal.get("create_document")
    if create_spec is not None:
        if not isinstance(create_spec, dict):
            violations.append((label, field + ".create_document", "必须是映射"))
        else:
            primitive = str(create_spec.get("primitive") or "").strip()
            if not primitive:
                violations.append((label, field + ".create_document.primitive",
                                   "必须声明已注册创建器 id"))
            elif primitive not in doc_creators:
                violations.append((label, field + ".create_document.primitive",
                                   "%r 未在 DOC_CREATORS 注册（%s）"
                                   % (primitive, "/".join(sorted(doc_creators)))))

    audit_fields = reversal.get("write_audit_fields")
    if audit_fields is not None:
        if not isinstance(audit_fields, dict) or not all(
                str(k).strip() and str(v).strip()
                for k, v in (audit_fields or {}).items()):
            violations.append((label, field + ".write_audit_fields",
                               "必须是 {列: 模板} 映射"))
    return violations


def _aspect_field_index():
    """aspects.yaml -> {aspect 名: 字段名集合}（切面注入字段不属本对象 fields）。"""
    path = SCHEMAS_DIR / "aspects.yaml"
    if not path.exists():
        return {}
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except Exception:  # noqa: BLE001
        return {}
    index = {}
    for name, entry in raw.items():
        if not isinstance(entry, dict):
            continue
        names = set()
        for item in entry.get("fields") or ():
            if isinstance(item, dict):
                for key in ("id", "db_column"):
                    if item.get(key):
                        names.add(str(item[key]))
        index[str(name)] = names
    return index


def _state_codes(raw, state_field):
    """对象可达状态集合：`states:` 块 ∪ 状态字段 `enum_values`。

    多数 YAML 用字段 enum_values 声明状态（仅 3 个文件用 `states:`），
    逆向可达性判定必须以真实声明为准，不能只看 `states:`。
    """
    codes = set()
    for item in raw.get("states") or ():
        if isinstance(item, dict) and item.get("code"):
            codes.add(str(item["code"]))
    if not state_field:
        return codes
    for item in raw.get("fields") or ():
        if not isinstance(item, dict):
            continue
        if state_field not in (item.get("id"), item.get("db_column")):
            continue
        for option in item.get("enum_values") or ():
            if isinstance(option, dict) and option.get("value"):
                codes.add(str(option["value"]))
    return codes


def _r21_scan_hits():
    """扫描 meta/ 生产代码中的「UPDATE + 数量列」命中，返回 [(相对路径, 表名)]。"""
    hits = []
    for path in sorted(R21_SCAN_ROOT.rglob("*.py")):
        rel = path.relative_to(ROOT).as_posix()
        if "tests" in path.relative_to(R21_SCAN_ROOT).parts:
            continue
        try:
            source = path.read_text(encoding="utf-8")
        except Exception:  # noqa: BLE001
            continue
        if "UPDATE" not in source:
            continue
        for table, set_clause in R21_UPDATE_RE.findall(source):
            if R21_QUANTITY_RE.search(set_clause):
                hits.append((rel, table))
    return hits


def lint_r21():
    """R21 原边不可变：返回 (阻断违规, 报告命中)。

    - 阻断面 = ``R21_REVERSAL_IMPL_FILES``（冲销/补偿实现集），白名单除外；
    - 报告面 = 其余 meta/ 生产代码命中，扣除 ``R21_LEGACY_BASELINE`` 后仅披露，
      不阻断（存量基线只减不增）。
    """
    violations = []
    report = []
    for rel, table in _r21_scan_hits():
        if rel in R21_REVERSAL_IMPL_FILES:
            if (rel, table) in R21_ALLOWLIST:
                continue
            violations.append((rel, "UPDATE " + table,
                               "R21：改写原单数量列（只允许追加边）"))
        elif (rel, table) not in R21_LEGACY_BASELINE:
            report.append((rel, table))
    return violations, report


#: [B13 2026-12-15] business_document 必须声明 document 画像；
#: 4 个日志/投影对象（不承载单据状态机与取号）显式豁免。
DOCUMENT_PROFILE_EXEMPT_OBJECTS = frozenset({
    "hu_transaction", "kb_article", "measurement_record", "workflow_run",
})


def lint_doc_flow():
    """R-MM-05 正/逆/调整同构 lint；返回 (违规列表, 扫描的事实单据数)。"""
    profiles, valid_modes, valid_commitments, doc_creators = _reversal_constants()
    aspect_fields = _aspect_field_index()
    violations = []
    scanned = 0
    fact_schemas = {}          # schema id -> 文件名（有 document: 段）
    declared_reversal = []     # 有 doc_effect.reversal 的文件标签
    documents = []             # (label, schema_id, document, own_fields, state_codes)
    object_fields = {}         # schema id -> 字段名集合（fields + 切面 fields）
    schema_ids = set()
    line_object_ids = set()    # 被父对象声明为 line_object 的行对象 id
    schema_reversal = {}       # schema id -> true / false / waived / absent
    schema_labels = {}         # schema id -> 文件名
    schema_waiver = {}         # schema id -> reversal_waiver 映射
    posted_objects = []        # (label, schema_id) 状态枚举含 posted 的对象

    for path in sorted(SCHEMAS_DIR.glob("*.yaml")):
        try:
            raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        except Exception as exc:  # noqa: BLE001
            violations.append((path.name, "yaml", "无法解析: %s" % exc))
            continue
        if not isinstance(raw, dict) or not raw.get("id"):
            continue

        label = path.name
        schema_id = str(raw.get("id"))
        schema_ids.add(schema_id)
        schema_labels[schema_id] = label

        # [B13 2026-12-15] business_document 必须有 document 画像（日志/投影对象登记豁免）。
        _semantics = raw.get("semantics")
        _category = (str(_semantics.get("category") or "").strip()
                     if isinstance(_semantics, dict) else "")
        if _category in ("business_document", "document") \
                and not isinstance(raw.get("document"), dict) \
                and schema_id not in DOCUMENT_PROFILE_EXEMPT_OBJECTS:
            violations.append(
                (label, "document",
                 "business_document 必须声明 document 画像（日志/投影豁免需登记）"))

        field_names = set()
        for item in raw.get("fields") or ():
            if isinstance(item, dict):
                for key in ("id", "db_column"):
                    if item.get(key):
                        field_names.add(str(item[key]))
        # 切面注入字段（如 document_type_aspect -> document_type_id）等价于本对象可解析字段
        for aspect_name in raw.get("aspects") or ():
            field_names |= aspect_fields.get(str(aspect_name), set())
        object_fields[schema_id] = field_names

        state_codes = set()
        for item in raw.get("states") or ():
            if isinstance(item, dict) and item.get("code"):
                state_codes.add(str(item["code"]))

        doc_effect = raw.get("doc_effect")
        document = raw.get("document")
        state_field = (str(document.get("state_field") or "").strip()
                       if isinstance(document, dict) else "")
        reachable_codes = _state_codes(raw, state_field)

        # 1) 覆盖度：统计事实单据（document 段）覆盖数
        if isinstance(document, dict):
            scanned += 1
            fact_schemas[schema_id] = label
            documents.append((label, schema_id, document, field_names, state_codes))
            line_object = str(document.get("line_object") or "").strip()
            if line_object:
                line_object_ids.add(line_object)

        reversal_value = (doc_effect.get("reversal")
                          if isinstance(doc_effect, dict) else None)
        waiver = (doc_effect.get("reversal_waiver")
                  if isinstance(doc_effect, dict) else None)
        if isinstance(waiver, dict):
            schema_waiver[schema_id] = waiver
        if isinstance(reversal_value, dict) and reversal_value:
            schema_reversal[schema_id] = "true"
        elif isinstance(waiver, dict) and str(waiver.get("reason") or "").strip():
            schema_reversal[schema_id] = "waived"
        elif reversal_value is False:
            schema_reversal[schema_id] = "false"
        else:
            schema_reversal[schema_id] = "absent"

        # 2) doc_effect.reversal 声明合法（缺省合法性由下方闸 2-1 按可达性判定）
        if isinstance(doc_effect, dict) and "reversal" in doc_effect:
            if schema_reversal[schema_id] == "true":
                declared_reversal.append(label)
            if isinstance(reversal_value, dict):
                violations.extend(_lint_reversal_block(
                    label, reversal_value, doc_creators, reachable_codes))

        if "posted" in reachable_codes:
            posted_objects.append((label, schema_id))

    # 3) document 声明：必填键 + 字段引用 / 状态值可解析（可选键不强制补齐）
    for label, _schema_id, document, own_fields, state_codes in documents:
        for key in DOC_REQUIRED_KEYS:
            # [B3/B7] 无 states 声明的事实/执行对象（如 task 1:1 扩展）无状态列可挂，
            # document.state_field 仅在对象声明状态机时必填。
            if key == "state_field" and not state_codes:
                continue
            if not str(document.get(key) or "").strip():
                violations.append((label, "document.%s" % key, "必填键缺失"))
        for key in DOC_HEADER_FIELD_KEYS:
            value = str(document.get(key) or "").strip()
            if value and value not in own_fields:
                violations.append((label, "document.%s" % key,
                                   "字段 %r 未在本对象 fields 中声明" % value))
        for key in DOC_STATE_KEYS:
            value = str(document.get(key) or "").strip()
            if value and value not in state_codes:
                violations.append((label, "document.%s" % key,
                                   "状态 %r 不在本对象 states 中声明" % value))
        line_object = str(document.get("line_object") or "").strip()
        if line_object:
            line_fields = object_fields.get(line_object)
            if line_fields is None:
                violations.append((label, "document.line_object",
                                   "行对象 %r 未声明" % line_object))
            else:
                parent = str(document.get("line_parent_field") or "").strip()
                if not parent:
                    violations.append(
                        (label, "document.line_parent_field",
                         "声明 line_object 必须同时声明 line_parent_field"))
                elif parent not in line_fields:
                    violations.append(
                        (label, "document.line_parent_field",
                         "%r 不在 %s 的 fields 内" % (parent, line_object)))
                seq = str(document.get("line_sequence_field") or "").strip()
                if seq and seq not in line_fields:
                    violations.append(
                        (label, "document.line_sequence_field",
                         "%r 不在 %s 的 fields 内" % (seq, line_object)))

    # 3.1) 闸 2-1 能力三态：posted 可达对象必须显式声明逆向能力
    #      true / false+reason / waived（reason 必填）三选一，禁止「缺省即策略」
    for label, schema_id in posted_objects:
        capability = schema_reversal.get(schema_id, "absent")
        if capability in ("true", "waived"):
            continue
        if schema_id in line_object_ids:
            continue  # 行对象生命周期由父对象拥有，随头红冲
        if capability == "false":
            violations.append((
                label, "doc_effect.reversal_waiver",
                "reversal: false 必须同时声明 reversal_waiver.reason"))
            continue
        violations.append((
            label, "doc_effect.reversal",
            "posted 可达但未声明逆向能力（缺省即策略）：须显式 reversal: true，"
            "或 reversal: false + reversal_waiver.reason"))

    # 3.2) 闸 2-2 引用闭包：REVERSAL_PROFILES 的 key 必须是已声明逆向能力的对象
    #      单向断言（profile -> schema）；orchestrator-only 对象不需要 profile
    for doc_type in sorted(profiles):
        field = "REVERSAL_PROFILES[%s]" % doc_type
        capability = schema_reversal.get(doc_type)
        if capability is None:
            continue  # 对象不存在由 4) 段报错，避免重复
        waiver = schema_waiver.get(doc_type) or {}
        delegated = str(waiver.get("delegated_to") or "").strip()
        if capability == "true":
            continue
        if (str(waiver.get("reason") or "").strip() and delegated
                and schema_reversal.get(delegated) == "true"):
            continue  # 显式委派：红冲由另一个已声明能力的对象统一编排
        violations.append((
            field, "document_type",
            "档位指向的对象未声明逆向能力（当前 %s），"
            "须删除档位或在其 YAML 声明 reversal / reversal_waiver" % capability))

    # 3.3) 闸 2-2 反向闭包：声明 reversal: true 的对象必须有档位或显式白名单
    #      双向断言（schema -> profile）；仅走编排器声明路径的对象须在
    #      ORCHESTRATOR_ONLY_REVERSAL 登记理由，禁止静默缺档位
    for schema_id in sorted(schema_reversal):
        if schema_reversal[schema_id] != "true":
            continue
        if schema_id in profiles or schema_id in ORCHESTRATOR_ONLY_REVERSAL:
            continue
        violations.append((
            schema_labels.get(schema_id, schema_id), "doc_effect.reversal",
            "声明 reversal: true 但档位表无对应 key（双向不一致）："
            "须登记 REVERSAL_PROFILES，或在 ORCHESTRATOR_ONLY_REVERSAL 说明"
            "仅由编排器声明驱动"))

    # 3.3.1) 白名单不得过期：登记对象必须真实存在且声明 reversal: true
    for schema_id in sorted(ORCHESTRATOR_ONLY_REVERSAL):
        if schema_reversal.get(schema_id) == "true":
            continue
        violations.append((
            schema_labels.get(schema_id, schema_id),
            "ORCHESTRATOR_ONLY_REVERSAL[%s]" % schema_id,
            "白名单条目过期：对象未声明 reversal: true（当前 %s）"
            % schema_reversal.get(schema_id, "absent")))

    # 4) 档位表：mode / commitment / edges 声明完整性
    for doc_type, profile in sorted(profiles.items()):
        field = "REVERSAL_PROFILES[%s]" % doc_type
        if doc_type not in schema_ids:
            violations.append((field, "document_type",
                               "档位指向未声明的对象 id"))
        mode = str(profile.get("mode") or "")
        if mode not in valid_modes:
            violations.append((field, "mode",
                               "未知档位 %r，允许：%s"
                               % (mode, "/".join(sorted(valid_modes)))))
        commitment = str(profile.get("commitment") or "")
        if commitment not in valid_commitments:
            violations.append((field, "commitment",
                               "未知口径 %r，允许：%s"
                               % (commitment, "/".join(sorted(valid_commitments)))))
        for idx, edge in enumerate(profile.get("edges") or ()):
            if not isinstance(edge, dict):
                violations.append((field, "edges[%d]" % idx, "必须是映射"))
                continue
            if not str(edge.get("rule_id") or "").strip():
                violations.append((field, "edges[%d].rule_id" % idx,
                                   "必须声明 doc_flow_rule id"))
            if not str(edge.get("source_bo") or "").strip():
                violations.append((field, "edges[%d].source_bo" % idx,
                                   "必须声明来源对象"))

    # 4) R20：编排器不得出现按单据类型字面量分支
    literals = _orchestrator_string_literals()
    if literals is None:
        violations.append(("meta/core/reversal_orchestrator.py", "file",
                           "文件缺失，无法判定 R20"))
    else:
        for doc_type in sorted(fact_schemas):
            if doc_type in literals:
                violations.append((
                    "meta/core/reversal_orchestrator.py", "R20",
                    "出现单据类型字面量 %r：禁止为第二类单据新增 Python 分支"
                    % doc_type))

    # 5) R21：冲销/补偿实现面不得 UPDATE 原单数量列（原边 immutable）
    #    语义边界 = R21_REVERSAL_IMPL_FILES；其余 meta/ 命中仅报告，不阻断。
    r21_violations, r21_report = lint_r21()
    violations.extend(r21_violations)
    for rel, table in r21_report:
        print("[doc-flow][R21 report] %s :: write target %s — 非冲销实现面，仅报告"
              % (rel, table))

    return violations, scanned, fact_schemas, declared_reversal


ROLE_IN_WHEN_RE = re.compile(
    r"['\"]([A-Za-z_][A-Za-z0-9_]*)['\"]\s+in\s+user\.roles")

#: R28 单层承运：逐字段能力标记只能出现在 L1（对象级），L3 字段条目不得重复声明。
L1_ONLY_FIELD_KEYS = (
    "audit", "audited", "track_changes", "track_history",
    "numbering", "posting", "state_machine", "soft_delete",
)
#: R28 单层承运：L2 关联条目不得重复声明 L1 能力。
L2_FORBIDDEN_KEYS = ("audit", "numbering", "posting", "state_machine")


_FIELD_POLICY_CACHE = {}


def _field_policy_stamp(valid_roles, matrix_path):
    """(schema 目录, 文件数, 最新 mtime, 角色集合, 矩阵 mtime)：任一变化即失效。"""
    try:
        files = [p for p in SCHEMAS_DIR.glob("*.yaml") if not p.name.startswith("_")]
        matrix_mtime = matrix_path.stat().st_mtime_ns if matrix_path.exists() else 0
        return (str(SCHEMAS_DIR.resolve()), len(files),
                max((p.stat().st_mtime_ns for p in files), default=0),
                tuple(sorted(valid_roles)), matrix_mtime)
    except OSError:
        return None


def _legacy_container_baseline():
    """[DTBO §13.20.2 / M-A 2026-12-27] 旧字段策略容器冻结基线（只减不增）。

    读取 `meta/config/meta_model_baselines.yaml` 的 `meta_legacy_containers` 段，
    返回 {"state_field_policies": set(), "field_freezes": set()}（文件级）。
    """
    path = ROOT / "meta" / "config" / "meta_model_baselines.yaml"
    empty = {"state_field_policies": set(), "field_freezes": set()}
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except Exception:  # noqa: BLE001 - 基线不可读视作空（全部命中报违规）
        return empty
    block = raw.get("meta_legacy_containers") if isinstance(raw, dict) else None
    if not isinstance(block, dict):
        return empty
    return {key: set(block.get(key) or ()) for key in empty}


def lint_field_policies(role_codes=None):
    """R-MM-03：字段策略声明 lint + 覆盖度披露。

    校验（违规 → exit 1）：
    - R13：`field_policies.*.when` 引用的角色必须 ∈ permission_sets.code；
    - 策略引用的字段必须存在于对象 fields 或切面注入字段；
    - `state_field_policies` 的状态键必须在该对象 `states[].code` 中（声明了 states 时）。
    披露（不违规）：
    - R10：`meta/generated/state_field_matrix.yaml` 必须与 schema 一致（缺失/过期 → 违规）；
    - A-03-1：事实单据覆盖度与未覆盖清单显式打印。

    返回 (violations, scanned, coverage)。
    """
    from meta.tools.gen_state_field_matrix import (
        OUT_PATH as MATRIX_PATH,
        _build_payload,
        _collect,
        _render,
    )

    valid_roles = set(role_codes or ())
    stamp = _field_policy_stamp(valid_roles, MATRIX_PATH)
    if stamp is not None:
        cached = _FIELD_POLICY_CACHE.get(stamp)
        if cached is not None:
            violations, scanned, coverage = cached
            return list(violations), scanned, dict(coverage)
    # 切面字段按对象 `aspects:` 逐对象取并集（与 yaml_loader S1 ⑤ 校验同口径）；
    # 不能取全局并集，否则任何对象都被视作拥有所有切面字段（假绿）。
    aspect_index = _aspect_field_index()

    violations = []
    scanned = 0
    fact_total = 0
    covered = 0
    uncovered = []
    legacy_baseline = _legacy_container_baseline()
    # 冻结校验只针对仓库真实 schema 目录；测试 monkeypatch 的临时目录不适用基线
    enforce_freeze = Path(SCHEMAS_DIR).resolve() == (ROOT / "meta" / "schemas").resolve()

    for path in sorted(SCHEMAS_DIR.glob("*.yaml")):
        if path.name.startswith("_"):
            continue
        try:
            raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        except Exception as exc:  # noqa: BLE001
            violations.append((path.name, "yaml", "解析失败：%s" % exc))
            continue
        if not isinstance(raw, dict):
            continue
        object_id = str(raw.get("id") or path.stem)
        # [DTBO §13.20.2 / M-A 2026-12-27] 旧策略容器冻结：基线外出现即违规
        if (enforce_freeze and raw.get("state_field_policies")
                and path.name not in legacy_baseline["state_field_policies"]):
            violations.append((path.name, "state_field_policies",
                               "旧容器已冻结（DTBO §13.20.2）：新声明一律改用 field_policies 列表形态"))
        if (enforce_freeze and raw.get("field_freezes")
                and path.name not in legacy_baseline["field_freezes"]):
            violations.append((path.name, "field_freezes",
                               "旧容器已冻结（DTBO §13.20.2）：新声明一律改用 field_policies 列表形态"))
        document = raw.get("document") if isinstance(raw.get("document"), dict) else {}
        declared_states = raw.get("state_field_policies") if isinstance(
            raw.get("state_field_policies"), dict) else {}
        raw_field_policies = raw.get("field_policies")
        field_policies = raw_field_policies if isinstance(
            raw_field_policies, dict) else {}
        # [R2 2026-11-21] `field_policies` 列表形态与旧矩阵同为字段策略声明。
        inline_policies = raw_field_policies if isinstance(
            raw_field_policies, list) else []

        is_fact = bool(document) or bool(declared_states)
        if is_fact:
            fact_total += 1
            if declared_states:
                covered += 1
            else:
                uncovered.append(object_id)

        if not declared_states and not field_policies and not inline_policies:
            continue
        scanned += 1

        own_fields = {str(f.get("id")) for f in raw.get("fields") or ()
                      if isinstance(f, dict) and f.get("id")}
        valid_fields = set(own_fields)
        for aspect_name in raw.get("aspects") or ():
            valid_fields |= aspect_index.get(str(aspect_name), set())
        state_codes = {str(s.get("code")) for s in raw.get("states") or ()
                       if isinstance(s, dict) and s.get("code")}

        for state, policy in declared_states.items():
            if state_codes and str(state) not in state_codes:
                violations.append((path.name, "state_field_policies.%s" % state,
                                   "状态未在 states[].code 中声明"))
            if not isinstance(policy, dict):
                violations.append((path.name, "state_field_policies.%s" % state,
                                   "必须是 {hidden/readonly/required: [字段]}"))
                continue
            for kind, names in policy.items():
                # [B17 2026-12-16] 规则 ID 元数据（由 --rule-ids 校验），非字段效果键
                if kind in ("id", "previous_ids"):
                    continue
                if kind not in ("hidden", "readonly", "required"):
                    violations.append((path.name, "state_field_policies.%s" % state,
                                       "未知策略键 %r" % kind))
                    continue
                for name in names or ():
                    if str(name) not in valid_fields:
                        violations.append((path.name,
                                           "state_field_policies.%s.%s" % (state, kind),
                                           "字段 %r 未在 fields / 切面中声明" % name))

        for field_id, spec in field_policies.items():
            if str(field_id) not in valid_fields:
                violations.append((path.name, "field_policies.%s" % field_id,
                                   "字段未在 fields / 切面中声明"))
            if not isinstance(spec, dict):
                violations.append((path.name, "field_policies.%s" % field_id,
                                   "必须是 {editable/visible/required: [...]}"))
                continue
            for kind, rules in spec.items():
                if kind not in ("editable", "visible", "required"):
                    violations.append((path.name, "field_policies.%s" % field_id,
                                       "未知策略键 %r" % kind))
                    continue
                if isinstance(rules, dict):
                    rules = rules.get("determination") or []
                if not isinstance(rules, list):
                    violations.append((path.name, "field_policies.%s.%s" % (field_id, kind),
                                       "策略必须是规则列表"))
                    continue
                for index, rule in enumerate(rules):
                    if not isinstance(rule, dict):
                        violations.append((path.name,
                                           "field_policies.%s.%s[%d]" % (field_id, kind, index),
                                           "规则必须是 {when, value}"))
                        continue
                    expr = rule.get("when") or rule.get("when_expr") or ""
                    for role in ROLE_IN_WHEN_RE.findall(str(expr)):
                        if valid_roles and role not in valid_roles:
                            violations.append((path.name,
                                               "field_policies.%s.%s" % (field_id, kind),
                                               "角色 %r 不在 permission_sets.code（%s）"
                                               % (role, "/".join(sorted(valid_roles)))))

        if inline_policies:
            # [R2 2026-11-21] 列表形态复用加载期同一解析器（未知键 / effect / when / 字段）。
            from meta.core.field_policy_model import parse_inline_field_policies

            try:
                entries = parse_inline_field_policies(
                    inline_policies, object_id, valid_fields, path.name)
            except ValueError as exc:
                violations.append((path.name, "field_policies", str(exc)))
            else:
                for entry in entries:
                    for state in entry.when_states:
                        if state_codes and state not in state_codes:
                            violations.append((
                                path.name, "field_policies.%s" % state,
                                "状态未在 states[].code 中声明"))
                    for role in entry.when_roles:
                        if valid_roles and role not in valid_roles:
                            violations.append((
                                path.name, "field_policies",
                                "角色 %r 不在 permission_sets.code（%s）"
                                % (role, "/".join(sorted(valid_roles)))))

    # R10：派生矩阵必须与 schema 一致（缺失或过期都视为未生成）。
    objects, coverage, errors = _collect()
    expected = _render(_build_payload(objects, coverage, errors))
    current = (MATRIX_PATH.read_text(encoding="utf-8").replace("\r\n", "\n")
               if MATRIX_PATH.exists() else "")
    if not MATRIX_PATH.exists():
        violations.append(("meta/generated/state_field_matrix.yaml", "matrix",
                           "产物不存在，请运行 python -m meta.tools.gen_state_field_matrix"))
    elif current != expected:
        violations.append(("meta/generated/state_field_matrix.yaml", "matrix",
                           "产物与 schema 不一致，请重新生成"))
    for item in errors:
        violations.append((item["file"], "document", "装载失败：%s" % item["error"]))

    report = {
        "total": coverage["total"],
        "covered": coverage["covered"],
        "uncovered": coverage["uncovered"],
        "declared_objects": scanned,
    }
    # [B13 2026-12-15] 事实单据覆盖必须闭环：未覆盖清单非空即违规
    # （豁免对象已由 gen_state_field_matrix.STATE_FIELD_POLICY_EXEMPT 扣除）。
    for _name in report["uncovered"]:
        violations.append(
            (str(_name), "field_policies",
             "事实单据未声明状态字段策略（补策略或登记 STATE_FIELD_POLICY_EXEMPT）"))
    if stamp is not None:
        _FIELD_POLICY_CACHE[stamp] = (list(violations), scanned, dict(report))
    return violations, scanned, report


def lint_guard_containers(docs=None):
    """[D-M2/M-B 2026-12-27] 守卫两容器并存报告（WARN，不阻断，DTBO §13.20.3）。

    规范：`guards`（{name, actions, params}）= 具名可复用守卫（跨对象复用，按 name 分发）；
    `validation_guards`（{type: guard_rule, ...}）= 对象内校验规则。
    同一 BO 同时声明两者只报 WARN，作为后续评估输入，不自动迁移。
    返回 (warnings, scanned)。
    """
    warnings = []
    scanned = 0
    for label, raw in _iter_raw_docs(docs):
        if not isinstance(raw, dict) or not raw.get("id"):
            continue
        scanned += 1
        guards = raw.get("guards") or []
        vguards = raw.get("validation_guards") or []
        if guards and vguards:
            warnings.append((label, "guards+validation_guards",
                             "同时声明 guards(%d) 与 validation_guards(%d)：具名可复用"
                             "守卫用 guards，对象内一次性规则用 validation_guards"
                             % (len(guards), len(vguards))))
    return warnings, scanned


def _iter_raw_docs(docs=None):
    """产出 (label, raw)：缺省扫描 meta/schemas（跳过 _ 前缀与无效文档）。"""
    if docs is not None:
        for label, raw in docs:
            yield label, raw
        return
    for path in sorted(SCHEMAS_DIR.glob("*.yaml")):
        if path.name.startswith("_"):
            continue
        try:
            raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        except Exception as exc:  # noqa: BLE001
            yield path.name, {"_error": "yaml 解析失败：%s" % exc}
            continue
        yield path.name, raw


def _is_declared(value) -> bool:
    """能力标记视为「已声明」的判据：非空字符串/非空列表/非空映射/True。"""
    if value is None or value is False:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, (list, tuple, dict)):
        return bool(value)
    return bool(value)


def lint_capabilities(docs=None):
    """R24 / R28：能力维度的单层承运 lint。

    - R24：`semantics.category` 必须 ∈ 受控枚举（含 R25 别名）；
    - R28：同一能力只能挂一层，跨层重复声明即违规：
      * 级联删除归 L2 关联（`associations[].kind` / `cascade_delete`），
        对象级 `deletion_policy.cascade_delete` 必须为空；
      * 审计 / 编号 / 状态机 / 过账 / 软删归 L1 对象级，字段条目与关联条目
        不得再逐字段/逐关联声明。

    `docs` 允许注入 [(label, raw)] 供测试构造跨层重复；缺省扫描 meta/schemas。
    返回 (violations, scanned, report)。
    """
    from meta.core.models_enums import (
        ObjectSemanticsCategory,
        SEMANTICS_CATEGORY_ALIASES,
    )

    valid_categories = {c.value for c in ObjectSemanticsCategory}
    valid_categories |= set(SEMANTICS_CATEGORY_ALIASES)

    violations = []
    scanned = 0

    for label, raw in _iter_raw_docs(docs):
        if not isinstance(raw, dict):
            continue
        if raw.get("_error"):
            violations.append((label, "yaml", raw["_error"]))
            continue
        if not raw.get("id"):
            continue
        scanned += 1

        # R24：受控枚举（别名先归一）
        semantics = raw.get("semantics") if isinstance(raw.get("semantics"), dict) else {}
        category = str(semantics.get("category") or "").strip()
        if category and category not in valid_categories:
            violations.append(
                (label, "semantics.category",
                 "R24：未知取值 %r，允许值：%s"
                 % (category, "/".join(sorted(valid_categories)))))

        # R28：级联删除只允许在 L2 关联逐条声明；对象级清单与关联条目不得同时声明
        deletion_policy = raw.get("deletion_policy")
        if isinstance(deletion_policy, dict):
            if deletion_policy.get("cascade") is True:
                violations.append(
                    (label, "deletion_policy.cascade",
                     "R28：级联删除属 L2 关联能力，对象级不得用布尔声明"))
            cascade_names = {
                str(item) for item in (deletion_policy.get("cascade_delete") or ())
                if str(item).strip()
            }
            if cascade_names:
                for name, entry in _iter_associations(raw):
                    if _is_declared(entry.get("cascade_delete")) or (
                            str(entry.get("kind") or "").strip() == "master_detail"):
                        violations.append(
                            (label, "deletion_policy.cascade_delete",
                             "R28：级联删除在对象级清单与关联 %s 重复声明" % name))
                        break

        # R28：逐字段能力标记只能由 L1 对象级声明
        for field in raw.get("fields") or ():
            if not isinstance(field, dict):
                continue
            field_id = str(field.get("id") or field.get("name") or "?")
            for key in L1_ONLY_FIELD_KEYS:
                if key in field and _is_declared(field.get(key)):
                    violations.append(
                        (label, "fields.%s.%s" % (field_id, key),
                         "R28：%s 属 L1 对象级能力，字段层不得重复声明" % key))

        # R28：关联条目不得重复声明 L1 能力
        for name, entry in _iter_associations(raw):
            for key in L2_FORBIDDEN_KEYS:
                if key in entry and _is_declared(entry.get(key)):
                    violations.append(
                        (label, "associations.%s.%s" % (name, key),
                         "R28：%s 属 L1 对象级能力，关联层不得重复声明" % key))

    report = {
        "categories": sorted(valid_categories),
        "l1_only_field_keys": list(L1_ONLY_FIELD_KEYS),
        "l2_forbidden_keys": list(L2_FORBIDDEN_KEYS),
    }
    return violations, scanned, report


#: R-UI-03：允许出现在 params_map 值域的「前端参数名」。
#: 按真实需求扩展；新增前端参数名必须先加到这里。
UI_PARAMS_ALLOWED = {
    "page", "pageSize", "page_size", "sort", "order", "keyword",
    # 既有资源页已在用的前端参数（S8 落地口径，勿删）
    "object_type", "ordering",
    # M1 audit_log：筛选/日期区间/排序桥接的前端参数名
    "action", "user_name", "created_at_start", "created_at_end",
    "sort_field", "sort_direction",
    # M2 task_run：作业执行记录筛选参数
    "job_code", "status", "source", "from", "to",
    # 工程变更列表页（ca496c2d 换壳 MetaListPage）：按物料/项目过滤
    "item_id", "project_id",
}
_UI_CONDITION_OPS = ("in", "equals", "not_empty")
_UI_PLACEHOLDER_RE = re.compile(r"\{([^{}]+)\}")
_UI_VARIANT_NAME_RE = re.compile(r"^[a-z][a-z0-9_]*$")
#: [B2 §5.3 ②③ 2026-12-14] list.views 允许的呈现模式（V1）
UI_VIEW_MODES = ("table", "board", "calendar")
UI_CALENDAR_VIEW_MODES = ("month", "week")


def _ui_schema_field_ids(raw: dict) -> set:
    ids = set()
    for field in raw.get("fields") or ():
        if isinstance(field, dict):
            field_id = field.get("id") or field.get("name")
            if field_id:
                ids.add(str(field_id))
    return ids


def _ui_check_condition(cond, field_ids: set, where: str, violations: list, label: str) -> None:
    """R-UI-08：封闭条件文法（单层，不嵌套/不表达式）。"""
    if not isinstance(cond, dict) or not cond:
        violations.append((label, where, "R-UI-08：条件必须是对象"))
        return
    field = cond.get("field")
    ops = [op for op in _UI_CONDITION_OPS if op in cond]
    extra = set(cond) - {"field"} - set(ops)
    if not isinstance(field, str) or not field or len(ops) != 1 or extra:
        violations.append(
            (label, where, "R-UI-08：条件文法仅 {field, in|equals|not_empty}，禁止嵌套/表达式"))
        return
    if field not in field_ids:
        violations.append((label, where, "R-UI-08：条件字段 %r 不存在于 schema" % field))
    if ops[0] == "in" and (not isinstance(cond["in"], list) or not cond["in"]):
        violations.append((label, where, "R-UI-08：in 必须是非空数组"))
    if ops[0] == "not_empty" and not isinstance(cond["not_empty"], bool):
        violations.append((label, where, "R-UI-08：not_empty 必须是布尔"))


def _ui_check_roles(roles, where: str, violations: list, label: str) -> None:
    if roles is None:
        return
    if not isinstance(roles, list) or not all(isinstance(r, str) and r for r in roles):
        violations.append((label, where, "R-UI-08：roles 必须是非空字符串数组"))


def _ui_check_placeholders(url, field_ids: set, where: str, violations: list, label: str) -> None:
    """R-UI-05：占位符仅 {row.<field>} / {id}，且 field 必须存在。"""
    for token in _UI_PLACEHOLDER_RE.findall(str(url or "")):
        token = token.strip()
        if token == "id":
            continue
        if token.startswith("row.") and token[4:] in field_ids:
            continue
        violations.append((label, where, "R-UI-05：非法占位符 {%s}" % token))


def _ui_field_map(raw: dict) -> dict:
    return {
        str(field.get("id") or field.get("name")): field
        for field in raw.get("fields") or ()
        if isinstance(field, dict) and (field.get("id") or field.get("name"))
    }


def _ui_enum_values(field: dict) -> list:
    values = []
    for option in field.get("enum_values") or ():
        if isinstance(option, dict) and option.get("value") not in (None, ""):
            values.append(str(option["value"]))
        elif isinstance(option, str) and option:
            values.append(option)
    return values


def _ui_declares_enum(field: dict) -> bool:
    """字段是否声明了枚举取值（列顺序 SSOT 的前提）。"""
    if _ui_enum_values(field):
        return True
    if str(field.get("enum_type") or "").strip():
        return True
    source = (field.get("value_help") or {}).get("source") or {}
    return isinstance(source, dict) and bool(str(source.get("enum_type_id") or "").strip())


def _ui_list_column_keys(lst: dict) -> set:
    keys = set()
    for column in lst.get("columns") or ():
        if not isinstance(column, dict):
            continue
        key = column.get("key") or column.get("field")
        if key:
            keys.add(str(key))
    return keys


def _ui_list_action_map(lst: dict) -> dict:
    actions = {}
    for action in lst.get("actions") or ():
        if isinstance(action, dict):
            action_id = action.get("id") or action.get("key")
        else:
            action_id = action
        if action_id:
            actions[str(action_id)] = action
    return actions


def _ui_list_filter_keys(lst: dict) -> set:
    """可筛选 key：显式 filters ∪ filterable 列（筛选 SSOT 在 filterable 列）。"""
    keys = set()
    for item in lst.get("filters") or ():
        if isinstance(item, dict):
            key = item.get("key") or item.get("field")
            if key:
                keys.add(str(key))
        elif isinstance(item, str) and item:
            keys.add(item)
    for column in lst.get("columns") or ():
        if not isinstance(column, dict) or column.get("filterable") is not True:
            continue
        key = column.get("key") or column.get("field")
        if key:
            keys.add(str(key))
    return keys


def _ui_runtime_actions(raw: dict) -> dict:
    runtime = {}
    for item in raw.get("action_runtime") or ():
        if isinstance(item, dict) and item.get("action_ref"):
            runtime[str(item["action_ref"])] = item
    return runtime


def _ui_derive_move_field(input_schema, group_field: str) -> str:
    """从 action input_schema 推导移动目标参数（唯一命名口径，避免第二份声明）。"""
    if not isinstance(input_schema, dict):
        return ""
    properties = input_schema.get("properties")
    if not isinstance(properties, dict):
        return ""
    for name in ("to_" + group_field, "target_" + group_field, group_field):
        if name in properties:
            return name
    return ""


def _lint_list_views(label: str, prefix: str, lst: dict, raw: dict,
                     violations: list) -> None:
    """V1–V7：list.views（table/board/calendar）语义校验。

    只引用不重定义：动作 id / 列 key / 筛选 key / 枚举顺序必须命中既有元数据；
    任何自定义项都是硬失败（与 §2.2 一致）。
    """
    views = lst.get("views")
    if views is None:
        return
    where = prefix + ".list.views"
    if not isinstance(views, dict):
        violations.append((label, where, "V1：views 必须是对象"))
        return

    # ---- V1: enabled / default ----
    raw_enabled = views.get("enabled", ["table"])
    if not isinstance(raw_enabled, list) or any(
            not isinstance(item, str) or not item.strip() for item in raw_enabled):
        violations.append((label, where + ".enabled", "V1：enabled 必须是非空字符串数组"))
        enabled = ["table"]
    else:
        enabled = [item.strip() for item in raw_enabled]
        unknown = [item for item in enabled if item not in UI_VIEW_MODES]
        if unknown:
            violations.append(
                (label, where + ".enabled",
                 "V1：未知视图 %s（允许：%s）" % (",".join(unknown), "/".join(UI_VIEW_MODES))))
    default = views.get("default", "table")
    if not isinstance(default, str) or default not in enabled:
        violations.append(
            (label, where + ".default", "V1：default 必须是 enabled 中的一项"))

    field_map = _ui_field_map(raw)
    column_keys = _ui_list_column_keys(lst)

    # ---- V2–V4/V7: board ----
    board = views.get("board")
    if board is not None:
        board_where = where + ".board"
        if not isinstance(board, dict):
            violations.append((label, board_where, "V2：board 必须是对象"))
        else:
            group_field = str(board.get("group_field") or "").strip()
            enum_values = []
            if not group_field:
                violations.append(
                    (label, board_where + ".group_field", "V2：group_field 必填"))
            else:
                field = field_map.get(group_field)
                if field is None:
                    violations.append(
                        (label, board_where + ".group_field",
                         "V2：字段 %r 不存在于 schema" % group_field))
                elif not _ui_declares_enum(field):
                    violations.append(
                        (label, board_where + ".group_field",
                         "V2：%r 未声明枚举（列顺序 SSOT = enum_value.sort_order）" % group_field))
                else:
                    enum_values = _ui_enum_values(field)

            card_fields = board.get("card_fields")
            if card_fields is not None:
                if not isinstance(card_fields, list) or any(
                        not isinstance(item, str) or not item for item in card_fields):
                    violations.append(
                        (label, board_where + ".card_fields", "V3：card_fields 必须是字符串数组"))
                else:
                    for key in card_fields:
                        if key not in column_keys:
                            violations.append(
                                (label, board_where + ".card_fields",
                                 "V3：%r 不是 list.columns 的既有列" % key))

            column_order = board.get("column_order")
            if column_order is not None:
                if not isinstance(column_order, list) or any(
                        not isinstance(item, str) or not item for item in column_order):
                    violations.append(
                        (label, board_where + ".column_order", "V2：column_order 必须是字符串数组"))
                elif enum_values:
                    for value in column_order:
                        if value not in enum_values:
                            violations.append(
                                (label, board_where + ".column_order",
                                 "V2：%r 不是 %r 的枚举值" % (value, group_field)))

            collapsed = board.get("collapsed_columns")
            if collapsed is not None:
                if not isinstance(collapsed, list) or any(
                        not isinstance(item, str) or not item for item in collapsed):
                    violations.append(
                        (label, board_where + ".collapsed_columns", "V7：必须是字符串数组"))
                elif enum_values:
                    for value in collapsed:
                        if value not in enum_values:
                            violations.append(
                                (label, board_where + ".collapsed_columns",
                                 "V7：%r 不是 %r 的枚举值" % (value, group_field)))

            move_action = board.get("move_action")
            move_field = str(board.get("move_field") or "").strip()
            if move_action is not None and not isinstance(move_action, str):
                violations.append(
                    (label, board_where + ".move_action", "V4：move_action 必须是动作 id 字符串"))
            elif move_action:
                action_entry = _ui_list_action_map(lst).get(move_action)
                if action_entry is None:
                    violations.append(
                        (label, board_where + ".move_action",
                         "V4：%r 不是 list.actions 的既有 id" % move_action))
                else:
                    action_ref = ""
                    if isinstance(action_entry, dict):
                        action_ref = str(action_entry.get("action")
                                         or action_entry.get("action_ref") or "")
                    runtime = _ui_runtime_actions(raw).get(action_ref) if action_ref else None
                    if runtime is None:
                        violations.append(
                            (label, board_where + ".move_action",
                             "V4：动作 %r 未在 action_runtime 注册" % (action_ref or move_action)))
                    else:
                        schema = runtime.get("input_schema")
                        properties = (schema or {}).get("properties") if isinstance(schema, dict) else {}
                        if move_field and not (isinstance(properties, dict)
                                               and move_field in properties):
                            violations.append(
                                (label, board_where + ".move_field",
                                 "V4：%r 不在动作 input_schema.properties 中" % move_field))
                        elif not move_field and not _ui_derive_move_field(schema, group_field):
                            violations.append(
                                (label, board_where + ".move_action",
                                 "V4：无法从 input_schema 推导移动目标参数（请声明 move_field）"))

    # ---- V5/V6: calendar ----
    calendar = views.get("calendar")
    if calendar is not None:
        cal_where = where + ".calendar"
        if not isinstance(calendar, dict):
            violations.append((label, cal_where, "V5：calendar 必须是对象"))
        else:
            for key in ("date_field", "end_field"):
                value = str(calendar.get(key) or "").strip()
                if not value:
                    if key == "date_field":
                        violations.append((label, cal_where + ".date_field", "V5：date_field 必填"))
                    continue
                field = field_map.get(value)
                if field is None:
                    violations.append(
                        (label, cal_where + "." + key, "V5：字段 %r 不存在于 schema" % value))
                elif str(field.get("type") or "").strip().lower() != "datetime":
                    violations.append(
                        (label, cal_where + "." + key, "V5：字段 %r 必须是 datetime" % value))
            default_view = str(calendar.get("default_view") or "month").strip().lower()
            if default_view not in UI_CALENDAR_VIEW_MODES:
                violations.append(
                    (label, cal_where + ".default_view",
                     "V5：default_view ∈ {%s}" % ",".join(UI_CALENDAR_VIEW_MODES)))
            filter_fields = calendar.get("filter_fields")
            if filter_fields is not None:
                if not isinstance(filter_fields, list) or any(
                        not isinstance(item, str) or not item for item in filter_fields):
                    violations.append(
                        (label, cal_where + ".filter_fields", "V6：必须是字符串数组"))
                else:
                    filter_keys = _ui_list_filter_keys(lst)
                    for key in filter_fields:
                        if key not in filter_keys:
                            violations.append(
                                (label, cal_where + ".filter_fields",
                                 "V6：%r 不是 list.filters 的既有 key" % key))


def _lint_ui_view_block(label: str, prefix: str, cfg: dict, field_ids: set, violations: list,
                        strict: bool = False, raw: dict = None) -> None:
    """strict=True（version>=2）才启用列字段存在性/filter_type 硬校验；
    v1 语义已冻结，仅校验新声明（条件/roles/data_source）。"""
    lst = cfg.get("list")
    if not isinstance(lst, dict):
        return
    has_data_source = isinstance(lst.get("data_source"), dict)

    data_source = lst.get("data_source")
    if isinstance(data_source, dict):
        url = str(data_source.get("url") or "")
        if not url.startswith("/api/"):
            violations.append(
                (label, prefix + ".list.data_source.url", "R-UI-02：url 必须以 /api/ 开头"))
        if str(data_source.get("method") or "get").lower() not in ("get", "post"):
            violations.append(
                (label, prefix + ".list.data_source.method", "R-UI-02：method 只能是 GET/POST"))
        for key in ("items_path", "total_path"):
            if not str(data_source.get(key) or "").strip():
                violations.append(
                    (label, prefix + ".list.data_source." + key, "R-UI-02：%s 必填" % key))
        params = data_source.get("params_map")
        if isinstance(params, dict):
            for key, value in params.items():
                if str(value) not in UI_PARAMS_ALLOWED:
                    violations.append(
                        (label, prefix + ".list.data_source.params_map." + str(key),
                         "R-UI-03：不支持的前端参数 %r（允许：%s）"
                         % (value, "/".join(sorted(UI_PARAMS_ALLOWED)))))
        _ui_check_placeholders(url, field_ids, prefix + ".list.data_source.url", violations, label)

    actions = lst.get("actions")
    seen_action_ids = set()
    if isinstance(actions, list):
        for index, action in enumerate(actions):
            where = "%s.list.actions[%d]" % (prefix, index)
            if not isinstance(action, dict):
                violations.append((label, where, "R-UI-04：动作必须是对象"))
                continue
            action_id = action.get("id") or action.get("action") or action.get("key")
            if not action_id:
                violations.append((label, where, "R-UI-04：动作缺少 id"))
            elif action_id in seen_action_ids:
                violations.append((label, where, "R-UI-04：动作 id %r 重复" % action_id))
            else:
                seen_action_ids.add(action_id)
            position = action.get("position")
            if position is not None and position not in ("row", "toolbar"):
                violations.append(
                    (label, where + ".position", "R-UI-04：position ∈ {row,toolbar}"))
            http = action.get("http")
            if isinstance(http, dict):
                url = http.get("url")
                if not url:
                    violations.append((label, where + ".http.url", "R-UI-04：http.url 必填"))
                _ui_check_placeholders(url, field_ids, where + ".http.url", violations, label)
            dialog = action.get("dialog")
            if dialog is not None and dialog not in ("none", "form"):
                violations.append((label, where + ".dialog", "R-UI-04：dialog ∈ {none,form}"))
            if action.get("visible_when") is not None:
                _ui_check_condition(
                    action["visible_when"], field_ids, where + ".visible_when", violations, label)
            _ui_check_roles(action.get("roles"), where + ".roles", violations, label)

    columns = lst.get("columns")
    if isinstance(columns, list):
        for index, column in enumerate(columns):
            where = "%s.list.columns[%d]" % (prefix, index)
            if not isinstance(column, dict):
                violations.append((label, where, "R-UI-06：列必须是对象"))
                continue
            field_id = column.get("field") or column.get("key")
            if not field_id:
                violations.append((label, where, "R-UI-06：列缺少 field/key"))
            elif strict and not has_data_source and field_id not in field_ids and (
                    not column.get("computed") and not column.get("value_help")):
                violations.append(
                    (label, where,
                     "R-UI-06：字段 %r 不存在（computed/value_help 列豁免）" % field_id))
            if strict and column.get("filterable") is True and not str(
                    column.get("filter_type") or "").strip():
                violations.append(
                    (label, where + ".filter_type", "R-UI-06：filterable 列必须声明 filter_type"))
            if column.get("visible_when") is not None:
                _ui_check_condition(
                    column["visible_when"], field_ids, where + ".visible_when", violations, label)
            _ui_check_roles(column.get("roles"), where + ".roles", violations, label)

    # [B2 §5.3 ②③ 2026-12-14] 视图模式声明（V1–V7）：未声明 ⇒ 零校验/零输出
    if raw is not None:
        _lint_list_views(label, prefix, lst, raw, violations)


def lint_ui_config(docs=None) -> tuple:
    """R-UI-01..08：ui_view_config / variants / 条件文法 lint。"""
    violations = []
    scanned = 0

    for label, raw in _iter_raw_docs(docs):
        if not isinstance(raw, dict):
            continue
        if raw.get("_error"):
            violations.append((label, "yaml", raw["_error"]))
            continue

        field_ids = _ui_schema_field_ids(raw)

        # 字段级条件只读 / 角色（即使没有 ui_view_config 也要校验）
        for field in raw.get("fields") or ():
            if not isinstance(field, dict):
                continue
            field_id = str(field.get("id") or field.get("name") or "?")
            ui = field.get("ui")
            if not isinstance(ui, dict):
                continue
            if ui.get("readonly_when") is not None:
                _ui_check_condition(
                    ui["readonly_when"], field_ids,
                    "fields.%s.ui.readonly_when" % field_id, violations, label)
            _ui_check_roles(ui.get("roles"), "fields.%s.ui.roles" % field_id, violations, label)

        cfg = raw.get("ui_view_config")
        if not isinstance(cfg, dict):
            continue
        scanned += 1

        version = cfg.get("version", 1)
        if version not in (1, 2):
            violations.append(
                (label, "ui_view_config.version", "R-UI-01：version 只能是 1 或 2"))
            version = 1

        variants = cfg.get("variants")
        if variants is not None and not isinstance(variants, dict):
            violations.append(
                (label, "ui_view_config.variants", "R-UI-07：variants 必须是对象"))
            variants = {}
        variants = variants or {}
        if variants and version < 2:
            violations.append(
                (label, "ui_view_config.variants", "R-UI-01：声明 variants 必须 version: 2"))

        _lint_ui_view_block(
            label, "ui_view_config", cfg, field_ids, violations, strict=(version >= 2), raw=raw)

        for name, patch in variants.items():
            where = "ui_view_config.variants.%s" % name
            if not _UI_VARIANT_NAME_RE.match(str(name)) or str(name) == "default":
                violations.append(
                    (label, where, "R-UI-07：变体名须匹配 ^[a-z][a-z0-9_]*$ 且不能是 default"))
            if not isinstance(patch, dict):
                violations.append((label, where, "R-UI-07：变体必须是对象"))
                continue
            if "variants" in patch:
                violations.append((label, where + ".variants", "R-UI-07：变体不得嵌套 variants"))
                continue
            try:
                from meta.core.ui_config.variant_merge import merge_patch
                merged, _merge_warnings = merge_patch(cfg, patch, where="ui_view_config")
            except Exception as exc:  # noqa: BLE001
                violations.append((label, where, "R-UI-07：合并失败 %s" % exc))
                continue
            merged.pop("variants", None)
            _lint_ui_view_block(label, where, merged, field_ids, violations, strict=True, raw=raw)

    return violations, scanned


def lint_business_keys(docs=None):
    """身份键声明 lint（alternative_keys / import_export.conflict_key）。

    - alternative_keys 段结构、id 唯一、fields 非空且字段存在、非 virtual；
    - 每对象最多 1 个 primary，且 primary 必须 unique；
    - 同对象内两个键字段集合完全相同 → 重复声明；
    - conflict_key 的每个字段必须存在（存量 30+ 声明一次性受检）。

    返回 (violations, scanned)。
    """
    violations = []
    scanned = 0
    for label, raw in _iter_raw_docs(docs):
        if not isinstance(raw, dict) or raw.get("_error"):
            continue
        fields = raw.get("fields") or []
        field_map = {
            f.get("id"): f for f in fields
            if isinstance(f, dict) and f.get("id")
        }
        scanned += 1

        declared_sets = {}
        seen_ids = set()
        primary_count = 0
        keys = raw.get("alternative_keys")

        if keys is not None and not isinstance(keys, list):
            violations.append((label, "alternative_keys", "必须是列表"))
            keys = []
        for index, item in enumerate(keys or []):
            where = "alternative_keys[%d]" % index
            if not isinstance(item, dict):
                violations.append((label, where, "必须是映射"))
                continue
            key_id = str(item.get("id") or "").strip()
            if not key_id:
                violations.append((label, where, "缺少 id"))
                continue
            where = "alternative_keys.%s" % key_id
            if key_id in seen_ids:
                violations.append((label, where, "id 重复"))
            seen_ids.add(key_id)

            key_fields = item.get("fields")
            if not isinstance(key_fields, list) or not key_fields:
                violations.append((label, where, "fields 必须是非空列表"))
                continue
            field_ok = True
            for field_id in key_fields:
                if not isinstance(field_id, str) or field_id not in field_map:
                    violations.append((label, where, "字段不存在: %r" % (field_id,)))
                    field_ok = False
                    continue
                field = field_map[field_id]
                semantics = field.get("semantics") or {}
                if field.get("storage") == "virtual" or (
                        isinstance(semantics, dict) and semantics.get("virtual")):
                    violations.append((label, where, "字段 %s 是 virtual" % field_id))
                    field_ok = False
            if not field_ok:
                continue

            field_set = frozenset(key_fields)
            if field_set in declared_sets:
                violations.append(
                    (label, where, "与 %s 字段集合完全相同" % declared_sets[field_set]))
            else:
                declared_sets[field_set] = where

            if item.get("primary") is True:
                primary_count += 1
                if primary_count > 1:
                    violations.append((label, where, "primary 替代键最多 1 个"))
                if item.get("unique") is False:
                    violations.append((label, where, "primary 必须 unique"))

        import_export = raw.get("import_export")
        conflict_key = import_export.get("conflict_key") if isinstance(import_export, dict) else None
        if isinstance(conflict_key, str) and conflict_key.strip():
            parts = [p.strip() for p in conflict_key.replace("，", ",").split(",") if p.strip()]
            for field_id in parts:
                if field_id not in field_map:
                    violations.append(
                        (label, "import_export.conflict_key", "字段不存在: %s" % field_id))

    return violations, scanned


# [2026-11-29 §13 T5] 取号声明单源：同一对象两处声明不得重复键。
NUMBERING_DECL_KEYS = frozenset({
    "enabled", "code", "name", "pattern", "no_field", "date_field",
    "type_table", "scope_bo", "scope_fields", "fallback_sequence_code",
})
#: 存量双写豁免（只减不增）：迁移到 document.numbering 后须同步缩小。
#: 值为该文件当前允许的重叠键；新增重叠键仍会报错。
NUMBERING_OVERLAP_BASELINE = {}


#: [B13 2026-12-15] 有号不取号豁免注册表：number_field 非空但自定义/外部/引擎来号，
#: 不经 DocumentNumberService 门面（与 CUSTOM_NUMBERING_REGISTRY 对齐 + process_instance）。
NUMBERING_CUSTOM_OBJECTS = frozenset({
    "delivery", "process_instance", "signature_request",
    "supplier_response", "task_group", "transport_appointment",
})


def lint_numbering(docs=None):
    """取号声明单源 lint（§11.1 / §13 T5）。

    - `document.numbering` 仅在 `document.number_field` 非空时被解析，
      否则声明静默失效 → 报错。
    - 顶层 `numbering:` 与 `document.numbering` 不得重复声明同一键；
      存量双写在 `NUMBERING_OVERLAP_BASELINE` 内豁免，新增重叠键仍报错。
    """
    violations = []
    scanned = 0
    for label, raw in _iter_raw_docs(docs):
        if not isinstance(raw, dict) or raw.get("_error"):
            continue
        document = raw.get("document")
        if not isinstance(document, dict):
            document = {}
        top = raw.get("numbering")
        nested = document.get("numbering")
        has_top = isinstance(top, dict) and bool(top)
        has_nested = isinstance(nested, dict) and bool(nested)
        obj_id = str(raw.get("id") or "").strip()
        # [B13 2026-12-15] 有号必取号：document.number_field 非空时必须同时声明
        # document.numbering，或在显式非门面取号注册表内（自定义/外部来号豁免）。
        if document.get("number_field") and not has_nested \
                and obj_id not in NUMBERING_CUSTOM_OBJECTS:
            violations.append(
                (label, "document.numbering",
                 "document.number_field 非空但未声明 document.numbering，"
                 "且不在 NUMBERING_CUSTOM_OBJECTS 豁免注册表"))
        if not has_top and not has_nested:
            continue
        scanned += 1
        if has_nested and not document.get("number_field"):
            violations.append(
                (label, "document.numbering",
                 "document.number_field 为空时该声明不会被解析，请改用顶层 numbering"))
        if has_top and has_nested:
            overlap = NUMBERING_DECL_KEYS & set(top) & set(nested)
            allowed = NUMBERING_OVERLAP_BASELINE.get(label, set())
            new_overlap = sorted(overlap - allowed)
            if new_overlap:
                violations.append(
                    (label, "document.numbering",
                     "与顶层 numbering 重复声明: %s" % ", ".join(new_overlap)))
    return violations, scanned


# [MDM 2026-11-22] 主数据声明闭集
_MASTER_COMPOSE_TOKENS = frozenset({
    "source", "most_recent", "most_frequent", "tiebreaker_keep_local",
})
_MASTER_ON_CONFLICT = frozenset({"reject", "accept_with_flag", "manual"})


def lint_master_data(docs=None):
    """主数据声明 lint（mastered_by / alternative_keys 与 indexes 一致性）。

    - mastered_by：字段存在、非 virtual、标注 ``semantics.cde: true``；
      compose 非空且 token 闭集；``source="*"`` 时 compose 不得以 source 开头；
      on_conflict 闭集；同字段不得重复声明。
    - alternative_keys 与 indexes：唯一性声明不得与物理索引互相矛盾；
      indexes 内不得出现重复的唯一字段组。
    - 唯一替代键没有对应物理索引**不算错误**——schema_generator 会按声明建索引；
      此处只拦截「声明与索引打架」。

    返回 (violations, scanned)。
    """
    violations = []
    scanned = 0
    for label, raw in _iter_raw_docs(docs):
        if not isinstance(raw, dict) or raw.get("_error"):
            continue
        declared = raw.get("mastered_by")
        indexes = raw.get("indexes")
        if declared is None and indexes is None:
            continue
        scanned += 1
        fields = raw.get("fields") or []
        field_map = {
            f.get("id"): f for f in fields
            if isinstance(f, dict) and f.get("id")
        }

        # --- mastered_by ---
        if declared is not None and not isinstance(declared, list):
            violations.append((label, "mastered_by", "必须是列表"))
            declared = []
        seen_fields = set()
        for index, item in enumerate(declared or []):
            where = "mastered_by[%d]" % index
            if not isinstance(item, dict):
                violations.append((label, where, "必须是映射"))
                continue
            field_id = str(item.get("field") or "").strip()
            if not field_id:
                violations.append((label, where, "缺少 field"))
                continue
            where = "mastered_by.%s" % field_id
            if field_id in seen_fields:
                violations.append((label, where, "字段重复声明"))
            seen_fields.add(field_id)

            field = field_map.get(field_id)
            if field is None:
                violations.append((label, where, "字段不存在: %r" % (field_id,)))
                continue
            semantics = field.get("semantics") or {}
            if field.get("storage") == "virtual" or (
                    isinstance(semantics, dict) and semantics.get("virtual")):
                violations.append((label, where, "字段是 virtual，不能声明主控"))
            if not (isinstance(semantics, dict) and semantics.get("cde")):
                violations.append((label, where, "字段必须标注 semantics.cde: true"))

            source = item.get("source")
            if not isinstance(source, str) or not source.strip():
                violations.append((label, where, "缺少 source"))

            compose = item.get("compose")
            if not isinstance(compose, list) or not compose:
                violations.append(
                    (label, where, "compose 必须是非空列表（禁止隐式合并）"))
                compose = []
            if len(set(compose)) != len(compose):
                violations.append((label, where, "compose 存在重复 token"))
            for token in compose:
                if token not in _MASTER_COMPOSE_TOKENS:
                    violations.append(
                        (label, where, "未知 compose token: %r" % (token,)))
            if source == "*" and compose and compose[0] == "source":
                violations.append(
                    (label, where, "source='*' 时 compose 不得以 source 开头"))

            on_conflict = item.get("on_conflict")
            if on_conflict not in _MASTER_ON_CONFLICT:
                violations.append(
                    (label, where, "on_conflict 必须是 %s 之一"
                     % "/".join(sorted(_MASTER_ON_CONFLICT))))

        # --- alternative_keys vs indexes ---
        index_rows = []
        if isinstance(indexes, list):
            for idx, row in enumerate(indexes):
                if not isinstance(row, dict):
                    continue
                cols = row.get("fields")
                if not isinstance(cols, list) or not cols:
                    continue
                index_rows.append((tuple(cols), bool(row.get("unique")), idx))
        unique_tuples = {cols for cols, is_unique, _ in index_rows if is_unique}
        all_tuples = {cols: is_unique for cols, is_unique, _ in index_rows}

        seen_unique = set()
        for cols, is_unique, idx in index_rows:
            if not is_unique:
                continue
            if cols in seen_unique:
                violations.append(
                    (label, "indexes[%d]" % idx,
                     "重复的唯一索引字段组: %s" % ",".join(cols)))
            seen_unique.add(cols)

        keys = raw.get("alternative_keys")
        if isinstance(keys, list):
            for index, item in enumerate(keys):
                if not isinstance(item, dict):
                    continue
                key_fields = item.get("fields")
                if not isinstance(key_fields, list) or not key_fields:
                    continue
                key_id = str(item.get("id") or "alternative_keys[%d]" % index)
                cols = tuple(key_fields)
                declared_unique = item.get("unique", True)
                if declared_unique and cols in all_tuples and not all_tuples[cols]:
                    violations.append(
                        (label, "alternative_keys.%s" % key_id,
                         "声明 unique=true，但同字段组索引非唯一"))
                if (not declared_unique) and cols in unique_tuples:
                    violations.append(
                        (label, "alternative_keys.%s" % key_id,
                         "声明 unique=false，但存在唯一索引"))

    # [EM-P0 2026-12-18] 主数据治理画像与 MDM 首批声明（L1–L11）
    from meta.core.masterdata_registry import (
        MasterDataScopeError, load_scope_config, validate_registry,
    )
    labelled = [
        (label, raw) for label, raw in _iter_raw_docs(docs)
        if isinstance(raw, dict) and not raw.get("_error")
    ]
    try:
        scope = load_scope_config()
    except MasterDataScopeError as exc:
        violations.append(("masterdata_scope.yaml", "config",
                           "L10: %s" % exc))
    else:
        registry_docs = [
            (label, raw) for label, raw in labelled
            if raw.get("master_data_profile") is not None
            or raw.get("mastered_by") is not None
            or raw.get("tenancy") == "exempt"
            or raw.get("skip_generic_api")
            or raw.get("id") in set(scope.get("required_first_batch") or [])
        ]
        scanned += len(registry_docs)
        violations.extend(validate_registry(registry_docs, rules=None, scope=scope))
    return violations, scanned


def lint_field_sets(docs=None):
    """FieldSet 声明 lint（field_sets）。

    - field_sets 段结构、id 唯一、fields 非空且字段存在、非 virtual；
    - 未声明 field_sets 的对象不参与（零影响）。

    返回 (violations, scanned)。
    """
    violations = []
    scanned = 0
    for label, raw in _iter_raw_docs(docs):
        if not isinstance(raw, dict) or raw.get("_error"):
            continue
        fields = raw.get("fields") or []
        field_map = {
            f.get("id"): f for f in fields
            if isinstance(f, dict) and f.get("id")
        }
        scanned += 1

        sets = raw.get("field_sets")
        if sets is None:
            continue
        if not isinstance(sets, list):
            violations.append((label, "field_sets", "必须是列表"))
            continue

        seen_ids = set()
        for index, item in enumerate(sets):
            where = "field_sets[%d]" % index
            if not isinstance(item, dict):
                violations.append((label, where, "必须是映射"))
                continue
            set_id = str(item.get("id") or "").strip()
            if not set_id:
                violations.append((label, where, "缺少 id"))
                continue
            where = "field_sets.%s" % set_id
            if set_id in seen_ids:
                violations.append((label, where, "id 重复"))
            seen_ids.add(set_id)

            set_fields = item.get("fields")
            if not isinstance(set_fields, list) or not set_fields:
                violations.append((label, where, "fields 必须是非空列表"))
                continue
            for field_id in set_fields:
                if not isinstance(field_id, str) or field_id not in field_map:
                    violations.append((label, where, "字段不存在: %r" % (field_id,)))
                    continue
                field = field_map[field_id]
                semantics = field.get("semantics") or {}
                if field.get("storage") == "virtual" or (
                        isinstance(semantics, dict) and semantics.get("virtual")):
                    violations.append((label, where, "字段 %s 是 virtual" % field_id))

    return violations, scanned


PRINT_HEADER_FIELD_SET = "print_header"


def lint_field_set_print_warnings(docs=None):
    """打印字段集 warning：声明 print_header 的对象，单号字段应落在集合内。

    依据 spec-print-fieldset-2026-11-20 D1：缺单号只告警，不阻断发布。
    单号字段取 ``numbering.no_field``（兼容 ``number_field``）。
    返回 (warnings, scanned)；warning 不参与 exit code。
    """
    warnings = []
    scanned = 0
    for label, raw in _iter_raw_docs(docs):
        if not isinstance(raw, dict) or raw.get("_error"):
            continue
        sets = raw.get("field_sets")
        if not isinstance(sets, list):
            continue
        header = None
        for item in sets:
            if isinstance(item, dict) and str(item.get("id") or "") == PRINT_HEADER_FIELD_SET:
                header = item
                break
        if header is None:
            continue
        scanned += 1
        numbering = raw.get("numbering") or {}
        if not isinstance(numbering, dict):
            continue
        number_field = str(numbering.get("no_field")
                           or numbering.get("number_field") or "").strip()
        if not number_field:
            continue
        header_fields = header.get("fields") or []
        if number_field not in header_fields:
            warnings.append(
                (label, "field_sets.%s" % PRINT_HEADER_FIELD_SET,
                 "单号字段 %s 不在集合内（仅告警，不阻断发布）" % number_field))
    return warnings, scanned


def lint_rule_triggers(docs=None):
    """[B13 2026-12-15] validation 规则必须显式声明 triggers 且取值合法（禁旧键 trigger）。"""
    from meta.core.yaml_loader import RULE_TRIGGER_MAP
    valid = {str(k).lower() for k in RULE_TRIGGER_MAP}
    violations = []
    scanned = 0
    for label, raw in _iter_raw_docs(docs):
        if not isinstance(raw, dict) or raw.get("_error"):
            continue
        obj_id = str(raw.get("id") or label)
        for idx, rule in enumerate(raw.get("rules") or []):
            if not isinstance(rule, dict):
                continue
            rule_type = str(rule.get("type") or rule.get("rule_type") or "validation").lower()
            if rule_type != "validation":
                continue
            rid = str(rule.get("id") or "#%d" % idx)
            scanned += 1
            if "trigger" in rule and "triggers" not in rule:
                violations.append(
                    ("%s.%s" % (obj_id, rid), "trigger",
                     "旧键 trigger 已被忽略，须显式声明 triggers"))
            if "triggers" not in rule:
                violations.append(
                    ("%s.%s" % (obj_id, rid), "triggers",
                     "validation 规则必须显式声明 triggers"))
                continue
            tokens = rule.get("triggers")
            if not isinstance(tokens, list) or not tokens:
                violations.append(
                    ("%s.%s" % (obj_id, rid), "triggers",
                     "triggers 必须是非空列表"))
                continue
            for token in tokens:
                if str(token).lower() not in valid:
                    violations.append(
                        ("%s.%s" % (obj_id, rid), "triggers",
                         "非法 trigger %r，允许：%s"
                         % (token, "/".join(sorted(valid)))))
    return violations, scanned


def lint_rule_ids(docs=None):
    """[B17 2026-12-16] 运行时规则 ID lint（委托 meta.core.rule_ids 实现）。"""
    from meta.core.rule_ids import lint_rule_ids as _impl
    return _impl(docs)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--relations", action="store_true",
                        help="R-MM-01 关联语义 lint")
    parser.add_argument("--actions", action="store_true",
                        help="R-MM-02 动作声明结构 lint")
    parser.add_argument("--permissions", action="store_true",
                        help="R-MM-04 关系感知授权声明 lint")
    parser.add_argument("--doc-flow", action="store_true",
                        help="R-MM-05 正/逆/调整同构声明 lint")
    parser.add_argument("--field-policies", action="store_true",
                        help="R-MM-03 字段策略声明 + 派生状态字段矩阵 lint")
    parser.add_argument("--capabilities", action="store_true",
                        help="R24/R28 能力维度单层承运 lint")
    parser.add_argument("--ui-config", action="store_true",
                        help="R-UI-01..08 ui_view_config / variants / 条件文法 lint")
    parser.add_argument("--keys", action="store_true",
                        help="身份键声明 lint（alternative_keys / conflict_key）")
    parser.add_argument("--field-sets", action="store_true",
                        help="FieldSet 声明 lint（field_sets 引用/非 virtual/id 唯一）")
    parser.add_argument("--master-data", action="store_true",
                        help="主数据声明 lint（mastered_by / alternative_keys 与 indexes 一致性）")
    parser.add_argument("--numbering", action="store_true",
                        help="取号声明单源 lint（顶层与 document.numbering 重叠键）")
    parser.add_argument("--rule-ids", action="store_true",
                        help="B17 规则 ID 入 YAML lint（格式/唯一性/previous_ids/action_ref/快照）")
    parser.add_argument("--org-domain", action="store_true",
                        help="组织域策略/枚举/schema 引用门禁（OD-P0）")
    parser.add_argument("--guard-containers", action="store_true",
                        help="守卫两容器并存报告（WARN，不阻断；guards vs validation_guards）")
    parser.add_argument("--all", action="store_true",
                        help="全部已实现 lint（relations + actions + permissions + "
                             "doc-flow + field-policies + capabilities + ui-config + "
                             "keys + field-sets + master-data + numbering + rule-ids + "
                             "org-domain + guard-containers）")
    args = parser.parse_args()

    # 无参数时默认执行全部已实现项，便于直接 `python meta/tools/lint_metamodel.py`
    run_all = args.all or not (
        args.relations or args.actions or args.permissions or args.doc_flow
        or args.field_policies or args.capabilities or args.ui_config or args.keys
        or args.field_sets or args.master_data or args.numbering or args.rule_ids
        or args.org_domain or args.guard_containers
    )

    failed = False

    if run_all or args.org_domain:
        from meta.tools.org_domain import run_check as _org_domain_check
        problems = _org_domain_check()
        for problem in problems:
            print("[org-domain] %s" % problem)
        print("[org-domain] %d problem(s)" % len(problems))
        failed = failed or bool(problems)

    if run_all or args.relations:
        violations, scanned = lint_relations()
        for file_label, field, reason in violations:
            print("[relations] %s :: %s — %s" % (file_label, field, reason))
        print("[relations] %d schema(s) scanned, %d violation(s)"
              % (scanned, len(violations)))
        failed = failed or bool(violations)

    if run_all or args.actions:
        actions = _load_standard_actions()
        violations = lint_actions(actions, _seed_role_codes(), _registered_events())
        for action_id, field, reason in violations:
            print("[actions] %s :: %s — %s" % (action_id, field, reason))
        print("[actions] %d action(s) scanned, %d violation(s), 声明-实现签名差异: 0"
              % (len(actions), len(violations)))
        trigger_violations, trigger_scanned = lint_rule_triggers()
        for rule_id, field, reason in trigger_violations:
            print("[rule-triggers] %s :: %s — %s" % (rule_id, field, reason))
        print("[rule-triggers] %d validation rule(s) scanned, %d violation(s)"
              % (trigger_scanned, len(trigger_violations)))
        failed = failed or bool(violations) or bool(trigger_violations)

    if run_all or args.permissions:
        declarations = _load_authorization_declarations()
        violations = lint_permissions(declarations, _declared_relation_rule_codes())
        for file_label, field, reason in violations:
            print("[permissions] %s :: %s — %s" % (file_label, field, reason))
        print("[permissions] %d authorization block(s) scanned, %d violation(s)"
              % (len(declarations), len(violations)))
        failed = failed or bool(violations)

    if run_all or args.doc_flow:
        violations, scanned, _fact, declared = lint_doc_flow()
        for file_label, field, reason in violations:
            print("[doc-flow] %s :: %s — %s" % (file_label, field, reason))
        print("[doc-flow] %d document schema(s) scanned, %d reversal "
              "declaration(s), %d violation(s)"
              % (scanned, len(declared), len(violations)))
        failed = failed or bool(violations)

    if run_all or args.field_policies:
        violations, scanned, report = lint_field_policies(_seed_role_codes())
        for file_label, field, reason in violations:
            print("[field-policies] %s :: %s — %s" % (file_label, field, reason))
        print("[field-policies] %d 对象已声明，%d violation(s)；事实单据覆盖 %d/%d，"
              "未覆盖清单: %s"
              % (scanned, len(violations), report["covered"], report["total"],
                 ", ".join(report["uncovered"]) or "无"))
        failed = failed or bool(violations)

    if run_all or args.capabilities:
        violations, scanned, capability_report = lint_capabilities()
        for file_label, field, reason in violations:
            print("[capabilities] %s :: %s — %s" % (file_label, field, reason))
        print("[capabilities] %d schema(s) scanned, %d violation(s)；单层承运键：%s"
              % (scanned, len(violations),
                 "/".join(capability_report["l1_only_field_keys"])))
        failed = failed or bool(violations)

    if run_all or args.ui_config:
        violations, scanned = lint_ui_config()
        for file_label, field, reason in violations:
            print("[ui-config] %s :: %s — %s" % (file_label, field, reason))
        print("[ui-config] %d ui_view_config(s) scanned, %d violation(s)"
              % (scanned, len(violations)))
        failed = failed or bool(violations)

    if run_all or args.keys:
        violations, scanned = lint_business_keys()
        for file_label, where, reason in violations:
            print("[keys] %s :: %s — %s" % (file_label, where, reason))
        print("[keys] %d schema(s) scanned, %d violation(s)"
              % (scanned, len(violations)))
        failed = failed or bool(violations)

    if run_all or args.master_data:
        violations, scanned = lint_master_data()
        for file_label, where, reason in violations:
            print("[master-data] %s :: %s — %s" % (file_label, where, reason))
        print("[master-data] %d schema(s) scanned, %d violation(s)"
              % (scanned, len(violations)))
        failed = failed or bool(violations)

    if run_all or args.numbering:
        violations, scanned = lint_numbering()
        for file_label, where, reason in violations:
            print("[numbering] %s :: %s — %s" % (file_label, where, reason))
        print("[numbering] %d schema(s) scanned, %d violation(s)"
              % (scanned, len(violations)))
        failed = failed or bool(violations)

    if run_all or args.field_sets:
        violations, scanned = lint_field_sets()
        for file_label, where, reason in violations:
            print("[field-sets] %s :: %s — %s" % (file_label, where, reason))
        print("[field-sets] %d schema(s) scanned, %d violation(s)"
              % (scanned, len(violations)))
        failed = failed or bool(violations)

        warnings, print_scanned = lint_field_set_print_warnings()
        for file_label, where, reason in warnings:
            print("[field-sets-print] %s :: %s — %s"
                  % (file_label, where, reason))
        print("[field-sets-print] %d print_header set(s) scanned, %d warning(s)"
              % (print_scanned, len(warnings)))

    if run_all or args.rule_ids:
        violations, scanned = lint_rule_ids()
        for file_label, where, reason in violations:
            print("[rule-ids] %s :: %s — %s" % (file_label, where, reason))
        print("[rule-ids] %d rule id(s) scanned, %d violation(s)"
              % (scanned, len(violations)))
        failed = failed or bool(violations)

    if run_all or args.guard_containers:
        warnings, gscanned = lint_guard_containers()
        for file_label, where, reason in warnings:
            print("[guard-containers] WARN %s :: %s — %s"
                  % (file_label, where, reason))
        print("[guard-containers] %d schema(s) scanned, %d warning(s)"
              % (gscanned, len(warnings)))

    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())