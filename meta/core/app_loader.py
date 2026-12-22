# -*- coding: utf-8 -*-
"""
[多产品平台] 应用包加载器（PoC 1）

职责:
- 解析 apps/<app_id>/app.yaml 描述符 → AppManifest
- 校验必填字段、命名规范、路径存在性
- 扫描 apps/ 根目录, 发现所有应用包

设计约束:
- 本模块只做"解析 + 校验", 不做 Flask 注册 / DB 写入
  (注册与写入由 ApplicationBuilder.with_app() 承担, 见 roadmap §6.4)
- 不依赖任何平台重模块, 保证可独立单测、启动期快速失败

对应方案: docs/platform/MULTI_PRODUCT_PLATFORM_ROADMAP.md
  - §6.2  app.yaml 描述符规范
  - §6.5.1 F2  应用库路径
"""
from __future__ import annotations

import ast
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

import yaml
from meta.core.yaml_compat import safe_load as _yaml_safe_load

# 应用 ID 规范: 小写字母开头, 仅含小写字母/数字/下划线
# 该 ID 会同时用作: 目录名 / 路由前缀 / DB 文件名 / 权限命名空间前缀
APP_ID_PATTERN = re.compile(r"^[a-z][a-z0-9_]{1,39}$")

# 应用表前缀规范 (roadmap §6.2.2 / G2):
# 小写字母开头, 仅含小写字母/数字/下划线, 不以下划线结尾、无连续下划线
TABLE_PREFIX_PATTERN = re.compile(r"^[a-z][a-z0-9]*(?:_[a-z0-9]+)*$")
TABLE_PREFIX_MAX_LEN = 32

# 产品绑定模式 (roadmap §6.2)
PRODUCT_BINDING_MODES = ("fixed", "multi")

# 应用包内约定的子目录
SUBDIR_SCHEMAS = "schemas"
SUBDIR_BLUEPRINTS = "blueprints"
SUBDIR_COMPONENTS = "components"
SUBDIR_MIGRATIONS = "migrations"

MANIFEST_FILENAME = "app.yaml"

#: 事件触发点（roadmap §6.14.3）；与平台 action 常量的对应关系见
#: `meta/core/event_outbox.py` 的 ACTION_TO_TRIGGER
EVENT_TRIGGERS = ("after_create", "after_update", "after_delete")

# 外部执行系统的四项契约取值（roadmap §6.2.5 (3)）。设计稿：本模块只做
# 「声明 → 解析 → 校验」，不产生任何运行时行为（无外部系统注册表、无连接）。
# 单一事实：transport / direction 的取值**必须**与 `integration_connection`
# schema（运行期唯一事实）完全一致 —— 由 test_app_loader 的一致性测试守护，
# 改任一侧而不同步另一侧会直接失败。
EXTERNAL_SYSTEM_TRANSPORTS = ("rest", "webhook", "file", "b2b", "mqtt", "opcua")
EXTERNAL_SYSTEM_FORMATS = ("json", "xml", "csv", "idoc")
EXTERNAL_SYSTEM_DIRECTIONS = ("inbound", "outbound", "both")
EXTERNAL_SYSTEM_MASTER_DATA_OWNERS = ("internal", "external", "shared")
#: 库存真相归属与主数据归属**共用同一词汇**（别名，不写第二份字面量）
EXTERNAL_SYSTEM_INVENTORY_TRUTH_OWNERS = EXTERNAL_SYSTEM_MASTER_DATA_OWNERS
#: 断连降级：continue=继续生产 / queue=本地排队待恢复 / block=阻断业务。
#: queue 的落地必须复用消息中心既有重试 / DLQ，不新建队列。
#: queue_with_reconciliation 与 reconciliation 段**成对出现**（双向校验）。
EXTERNAL_SYSTEM_DEGRADATIONS = (
    "continue", "queue", "queue_with_reconciliation", "block",
)
#: 对账口径。direction / source_of_truth **不在此声明** —— 分别继承本声明的
#: `direction` 与 `inventory_truth_owner`，避免同一事实两处可写。
EXTERNAL_SYSTEM_RECON_FREQUENCIES = ("realtime", "hourly", "shift", "daily")
EXTERNAL_SYSTEM_RECON_CARRIERS = ("report", "api", "file")


class AppManifestError(ValueError):
    """app.yaml 缺失、格式错误或校验失败。启动期快速失败用。"""


@dataclass
class ProductBinding:
    """应用与 platform.db 中 product 记录的绑定关系。

    mode='fixed': 应用与 product 1:1, 需 product_code
    mode='multi': 应用服务多条产品线, product 由客户自建
    """

    mode: str
    product_code: str = ""


@dataclass
class EventPublishDecl:
    """发布声明（roadmap §6.14.3）。

    ```yaml
    events:
      publish:
        - name: outbound_completed
          entity: outbound_order      # 本应用的 BO id
          trigger: after_update
          condition: "status == 'shipped'"   # 可选
          payload: [order_no, quantity]      # 只带必要字段
          state_field: is_active             # 可选：仅 bo.status_changed 使用
    ```
    """

    name: str
    entity: str
    trigger: str
    condition: str = ""
    payload: List[str] = field(default_factory=list)
    # [Spec 2026-10-29] 保留事件 bo.status_changed 的状态字段；空=由元模型推导/回落 status
    state_field: str = ""


