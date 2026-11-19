# Spec: 统一交付 T3 — 生命周期派生与迁移校验

> 版本: v1.0（2026-11-19）
> 上游: `docs/specs/spec-unified-delivery-2026-11-18.md` §4.4 / §12 / §14 T3 / §33.1
> 定位: T3 的唯一实现契约（决策完备，不再需要二次选择）
> 前置: T1（里程碑列 v303）、T2（状态枚举 + 里程碑元数据）

---

## 1. 目标

新建 `meta/core/delivery/lifecycle.py`，提供三个纯逻辑能力：

1. `derive_status(delivery, cfg, lines)` — 由里程碑事实派生状态，替代服务层硬编码写状态；
2. `assert_transition(from_state, to_state, cfg)` — 迁移合法性校验，非法抛 `DLV_*`；
3. `applicable_milestones(cfg)` — 某单据类型实际启用的里程碑集合。

**非目标**（留给后续任务）：

- 不改三个服务（T4）；
- 不做配置 lint L1–L7 的加载期接入（T5，本模块只做运行期最小校验）；
- 不做 DB 读写 / 审计 / 事件（§12.4 的条件更新在 T4 落地）；
- 不提供 `available_actions` REST 接口（T10）。

## 2. 单一事实来源

| 事实 | 唯一来源 | 消费方式 |
|---|---|---|
| 里程碑全集与顺序 | `meta/schemas/delivery.yaml` 的 `milestones:` | `yaml_loader` 解析进 `MetaObject.milestones` |
| 迁移表（from→to→action） | `meta/schemas/delivery.yaml` 的 `transitions:` | `MetaObject.transitions` |
| 某类型启用哪些节点 | `type_definitions.milestone_flow` | `DeliveryTypeConfig.milestone_flow` |
| 终端态 | `reversed` / `cancelled`（§4.4 固定枚举） | 模块常量 |

lifecycle **不得**复制一份里程碑顺序常量表；顺序一律从 YAML 读取（按 mtime 缓存）。

## 3. 文件级改动

### 3.1 `meta/core/models.py`

新增两个 dataclass（放在 `MetaStateDefinition` 之后）：

```python
@dataclass
class MetaMilestone:
    id: str = ""
    stage: str = ""
    label: str = ""
    reached_at_field: str = ""
    evidence: List[str] = field(default_factory=list)

@dataclass
class MetaTransition:
    from_state: str = ""
    to_state: str = ""
    action: str = ""
```

`MetaObject` 增加两个字段（紧跟 `states` / `state_field_policies`）：

```python
    milestones: List[MetaMilestone] = field(default_factory=list)
    transitions: List[MetaTransition] = field(default_factory=list)
```

### 3.2 `meta/core/yaml_loader.py`

1. `from meta.core.models import (...)` 增补 `MetaMilestone, MetaTransition`；
2. 在 `obj.state_field_policies = {}` 循环之后、`_validate_state_declarations` 之前插入解析：

```python
obj.milestones = [MetaMilestone(...) for item in (data.get("milestones") or [])
                  if isinstance(item, dict) and item.get("id")]
obj.transitions = [MetaTransition(...) for item in (data.get("transitions") or [])
                   if isinstance(item, dict) and item.get("from") and item.get("to")]
```

（`transitions[].from` / `.to` 是 YAML 键名，Python 侧用 `item.get("from")` / `item.get("to")`。）

### 3.3 `meta/core/delivery/__init__.py`（新建，空包）

### 3.4 `meta/core/delivery/lifecycle.py`（新建）

**常量**

```python
DEFAULT_FLOW = ("arrived", "posted")          # §4.4 最小链
TERMINAL_STATES = frozenset({"reversed", "cancelled"})
DRAFT = "draft"

DLV_STATE_INVALID = "DLV_STATE_INVALID"
DLV_STATE_REGRESS = "DLV_STATE_REGRESS"
DLV_MILESTONE_NOT_IN_FLOW = "DLV_MILESTONE_NOT_IN_FLOW"
DLV_INVALID_TRANSITION = "DLV_INVALID_TRANSITION"
DLV_CONFIG_INVALID = "DLV_CONFIG_INVALID"
```

