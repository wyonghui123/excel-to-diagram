# Phase 0 基线报告 — HU 五方一致性（只读）

- 执行日期：2026-12-01
- 执行范围：全部组织（`--org 0`）
- 数据源：`meta/architecture.db`（只读，无任何写操作）
- 脚本版本：`meta/services/hu_consistency_service.py`（新增）

## 1. 基线结果

```
HU consistency scan @ 2026-12-01 15:18:43 (org=ALL)
total=0  by_severity={}
by_code={}
```

当前开发库未发现一致性异常：壳箱、双父、根不一致、空密封、序列缺失/库位漂移、
重复事件、重复反冲、孤儿单据关系、余额短缺、历史 `in_transit` 均为 0。

结论：Phase 1 迁移无需大规模历史清障；唯一索引可在 Phase 3 直接启用（仍保留清障分支以防其他环境有脏数据）。

## 2. 已落地的检查项

| 检查码 | 含义 | 级别 |
|---|---|---|
| SHELL_HU | 子箱有父箱但父箱无装箱行 | high |
| DUAL_PARENT | 同一子箱被多个父箱引用 | high |
| ORPHAN_CHILD_LINK | 装箱行与子箱 `parent_hu_id` 不一致 | high |
| ROOT_MISMATCH / HU_PARENT_CYCLE | 冗余根不一致 / 父子成环 | medium / high |
| EMPTY_SEALED | sealed/shipped 无任何内容行 | high |
| SERIAL_MISSING | 箱内序列不存在 | high |
| SERIAL_LOCATION_MISMATCH | 封箱内序列库位不一致 | medium |
| SHIPPED_SERIAL_IN_STORES | 已发运箱内序列仍在库 | medium |
| DUP_EVENT | 事件幂等键重复（历史口径） | medium |
| DUP_REVERSAL | 同一源事件被反冲多次 | high |
| LINK_ORPHAN | 单据关系指向不存在的 HU | high |
| BALANCE_SHORTAGE | 封箱内容超过库位余额 | medium |
| IN_TRANSIT_LEGACY | 历史 `in_transit` 状态 | info |

旧库缺表/缺列时对应检查自动 `skipped`，不阻断扫描（已由测试覆盖）。

## 3. 交付物

| 文件 | 说明 |
|---|---|
| `meta/services/hu_consistency_service.py` | 只读扫描服务 + CLI（`python -m meta.services.hu_consistency_service`） |
| `meta/tests/service/test_hu_consistency.py` | 10 个用例，覆盖全部检查码与缺表容错 |
| `scripts/service_manager.py` | doctor 新增 `[10] HU 五方一致性 (只读)`，仅 high 级计入问题 |

验证：

```
python d:\filework\test.py --file meta/tests/service/test_hu_consistency.py
# Total: 10 (P=10, F=0, E=0, S=0)

python scripts/service_manager.py doctor
# [10] HU 五方一致性 (只读)
#   发现项: 0  按级别: {}
```

## 4. 未包含（按计划后移）

- 8 个行为探针（红冲后内容/状态、跨组织污染、调拨卡死等）属于 Phase 2 的行为修复回归，
  将在 `test_hu_reversal.py` / `test_hu_transfer.py` 中以“期望行为”断言落地，而不是在 Phase 0 固化当前错误行为。
- 迁移、事件服务、异常队列属于 Phase 1；本次未改任何业务写路径。

## 5. 下一步

Phase 1：`v421__hu_ssot_hardening.py`（增量列/表/索引，先清障后建约束）+ `HuEventService` 唯一写入口 + `hu_exceptions` 异常队列 + 旧写点 shim 打点。