@dataclass
class EventSubscribeDecl:
    """订阅声明（roadmap §6.14.3）。

    ```yaml
    events:
      subscribe:
        - name: outbound_completed
          from: warehouse                    # 来源应用（启动期校验必须存在发布方）
          handler: blueprints/handlers/on_outbound_completed.py
          idempotency_key: "order_no"        # 去重依据（at-least-once，硬要求）
    ```
    """

    name: str
    source_app: str
    handler: str
    idempotency_key: str


@dataclass
class DocFlowRuleDecl:
    """单据流派生规则声明（DOC_FLOW Phase 1，spec 2026-09-29 §5.3）。

    ```yaml
    doc_flow:
      enabled: true
      rules:
        - rule_id: demo-sales-to-delivery-v1
          source_bo: demo_sales_order
          target_bo: demo_delivery
    ```

    Phase 1 边界：source_bo / target_bo 必须是**本应用声明的 BO**（同库才能
    同事务派生，F5 铁律）——该约束在启动期 `_prepare_doc_flow` 校验。

    Phase 2 增补（spec 2026-09-29-doc-flow-phase2-spec.md §4.1/§5）：
    - `field_map`：字段映射表 `{"源字段": "目标字段"}`（改名映射）
    - `split_key`：分单键字段名数组；空 = 每行自成一组（1 源行 = 1 目标单）
    - `target_line_bo`：明细行 BO ID；空 = 单表模式（Phase 1 行为）
    - `head_fk_field`：明细行指向单头的外键字段；空 = 走约定解析
    - `target_qty_field`：目标行数量字段名；空 = 自动解析 quantity → qty
    - `copied_fields`：显式声明的同名字段直拷白名单（如 description）；
      未声明的非引用字段（除 created_at/updated_at）不再隐式拷贝
    """

    rule_id: str
    source_bo: str
    target_bo: str
    source_qty_field: str = "quantity"   # Σ 校验读源行数量的字段名
    target_qty_field: str = ""           # 目标行数量字段；空 = 自动解析
    pool: str = "default"                # 消耗池（§6.5，Phase 1 单池够用）
    check_hook: str = ""                 # [L25 S5] 前置校验 hook ID（空 = 不启用）
    map_hook: str = ""                   # [L25 S5] 映射后 hook ID（空 = 默认映射）
    create_hook: str = ""                # [L25 S5] 目标创建后补丁 hook ID（空 = 不启用）
    field_map: Dict[str, str] = field(default_factory=dict)   # 源字段 → 目标字段
    copied_fields: List[str] = field(default_factory=list)    # 显式直拷白名单
    #: [M4 2026-11-16] 规则级前置判定表达式（空 = 恒成立）
    condition: str = ""
    #: [M4 2026-11-16] 字段转换表达式 {目标字段: 表达式}
    transform: Dict[str, str] = field(default_factory=dict)
    #: [M4 2026-11-16] 码表转换 {目标字段: lookup_code}
    lookup_ref: Dict[str, str] = field(default_factory=dict)
    split_key: List[str] = field(default_factory=list)        # 分单键字段名
    target_line_bo: str = ""             # 明细行 BO；空 = 单表模式
    head_fk_field: str = ""              # 明细行→单头 外键字段（显式声明优先）
    # [CD-3 2026-12-19] 方向 / 类型约束 / 合并（租户覆盖经 doc_conversion_contract）
    direction: str = "push"              # push=下推 / pull=拉单
    source_doc_type: str = ""            # 源单据类型约束（type_definitions.code）
    target_doc_type: str = ""            # 目标单据类型约束
    source_line_type: str = ""           # 源行类型约束
    target_line_type: str = ""           # 目标行类型约束
    merge_key: List[str] = field(default_factory=list)        # 合并匹配键字段名
    merge_strategy: str = "sum"          # 合并数量聚合策略

    def to_store_dict(self) -> Dict[str, Any]:
        """转成 doc_flow_rule_store.upsert_rules 需要的字典。"""
        return {
            "rule_id": self.rule_id,
            "source_bo": self.source_bo,
            "target_bo": self.target_bo,
            "source_qty_field": self.source_qty_field,
            "target_qty_field": self.target_qty_field,
            "pool": self.pool,
            "direction": self.direction,
            "source_doc_type": self.source_doc_type,
            "target_doc_type": self.target_doc_type,
            "source_line_type": self.source_line_type,
            "target_line_type": self.target_line_type,
            "check_hook": self.check_hook,
            "map_hook": self.map_hook,
            "create_hook": self.create_hook,
            "field_map": dict(self.field_map),
            "copied_fields": list(self.copied_fields),
            "condition": self.condition,
            "transform": dict(self.transform),
            "lookup_ref": dict(self.lookup_ref),
            "split_key": list(self.split_key),
            "merge_key": list(self.merge_key),
            "merge_strategy": self.merge_strategy,
            "target_line_bo": self.target_line_bo,
            "head_fk_field": self.head_fk_field,
        }


