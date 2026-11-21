# 单租户拆出 Runbook（SQLite / DELETE journal）

> 依据：[sqlite-migration-feasibility-2026-11-21.md](./sqlite-migration-feasibility-2026-11-21.md) 实测、
> [architecture-rebaseline-2026-11-21.md](./architecture-rebaseline-2026-11-21.md) P1.5、
> [HANDOFF_LOG_SERVICE.md](../../HANDOFF_LOG_SERVICE.md) §12.3（WAL 禁止项）。
>
> 适用：把一个 tenant 从 Pool 库拆到独立实例（Silo）。不适用于整库搬迁。

## 0. 前置检查（不过则停止）

| 检查 | 方法 | 通过标准 |
|---|---|---|
| 生产 journal_mode | 读 db 文件偏移 18/19 的 2 字节 | `1/1`（DELETE）→ 走停机方案；`2/2` → 需先满足 WAL 五前置 |
| 目标实例为空 | `ls <target>/architecture.db` | 不存在或可覆盖 |
| 审计排空 | `AUDIT_WRITE_FAILED` 计数 | 0 |
| 后台任务停止 | `audit_retry_worker` / `change_event_worker` / 调度器 | 已停 |
| 基线数据 | `python scripts/bench_migration.py` | 记录拷贝/校验耗时，用于核对窗口 |

## 1. 冻结写

1. 入口切只读（维护页或反向代理 503），保留健康检查。
2. 等 3–5 秒，确认无新请求进入（访问日志静止）。
3. 停止后台 worker（顺序：调度器 → change_event → audit_retry）。

## 2. 生成目标库

```powershell
# 一致性全量副本（backup API，实测 238 MiB 约 3.7 秒）；产物为带时间戳的文件，重命名为 architecture.db
python scripts/backup_db.py --db meta/architecture.db --backup-dir <target> --no-cleanup
```

- 产物与事务一致；`VACUUM INTO` 等价（实测 5.3 秒），二者取其一。
- **不要**用资源管理器复制文件替代（DELETE 模式下可能拿到半写页）。

## 3. 裁剪到单租户

按 FK 闭包**父表优先**顺序执行 `DELETE FROM <t> WHERE tenant_id <> ?`（或反向保留）。

- 平台表（`PLATFORM_TABLES`）与共享表（`SCHEMA_SHARED_TABLES`）**不裁剪**。
- 每张表执行前后记录 `COUNT(*)`，写入对账清单。
- 跨租户引用（单据指向他租户物料/供应商）单独列白名单，不裁剪但登记。

## 4. 对账（缺一不可）

| 项 | 方法 | 通过标准 |
|---|---|---|
| 行数 | 源库按 `tenant_id=?` 过滤 vs 目标库全表 | 逐表相等 |
| 主键连续性 | `MAX(id)` 抽样 | 相等 |
| 外键完整性 | `PRAGMA foreign_key_check` | 空结果 |
| 唯一键 | 重建唯一索引 | 无冲突 |
| 审计一致性 | 源/目标 `audit_logs` 按租户计数 | 相等 |

任意一项不等 → 回到步骤 2，**不要进入切换**。

## 5. 切换

1. 连接串指向新库（实例清单登记：`instance_id` / `db_path` / `tenant_ids`）。
2. 启动自检：`PRAGMA integrity_check`（实测 8.6 秒，可接受）+ `sync_schema --check`。
3. 放开只读，恢复 worker。
4. 观察 30 分钟：5xx、慢查询、审计写入失败数。

## 6. 回滚

- 保留源库只读副本，窗口 **≥ 1 小时**。
- 回滚 = 连接串切回 + 恢复已停止的 worker；期间新库写入需人工合并（默认丢弃）。
- 超过窗口后，源库该租户行标记只读，30 天后清理。

## 7. 验收（缺一不算完成）

- [ ] 演练报告：开始/结束时间、冻结时长、各步骤实测耗时
- [ ] 对账清单：逐表行数与差异（必须全 0）
- [ ] RTO 实测值写入实例清单
- [ ] 回滚演练结果（至少一次成功回退）

## 已知限制

- **无 CDC**：DELETE 模式下没有 binlog，增量只能靠 `audit_logs` 补，且审计是提交后刷写（best-effort）。因此本 runbook 采用「冻结 + 全量」，冻结窗口随库增长线性上升。
- **审计覆盖**：53 张可更新租户表已接入（2026-11-21），追加型表用 `id` 水位线；未接入的表只能冻结期全量搬。
- **机制表租户值**：`doc_flow_edges.tenant_id` 为 2026-11-21 新增，存量行默认 1（当前单租户，取值正确）。**开启 Pool 前**必须按源单据回填该列，否则引用边会跨租户可见。
- **触发迁 PG**：停机窗口超过业务上限且 WAL 五前置无法满足。