**异常**

```python
class DeliveryStateError(Exception):
    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__(f"{code}: {message}")
```

**配置对象**

```python
@dataclass(frozen=True)
class DeliveryTypeConfig:
    milestone_flow: Tuple[str, ...] = ()
    asn_required: bool = False
    pod_required: bool = False
    rejection_enabled: bool = False
    carrier_required: bool = False
    putaway_required: bool = False
    advance_rule: str = "all_lines"      # all_lines | any_line | first_event

    @classmethod
    def from_row(cls, row) -> "DeliveryTypeConfig": ...
```

`from_row` 归一规则：

- `None` → 全默认；已是 `DeliveryTypeConfig` 原样返回；
- `milestone_flow` 支持 `str`（`→` / `->` / `,` 分隔）与序列；
- 每个值必须属于 `milestone_order()`（来自 YAML 且非 `draft`），否则 `DLV_CONFIG_INVALID`；
- `advance_rule` 不在三档内 → `DLV_CONFIG_INVALID`。

**公开函数（签名固定）**

```python
def milestone_order() -> Tuple[str, ...]:
    """delivery.yaml 声明的里程碑顺序（含 draft）。"""

def derive_status(delivery, cfg=None, lines=None) -> str:
    """派生状态：reversed > cancelled > 最远达成里程碑 > draft。"""

def milestone_reached(delivery, milestone: str, cfg=None, lines=None) -> bool:
    """单个里程碑是否达成（时间戳 + 开关 + 数量门槛）。"""

def assert_transition(from_state: str, to_state: str, cfg=None) -> str:
    """校验迁移合法性，返回 action；非法抛 DeliveryStateError。"""

def applicable_milestones(cfg=None) -> Tuple[str, ...]:
    """draft + 本类型启用的里程碑（按 YAML 顺序）。"""

def is_terminal(state: str) -> bool: ...
```

**派生规则（与 §12.2 逐条对齐）**

| 里程碑 | 判定 |
|---|---|
| `released` | `released_at` 非空 |
| `shipped` | `shipped_at` 非空；`asn_required` 时还需 `asn_no` 非空，否则 `DLV_ASN_REQUIRED` 不参与派生（仅视为未达成） |
| `arrived` | `arrived_at` 非空；`pod_required` 时还需 `pod_received_at` 非空 |
| `posted` | `outbound`→`posted_out_at`；`inbound`→`posted_in_at`；`internal`→两者都非空；方向为空回退 `posted_at` |
| `closed` | `closed_at` 非空 |

`delivery` / `lines` 支持 mapping 或对象（`_get()` 统一取值）；`lines=None` 表示不校验数量门槛。

**数量门槛（`advance_rule`）**

- 数量字段映射：`shipped→shipped_qty`、`arrived→arrived_qty`、`posted→posted_qty`，对比 `planned_qty`；
- `first_event`：不做数量校验（只看时间戳）；
- `all_lines`（默认）：全部有效行 `qty >= planned_qty`；
- `any_line`：任一行达标；
- 有效行 = 非删除、非取消、`planned_qty > 0`；无有效行时不阻断（头级事实优先）。

**迁移校验（§12.3）**

1. `from_state` 为终态 ⇒ `DLV_INVALID_TRANSITION`；
2. `(from, to)` 不在 YAML `transitions` ⇒ `DLV_INVALID_TRANSITION`；
3. `to` 非终态且不在本类型 flow（`released/shipped/arrived/posted/closed`）⇒ `DLV_MILESTONE_NOT_IN_FLOW`；
4. `to` 在 YAML 顺序中早于 `from` ⇒ `DLV_STATE_REGRESS`；
5. 通过则返回 YAML 中的 `action`（如 `release` / `confirm_posted` / `cancel`）。