@dataclass
class RequiresDecl:
    """应用声明的外部依赖（S6 / G5 安装期校验，roadmap §五 S6）。

    未声明 = 旧行为（零影响）。只声明应用**无法自带**的依赖（他应用的 BO /
    规则 / 列版本）；自有 schema 的 BO 无需声明（校验时自动并入）。
    """

    bo: List[str] = field(default_factory=list)
    rules: List[str] = field(default_factory=list)
    column_version: str = ""   # 预留：schema hash 机制未落地，本版仅登记不校验


@dataclass
class ReconciliationDecl:
    """断连期间的跨系统对账口径（roadmap §6.2.5 (3)，设计稿：仅解析与校验）。

    只在 `degradation: queue_with_reconciliation` 时出现，二者**成对声明**
    （缺一或多一都在启动期失败）——避免声明悬空、也避免"排队但对账口径未定"。

    事实边界（单一事实）：
      - 对账 `direction` 与 真相归属 `source_of_truth` **不在此声明**，分别继承
        本声明的 `direction` 与 `inventory_truth_owner`；写死在这里会形成第二份
        可写的同一事实，故解析期显式拒绝这两个键。
      - `carrier` 只表达「靠什么载体对账」，具体载体配置归运行期连接。

    ```yaml
    reconciliation:
      frequency: hourly    # realtime / hourly / shift / daily
      carrier: report      # report / api / file
    ```
    """

    frequency: str
    carrier: str


@dataclass
class ExternalSystemDecl:
    """外部执行系统声明（roadmap §6.2.5 (3)，设计稿：仅解析与校验）。

    用途：某项能力由外部系统执行时**不新建并列 app**，而是在这里声明「由谁执行」
    与集成契约（传输 / 主数据归属 / 库存真相 / 幂等 / 断连降级）。

    事实边界（单一事实）：
      - `code`：本声明是**需求事实**；`external_systems` 注册表（tenant-model
        spec §3.7.8，尚未实现）是**运行事实**。注册表落地后只做「安装期以声明
        单向同步」，禁止在 UI 侧改 code 反写。
      - `transport` / `direction`：取值与 `integration_connection` schema 同值，
        运行期以连接行为唯一事实（声明只表达意图）。
      - `external_key_field`：声明的是**外部业务键字段名**，不是幂等机制本身；
        跨系统唯一性由 `external_identifiers` 的唯一索引保证。
      - `inventory_truth_owner`：**解析期已物化**（缺省 = `master_data_owner`），
        下游不再自行推导；与主数据归属共用同一词汇。
      - `reconciliation`：仅在 `degradation: queue_with_reconciliation` 时存在，
        其 direction / source_of_truth 由本声明继承，不重复可写。
      - `capability`：能力注册表尚不存在，当前仅记录不校验（拼错不会失败）。

    ```yaml
    external_systems:
      - code: erp_sap
        capability: production_order   # 空 = 整个应用（非能力级）
        transport: file                # rest / webhook / file / b2b
        format: idoc                   # json / xml / csv / idoc
        direction: both
        master_data_owner: external
        inventory_truth_owner: external   # 可选，缺省继承 master_data_owner
        external_key_field: order_no
        degradation: queue_with_reconciliation
        reconciliation:
          frequency: hourly            # realtime / hourly / shift / daily
          carrier: report              # report / api / file
    ```

    未声明 = 空列表 → 零影响（不校验、不注册、不改变现有行为）。
    """

    code: str
    transport: str
    format: str
    direction: str
    master_data_owner: str
    external_key_field: str
    degradation: str
    inventory_truth_owner: str
    capability: str = ""
    reconciliation: Optional[ReconciliationDecl] = None


@dataclass
class AppManifest:
    """app.yaml 的解析结果（不可变视图）。"""

    app_id: str
    name: str
    version: str
    app_dir: Path
    description: str = ""
    vendor: str = ""
    platform_min_version: str = ""
    platform_max_version: str = ""
    schemas: List[str] = field(default_factory=list)
    blueprints: List[str] = field(default_factory=list)
    components: List[str] = field(default_factory=list)
    migrations_dir: str = ""
    menu_internal_root: str = ""
    menu_portal_mount: Dict[str, Any] = field(default_factory=dict)
    permission_namespace: str = ""
    # [G2] 应用物理表前缀（缺省 = app_id；目前仅声明与校验，不改写物理表名）
    table_prefix: str = ""
    product_binding: Optional[ProductBinding] = None
    database_file: str = ""
    allowed_platform_modules: List[str] = field(default_factory=list)
    events_publish: List[EventPublishDecl] = field(default_factory=list)
    events_subscribe: List[EventSubscribeDecl] = field(default_factory=list)
    # [DOC_FLOW Phase 1] 单据流派生资格化声明（spec 2026-09-29 §5.3）
    doc_flow_enabled: bool = False
    doc_flow_rules: List[DocFlowRuleDecl] = field(default_factory=list)
    # [S6 / G5] 外部依赖声明（未声明 = None → 零校验、零影响）
    requires: Optional[RequiresDecl] = None
    # [§6.2.5] 外部执行系统声明（未声明 = 空列表 → 零影响）
    external_systems: List[ExternalSystemDecl] = field(default_factory=list)

    @property
    def route_prefix(self) -> str:
        """应用 API 路由前缀（roadmap §6.7）。"""
        return f"/api/v1/apps/{self.app_id}"

    @property
    def frontend_prefix(self) -> str:
        """应用前端路由前缀（roadmap §6.7）。"""
        return f"/app/{self.app_id}"

    def schema_paths(self) -> List[Path]:
        """应用 schema 文件的绝对路径列表。"""
        return [self.app_dir / p for p in self.schemas]

    def blueprint_paths(self) -> List[Path]:
        """应用 blueprint 文件的绝对路径列表。"""
        return [self.app_dir / p for p in self.blueprints]


def get_apps_root() -> Path:
    """应用包根目录: <repo>/apps。"""
    return Path(__file__).resolve().parents[2] / "apps"


def _require_str(raw: Dict[str, Any], key: str, ctx: str) -> str:
    value = raw.get(key)
    if not isinstance(value, str) or not value.strip():
        raise AppManifestError(f"{ctx}: 缺少必填字段 '{key}'（需为非空字符串）")
    return value.strip()


def _optional_str(raw: Dict[str, Any], key: str, default: str = "") -> str:
    value = raw.get(key)
    return value.strip() if isinstance(value, str) else default


def _str_list(raw: Dict[str, Any], key: str) -> List[str]:
    value = raw.get(key)
    if value is None:
        return []
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise AppManifestError(f"字段 '{key}' 需为字符串列表")
    return [v.strip() for v in value]


def _parse_product_binding(raw: Dict[str, Any], app_id: str) -> Optional[ProductBinding]:
    """解析并校验 product_binding（roadmap §6.2 的三条不变量之一）。"""
    node = raw.get("product_binding")
    if node is None:
        return None
    if not isinstance(node, dict):
        raise AppManifestError("product_binding 需为对象")

    mode = _optional_str(node, "mode")
    if mode not in PRODUCT_BINDING_MODES:
        raise AppManifestError(
            f"product_binding.mode 必须为 {PRODUCT_BINDING_MODES} 之一, 实际为 '{mode}'"
        )

    product_code = _optional_str(node, "product_code")
    if mode == "fixed" and not product_code:
        raise AppManifestError(
            f"app '{app_id}': product_binding.mode='fixed' 时必须提供 product_code"
        )
    return ProductBinding(mode=mode, product_code=product_code)


def _parse_events(raw: Dict[str, Any]) -> tuple:
    """解析并校验 `events.publish` / `events.subscribe`（roadmap §6.14.3）。

    命名冲突（同一事件被同一应用既发布又订阅）属于配置错误，直接失败。

    Returns:
        (publish_decls, subscribe_decls)
    """
    node = raw.get("events")
    if node is None:
        return [], []
    if not isinstance(node, dict):
        raise AppManifestError("events 需为对象（含 publish / subscribe）")

    publishes: List[EventPublishDecl] = []
    for index, item in enumerate(_dict_list(node, "publish")):
        ctx = f"events.publish[{index}]"
        decl = EventPublishDecl(
            name=_require_str(item, "name", ctx),
            entity=_require_str(item, "entity", ctx),
            trigger=_require_str(item, "trigger", ctx),
            condition=_optional_str(item, "condition"),
            payload=_str_list(item, "payload"),
            state_field=_optional_str(item, "state_field"),
        )
        if decl.trigger not in EVENT_TRIGGERS:
            raise AppManifestError(
                f"{ctx}: trigger 必须为 {EVENT_TRIGGERS} 之一, 实际为 '{decl.trigger}'"
            )
        if not decl.payload:
            raise AppManifestError(
                f"{ctx}: payload 需声明至少一个字段（跨应用写只带必要字段, §6.14.3）"
            )
        publishes.append(decl)

    subscribes: List[EventSubscribeDecl] = []
    for index, item in enumerate(_dict_list(node, "subscribe")):
        ctx = f"events.subscribe[{index}]"
        subscribes.append(EventSubscribeDecl(
            name=_require_str(item, "name", ctx),
            source_app=_require_str(item, "from", ctx),
            handler=_require_str(item, "handler", ctx),
            idempotency_key=_require_str(item, "idempotency_key", ctx),
        ))

    duplicated = {p.name for p in publishes} & {s.name for s in subscribes}
    if duplicated:
        raise AppManifestError(
            f"同一应用不能既发布又订阅同一事件: {sorted(duplicated)}"
            "（跨应用事件是应用间机制, §6.14）"
        )
    return publishes, subscribes


def _parse_requires(raw: Dict[str, Any]) -> Optional[RequiresDecl]:
    """解析 `requires` 依赖声明段（S6 / G5）；未声明返回 None。

    Raises:
        AppManifestError: 结构非法
    """
    node = raw.get("requires")
    if node is None:
        return None
    if not isinstance(node, dict):
        raise AppManifestError("requires 需为对象（含 bo / rules / column_version）")
    return RequiresDecl(
        bo=_str_list(node, "bo"),
        rules=_str_list(node, "rules"),
        column_version=_optional_str(node, "column_version"),
    )