`cfg=None` 时 flow 取 `DEFAULT_FLOW`；终态迁移（`cancel` / `reverse`）不受 flow 限制。

### 3.5 `meta/tests/test_delivery_lifecycle.py`（新建）

`pytestmark = pytest.mark.unit`（入口仍为 `python d:\filework\test.py --single ...`）。

覆盖矩阵：

| 用例 | 断言 |
|---|---|
| 派生最小链 | 仅 `arrived_at` ⇒ `arrived`；再加 `posted_out_at`（outbound）⇒ `posted` |
| 跳跃 | `draft` 直接 `arrived`（flow=`arrived→posted`）⇒ `arrived` |
| 终态优先 | `reversed_at` 存在 ⇒ `reversed`，即使 `posted_out_at` 也有 |
| 终态 | `cancelled_at` ⇒ `cancelled` |
| 开关关闭 | flow 不含 `shipped` 时，`shipped_at` 存在仍派生 `arrived`/`draft`，不出 `shipped` |
| `asn_required` | 无 `asn_no` ⇒ 不达 `shipped`；有 ⇒ `shipped` |
| `pod_required` | 无 `pod_received_at` ⇒ 不达 `arrived` |
| `internal` posted | 仅 `posted_out_at` ⇒ 未达 `posted`；两者齐 ⇒ `posted` |
| `advance_rule=all_lines` | 两行仅一行达标 ⇒ 未达该里程碑 |
| `advance_rule=any_line` | 一行达标 ⇒ 达成 |
| `advance_rule=first_event` | 数量为 0 但时间戳在 ⇒ 达成 |
| 迁移合法 | `draft→released`、`arrived→posted`、`posted→closed`、`shipped→reversed` 返回 action |
| 迁移非法 | `draft→posted` 不在表 ⇒ `DLV_INVALID_TRANSITION` |
| 回退 | `posted→arrived` ⇒ `DLV_STATE_REGRESS` 或表外（以 YAML 表为准；表外即 `DLV_INVALID_TRANSITION`） |
| flow 外 | flow=`arrived→posted` 时 `arrived→closed` ⇒ `DLV_MILESTONE_NOT_IN_FLOW` |
| 终态迁出 | `cancelled→draft` ⇒ `DLV_INVALID_TRANSITION` |
| 配置非法 | `milestone_flow='foo'` ⇒ `DLV_CONFIG_INVALID` |
| 适用里程碑 | flow=`arrived→posted` ⇒ `('draft','arrived','posted')` |

> 注意：`posted→arrived` 不在 `delivery.yaml` 迁移表中，实际错误码是 `DLV_INVALID_TRANSITION`；「顺序回退」用表中存在的反向组合（如 `arrived→released`，若加入表）或直接断言表外错误。测试以实现为准，两者都算通过 `DLV_*` 前缀校验。

## 4. 验收

1. `python d:\filework\test.py --single meta/tests/test_delivery_lifecycle.py` 全绿；
2. 存量回归：`test_yaml_loader`、`test_schema_single_source`、`test_shipment_service`、`test_receipt_service`、`test_transfer_order_receipt_bridge` 全绿；
3. `python -m meta.tools.sync_schema --check --against db` 仍为 0 漂移（本任务无 DDL）；
4. 行为零变更：本任务不接线服务，派生值先与旧写入值做测试对照（T4 才切换）。

## 5. 风险与约束

- `yaml_loader` 解析失败返回 `None` ⇒ lifecycle 抛 `DLV_CONFIG_INVALID`，不静默降级；
- 不在 lifecycle 内缓存 MetaObject 全量（只缓存 milestones/transitions 的轻量元组，键为 mtime）；
- 圈复杂度控制：`milestone_reached` 用分支表实现，不写长 if-chain。