def _parse_enum(item: Dict[str, Any], key: str, allowed: tuple, ctx: str) -> str:
    """解析必填枚举字段（外部系统声明用）；非法取值直接失败。"""
    value = _require_str(item, key, ctx)
    if value not in allowed:
        raise AppManifestError(
            f"{ctx} {key} 必须为 {allowed} 之一, 实际为 '{value}'"
        )
    return value


def _parse_reconciliation(item: Dict[str, Any],
                          ctx: str) -> Optional[ReconciliationDecl]:
    """解析 `reconciliation` 段；与 degradation 的成对校验在调用方。

    Raises:
        AppManifestError: 结构非法 / 重复声明继承字段 / 枚举缺失或越界
    """
    node = item.get("reconciliation")
    if node is None:
        return None
    if not isinstance(node, dict):
        raise AppManifestError(
            f"{ctx} reconciliation 需为对象（含 frequency / carrier）"
        )
    # 单一事实：这两项分别继承本声明的 direction / inventory_truth_owner
    for inherited in ("direction", "source_of_truth"):
        if inherited in node:
            raise AppManifestError(
                f"{ctx} reconciliation 不得声明 '{inherited}'"
                "（分别继承本声明的 direction / inventory_truth_owner）"
            )
    recon_ctx = f"{ctx} reconciliation"
    return ReconciliationDecl(
        frequency=_parse_enum(
            node, "frequency", EXTERNAL_SYSTEM_RECON_FREQUENCIES, recon_ctx),
        carrier=_parse_enum(
            node, "carrier", EXTERNAL_SYSTEM_RECON_CARRIERS, recon_ctx),
    )


def _parse_external_systems(raw: Dict[str, Any],
                            app_id: str) -> List[ExternalSystemDecl]:
    """解析 `external_systems` 声明段（roadmap §6.2.5 (3)）。

    声明的语义是「能力由外部系统执行」+ 集成契约；未声明返回空列表。
    契约字段全部必填 —— 缺一项都会在集成期返工，故在启动期快速失败。
    `inventory_truth_owner` 在此**物化**（缺省继承 master_data_owner），
    `reconciliation` 与 `degradation: queue_with_reconciliation` **双向成对**。

    Raises:
        AppManifestError: 结构非法 / 必填缺失 / 枚举越界 / code 重复 / 成对校验失败
    """
    decls: List[ExternalSystemDecl] = []
    seen_codes = set()
    for index, item in enumerate(_dict_list(raw, "external_systems")):
        ctx = f"app '{app_id}' external_systems[{index}]"
        code = _require_str(item, "code", ctx)
        if not APP_ID_PATTERN.match(code):
            raise AppManifestError(
                f"{ctx} code '{code}' 不符合规范 {APP_ID_PATTERN.pattern}"
                "（小写字母开头, 仅含小写字母/数字/下划线）"
            )
        if code in seen_codes:
            raise AppManifestError(
                f"{ctx} code '{code}' 重复（同一外部系统只声明一次）"
            )
        seen_codes.add(code)

        master_data_owner = _parse_enum(
            item, "master_data_owner", EXTERNAL_SYSTEM_MASTER_DATA_OWNERS, ctx)
        # 缺省继承 + 解析期物化：下游读字段即可，不再二次推导
        inventory_truth_owner = (
            _optional_str(item, "inventory_truth_owner") or master_data_owner)
        if inventory_truth_owner not in EXTERNAL_SYSTEM_INVENTORY_TRUTH_OWNERS:
            raise AppManifestError(
                f"{ctx} inventory_truth_owner 必须为 "
                f"{EXTERNAL_SYSTEM_INVENTORY_TRUTH_OWNERS} 之一,"
                f" 实际为 '{inventory_truth_owner}'"
            )

        degradation = _parse_enum(
            item, "degradation", EXTERNAL_SYSTEM_DEGRADATIONS, ctx)
        reconciliation = _parse_reconciliation(item, ctx)
        if degradation == "queue_with_reconciliation" and reconciliation is None:
            raise AppManifestError(
                f"{ctx} degradation 'queue_with_reconciliation'"
                " 必须同时声明 reconciliation（否则对账口径悬空）"
            )
        if degradation != "queue_with_reconciliation" and reconciliation is not None:
            raise AppManifestError(
                f"{ctx} reconciliation 仅在 degradation"
                " 'queue_with_reconciliation' 时声明"
            )

        decls.append(ExternalSystemDecl(
            code=code,
            transport=_parse_enum(
                item, "transport", EXTERNAL_SYSTEM_TRANSPORTS, ctx),
            format=_parse_enum(item, "format", EXTERNAL_SYSTEM_FORMATS, ctx),
            direction=_parse_enum(
                item, "direction", EXTERNAL_SYSTEM_DIRECTIONS, ctx),
            master_data_owner=master_data_owner,
            external_key_field=_require_str(item, "external_key_field", ctx),
            degradation=degradation,
            inventory_truth_owner=inventory_truth_owner,
            capability=_optional_str(item, "capability"),
            reconciliation=reconciliation,
        ))
    return decls


def _parse_doc_flow(raw: Dict[str, Any], app_id: str) -> tuple:
    """解析并校验 `doc_flow` 资格化声明（DOC_FLOW Phase 1，spec §5.3）。

    Returns:
        (enabled, rules)

    Raises:
        AppManifestError: 结构非法 / 必填缺失 / rule_id 重复
    """
    node = raw.get("doc_flow")
    if node is None:
        return False, []
    if not isinstance(node, dict):
        raise AppManifestError("doc_flow 需为对象（含 enabled / rules）")

    enabled = node.get("enabled", False)
    if not isinstance(enabled, bool):
        raise AppManifestError(f"app '{app_id}': doc_flow.enabled 需为布尔值")

    rules: List[DocFlowRuleDecl] = []
    seen_rule_ids = set()
    for index, item in enumerate(_dict_list(node, "rules")):
        ctx = f"doc_flow.rules[{index}]"
        decl = DocFlowRuleDecl(
            rule_id=_require_str(item, "rule_id", ctx),
            source_bo=_require_str(item, "source_bo", ctx),
            target_bo=_require_str(item, "target_bo", ctx),
            source_qty_field=_optional_str(item, "source_qty_field") or "quantity",
            target_qty_field=_optional_str(item, "target_qty_field"),
            pool=_optional_str(item, "pool") or "default",
            direction=_optional_str(item, "direction") or "push",
            source_doc_type=_optional_str(item, "source_doc_type"),
            target_doc_type=_optional_str(item, "target_doc_type"),
            source_line_type=_optional_str(item, "source_line_type"),
            target_line_type=_optional_str(item, "target_line_type"),
            check_hook=_optional_str(item, "check_hook"),
            map_hook=_optional_str(item, "map_hook"),
            create_hook=_optional_str(item, "create_hook"),
            field_map=_parse_field_map(item, ctx),
            copied_fields=_parse_str_list(
                item, "copied_fields", ctx, "显式直拷字段名"),
            condition=_optional_str(item, "condition"),
            transform=_parse_str_map(item, "transform", ctx, "字段转换表达式"),
            lookup_ref=_parse_str_map(item, "lookup_ref", ctx, "码表编码"),
            split_key=_parse_split_key(item, ctx),
            merge_key=_parse_str_list(item, "merge_key", ctx, "合并键字段名"),
            merge_strategy=_optional_str(item, "merge_strategy") or "sum",
            target_line_bo=_optional_str(item, "target_line_bo"),
            head_fk_field=_optional_str(item, "head_fk_field"),
        )
        if decl.rule_id in seen_rule_ids:
            raise AppManifestError(
                f"app '{app_id}': {ctx} rule_id '{decl.rule_id}' 重复"
                "（规则 ID 全局唯一，换版 = 新 ID，spec §9.5）"
            )
        seen_rule_ids.add(decl.rule_id)
        rules.append(decl)

    # enabled: true 但未声明任何规则 → 合法（只资格化建表，暂不注册规则）
    return enabled, rules


def _parse_field_map(item: Dict[str, Any], ctx: str) -> Dict[str, str]:
    """解析 field_map（源字段 → 目标字段）；缺省 = 空 dict（同名直拷）。"""
    value = item.get("field_map")
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise AppManifestError(f"{ctx} field_map 需为映射对象（源字段: 目标字段）")
    result: Dict[str, str] = {}
    for src, tgt in value.items():
        if not isinstance(src, str) or not isinstance(tgt, str) or not src or not tgt:
            raise AppManifestError(
                f"{ctx} field_map 的键与值均需为非空字符串（实际: {src!r} → {tgt!r}）"
            )
        result[src] = tgt
    return result


def _parse_split_key(item: Dict[str, Any], ctx: str) -> List[str]:
    """解析 split_key（分单键字段名数组）；缺省 = 空 list（每行自成一组）。"""
    return _parse_str_list(item, "split_key", ctx, "分单键字段名")


def _parse_str_map(item: Dict[str, Any], key: str, ctx: str,
                   label: str) -> Dict[str, str]:
    """解析 {目标字段: 字符串} 声明（transform / lookup_ref 共用）。"""
    value = item.get(key)
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise AppManifestError(
            f"{ctx} {key} 需为映射对象（目标字段: {label}）")
    result: Dict[str, str] = {}
    for tgt, text in value.items():
        if (not isinstance(tgt, str) or not tgt
                or not isinstance(text, str) or not text):
            raise AppManifestError(
                f"{ctx} {key} 的键与值均需为非空字符串（实际: {tgt!r} → {text!r}）"
            )
        result[tgt] = text
    return result


def _parse_str_list(item: Dict[str, Any], key: str, ctx: str,
                    label: str) -> List[str]:
    """解析非空字符串数组声明（split_key / copied_fields 共用）。"""
    value = item.get(key)
    if value is None:
        return []
    if not isinstance(value, list) or not all(
            isinstance(v, str) and v for v in value):
        raise AppManifestError(f"{ctx} {key} 需为非空字符串数组（{label}）")
    return list(value)


def _dict_list(raw: Dict[str, Any], key: str) -> List[Dict[str, Any]]:
    value = raw.get(key)
    if value is None:
        return []
    if not isinstance(value, list) or not all(isinstance(v, dict) for v in value):
        raise AppManifestError(f"'{key}' 需为对象列表")
    return value


def _check_files_exist(app_dir: Path, rel_paths: List[str], kind: str) -> None:
    """校验 app.yaml 中声明的文件真实存在（启动期快速失败）。"""
    for rel in rel_paths:
        if not (app_dir / rel).is_file():
            raise AppManifestError(
                f"app '{app_dir.name}': {kind} 声明的文件不存在: {rel}"
            )


def load_manifest(app_dir: Path) -> AppManifest:
    """解析单个应用包的 app.yaml。

    Args:
        app_dir: 应用包目录（应含 app.yaml）

    Raises:
        AppManifestError: 文件缺失 / YAML 非法 / 校验不通过
    """
    app_dir = Path(app_dir)
    manifest_path = app_dir / MANIFEST_FILENAME
    if not manifest_path.is_file():
        raise AppManifestError(f"未找到描述符: {manifest_path}")

    try:
        raw_all = _yaml_safe_load(manifest_path.read_text(encoding="utf-8"))
    except yaml.YAMLError as e:
        raise AppManifestError(f"{manifest_path} YAML 解析失败: {e}") from e

    if not isinstance(raw_all, dict) or not isinstance(raw_all.get("app"), dict):
        raise AppManifestError(f"{manifest_path} 顶层需为 'app:' 对象")
    raw = raw_all["app"]

    app_id = _require_str(raw, "id", str(manifest_path))
    if not APP_ID_PATTERN.match(app_id):
        raise AppManifestError(
            f"app.id '{app_id}' 不符合规范 {APP_ID_PATTERN.pattern}"
            "（小写字母开头, 仅含小写字母/数字/下划线, 2-40 位）"
        )
    if app_id != app_dir.name:
        raise AppManifestError(
            f"app.id '{app_id}' 与目录名 '{app_dir.name}' 不一致"
            "（app_id 同时用作目录名/路由前缀/DB 文件名, 必须一致）"
        )

    namespace = _optional_str(raw, "permission_namespace") or app_id
    if namespace != app_id:
        raise AppManifestError(
            f"permission_namespace '{namespace}' 必须等于 app.id '{app_id}'"
            "（保证权限点前缀与路由前缀一致, roadmap §6.6）"
        )

    # [G2 / roadmap §6.2.2] 表前缀：缺省 = app.id。此处只做命名空间声明与合法性
    # 校验；物理表名改写（<prefix>_<bo_id>）尚未启用（v1.27 决策推迟）。
    table_prefix = _optional_str(raw, "table_prefix") or app_id
    if (len(table_prefix) > TABLE_PREFIX_MAX_LEN
            or not TABLE_PREFIX_PATTERN.match(table_prefix)):
        raise AppManifestError(
            f"table_prefix '{table_prefix}' 不符合规范 {TABLE_PREFIX_PATTERN.pattern}"
            f"（小写字母开头, 仅含小写字母/数字/下划线, 长度 ≤ {TABLE_PREFIX_MAX_LEN}）"
        )

    platform = raw.get("platform") or {}
    if not isinstance(platform, dict):
        raise AppManifestError("platform 需为对象")

    menu = raw.get("menu") or {}
    if not isinstance(menu, dict):
        raise AppManifestError("menu 需为对象")

    database = raw.get("database") or {}
    if not isinstance(database, dict):
        raise AppManifestError("database 需为对象")

    schemas = _str_list(raw, "schemas")
    blueprints = _str_list(raw, "blueprints")
    components = _str_list(raw, "components")

    migrations_dir = ""
    migrations_node = raw.get("migrations")
    if isinstance(migrations_node, dict):
        migrations_dir = _optional_str(migrations_node, "directory")
    elif isinstance(migrations_node, str):
        migrations_dir = migrations_node.strip()

    # 文件存在性校验
    _check_files_exist(app_dir, schemas, "schemas")
    _check_files_exist(app_dir, blueprints, "blueprints")
    _check_files_exist(app_dir, components, "components")

    events_publish, events_subscribe = _parse_events(raw)
    _check_files_exist(
        app_dir, [s.handler for s in events_subscribe], "events.subscribe.handler"
    )

    doc_flow_enabled, doc_flow_rules = _parse_doc_flow(raw, app_id)

    return AppManifest(
        app_id=app_id,
        name=_require_str(raw, "name", str(manifest_path)),
        version=_require_str(raw, "version", str(manifest_path)),
        app_dir=app_dir,
        description=_optional_str(raw, "description"),
        vendor=_optional_str(raw, "vendor"),
        platform_min_version=_optional_str(platform, "min_version"),
        platform_max_version=_optional_str(platform, "max_version"),
        schemas=schemas,
        blueprints=blueprints,
        components=components,
        migrations_dir=migrations_dir,
        menu_internal_root=_optional_str(menu, "internal_root"),
        menu_portal_mount=menu.get("portal_mount") or {},
        permission_namespace=namespace,
        table_prefix=table_prefix,
        product_binding=_parse_product_binding(raw, app_id),
        database_file=_optional_str(database, "file"),
        allowed_platform_modules=_str_list(raw, "allowed_platform_modules"),
        events_publish=events_publish,
        events_subscribe=events_subscribe,
        doc_flow_enabled=doc_flow_enabled,
        doc_flow_rules=doc_flow_rules,
        requires=_parse_requires(raw),
        external_systems=_parse_external_systems(raw, app_id),
    )


def discover_apps(apps_root: Optional[Path] = None) -> Dict[str, AppManifest]:
    """扫描应用根目录, 返回 {app_id: AppManifest}。

    跳过下划线开头的目录（如 _template）与非目录项。
    """
    root = Path(apps_root) if apps_root else get_apps_root()
    manifests: Dict[str, AppManifest] = {}
    if not root.is_dir():
        return manifests

    for child in sorted(root.iterdir()):
        if not child.is_dir() or child.name.startswith("_"):
            continue
        if not (child / MANIFEST_FILENAME).is_file():
            continue
        manifest = load_manifest(child)
        if manifest.app_id in manifests:
            raise AppManifestError(f"应用 ID 重复: {manifest.app_id}")
        # [G2] 前缀唯一性：APP_DB_ROUTING=0 时各应用表共用一库，同前缀会互相覆盖
        for prev in manifests.values():
            if prev.table_prefix == manifest.table_prefix:
                raise AppManifestError(
                    f"table_prefix '{manifest.table_prefix}' 被应用 "
                    f"'{prev.app_id}' 与 '{manifest.app_id}' 重复声明"
                    "（roadmap §6.2.2）"
                )
        manifests[manifest.app_id] = manifest
    return manifests


def load_apps(app_ids: List[str], apps_root: Optional[Path] = None) -> List[AppManifest]:
    """按 ID 列表加载应用包, 任一缺失即报错（供 --apps 启动参数使用）。"""
    available = discover_apps(apps_root)
    missing = [a for a in app_ids if a not in available]
    if missing:
        raise AppManifestError(
            f"未找到应用: {missing}; 可用应用: {sorted(available)}"
        )
    return [available[a] for a in app_ids]


# ─────────────────────────────────────────────────────────────────────────────
# [FR-011 2026-10-31] 平台模块 import 门禁
#
# `allowed_platform_modules` 此前只有声明、没有执行点（ARCHITECTURE_V3 §0.4.7）。
# 本段在应用加载期做静态 AST 扫描：应用目录下任何 `import meta.*` /
# `from meta.* import ...` 都必须命中白名单，否则拒绝启用。
#
# 已知边界：只覆盖静态 import 语句；`importlib` / `__import__` 动态加载
# 不在扫描范围内（不引入运行时 import hook，避免污染平台进程与测试）。
# ─────────────────────────────────────────────────────────────────────────────

#: 平台模块命名空间根：应用只允许引用这里之下的模块（且须在白名单内）。
PLATFORM_MODULE_ROOT = "meta"


def _iter_platform_imports(py_file: Path) -> List[tuple]:
    """按 import 语句收集该文件对平台模块的引用。

    Returns:
        [(行号, 候选全名列表), ...]；候选只包含 `meta` / `meta.*`，
        同一语句的多个候选（如 ``from meta.core import datasource`` →
        ['meta.core', 'meta.core.datasource']）保留在同一个元组内，
        调用方按"任一命中白名单即通过"判定。
    """
    tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
    statements: List[tuple] = []
    for node in ast.walk(tree):
        candidates: List[str] = []
        if isinstance(node, ast.Import):
            candidates = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            candidates = [node.module]
            candidates += [
                f"{node.module}.{alias.name}"
                for alias in node.names
                if alias.name != "*"
            ]
        platform = [
            name for name in candidates
            if name == PLATFORM_MODULE_ROOT or name.startswith(PLATFORM_MODULE_ROOT + ".")
        ]
        if platform:
            statements.append((getattr(node, "lineno", 0), platform))
    return statements


def is_platform_module_allowed(module: str, allowed_modules: List[str]) -> bool:
    """白名单匹配：精确命中，或 `<白名单项>.` 前缀（允许其子模块）。"""
    return any(
        module == entry or module.startswith(entry + ".")
        for entry in (allowed_modules or [])
    )


def validate_platform_imports(manifest: AppManifest) -> None:
    """[FR-011] 应用加载期 import 门禁。

    扫描应用目录下全部 `*.py`，任何未在白名单内的平台模块引用即失败。
    错误信息包含 app 名、相对文件名、模块名与已声明的白名单。

    Raises:
        AppManifestError: 越界 import / 应用源码无法解析
    """
    whitelist = manifest.allowed_platform_modules or []
    for py_file in sorted(manifest.app_dir.rglob("*.py")):
        try:
            statements = _iter_platform_imports(py_file)
        except (SyntaxError, UnicodeDecodeError) as e:
            raise AppManifestError(
                f"app '{manifest.app_id}': 源码无法解析 {py_file.name}: {e}"
            ) from e
        for lineno, candidates in statements:
            if any(is_platform_module_allowed(m, whitelist) for m in candidates):
                continue
            # 报最具体的模块名（最长候选），便于定位真实越界引用
            offending = max(candidates, key=len)
            rel = py_file.relative_to(manifest.app_dir).as_posix()
            raise AppManifestError(
                f"app '{manifest.app_id}': {rel}:{lineno} 导入了未授权平台模块 "
                f"'{offending}'（app.yaml 的 allowed_platform_modules 未声明；"
                f"已声明: {whitelist or '无'}）"
            )
