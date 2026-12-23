# 中长期改进方案 TODO

> 最后更新: 2026-07-13 | 来源: BUG-V056/V060 复盘 + 20260713 部署记录
> 关联文档: [DEPLOY_CHECKLIST.md](../DEPLOY_CHECKLIST.md), [DEPLOY_SOP_V2.md](../DEPLOY_SOP_V2.md)

> **本文档仅作为未来 roadmap 跟踪**，不要求立即执行。每项标注预估工作量和优先级。

---

## 部署记录: 2026-07-13 (deploy-v20260713_001)

### Commit 清单 (6 commits, 本地领先 origin 6)

| Commit | 作者 | 说明 | 影响范围 |
|--------|------|------|----------|
| `7e31be0` | 智能体2 | fix(fe): BUG-V062 save() 传递 source='manual' 权限 | 前端 useMenuPermission.ts |
| `0ee90da` | 智能体2 | docs: HANDOFF V20260712_004 补充 BUG-V062 | 文档 |
| `eb918eb` | 智能体2 | test(role-delete): BUG-V061 一致测试完整代码 | 测试 |
| `e9e433d` | 智能体1 | feat(help): P3 简化帮助中心 + 公开 URL 入口 | 前端 (16 files, +1193/-2587) |
| `3bcbd24` | 智能体1 | feat(help): 公开 URL 场景素材 (mp4 + png) | 静态资源 (4 media files, 67MB) |
| `2782a0b` | 协调智能体 | fix+feat: P0 init_menu_permissions 增量 UPSERT + log_service v4.11 | 后端 init_menu_permissions.py + log_service.py |

### 部署包内容

- **deploy-v20260713_001.zip** (78.5MB, 659 files)
- 前端: 包含帮助中心简化 + BUG-V062 权限修复 + 公开 URL 入口
- 后端: P0 init_menu_permissions.py 增量更新 + log_service v4.11 + sql_connection_pool 同步

### 额外需部署到生产服务器的运维工具

| 文件 | 用途 | 部署路径 |
|------|------|----------|
| `tools/verify_deployment.py` | 部署后自动验证 (5 项检查) | /opt/app/shared/ |
| `tools/ops_scheduler_v1.1.py` | ops_scheduler 升级版 | /opt/app/shared/ |
| `monitor_prod.py` | 生产监控脚本 (8 项检查) | /opt/app/shared/ |

### 遗漏检查结果

- [OK] 5 个 agent commit 全部包含
- [OK] P0 init_menu_permissions 增量更新已包含
- [OK] log_service v4.11 已包含
- [OK] deploy_bundle/meta/core/sql_connection_pool.py 已同步
- [WARN] 本地有未提交的 dev config 变更 (meta/server.py 3011->5000, package.json, vite.config.js) - 仅影响本地开发，不影响生产
- [OK] 前端已重新构建 (2m 11s, 117 files)

---

## L1: 部署自动化平台 (工作日: 3-5d)

**目标**: 消灭"手动 rsync / upload_multi" 流程

| 子任务 | 工作量 | 优先级 |
|--------|--------|--------|
| 1.1 部署工单系统 (类似 Jira/ServiceNow) | 2d | 高 |
| 1.2 部署执行器 (read-only → staging → prod pipeline) | 1d | 高 |
| 1.3 自动回滚机制 (基于 health_supervisor 监控) | 1d | 中 |
| 1.4 部署历史 / audit log | 0.5d | 中 |

**收益**:
- 部署有据可查
- 失败自动回滚
- 减少人工操作失误

---

## L2: 数据迁移版本管理 (工作日: 2-3d)

**目标**: 像代码一样管理 schema / 静态数据变更

| 子任务 | 工作量 | 优先级 |
|--------|--------|--------|
| 2.1 migration 框架 (类似 Alembic / Flyway) | 2d | 高 |
| 2.2 schema_version 表 + 自动 baseline | 0.5d | 高 |
| 2.3 init_*.py 改造为可回滚的 migration | 0.5d | 中 |
| 2.4 dry-run 模式 (生产前预演) | 0.5d | 低 |

**收益**:
- 不再"部署后才知 DB 状态"
- 可回滚的数据库变更
- 历史清晰可追溯

---

## L3: 配置中心 (工作日: 2d)

**目标**: 消除"代码硬编码" 类问题 (本次 bug-V060 的根因)

| 子任务 | 工作量 | 优先级 |
|--------|--------|--------|
| 3.1 配置中心 (类似 Nacos / Consul) | 1d | 高 |
| 3.2 业务规则外置 (filter order, scope mode 等) | 0.5d | 高 |
| 3.3 实时生效 (不重启即可调参) | 0.5d | 中 |

**收益**:
- 改业务规则不需要部署代码
- 不同环境不同配置
- 配置变更可审计

---

## L4: 监控 / 告警增强 (工作日: 1-2d)

**目标**: 部署后立即发现问题

| 子任务 | 工作量 | 优先级 |
|--------|--------|--------|
| 4.1 部署后 5 分钟黄金窗口自动烟测 | 0.5d | 高 |
| 4.2 权限 4xx/5xx 异常率告警 | 0.5d | 中 |
| 4.3 "DB 数据 vs 代码声明" 一致性告警 | 0.5d | 中 |
| 4.4 前端 hash 与后端版本不匹配告警 | 0.5d | 低 |

**收益**:
- 部署后用户还没发现问题，我们先发现
- 长期看，能定位"哪些部署引入回归"

---

## L5: 测试覆盖 (工作日: 5-7d)

**目标**: 类似 bug 不再通过人工测试发现

| 子任务 | 工作量 | 优先级 |
|--------|--------|--------|
| 5.1 init_menu_permissions 的单元测试 (UPSERT 场景) | 0.5d | 高 |
| 5.2 数据权限拦截器的集成测试 (BUG-V055~V060 全部) | 2d | 高 |
| 5.3 部署 E2E 测试 (PlaywrightCLI) | 1d | 中 |
| 5.4 权限矩阵全量回归 | 2d | 中 |
| 5.5 数据库迁移的快照测试 | 1d | 低 |

**收益**:
- 一旦未来回归，会被自动捕获
- 减少手动测试

---

## L6: 文档与培训 (工作日: 2-3d)

**目标**: 团队认知一致

| 子任务 | 工作量 | 优先级 |
|--------|--------|--------|
| 6.1 完整 OPS_MANUAL.md v2 (基于真实教训) | 1d | 高 |
| 6.2 部署视频教程 | 1d | 中 |
| 6.3 故障复盘 wiki 模板 | 0.5d | 中 |
| 6.4 新人 onboarding 文档 | 0.5d | 中 |

---

## L7: 架构演进 (工作日: 5-10d)

**目标**: 长远避免类似架构问题

| 子任务 | 工作量 | 优先级 |
|--------|--------|--------|
| 7.1 拆开"代码逻辑"和"业务规则"分层 | 3d | 中 |
| 7.2 业务规则 DSL (类似 SAP BRFplus) | 5d | 低 |
| 7.3 多租户隔离层 (sub_domain/team/scene) | 3d | 中 |

---

## 跟踪 / 提醒

- [ ] 每月回顾进度 (推荐在月度 ops 会议)
- [ ] 每次类似 bug 复盘后, 检查是否需要新增 L 条目
- [ ] 标注 P0/L1 = 季度计划, P2/L2-3 = 半年计划, L4-7 = 明年计划

---

## CHANGELOG

| 日期 | 变更人 | 变更内容 |
|------|--------|----------|
| 2026-12-22 | AI Assistant | **新增 L24 主数据治理全量盘点与 Backlog**: 记录 PS 项目/WBS 模板与编码掩码（24.1）、全量主数据候选纳管 22 项（24.2）、配置/参考边界 40 项（24.3）、分类冲突 6 项（24.4）、健康指标扩容（24.5）与存量门禁清理（24.6） |
| 2026-12-21 | AI Assistant | **L23 A（23.1–23.3）完成**（代码 `78a859e5` + `64d8ee23` + `d8676c72`）：治理迁移重编 v666/v667 + 合并主干售后迁移重编 v668–v670 消除重复版本；v643 补 `requires_tables/prerequisites/migrate_pg/downgrade`；v617–v665 清理 AUTOINCREMENT/PRAGMA/sqlite_master/strftime 并补 6 契约函数与 PG 兼容；CI `schema-check` 触发路径/步骤与 pre-commit 新增迁移硬门禁（重复版本/6 契约函数/migrate_pg/lint）+ 门禁自测；`migration_equivalence --check` 恢复 PASS（0 差异 / 0 failed，补齐迁移回放/种子闭包/schema 自愈）；`metadata_gate` 迁移与 schema 相关 9 步全绿；`test_migrations_contracts` 33 passed / 4 skipped |
| 2026-12-20 | AI Assistant | **新增 L22 多租户 SaaS Transport 控制面与 AI Agent 治理**: 细化 spec `docs/specs/spec-saas-transport-agent-governance-2026-12-20.md`（薄控制面/审批策略/舰队渐进发布/制品供应链/Agent 治理/任务 TG-0..TG-3/验收矩阵）；Phase 0 可先启动，Phase 1+ 受 ADR-0002 D6 触发判定约束 |
| 2026-12-20 | AI Assistant | **L18 18.1/18.2 完成**: `drift_check` 修复系统列误报/跳过视图与运行期表/尊重 `--local`/`--strict` 仅对基线外新增 drift 阻断；新增 `drift_check_baseline.json` 存量豁免与 CI `Schema drift guard`；刷新 `.drift_report.json`；`schema_lint` 增 LINT-9 单库裸表名唯一性守卫 + `test_drift_and_table_naming.py` |
| 2026-12-20 | AI Assistant | **L18 18.3/18.4/18.5 完成**: 删除死字段 `MetaField.data_quality_rules`（`skip_auto_menu` 已实现）；`server.py` 明确自动菜单 INSERT OR IGNORE → 手工声明 UPSERT 覆盖的单一归属/顺序约定；复核 `allowed_platform_modules` 加载期强制（APP-002/FR-011）为既有实现 |
| 2026-12-20 | AI Assistant | **L18 18.8/18.9 完成**: 18.8 评估维持 `aspects` 复用，`schema_lint` 增 LINT-10 禁止未评估 `extends/inherits`；18.9 明确规则型对象菜单暴露只由显式 UI 元数据（`ui_view_config.list.columns`/`skip_auto_menu`/`menu_eligibility`）+ 手工声明决定、不按命名推断，守卫 `test_l18_meta_policy.py` |
| 2026-12-20 | AI Assistant | **L18 18.6 完成（口径收敛）**: 基座 DDL 唯一入口为 `guarded_sync_schema`（声明哈希守卫；`manage_api` 启动仅经 guarded sync，禁止裸 `sync_schema_from_meta`）；迁移增量必须通过 `migration_equivalence --check`（metadata_gate）与基座对账；守卫测试 `test_ddl_authority_uses_guarded_sync_only` |
| 2026-12-20 | AI Assistant | **L8–L17 陈旧待办复核归档**: 标注为 2026-07-13 yonaa 部署事件历史证据，不再作为活跃待办；部署/运维 SSOT 指向 spec-ops-topology-deploy-infra-2026-12-17 + deploy_topology.yaml；旧 yonaa 兼容由运维按需单独立项 |
| 2026-12-20 | AI Assistant | **L21 21.4 M10c where-used 收口**: `RuleOpsService` 新增 `_where_used_rule_sets` 扫描目标 BO YAML `rules` 引用并接入 `custom_field` where-used（`group='rule_sets'`，`bo_yaml:` 键）；新增 `test_rule_m10c_where_used_rule_sets.py`；`packages` 分组因 CP 账本缺少目标键暂缓，`rule_key` 维持三类决策目标；drift 基线两处历史列清理暂缓 |
| 2026-11-17 | AI Assistant | **L19 期初建模 19.1.1/19.1.2/19.1.3 完成**: 新增 v285 控制参数 `inventory_enable_date` / `inventory_initialization_closed`；调整单创建/过账/红冲三处闸门（期初日期 < 启用日期 ≤ 正常单据日期，初始化结束后禁止新增/过账/红冲期初）；删除未接线的 `InventoryOpeningService` 及其测试，期初唯一写入口收敛为 opening 调整单 |
| 2026-10-26 | AI Assistant | **新增 L18 元模型驱动架构治理**: 按「YAML → registry → DDL → 菜单/权限/UI」四段链路评估出 9 项（P0 2 项 / P1 5 项 / P2 2 项），含证据基线（drift_report 陈旧、table_prefix 未实现、菜单双写入者、DDL 双通道、死声明、设计态/运行态双轨、模块约束无执行点、无对象继承、规则型 BO 口径不一致）与推进顺序 |
| 2026-07-13 16:40 | 协调智能体 | **审计恢复方向确认 + multipart 污染修复 + P0 升级** (TODO_LONGTERM.md v2)<br/>- 创建 `docs/HANDOFF_object_recovery.md` 接手文档 (L13 阶段 1-3)<br/>- 实测: AM-ROLE audit_logs 主实体 100% 完整, 关联 26/28 (缺 2)<br/>- 实测: 4 个 audit 缺口 (role_menu + role_dim_scope 完全无 audit)<br/>- **L8.5 紧急 P0 (新)**: multipart 污染 bug, 影响今天 4 个文件 (2 zip + monitor_prod.py + verify_deployment.py)<br/>- 临时修复 3 个文件 (移除 multipart 头), v002 zip 清理后 82286200 字节<br/>- **L11.3 升级**: DELETE 二次确认 + L13 强绑定<br/>- **新增 L15 (监控) L16 (SSH) L17 (部署前检查)**<br/>- L8.2 observability /api/upload_multi 待二次确认 (可能与 L8.5 是同一个 bug) |
| 2026-07-13 15:30 | AI Assistant | **3 个 P0 小步完成** (V007.49-B):<br/>- `5e750ba` fix(tools): rebuild_zip.py V007.49-B 自动同步 meta/ + git HEAD 对账<br/>- `3e3c202` fix(tools): rebuild_zip.py ROOT 自适应 (deploy_bundle 路径下向上 2 层)<br/>- `a6aaee0` feat(core_service): /api/upload 增加契约校验 (verified_size + md5)<br/>- `71db29b` feat(tools): post_deploy_check.py - 3 层对账 (HEAD vs bundle vs zip vs remote)<br/>首次 post_deploy_check.py 运行发现 deploy_bundle/ vs git HEAD 3 文件 drift |
| 2026-07-13 14:00 | AI Assistant | **基础设施深度分析** + 新增长期 TODO (本文 L8-L13) |
| 2026-07-13 11:30 | AI Assistant | **第二次部署完成** - deploy-v20260713_002 (BUG-V061 修复版) - AM-ROLE 角色删除 28 条引用清空验证成功 |
| 2026-07-13 11:30 | AI Assistant | **部署完成** - deploy-v20260713_001 已发布到生产 v20260712_001 → v20260713_001。<br/>- Phase 1.5 自动触发: menu_permissions +0/~7, menus +0/~7 (bo_bindings)<br/>- 业务验证: arch-data 32 perms, SCMEDIT 拥有 relationship:create<br/>- 监控: 13/13 services UP, 8/8 ops_scheduler tasks OK, disk_check 100/100 |
| 2026-07-12 | AI Assistant | 创建（基于 BUG-V056/V060 复盘） |

---

## L8: 上传契约与"假成功"防护 (工作日: 0.5-1d)

> **归档说明（2026-12-20 陈旧待办复核）**：L8–L17 为 2026-07-13 yonaa 部署事件遗留的运维/部署待办（core_service/upload、PrivateTmp、rebuild_zip、monitor_prod、SSH、audit_recovery、deploy_service 等）。当前部署/运维事实与门禁 SSOT 已迁移为 `docs/specs/spec-ops-topology-deploy-infra-2026-12-17/spec.md` + `tools/config/deploy_topology.yaml`（启停/备份/告警/发布按该体系）；本节仅保留历史证据，**不再作为活跃待办排期**。若仍需兼容旧 yonaa 通道（`tools/rebuild_zip.py`、`tools/post_deploy_check.py`、`tools/unzip_safe.py` 仍在库），由运维按需单独立项，不混入 L18–L21。

> **状态**: ✅ P0 部分已实现 (a6aaee0) | ⚠️ **新发现 P0: multipart 污染**

| 子任务 | 工作量 | 优先级 | 状态 |
|--------|--------|--------|------|
| 8.1 core_service /api/upload 增加 verified_size + md5 字段 | 0.5d | P0 | ✅ DONE (a6aaee0) |
| ~~8.2 observability /api/upload_multi 假成功 bug 修复~~ | 0.5d | ~~P0~~ | ❌ 误诊, **已重新归类 L8.7** |
| 8.3 所有上传路径统一契约 (write → read-back → compare) | 1d | P1 | TODO |
| 8.4 upload 客户端工具校验返回值 (verified_size == size) | 0.5d | P1 | TODO |
| **8.5 multipart 污染 bug 修复 (客户端发 multipart, server 不解析直接写入)** | 1d | **P0** | **TODO 紧急** |
| 8.6 修复工具 `unzip_safe` (检测 zip 头是否被污染) | 0.5d | P1 | TODO |
| **8.7 systemd PrivateTmp 隔离导致"假成功"修复 (重新归类自 L8.2)** | 1d | **P0** | **TODO 紧急** |
| 8.8 所有服务加 `/api/isolation_check` 端点 (验证 PrivateTmp 状态) | 0.5d | P1 | TODO |

**L8.2 → L8.7 重新归类说明 (2026-07-13 19:05 实测确认)**:
- ❌ **原 L8.2 误诊**: "observability /api/upload_multi 报告 200 但实际未写盘"
- ✅ **真正根因**: **systemd PrivateTmp 隔离**
  - 13 个 yonaa 服务都用 `PrivateTmp=yes` (systemd 隔离 `/tmp`)
  - 上传写到 `/tmp/systemd-private-<UUID>-<service>.service-XXX/tmp/`
  - 外部 `ls /tmp/` 看不到, 看起来"假成功"
  - **服务重启时隔离区清空** → 文件消失
- **实测证据** (今天 19:07):
  - 上传 `/tmp/immediate_test_1.txt` 返回 200 + contract=ok
  - 外部 `ls /tmp/immediate_test_1.txt` → 不存在
  - 内部实际路径: `/tmp/systemd-private-52d13d07be9c4e9aa3dc3381cb306d02-core_service.service-VurR9W/tmp/immediate_test_1.txt`
  - **所以不是"假成功"而是"在隔离区成功"**
- **修复方案**:
  - **方案 A** (推荐, 0.5d): 关闭 core_service / log_service / observability 的 `PrivateTmp=yes`, 让 `/tmp` 共享
  - **方案 B** (备选, 1d): 上传时强制写到 `/opt/app/tmp/` (非隔离目录)
  - **方案 C** (治标, 0.1d): 文档说明 `/tmp` 是隔离的, 部署脚本需 `--no-isolation` 启动
- **影响范围**:
  - ✅ 之前所有"假成功"上传实际**都成功写盘了** (在隔离区), 部署可能正常
  - ⚠️ 但**部署工具的逻辑有 bug** — 因为上传后没在隔离区 unzip, 可能 unzip 的是旧版
  - 这解释了为什么有些部署"看起来成功但代码没更新"

**L8.5 详细说明 (2026-07-13 16:30 实测)**:
- **bug 描述**: 客户端发 `multipart/form-data` body, server `/api/upload` 只读 `Content-Length` 字节直接写入文件，**不解析 multipart boundary**。结果: 文件被 multipart 头污染 (如 `--CoreUploadBoundary777\r\n...`)
- **影响** (本次部署事件):
  - `/opt/app/deploy-v20260713_002.zip` 被污染 149 字节 (今天 11:30 部署的 BUG-V061 修复版本!)
  - `/opt/app/deploy-v20260713_007.zip` 被污染 149 字节 (新打包的 V007.49-B 修复版本)
  - `/opt/app/shared/monitor_prod.py` 被污染 140 字节 (生产监控工具!)
  - `/opt/app/shared/verify_deployment.py` 被污染 145 字节 (部署验证工具!)
- **已临时修复** (2026-07-13 16:35 协调智能体): 3 个关键文件已 `unzip_safe` 清理, v002 zip 清理后大小 82286200 字节 (移除 149 字节 multipart 头)
- **根本修复** (开发智能体):
  - **客户端**: 改用 `Content-Type: application/octet-stream`, body 是 raw file content
  - **server 端**: 检测 multipart boundary, 解析 `Content-Disposition: form-data; filename=...`, **只写 boundary 后的数据**
  - **向后兼容**: raw body (无 boundary) 仍直接写入
- **L8.6 unzip_safe 工具**: 上传后立即检测文件 magic number (zip: `PK\x03\x04`, .py: `"""` or `import` 等), 不匹配则拒收或自动剥离
- **L8.6.1**: 部署前自动检查所有 zip/py 文件 magic number, 部署历史 zip 也清理 (今天已清理 001/002/007)

---

## L9: rebuild_zip.py ROOT 自适应 + meta/ 同步 (工作日: 0.5d)

> **状态**: ✅ P0 部分已实现 (5e750ba + 3e3c202)

| 子任务 | 工作量 | 优先级 | 状态 |
|--------|--------|--------|------|
| 9.1 ROOT 自适应 (deploy_bundle/tools/ 路径下向上 2 层) | 0.1d | P0 | ✅ DONE (3e3c202) |
| 9.2 同步 meta/ 关键文件 (action_executor / init_menu_permissions / server) | 0.2d | P0 | ✅ DONE (5e750ba) |
| 9.3 完成后对账 (deploy_bundle/ vs git HEAD) | 0.1d | P0 | ✅ DONE (5e750ba) |
| 9.4 自动 rebuild 后重建 deploy_bundle 副本 | 0.1d | P1 | TODO |

**修复 bug**: rebuild_zip.py 只同步 tools/ 不同步 meta/, BUG-V061 漏部署根因

---

## L10: post_deploy_check.py 三层对账 (工作日: 1d)

> **状态**: ✅ P0 已实现 (71db29b)

| 子任务 | 工作量 | 优先级 | 状态 |
|--------|--------|--------|------|
| 10.1 L1: git HEAD vs deploy_bundle/ | 0.2d | P0 | ✅ DONE |
| 10.2 L2: deploy_bundle/ vs zip | 0.2d | P0 | ✅ DONE |
| 10.3 L3: zip vs /opt/app/deployments/ (远程) | 0.3d | P0 | ✅ DONE |
| 10.4 部署前自动跑 (在 deploy.sh 末尾调用) | 0.2d | P1 | TODO |
| 10.5 部署后 5 分钟自动跑 + 不通过告警 | 0.5d | P1 | TODO |

**修复 bug**: 用户测试 BUG-V061 时才发现漏部署, 应在部署时自动发现

---

## L11: 部署溯源与审计 (工作日: 1-2d)

| 子任务 | 工作量 | 优先级 | 触发原因 |
|--------|--------|--------|----------|
| 11.1 部署完成后写入 `/opt/app/deployments/LAST_DEPLOY.json` (含 deploy_id, who, when, commit_list, zip_md5) | 0.5d | P1 | 事后无法追溯"当前在跑什么" |
| 11.2 core_service 接收 X-Agent-Id header, 写入 audit_log | 0.5d | P1 | 多 AI 操作责任不清 |
| **11.3 危险操作 (DELETE) 二次确认 header** | 0.5d | **P0 升级** | 误删 AM-ROLE 角色事件 (今天 16:01) |
| 11.4 软删除优先 (deleted_at 列), 关键实体可恢复 | 1d | P1 | 数据恢复靠手工 SQL (已由 L13 替代) |

**L11.3 紧急性升级理由** (2026-07-13):
- AM-ROLE 删除测试事件中, 二次确认可阻止 AI 在 16:01 重复删除已恢复的角色
- L13 接手文档 (HANDOFF_object_recovery.md) 应与 L11.3 强绑定: 恢复前必须强制 X-Confirm-Delete (避免误恢复)

---

## L12: 远程 Shell 能力增强 (工作日: 2-3d)

| 子任务 | 工作量 | 优先级 | 触发原因 |
|--------|--------|--------|----------|
| 12.1 SSH 持续失败的根因调查 + 修复 | 1d | P0 | 整个部署靠 HTTP exec 兜底 |
| 12.2 /api/exec 支持 shell session (cd X && Y) | 1d | P1 | 每条命令都要发完整 bash 脚本 |
| 12.3 /api/exec 命令白名单 + 审计 | 0.5d | P1 | 当前能 rm -rf / |
| 12.4 /api/upload 路径白名单精简 | 0.5d | P2 | 当前过宽 |

---

## L13: 数据库子集 PIT 恢复 (工作日: 2d)

> **状态**: 🎯 接手文档已就绪, 待开发智能体执行
> **接手文档**: `docs/HANDOFF_object_recovery.md` (2026-07-13 创建)
> **实测基础**: AM-ROLE id=1201 删除事件 + audit_logs 完整快照

| 子任务 | 工作量 | 优先级 | 状态 |
|--------|--------|--------|------|
| 13.1 audit_logs 缺口补全 (role_menu + role_dim_scope + role_permissions 2 条) | 0.5d | P0 | TODO (接手文档阶段 1) |
| 13.2 audit_recovery.py 通用恢复框架 (find/preview/restore API) | 1d | P0 | TODO (接手文档阶段 2) |
| 13.3 HTTP API 集成 (dbops_service 加 3 端点) | 0.5d | P0 | TODO (接手文档阶段 3) |
| 13.4 audit_coverage_check.py 自动覆盖率检测 (CI 用) | 0.5d | P1 | TODO |
| 13.5 admin UI (Vue 审计恢复页面) | 1d | P2 | TODO (接手文档阶段 4) |

**实测数据** (2026-07-13 16:35):
- AM-ROLE 主实体恢复: ✅ 100% 完整
- role_permissions 恢复: ⚠️ 26/28 (缺 2 条待查)
- role_menu_permissions 恢复: ❌ 0% (audit 缺口)
- role_dimension_scopes 恢复: ❌ 0% (audit 缺口)

**触发原因**:
- 误删 AM-ROLE 角色 2026-07-13 16:01, 靠 backup 整库恢复
- audit_logs 实际已经有 95% 完整快照, 仅需补 4 个缺口 + 写 1 个恢复框架

**关联**: L11.3 (恢复前必须 confirm) + L8.5 (audit 缺口补全时上传不要用 multipart)

---

## L14: deploy_service 新建 (工作日: 3-5d)

> **架构铁律**: core_service 已 500 行, 不能再加新端点

| 子任务 | 工作量 | 优先级 |
|--------|--------|--------|
| 14.1 创建 deploy_service.py (9205), 独立 token + watchdog | 1d | P1 |
| 14.2 /api/deploy/start (接收 zip + commit 列表, 创建 deploy_id) | 0.5d | P1 |
| 14.3 /api/deploy/status (查询 6 状态机) | 0.5d | P1 |
| 14.4 /api/deploy/rollback (一键回滚) | 1d | P1 |
| 14.5 /api/deploy/history | 0.5d | P2 |
| 14.6 集成 post_deploy_check.py 到 /api/deploy/verify | 0.5d | P1 |

**4 问检查清单**:
- Q1 元能力？勉强算, 依赖 git/db/zip, 属于"组合能力"
- Q3 行数 < 500? 会超过, 必须独立
- Q4 独立部署? 是
- **结论**: 必须独立

---

## L15: 监控工具随架构演进 (工作日: 0.5d)

> **触发原因** (2026-07-13): `monitor_prod.py` 还在用 `/api/services/status` 端点, 但 core_service V2.0 已拆分到 config_service

| 子任务 | 工作量 | 优先级 | 状态 |
|--------|--------|--------|------|
| 15.1 更新 monitor_prod.py 端点列表 (core_service V2.0 + 4 问铁律) | 0.2d | P1 | TODO |
| 15.2 增加 post_deploy_check 集成 (部署后自动跑) | 0.1d | P1 | TODO |
| 15.3 增加 audit 覆盖率检查 (audit_coverage_check.py) | 0.2d | P1 | TODO |

**当前监控盲点**:
- ❌ core_service /api/services/status (404) — 已拆分, 监控没更新
- ❌ post_deploy_check 跑没跑 — 没强制集成
- ❌ audit_logs 覆盖率 — 没检查

---

## L16: SSH + 远程能力根因 (工作日: 1d)

> **触发原因** (2026-07-13): SSH 持续 Connection reset, 整个部署靠 HTTP 兜底
> **最新状态** (2026-07-13 16:35): SSH 服务正常 LISTEN 0.0.0.0:22, 客户端问题

| 子任务 | 工作量 | 优先级 | 状态 |
|--------|--------|--------|------|
| 16.1 Windows 端 SSH key 有效期检查 | 0.25d | P0 | TODO |
| 16.2 SSH 连接 timeout 调优 (现 ConnectTimeout=10s 太短) | 0.25d | P0 | TODO |
| 16.3 HTTP 兜底 + SSH 双通道自动切换 (log_service) | 0.5d | P1 | TODO |

**当前根因分析** (2026-07-13):
- `netstat -tln`: tcp 0.0.0.0:22 LISTEN ✓
- Windows 端 `ssh user@172.20.59.7`: Connection reset
- **可能原因**: (1) Windows SSH key 过期 (2) known_hosts 错误 (3) MTU/防火墙
- **绕过方案**: 用 log_service:9101 /api/exec 兜底 (今天已成功)

---

## L17: 部署前自动检查 (工作日: 0.5d)

> **触发原因** (2026-07-13): 今天多次部署都是"先部署, 再发现问题", 应该 deploy 前自动检查

| 子任务 | 工作量 | 优先级 | 状态 |
|--------|--------|--------|------|
| 17.1 部署前检查 deploy_bundle/ == git HEAD (drift detection) | 0.2d | P0 | 部分已有 (L10) |
| 17.2 部署前检查目标文件 magic number (zip: PK\x03\x04, .py: import/""") | 0.1d | P0 | TODO (新) |
| 17.3 部署前检查 zip 内必需文件清单 (MANIFEST + 关键 .py) | 0.1d | P1 | TODO |
| 17.4 部署前 dry-run (本地解压验证) | 0.1d | P1 | 已部分实现 (rebuild_zip.py) |

**今天发生的"部署后才发现"问题**:
- 16:01 AM-ROLE 删除测试才发现 BUG-V061 没部署
- 16:15 core_service 污染才发现 core_service.py 被 multipart 头破坏
- 16:25 monitor_prod.py 污染才发现

**改进**: 部署前 5 秒跑自动检查, 失败则 abort 部署并打印修复建议

---

> **↑ L8–L17 归档区结束（2026-12-20）**；以下 L18 起为当前活跃/受控待办。

## L18: 元模型驱动架构治理 (工作日: 6-10d)

**目标**: 让「YAML 声明 → registry → DDL 物化 → 菜单/权限/UI 派生」四段链路可度量、可校验、单一权威

> 评估口径: 以元模型驱动架构的四段链路为基准，逐段检查「声明是否生效、是否有唯一权威、是否可自动发现漂移」。
> 进展（2026-12-20）：**18.1–18.9 全部完成**。18.6 权威口径：YAML + guarded sync（`guarded_sync_schema` 声明哈希守卫）作为 SQLite 基座 DDL 唯一生成入口（启动禁止裸 `sync_schema_from_meta`）；迁移作为增量变更通道，必须通过 `migration_equivalence --check` 与基座 schema 对账并纳入 `metadata_gate`，不再作为第二 DDL 生成源。18.1 drift_check 修复系统列误报（tenant_id/uid/updated_at 按生成器规则归一）、跳过视图/写锚/运行期表、真正使用 `--local`、非严格不阻断；新增存量基线 `meta/tools/drift_check_baseline.json`（仅 `permission` / `permission_set_dimension_scope` 遗留列，新增 drift fail-closed），`.drift_report.json` 以 fresh DB 刷新，CI 新增 `Schema drift guard` 步骤；18.2 采用显式「单库裸表名」约束：`schema_lint` 新增 LINT-9 全局物理表名唯一性（`table_prefix` 仍保留作未来独立库形态扩展点），守卫测试 `test_drift_and_table_naming.py`；18.3 `skip_auto_menu` 已实现并测试（旧证据过期），删除死字段 `MetaField.data_quality_rules`；18.4 复核确认既有「自动菜单 `INSERT OR IGNORE`(auto_generated=1) → 手工声明 UPSERT 覆盖(auto_generated=0)」的按行归属与启动顺序语义（`server.py` 先 auto 后 manual；手工声明为最终权威、stale 清理只删手工行）；18.5 `allowed_platform_modules` 已在 `app_loader` 加载期强制（APP-002 + `test_platform_gates_all.py` FR-011），旧证据过期。

| 子任务 | 工作量 | 优先级 | 状态 |
|--------|--------|--------|------|
| 18.1 漂移可度量: drift_check 常态化 (CI/启动自检 + 报告入库) | 1d | P0 | ✅ DONE (2026-12-20) |
| 18.2 撞表检测: `table_prefix` 落地或显式断言「单库裸表名」约束 | 1d | P0 | ✅ DONE (2026-12-20，显式单库裸表名约束) |
| 18.3 死声明清理: `data_quality_rules` / `skip_auto_menu` 二选一（实现或删除） | 0.5d | P1 | ✅ DONE (2026-12-20) |
| 18.4 菜单单一权威: 收敛 `menu_auto_generator` 与 `init_menu_permissions` 双写入者 | 1.5d | P1 | ✅ DONE (2026-12-20，按行归属单写 + 顺序/覆盖语义显式化) |
| 18.5 平台模块约束执行点: `allowed_platform_modules` 落到加载期断言 | 0.5d | P1 | ✅ DONE (既有实现，复核确认) |
| 18.6 DDL 权威收敛: 启动 sync 与冻结迁移二选一（迁移优先，sync 降级为校验） | 2d | P1 | ✅ DONE (2026-12-20，基座 DDL 仅走 guarded sync；迁移走等价性门禁对账) |
| 18.7 设计态/运行态同步契约: `business_objects` 表与 BO YAML 的字段对齐规则 | 1d | P1 | ✅ DONE (2026-12-20，fresh drift 复核对齐；剩余 permission 历史列入 baseline) |
| 18.8 对象继承/组合: `aspects` 之外评估 `extends`，消 138 对象重复声明 | 2d | P2 | ✅ DONE (2026-12-20，评估维持 aspects；LINT-10 禁止 extends/inherits) |
| 18.9 规则型 BO 暴露口径统一: 菜单/权限策略按对象类别收敛 | 0.5d | P2 | ✅ DONE (2026-12-20，口径：菜单暴露只由显式 UI 元数据+手工声明决定，不按命名推断；守卫 `test_l18_meta_policy.py`) |

**关键证据（评估基线）**:

- **18.1**: `meta/schemas/.drift_report.json` 为 git 跟踪的静态快照，`yaml_objects_scanned: 79` / `yaml_objects_with_drift: 36`，mtime 2026-10-11；而 `meta/schemas` 当前已有 138 个 YAML —— 报告本身已陈旧。`meta/tools/drift_check.py` 仅手动 CLI，无 CI/启动调用；`meta/tests/test_yaml_single_source_of_truth.py` 只断言 `export_visible` 默认值、字段语义、associations、detail tabs，**不是** yaml↔DB↔UI↔菜单↔权限 全链路 conformance。
- **18.2**: `table_prefix` 全仓未实现（仅 `sql_adapters.py:244` 同名无关参数 + `init_menu_permissions.py:1141` 注释），多应用默认同库裸表名，撞表只能事后发现。
- **18.3**: `meta/core/models.py:530 data_quality_rules` 全仓唯一引用；`skip_auto_menu` 在 `menu_auto_generator.py:290` 被读取，但 `parse_ui_view_config` 不写入、`UIViewConfig` 无该字段 → 恒 False。
- **18.4**: 启动序列 `meta/server.py:618 menu_auto_generator.persist_to_db()` + `:623 init_menu_permissions()` 两个写入者写同一批 `menus` / `menu_permissions`（`app_builder.py:356`、`:625-626` 同模式），写入用 `INSERT OR IGNORE`，冲突时无告警。`init_menu_permissions.py` 约 2481 行 / 54 个 menu_code / 25 个 `-list`。
- **18.5**: `allowed_platform_modules` 在 `app_loader.py:194` 声明、`:533` 解析，**无任何消费点**；模块越界无断言。
- **18.6**: DDL 双通道 —— 启动自动 `sync_schema_from_meta`（`app_registry.py:381`、`manage_api.py:50-54`、`schema_generator.py:471-474`）+ 100 个 .py 迁移（另有 3 个 .sql）。
- **18.7**: `business_objects` 表存在 YAML 未声明的 12 列（`updated_at/product_code/version_code/service_module_code/domain_name/sub_domain_name/service_module_name/version_name/relation_count/bo_category/bo_sub_category/category_config`），`menu` 表多 4 列；另有 `party_archive`/`party_internal` 在报告中 `exists: false`、`missing_columns` 全字段。
- **18.8**: `meta/schemas` 全量 `extends/inherits` 0 命中；`_action_groups.yaml` 的 `includes:` 是操作组组合而非对象继承；复用仅靠 `aspects`（约 60 个对象用 `audit_aspect`）。
- **18.9**: 同类「规则型」对象菜单策略不一致 —— `permission_rule` 有表无菜单，`rate_type` / `allocation_rule` 有菜单。

**建议推进顺序**:

1. 18.1（漂移可度量）→ 18.2（撞表检测）—— 先让问题可见
2. 18.3（死声明清理）+ 18.4（菜单单一权威）—— 低风险高收益
3. 18.5（模块越界断言）→ 18.6（DDL 权威收敛）→ 18.7（同步契约）
4. 18.8 / 18.9 —— 登记待评估

**收益**:
- 元模型声明与运行时事实可自动对账，不再依赖人工复查
- 消除双写入者 / 双通道导致的不确定性
- 死声明与无执行点的约束不再误导后续开发

---

## L19: 期初建模（Opening）— 研究结论与待办

> 日期: 2026-11-17 | 来源: SAP / Oracle / NetSuite / Dynamics / Workday / Salesforce / 金蝶 对照研究
> 关联: `docs/specs/spec-doc-flow-end-to-end-2026-11-05.md`（期初归 C 类）、`docs/specs/spec-sales-order-billing-object-model-2026-11-07.md`（§25 收付款/核销）、`docs/handoffs/HANDOFF_20261109_sap_payment_clearing_research.md`

**研究结论**: 不新增"期初 XX 单"独立对象。行业共识 = 域内 opening 类型/来源 + 横切期初批次 + 期间/启用状态。当前库存已有 `inventory_adjustment.adjustment_type='opening'`，方向正确；缺口是闸门、入口收敛与财务域地基。

### 19.0 现状

| 项 | 现状 |
|---|---|
| 库存期初单据 | ✅ `inventory_adjustment(adjustment_type='opening')`，含 draft→posted→reversed、独立权限、序列号建档 |
| 批量导入 | ✅ 已收敛：`InventoryOpeningService` 删除，期初只能走 `inventory_adjustment(opening)` 单据（v285） |
| 期初闸门 | ✅ 已实现（v285）：`inventory_enable_date` + `inventory_initialization_closed`；`document_invariants.py` 的 `period_closed`（D7）仍属财务期间，未动 |
| 财务域 | ⚠️ `customer_invoice` / `vendor_invoice` 已有 `document_type_id` + 会计属性；无 GL / 日记账 / 付款 / 固定资产对象 |
| 库存估值 | ❌ `inventory_transaction` / `inventory_balance` 只有数量，无金额/成本 |

### 19.1 当前可做（库存域，独立于财务立项）

| # | 事项 | 优先级 | 验收 |
|---|---|---|---|
| 19.1.1 | 期初闸门：启用日期 + 结束初始化状态；opening 单据日期必须早于启用日期，结束后禁止新增期初/反向 | P0 | ✅ DONE（v285：`inventory_enable_date` / `inventory_initialization_closed`，创建/过账/红冲三处拦截） |
| 19.1.2 | 入口收敛：`InventoryOpeningService` 二选一——接线到 opening 调整单，或删除 | P1 | ✅ DONE（已删除服务与仅测试引用；期初唯一写入口 = opening 调整单） |
| 19.1.3 | 批次反向/审计：明确导入批次只能通过 opening 调整单红冲，或补批次反向 API | P1 | ✅ 口径确定：批次概念随 19.1.2 消失，期初按单据红冲（`adjustment:{no}` → `reversal:{no}`，单事务无半批） |

### 19.2 财务立项后再做

| # | 事项 | 前置 |
|---|---|---|
| 19.2.1 | `fiscal_period` 期间状态（open/closed/permanently_closed）+ 账簿/法人启用状态 | 财务域立项 |
| 19.2.2 | `opening_run` 期初批次对象（scope / 状态机 / 笔数金额汇总 / 一键反向 / 对平校验） | 19.2.1 |
| 19.2.3 | AR/AP：给 `customer_invoice` / `vendor_invoice` 加 `OPEN` 单据类型 + `opening_run_id`；opening 作为结算链路根节点接入 doc_flow | 19.2.2 |
| 19.2.4 | FA：新增 `fixed_asset` + `asset_transaction`（OPENING/LEGACY），对标 SAP AS91 | 19.2.1 |
| 19.2.5 | 库存估值字段（金额/成本/币种）+ 期初金额与 GL 对平 | 19.2.1 |
| 19.2.6 | 多账簿/多币种期初折算（对标 Oracle Opening Balance Initialization） | 19.2.3/19.2.4 |

### 19.3 明确不做

- ❌ 新增"期初采购入库单 / 期初销售出库单 / 期初应收单"等平行对象；
- ❌ 现在预建 `opening_run` / `fiscal_period` / `fixed_asset` 空壳；
- ❌ 把所有期初一刀切归 doc-flow C 类（AR/AP 期初是结算根，应接入）。

---

## L20: 租户级类型字典 / 转单规则 / 相邻对象打包评估（2026-12-19 记录）

> 来源：M9c Rule Package / ALM 研究与后续确认，详见
> [research-m9c-rule-package-alm-value-2026-12-19.md](./specs/research-m9c-rule-package-alm-value-2026-12-19.md) §6.6–§6.9、§7 补充研究、
> [ADR-0002-rule-package-alm-boundary.md](./adr/ADR-0002-rule-package-alm-boundary.md) D5、
> [ADR-0003-customizing-transport-and-doc-conversion-boundary.md](./adr/ADR-0003-customizing-transport-and-doc-conversion-boundary.md)。
> 状态：20.1 已确认租户级；20.2/20.4/20.5 已完成（2026-12-19）；20.3/20.6 已完成（2026-12-20，随 CD-4/CD-5/CD-6 运行时接线）；不属 M9c 规则包范围。
> 后续研究与实施计划：`docs/specs/research-ai-coding-layered-delivery-2026-12-19.md`、`docs/specs/spec-layered-config-delivery-ai-coding-2026-12-19.md`（L0-L5 分层、扩展包 Extension Package 复合交付与命名/子类/upgrade_policy、AI Coding 与迁移部署、AI-L0..AI-L11 + CD-1..CD-6 任务计划、§9 决策快照）。component 清单/契约/优先级/任务/决策以该 spec §3/§6.1/§7/§9/§12/§13 为文档 SSOT，TODO 只做状态与链接。

- [x] **20.1 `type_definitions` 是否改租户级 — 决策**：**已确认需要租户级（2026-12-19）**。现状无 `tenant_id`、硬编码在 `PLATFORM_TABLES`，`document_type`/`line_type` 为 `tenancy: shared` 视图；后续按租户级配置字典改造，平台保留标准模板/基线，租户开通时复制；不进入 M9c `rule_package`。
- [x] **20.2 20.1 已确认租户级 — 数据模型与迁移（已完成 2026-12-19，CD-2）**：新增代码迁移 `meta/migrations/v620__type_definitions_tenant.py`：加 `tenant_id`、存量回填、唯一键改 `(tenant_id, scope_bo, level, code)`、`document_type`/`line_type` 视图去 `tenancy: shared` 并租户感知；同步 `tenancy.py` 分类、`type_definition_guard_service`、行类型 resolver 缓存、权限/种子/测试；租户开通时从平台模板复制基线类型（`default_type_id` 同租户重映射、`number_sequence_id` 绑定租户序列）。
- [x] **20.3 类型字典交付方式（已完成 2026-12-20）**：不进入 M9c `rule_package`；走“代码迁移（DDL+回填）+ 租户初始化/配置种子包”（dry-run、幂等 upsert、默认 preserve/skip 保留租户修改、`revert/replace/delete` 显式审批；依赖顺序：类型字典 → 属性字典 → 编号/控制参数 → `line_type_assignment`/`doc_conversion` → 决策表/变体；见 spec §9 决策 2/5）。**进展（2026-12-19）**：代码迁移 `v620` 与 `meta/core/type_dictionary_tenant.py` 已完成（CD-2），配置包侧契约前置 `customizing_package.py` / `extension_package_contract.py` 与虚拟分发仿真已落；**补充（2026-12-20）**：CD-4 运行时包导入器与 `type_dictionary` 写库适配器已接 `package_deployments` 账本/API/UI 最小页签，Export 支持确定性 CP zip 回灌。
- [x] **20.4 `doc_flow_rule` 租户级与 Document Conversion / Copy Control 归一（已完成 2026-12-19，CD-3）**：`doc_flow_rule` 已按 CD-3 迁入 `meta/schemas/doc_flow_rule.yaml` 并支持 `tenant_id=0` 平台默认 + 租户覆盖（`v621` + `doc_conversion_contract.py`），`doc_flow_edges` 保持运行数据不进包；确认 `doc_type copy control` 属于 Document Flow 转单链路的配置侧，统一升级 `doc_flow_rule` 为租户级/平台默认+租户覆盖的 Document Conversion（Copy Control）规则 owner，承载下推/拉单、分拆合并、过滤、公式/字段映射（声明式表达式）；hooks/VOFM 式例程归代码扩展层。同步评估通用 `/api/v2/doc-flow/derive` 与专属 `create_from_*` 服务的收敛（CAP-10：先抽共用助手，字段映射声明式化列为二期）。
- [x] **20.5 未来 `doc_type copy control` — 已决策归一**：**不新建平行 copy control 表/引擎（2026-12-19）**；按 20.4 并入 `doc_flow_rule`/Document Conversion 配置语义，作为未来 Customizing Transport 的 `doc_conversion` component；VOFM 式脚本例程归代码扩展层，不进包。
- [x] **20.6 通用 Customizing / Config Package（轻量 Export/Import，原 Transport 语义）— 已完成 2026-12-20（契约前置 + CD-4 运行时 + CD-5/CD-6 适配器 + UI 最小页签；AI-L4r 种子运行时、AI-L6r 扩展包完整升级/回滚、AI-L8 发布列车/feature flag、AI-L9r 健康/告警/备份联动均已完成；CD-6 属性值层遗留风险见 spec §13.5；补齐方案/任务清单见 spec §14）**：按 ADR-0003、ADR-0004 与 spec §15.15 设计通用 zip/manifest、版本、hash、scope/依赖、dry-run/compare、plan/apply/result/audit 外壳；**不建 SAP CTS 式 Transport Request/传输层/TMS/传输锁**；Rule Package 仅作为 `rule_model` component；component 封闭集合（含 `type_dictionary` / `attribute_dictionary` / `doc_conversion` 等）以 `spec-layered-config-delivery-ai-coding-2026-12-19.md` §3.2 为文档 SSOT；种子类幂等 create/update、默认不自动删除、`preserve/skip` 保留租户修改，规则类复用 draft→activate/rollback，分账本/分失败策略；主数据种子、平台应用元数据、业务单据/edges、代码 hooks 不入包。任务拆解 CD-1..CD-6 见 spec §15.15.5 与 `spec-layered-config-delivery-ai-coding-2026-12-19.md` §7/§9。**进展**：`meta/core/customizing_package.py` 已落 owner registry/生成 JSON Schema/canonical zip + MANIFEST.sha256/依赖拓扑/scope/零写入 plan；`meta/core/upgrade_preview_contract.py` 已落预测处置与审阅契约；`meta/core/extension_package_contract.py` 已落 AI-L6 扩展包复合 manifest/物理子包拆分/升级策略/零写入 plan 契约（`test_extension_package_contract.py`），并以纯内存虚拟分发仿真 `test_virtual_extension_distribution.py` 验证安装/升级保留/双改人工合流/显式审批回滚/种子独立轨/跨租户隔离/push 与账本契约；2026-12-19 用户授权门禁后已落 `package_deployments` schema/v624 迁移、`rule_package_delivery_service` 账本与 plan/apply、`rule_center_api` 包交付四端点及服务/API 测试（写库适配器仅 `type_dictionary`/`doc_conversion`；含 code_extension 与未接适配器组件 fail-closed，种子保持独立轨）；Export 运行时（`/packages/export` 租户配置行 → 确定性 CP manifest zip 并可回灌 plan/apply）已落；写库适配器已接 5 类已有 owner 的组件（清单以 `meta/core/customizing_package.py` owner registry 为准；控制参数/行类型分配经 `RuleConfigPublishService` draft→publish），CP 契约前置允许可空业务键维度缺省；2026-12-20 补 `attribute_dictionary`（定义/范围走 `AttributeLintService` 校验、物料组模板走 `ItemGroupAttributeService.upsert`）与 `rule_model`（决策表聚合子行、命名决策/变体经 `RuleConfigPublishService`、自定义字段经 `RuleCustomFieldService`）适配器，Export 支持多实体组件只导出有行实体；CD-4 UI 最小页面已落（规则中心 `package_delivery` 页签：导出/plan/apply/账本）；2026-12-20 CD-6 已完成：`meta/core/attribute_origin.py` 声明三层 `origin`（platform < extension < tenant）与 provenance 字段唯一真源，属性定义/范围/物料组模板 schema + `generated_schema*.sql` + `v626` 迁移（SQLite/PG）补 `origin`/`source_package_code`/`source_package_version`、回填平台行并重建含 origin/package 维度的唯一键；`AttributeScopeService`/`AttributeProvider`/`ItemGroupAttributeService`/`AttributeLintService` 按三层优先且同层 `item_group > object` 解析，同租户同 code 允许 baseline 与 override 并存、按层取生效行；包交付 `attribute_dictionary` 适配器物化扩展基线到目标租户行（origin=extension + source_package provenance），升级只更新基线行、保留租户覆盖、Export 只导出本租户生效层且 provenance 不入包；scope 引用按属性 code 跨租户重映射；测试覆盖区间 `meta/tests/service/attribute/test_attribute_layered_origin.py` 与包交付 CD-6 用例。

---

## L21: 规则模型收尾受控项（2026-12-19 记录）

> 来源：M9b/M10a/M10c/M9c-0/M10b-0 收尾复审；2026-12-20 头部产品对标瘦身复审 + MD-1~MD-8 审视。
> 状态：受控待办，未排期；M9c-1/2 与 M10b-1+ 仍遵守 ADR-0002 与 spec §15.8 门禁。§15.3/ADR-0002 Q1–Q8 目标规格已细化充分；触发后按 §15.3“触发后实施基线（瘦身）”实施，不再直接按历史三表/全局重构方案开工。

- [ ] **21.1 M9c-1（Rule Package 运行时草稿层，瘦身基线）**：默认复用通用 CP 的 `rule_model` component + `package_deployments`/`extension_package_installations` 账本/依赖环/哈希/plan-apply，不直接建三张 `rule_package*` 表；优先补 `rule_sets` bundle manifest/版本/依赖校验与 CLI/组件校验；仅当外部发布者/多租户模板分发需要独立包身份时才升级薄三表（header/component/dependency，不复制 CP manifest 字段）；需真实多租户/模板分发触发。
- [ ] **21.2 M9c-2（包激活/回滚/严格模式，瘦身基线）**：优先在 `RuleConfigPublishService` 新增多规则集原子 activate/rollback 事务编排入口，复用现有 validate/compile/publish 步骤，不做全局 `publish_in_tx` 重构；`RULE_PACKAGE_STRICT` 以现有 feature flag/control_parameter 表达，不建独立运行开关/健康子系统；API/UI 复用规则中心/包交付页签；仅升级薄三表时再补包归属只读/disable。
- [ ] **21.3 M10b-1+（字段策略运行期，瘦身基线）**：先做只读字段策略投影（复用 `FieldPolicyEngine` 与现有权限过滤，按可见字段返回 policy），不先做 typed decision 注册与缓存失效/explain 框架；真实前端 metadata 消费需求评审后再评估缓存/fail-open explain；不得绕过现有 `FieldPolicyEngine` 硬守卫，不改变 TBD-2 决策表三类边界。
- [x] **21.4 M10c where-used 剩余索引（已完成 2026-12-20）**：`rule_sets` 分组已补 BO YAML 规则集引用索引（`RuleOpsService._where_used_rule_sets`，仅扫描目标 BO 自身 `rules`，按 `target_fields` 或 condition/action 字段标识符匹配，不做运行期全表 grep；随 `custom_field` where-used 返回 `group='rule_sets'`，key 形如 `bo_yaml:<bo>.<rule_id>`）；`rule_key` 目标评审结论为保持既有三类决策目标、不新增 target_type。`packages` 分组**暂缓**：CP 账本 `package_deployments.components_json` 仅记录 component/result/rows，无目标 code/key 标识，无法精确反演；待账本组件结果记录目标键或确需包影响分析时再补（不依赖 M9c-1 三表）。（2026-12-21 补充：`packages` 分组已由 L23 23.16 `components_json` 目标键 + `where_used`/`upgrade_impact` 恢复，不再暂缓。）
- [ ] **21.5 M10a 扩展内置清单与启动装配**：`bootstrap_extensions`/`health_summary` 已提供，但当前无内置扩展 manifest 源与 app 启动调用点；仅在引入内置受控扩展时补代码白名单 manifest 模块、启动 fail-fast/降级策略与健康页展示（轻量，无额外平台建设）。

---

## L22: 多租户 SaaS Transport 控制面与 AI Agent 治理（2026-12-20 记录）

> 来源：2026-12-20 头部产品对标研究（SAP BTP / Salesforce 2GP / ServiceNow / Power Platform / Argo CD & Rollouts / Sigstore / OPA / GitHub Copilot / Claude Code / MCP）。
> 状态：2026-12-20 评审已确认并落码（D-01..D-14 与 5 个开放问题按 Spec 建议确认）：Phase 0 已完成（PR-0.1/0.2 `e9fe4fa5`、PR-0.3 `bdb76a2b`）；Phase 1 PR-1.1 已完成（`7c3b7beb`），PR-1.2 已完成（`446efa22`），PR-1.3 已完成（`ca887eb7`），PR-1.4/1.5 已完成（`763be488`，registry+Agent 治理），PR-1.6 已完成（`b3a51348`，ops 接线），PR-1.7 已完成（`6d565196`，live E2E 隔离环境用例，缺失 `E2E_BASE_URL`/`E2E_DB_PATH` 自动 skip）。Phase 1 代码/测试/文档齐备；live E2E 已于 2026-12-21 在隔离库+本地服务实跑 3 passed（隔离进程/目录已清理）。
> 文档 SSOT：[spec-saas-transport-agent-governance-2026-12-20.md](./specs/spec-saas-transport-agent-governance-2026-12-20.md)（对象模型/状态机/API/表契约/任务 TG-0..TG-3/验收/风险）。TODO 只做状态与链接。

- [x] **22.1 Phase 0 契约与守卫**（TG-0.1..0.6）：控制面纯契约 owner、D6/边界评审与 flag 词表、只读投影 PoC、权限单源方案、文档/索引接线、迁移声明链与 `migration_lint` 接入 `metadata_gate`（PR-0.1/0.2 `e9fe4fa5`、PR-0.3 `bdb76a2b`）；无新表/API。
- [x] **22.2 Phase 1 P0**（TG-1.1..1.6）：Change/Approval/Policy 控制面、Fleet Rollout + 定向 flag、Registry/供应链验签与 semver 依赖、Agent 治理平面、运维/可观测接线、live E2E（代码/测试/文档完成；live E2E 隔离环境实跑待配）。
  - [x] TG-1.1 / PR-1.1（`7c3b7beb`）：`governance_change_{requests,request_targets}` / `governance_approval_{requests,decisions}` / `governance_policy_decisions` + YAML/`RUNTIME_MANAGED_TABLES`/权限种子 + 3 服务 + `/api/v2/governance` changes/approvals 11 路由 + 服务/API 正负向与迁移探针测试。
  - [x] PR-1.2 执行面审批收敛（`446efa22`）：`governance_authorization.resolve_execution_approval`（flag off 旧 env 行为不变；flag on 以控制面 approved 审批单或 break-glass 授权）+ 包/种子/回滚/卸载服务透传 + API 拒绝客户端伪造 `approval_env` + break-glass 审计/高优告警映射 + 测试 51 passed。
  - [x] PR-1.3 TG-1.2（`ca887eb7`）：迁移 v637 `rollout_plans`/`rollout_steps` + v640 `feature_flag_targeting_rules` + YAML/运行时登记；`FleetRolloutService`（环顺序/租户隔离/健康门控 fail-closed/暂停续跑只跑 pending+failed/自动回退/取消）；`resolve_release_flag_for`（确定性万分比分桶/优先级/fail-closed）与 `ReleaseFlagService` 定向规则读写；`/rollouts/{id}/start|pause|resume|cancel|rollback` 路由与 `/changes/{code}/execute` rings 联动；迁移/服务/API 测试 11+7 passed。
  - [x] PR-1.4/PR-1.5 TG-1.3/TG-1.4（`763be488`）：迁移 v638 `package_registry_artifacts` + v639 `agent_principals/agent_runs/agent_tool_invocations` + YAML/`RUNTIME_MANAGED_TABLES`（2026-12-21 去重重编为 v666/v667，原号与质量侧 v638/v639 撞号）；`PackageRegistryService`（同版本不同 sha256 拒绝/同摘要幂等/验签策略/生命周期与撤销/semver 依赖 fail-closed）；`AgentGovernanceService`（主体/run/工具证据 append-only、默认 read_only、scope/自治/预算/有效变更绑定、无 token/prompt/密钥入库）；EP `dependencies` 校验与安装态冻结；registry 4 路由 + agent/runs 6 路由（分项 feature flag 控制）；迁移/服务/API 测试 3+4+5+8 passed。
  - [x] PR-1.6 TG-1.5（`b3a51348`）：`package_delivery_ops` 备份覆盖清单/恢复演练校验纳入治理控制面 11 表、健康摘要 `governance_control_plane`、事件映射（`governance_store_unavailable`/`governance_rollout_failed`/`break_glass_used`）、`governance_otel_attributes` 白名单属性；不新增阈值；`tools/tests/test_package_delivery_ops.py` 9 passed。
  - [x] PR-1.7 TG-1.6（`6d565196`）：新增 `meta/tests/e2e/test_governance_live_e2e.py`（`E2E_BASE_URL`/`E2E_DB_PATH` 隔离库+本地 HTTP；缺失自动 skip，不污染主库）；`test.py --file` 3 skipped 通过；隔离环境执行步骤见 Spec §17.6/§17.8；2026-12-21 隔离库+本地服务实跑 3 passed，随后补全为 5 passed（`43eeae9a`：production require_approval→审批→执行/账本关联、审批后 rollout 暂停(applying)→显式回滚、2 租户 rollout 健康门控失败自动回退），临时服务与隔离目录已清理。
  - [x] Phase 1 live E2E 补全（2026-12-21，`43eeae9a`）：`test_governance_live_e2e.py` 由 3 场景扩到 5 场景：① production change 走策略 require_approval→审批→审批人通过→执行（包服务分派+账本/安装态回填）；② 审批后执行 rollout 因健康门控暂停（change 保持 applying）→`/changes/{code}/rollback` 显式回滚为 rolled_back；③ 2 租户 rollout 第二租户健康失败→自动回退（plan/step/change 均 rolled_back，paused_reason=ROLLOUT_HEALTH_GATE_FAILED）；④ registry 验签失败零写入；⑤ Agent scope/自治/预算拒绝；隔离库实跑 5 passed，隔离服务/目录已清理。
  - [x] Phase 1 补漏（2026-12-21，`f89affd9`）：EP 安装 `artifact_ref` 强制校验（registry flag on）与依赖解析冻结入安装态；`ChangeControlService._apply_target` 执行适配（transient execution payload 分派 package/seed/flag，回填账本/安装态引用，缺清单 fail-closed）；策略自动通过（无审批单）变更的执行授权校验；`control_plane_enabled`/`is_enabled` 默认读取 `os.environ` 修复 env-only flag 生效；`/changes/<code>/execute` rings 走 `ENABLE_FLEET_ROLLOUT` 门控；health 响应接入 `governance_otel_attributes`；live E2E 扩展 change→执行→账本/安装关联与 Agent 预算超限；回归 37 service/API passed + live 3 passed。
- [ ] **22.3 Phase 2 P1**（TG-2.1..2.6）：CP 回滚对称/租户升级预览、迁移续跑与依赖运行时、OTel/SLO/DLQ、WORM 审计与租户级恢复、环境差异/密钥引用治理、Schema 演进与迁移柔性强化（TG-2.6）。
- [ ] **22.4 Phase 3 P2**（TG-3.1..3.3）：CLI/SDK/scaffold、租户模拟器、发布者门户/包目录/许可/Usage。

---

## L23: 近两天基础设施能力补齐任务清单（2026-12-21 全面审视）

> 来源：2026-12-21 对分层配置交付、质量 P2、规则模型、治理控制面与测试/PG 基础设施的综合审视；`metadata_gate` 实测 `migration_policy` / `migration_lint` / `migration_equivalence` FAIL（v638/v639 撞号、v643 缺 `migrate_pg`、多个迁移策略违规）。
> 执行顺序：A 迁移 → B rollout/rollback 真实执行 → C 质量运营化 → D 配置平面 → E Registry/审批/观测 → F 受控待办。完成一项勾选并附测试/门禁证据。

### A. P0 迁移去重与契约补齐

- [x] **23.1 迁移去重**（`78a859e5` + `64d8ee23` + `d8676c72`）：治理侧 `package_registry_tables`/`agent_governance_tables` 重编为 `v666__package_registry_tables.py`/`v667__agent_governance_tables.py`（质量侧 v638/v639 保持，不破坏 v641–v648 依赖顺序；同步测试/文档/schema 注释）；合并主干新增的售后重复迁移重编为 `v668__after_sale_p0_params.py`/`v669__case_evidence.py`/`v670__channel_after_sale_links.py` 并同步测试 import；`duplicate_version_report()` 0 违规；`test_migrations_contracts` 对齐 `KNOWN_DUPLICATE_VERSION_COUNTS`（v608 存量 2 文件为已知基线豁免，新增第三份仍阻断）。
- [x] **23.2 迁移契约与 PG 补齐**（`78a859e5` + `64d8ee23` + `d8676c72`）：v643 补 `requires_tables/prerequisites/migrate_pg(data_source)/downgrade`（PG 走 `SchemaGenerator('postgresql')`+`PgMigrationConn`）；v617–v648 清理 `AUTOINCREMENT`（`_migration_schema.sqlite_ddl_with_autoincrement`）/`PRAGMA`/`sqlite_master`/`strftime()` 改 helper owner API；同步合并主干 v649–v665 补齐 6 契约函数与 PG 兼容（`_migration_schema.migrate_ddl` 处理 SQLite/PG 自增差异）；2026-12-21 收尾（`d8676c72`）`migration_equivalence --check` 恢复 PASS（0 差异 / 0 failed）：修复 v607/v608/v622/v623/v625/v626/v651/v655/v659/v650/v662 等回放/DDL/CHECK/视图/触发器/种子漂移；`SchemaMigrator` 补 YAML 索引对账、冗余行内 UNIQUE 清理与 FK 重建后触发器恢复；v581/v584 用 `meta/config/seed_closure_baseline_20261216.json` 冻结基线种子闭包，v465 执行点对齐基线之后与新迁移之前；`test_migrations_contracts` 33 passed / 4 skipped。
- [x] **23.3 CI 硬门禁**（`78a859e5` + `d8676c72`）：`pg_compatibility_report` 对 v617+ 迁移强制 6 契约函数齐全（`requires_tables/prerequisites/migrate/verify/rollback/migrate_pg`），缺一即以 `missing contract function` 阻断；`schema-check.yml` 触发路径补 `meta/migrations/**` 与 policy/gate/lint 文件，步骤扩为 `migration_policy,migration_lint`；`.pre-commit-config.yaml` 新增 `migration-policy-gate`；补门禁自测（重复版本 FAIL、缺函数 FAIL）；`metadata_gate` 子进程超时放宽至 1800s 覆盖等价性冷缓存重建；干净验证工作树（`d8676c72`）`metadata_gate` 迁移/schema 相关步骤（`declaration_gate`/`schema_lint`/`sync_schema_sqlite`/`sync_schema_pg`/`capability_matrix`/`migration_equivalence`/`rule_model_audit`/`migration_policy`/`migration_lint`）全绿。
- 验收：CI 不可绕过，近期迁移可在 SQLite 与 PostgreSQL 路径完整回放。

### B. P0 rollout/rollback 真实执行适配

- [x] **23.4 执行引用模型**（`0387c541` + `f9183c5f`）：`meta/core/effect_contract.py` 不可变 `ExecutionRef`（effect_kind/resource_key/content_digest/plan_hash）落库与解析校验；执行请求只带引用、不依赖临时 payload；`plan_hash` 绑定保持 fail-closed；新增 effect_contract 与 effect_execution 服务/架构测试。
- [x] **23.5 rollout 每步真实执行**（`f9183c5f`）：`FleetRolloutService` 每步经 adapter 分派真实执行面（package/seed/flag），回填账本/安装态引用；rings 路径不再产生占位 `result_ref`；`test_fleet_rollout_service` 覆盖。
- [x] **23.6 rollout 自动回退真实执行**（`f9183c5f`）：`_rollback_step` 接真实 rollback/uninstall、seed revert、flag restore，失败 fail-closed 并记录账本/审计；健康门控失败自动回退验证业务数据恢复（`test_effect_execution_service`/`test_fleet_rollout_service`）。
- [x] **23.7 审批后补偿变更闭环**（`f9183c5f`）：已 `applied` 变更支持新建补偿/回滚 change，审批→执行→回滚闭环；EP rollback 授权动作走 `config-revert` 授权链；补偿/回滚不删除原证据；服务测试覆盖。
- 验收：服务测试 + live E2E 同时证明状态机与业务数据同步回退。

### C. P1 质量 P2 运营化

- [x] **23.8 供应商资质门禁启用准备**（`995c88cb`）：唯一配置 `meta/config/gate_readiness.yaml` + `meta/tools/gate_readiness.py` 预检；`quality_qualification_service.validate_scope_map_config()` 作为 `scope_map` 校验唯一入口（缺映射/多映射歧义/默认范围不明确 → issue）；默认开关保持 off，runbook `docs/runbooks/quality-gate-enablement.md` 覆盖启用/灰度/回滚/数据修复/验证。
- [x] **23.9 校准门禁启用准备**（`995c88cb`）：校准门禁预检复用 `equipment_calibration_service.validate_spec_scope()`（规格归属/周期/唯一 active 强制规格），数据检查覆盖 equipment/规格/校准记录；默认 off；到期/失准提醒、隔离降级、回查与人工放行流程登记 runbook。
- [x] **23.10 AQL 业务复核与边界**（`995c88cb`）：ANSI/ASQ Z1.4-2003 Level II 75 行复核记录落在唯一待确认台账 `docs/masterdata/open-confirmations.yaml::MDC-001`（owner/reviewer/version/scope/date/conclusion_ref）；`aql_boundary.auto_accept_reject_decision=false` 明确 B2 不做；AQL 缺行/歧义返回 422/409 且 `details.fix_hint` 给处置路径（`test_sampling_plan_aql`）。
- [x] **23.11 质量运营验收**（`995c88cb`）：`gate_readiness --phase declaration|preflight` 输出数据/映射完整率、开关默认/灰度/回滚、告警/SLO/runbook 可达、人工签字与 expires_on（统一 MGI JSON/退出码，`metadata_gate` 新增 `gate_readiness` 步骤）；`test_gate_readiness` 覆盖就绪/阻断/配置错误；质量 spec §12 已记录状态。MGI §5.3 所有权矩阵登记：本分支 MGI spec 未入库，已在 `gate_readiness.yaml/single_owner` 与质量 spec §12 登记单一 owner，合入 MGI 分支时同步表行。
- 验收：开关开启演练通过、关闭零回归、运营手册可执行。

### D. P1 配置平面收口

- [x] **23.12 Feature Flag 管理 API**（`634864d2`）：`governance_api` 新增 `/flags` 统一视图、`PUT/DELETE /flags/<flag>/override`（乐观并发/幂等/Agent 写拒绝）、定向规则 CRUD 与 `/flags/<flag>/evaluate`；含权限/审计与测试。
- [x] **23.13 运行时按 `resolve_for` 生效**（`634864d2`）：统一 `resolve_release_flag_decision_for`（env > override > targeting > default），`governance_api._feature_enabled/_control_plane_enabled`、`ChangeControlService._flag_enabled`、包交付/Agent gate 走统一 decision；`flag_consumer_guard` 静态守卫禁止 legacy 调用；`test_feature_flag_targeting`/`test_governance_flag_api`。
- [x] **23.14 开关统一视图**（`634864d2`）：`/flags` 输出统一状态/来源/reason_code/config_version/健康摘要，避免旧发布列车 flag 与 `ENABLE_*` 双语义漂移；测试覆盖。
- 验收：API 可配置、运行时生效、变更审计可追溯。

### E. P1 Registry / 审批 / 观测补全

- [x] **23.15 Registry 生命周期 API**（`634864d2`）：`governance_api` 新增 `/registry/artifacts/<id>/promote|revoke|dependencies|impact` 与 `/registry/where-used`（权限/幂等/审计）；revoke 增加 reason 校验、`already_revoked` 幂等、影响分析与告警；`test_package_registry_service`/`test_governance_api`。
- [x] **23.16 Where-used 目标键**（`634864d2`）：包交付写入 `components_json` 目标键（target_code/target_key/component_key/artifact_digest/entities）；Registry/交付服务提供 artifact dependents/dependencies/where_used/upgrade_impact；测试覆盖。
- [x] **23.17 审批运营闭环**（`fd7b01f1`）：`ApprovalService.run_expire_stale` 幂等批量（CLI `meta/tools/governance_approval_expire.py`）+ 告警形状（`approval_expired`/`approval_expire_failed`）；服务层审批角色/权限/用户目录校验（不存在/停用/无权限拒绝，Agent 永不通过）；`get_request`/`decide` 返回 `approval_progress`/`next_actions`；`test_approval_policy_service`。
- [x] **23.18 可观测与告警**（`fd7b01f1`）：`governance_otel_attributes` 扩展事件属性白名单与指标映射；`meta/core/governance_otel.py` 桥接既有 telemetry 并支持可选真实 OTel SDK；policy/approval/change/rollout/registry/flag/agent 拒绝与预算指标埋点；新增 `GET /runs/<id>` 只读摘要（trace/错误分类/预算，租户与 principal 隔离）；`test_governance_observability`/`test_agent_governance_service`/`test_package_delivery_ops`。
- [x] **23.19 备份恢复与不可变**（`fd7b01f1`）：治理新表与质量 P2 新表纳入 `BACKUP_COVERED_LEDGER_TABLES`/`REQUIRED_LEDGER_COLUMNS` 及恢复校验；`APPEND_ONLY_AUDIT_TABLES` 提供幂等触发器安装/校验与链式摘要只读 WORM 归档（`meta/tools/governance_audit_worm.py`）；`test_package_delivery_ops` 覆盖触发器拒绝改写/归档防覆盖/链式摘要。
- 验收：运营 API/定时任务/指标可用并纳入测试与 runbook。

### F. 受控待办（按触发条件排期）

- [x] **23.20 规则模型受控项**（`c17b1e3e`）：`meta/config/trigger_gates.yaml` 登记机器可判定 trigger_gate（条件/查询/当前值/阈值/owner/spec_ref/最近评估/证据引用/决策记录）；ADR-0002 D-01 已触发项仅记录 `triggered` 与人类规划下一步，不自动实现；`packages` where-used 依赖 23.16 已通过交付目标键落地并纳入触发记录。
- [x] **23.21 质量 P3**（`c17b1e3e`）：P3 需求（动态抽样切换/跳批、行级多仪器校准、到期提醒/失准回查、UOM 换算等）登记为 trigger_gate 机器可判定记录（多租户/到期校准/业务立项 predicate），未触发保持登记不排期。
- [x] **23.22 治理 Phase 2/3**（`c17b1e3e`）：TG-2.x/TG-3.x 登记为 trigger_gate（已应用治理变更/多租户/多外部发布者/人工立项 predicate）；条件满足仅提示人类立项/规划，`auto_implement=false`；`meta/tools/trigger_gates.py --json [--record] [--fail-on-trigger]`，`test_trigger_gates` 覆盖。
- 验收：触发立项后按对应 spec 验收；未触发保持本清单记录。

### L23 复审补充待办（2026-12-21 收尾复审）

- [x] **S1 live E2E 扩展**：`meta/tests/e2e/test_governance_live_e2e.py` 补 L23 隔离环境场景：flag 统一视图/override 幂等/evaluate/清理、registry verify→promote→dependencies→impact→where-used→revoke 幂等、审批详情 progress/next_actions + expirable 批量、`GET /runs/<id>` 摘要（trace/错误分类/预算）；既有 L22 rollback live 覆盖真实回退与授权路径（23.6/23.7 补偿细节由服务测试覆盖）。无环境变量仍自动 skip。
- [x] **S2 23.18 SLO/后台巡检/告警推送接线**：`collect_package_delivery_health` 增过期审批/失败变更/部分变更/补偿失败运营事件与 `approval_expired`/`change_apply_failed`/`change_partial`/`change_compensation_failed` 告警；新增只读巡检 CLI `meta/tools/governance_ops_inspect.py`（`--json/--fail-on-alert/--push`，复用 `tools.alert_monitor.send_im` 推送 owner 与既有告警映射）；`tools/ops_scheduler_v1.1.py` 增 `governance_ops_inspect`（30m）与 `governance_approval_expire`（10m）任务；测试 `test_package_delivery_ops`/`test_governance_ops_inspect`。
- [x] **S3 23.19 周期化**：`scripts/backup-scheduler.sh` 新增每日 03:20 `governance_audit_worm --ensure-triggers --verify --archive --environment ${TOPOLOGY_ENV}` 定时任务（目标环境执行 `install` 后生效并写 `logs/governance-worm.log`）；`test_backup_ops_a9` 校验调度内容；`ops_scheduler_v1.1.py` 增 `governance_approval_expire`。
- [x] **S4 23.8/23.9 初始化种子**：新增 `meta/tools/quality_gate_seed.py` + `meta/config/quality_gate_seed.template.yaml`：校验类别/地点/资质投影/vendor 关系/设备/校准规格/校准记录（复用 `equipment_calibration_service` 值域与二选一/唯一 active 强制规格规则），默认 dry-run 生成 NULL-safe 幂等 INSERT 计划，`--apply` 要求 `status: confirmed` 且目标表存在（category/site 跨域表缺失显式阻断）；`test_quality_gate_seed` 覆盖确认门禁/缺表阻断/幂等二次应用/非法日期与规格。真实业务数据仍需 owner 确认后填入模板执行。
- [ ] **S5 MGI §5.3 所有权矩阵行（待 MGI spec 入库）**：本分支 MGI spec 未入库且主工作树禁止写入；已备好待追加行（合并 MGI 分支时粘贴到 §5.3）：
  `| 质量门禁就绪/开关/人工签字检查 | meta.tools.gate_readiness + meta/config/gate_readiness.yaml（owner quality-platform） | metadata_gate 仅作为聚合步骤调用，不重写判定；质量域测试只验证行为 |`

### L24 智能体知识入口治理（阶段 0–4 已落码；Skill 薄封装留待观察后评估）

- [x] **阶段 0 入口收敛**：项目 `AGENTS.md` 增知识路由；新增 `docs/agent/ENV_AND_PORTS.md`（端口/worktree/service 槽位统一解释）与 `docs/agent/TOOLS.md`（Tier-1 工具目录）；`docs/INDEX.md` 改为活跃门户；`QUICK_START.md`/`docs/AGENT_INFRA.md`/`docs/AGENT_INFRA_DETAILED.md`/`docs/README.md` 收敛为历史指针；删除根目录过期任务单 `spec.md`；`AGENT_INDEX.md` 路由与端口口径同步。
- [x] **阶段 2 知识健康门禁**：新增 `scripts/check_agent_knowledge.py --strict`（活跃入口存在/front-matter、Markdown 死链、历史标记、Tier-1 工具登记、spec 索引一致性）与 `meta/tests/tools/test_agent_knowledge.py`；修正 `check_rules_consistency.py` 有警告时不再误报“全部通过”。
- [x] **阶段 1 Playbook**：新增 `docs/playbooks/INDEX.md` + 8 张任务卡（dev-migration / testing-and-fix / flag-change / artifact-release / change-rollout-compensation / quality-gate-enable / backup-restore-ops / multi-agent-handoff），统一含触发、先决、步骤、验证、停止条件、真源；接入 `AGENTS.md`/`AGENT_INDEX.md`/`TOOLS.md`/`docs/INDEX.md`。Skill 薄封装按计划留待 playbook 观察稳定后，按 `SKILL_AUTHORING.md` 评估接入。
- [x] **阶段 3 知识准入**：新增 `docs/agent/KNOWLEDGE_POLICY.md`（四问、落点矩阵、规则文件增长控制、功能/修复 DoD、复审/事故闭环）；`check_agent_knowledge.py --strict` 强制 `docs/agent/*` 与 `docs/playbooks/*` 元数据、Tier-1 Playbook 存在并被索引引用。
- [x] **阶段 4 空白 Agent 入口演练**：新增 `docs/agent/BLANK_AGENT_DRILL_2026-12-21.md`，5 类典型任务（测试修复/迁移门禁/flag 回滚/质量门禁/运营恢复）均 2 跳定位 + 工具/证据可达并记录 PASS；`check_agent_knowledge.py` 自动校验 5 个 PASS 与路由目标存在；合并后可用全新会话复跑记录。

### L25 DocFlow 元数据驱动与平台能力补齐（2026-12-22 已完成：S0–S7 已落码，S7-07 Vitest 5 passed；S8 评估备忘与 trigger_gates 已登记；S9-0/S9-1 只读基础已落码，S9-2 写入待前置评审）

> 文档 SSOT：[spec-doc-flow-metadata-platform-2026-12-22.md](./specs/spec-doc-flow-metadata-platform-2026-12-22.md)（现状缺口 G1–G13、头部产品对标 §2.1、目标契约 §4.1–4.9、切片 S0–S8、验收 AC-01–AC-20、开放问题 Q1–Q10）；实施计划与任务拆解：[plan-doc-flow-metadata-platform-2026-12-22.md](./specs/plan-doc-flow-metadata-platform-2026-12-22.md)。TODO 只做状态与链接。

- [x] **S0 守卫与清债**：新增 `doc_flow_rule_fields.py`（29 字段消费者/known_dead 登记）+ `test_doc_flow_rule_metadata_guard.py`；schema/store/DDL 一致；迁移基线无死字段赋值。
- [x] **S1 规则真源/覆盖**：新增 `meta/config/doc_flow_rules/platform_baseline.yaml`（23 条平台基线）+ `doc_flow_rule_seed.py`（check/apply/sync，默认不覆盖，租户覆盖保留）+ `app_registry._prepare_doc_flow` 不再 upsert；测试 `test_doc_flow_rule_seed.py` 5 passed、既有 doc_flow 29 passed、contract 14 passed。
- [x] **S2 校验与 simulate**：已落高级校验（pool/BO 引用/display_fields/类型兼容矩阵/lookup 存在/非默认旧 merge 拒绝/重复规则）、validate+simulate 服务/API、derive 与 simulate 共用 `build_mapping_plan/build_row_data` 纯映射、simulate 零写入测试、validate/simulate API 正负向/权限测试（`test_doc_flow_api.py` 12 passed、`test_doc_flow.py` 30 passed、`test_doc_flow_rule_validation.py` 6 passed）。
- [x] **S3 lookup 元数据化**：新增 `meta/schemas/doc_flow_lookup.yaml`（runtime-managed，复合 PK）、`v672__doc_flow_lookup_tenant_overrides`（tenant_id 回填/重建 PK/索引/回滚保留平台行）、`doc_flow_lookup_store` 租户覆盖/屏蔽与 `get_lookup_map`/`replace_lookup_code`/`list_lookup_codes`、`doc_flow_mapping_hooks` 租户缓存与 `DOC_FLOW_LOOKUP_MISSING`（details 带 lookup_code/source_value）、Customizing `doc_conversion` 纳入 lookup（lookup 先于 rule 应用、租户隔离写入、合并后 lookup_ref 校验、旧包兼容）；测试 `test_doc_flow_lookup_metadata.py` 6 passed、`test_doc_flow_mapping_hooks.py` 13 passed、相关 doc_flow/package 72+18 passed，metadata_gate（schema_lint/migration_policy/migration_lint）OK。
- [x] **S4 生命周期/API/权限/UI**：新增 `doc_flow_rule_revision` schema + `v673`（建表/唯一索引/既有 effective 回填 v1 published，幂等/回滚）/`v674`（doc_flow_rule/lookup read+manage 权限种子与查看者/编辑者授权）；新增 `doc_flow_rule_admin_service`（draft/publish/deprecate/rollback/list/detail/revisions/diff/snapshot/码表替换删除，`expected_version` 冲突 409、租户隔离、发布复用统一校验、写既有 `audit_logs` 含 actor/tenant/resource/action/before_hash/after_hash/revision/package_ref）；`doc_flow_api` 增 §4.5 管理端点与权限 helper，`/derive`、`/simulate` 强制源读+目标创建（API+服务层断言 `DOC_FLOW_FORBIDDEN`）；seed/包 apply 接线 admin service（`package_ref`）；前端 `docFlowService` 管理调用 + `DocFlowRuleWorkbench.vue` 路由 `/doc-flow/rules` + Vitest 测试；测试 `test_doc_flow_rule_admin_service.py` 9 passed、`test_doc_flow_api.py` 17 passed、seed/guard/lookup/contract/validation/service 回归通过、metadata_gate schema_lint/migration_policy/migration_lint OK。
- [x] **S5 hook 运行**：新增 `doc_flow_runtime_hooks.py`（三类 kind `doc_flow_check_hook/doc_flow_map_hook/doc_flow_create_hook` + 兼容旧 `doc_flow_hook` + 内置 no-op 占位；Context/Result 契约、字段白名单/只读/必填/类型复验、未知/禁用/错 kind/租户/脚本载荷 fail-closed）；`doc_flow_derive_engine` 按 §4.3 唯一顺序接入 `check_hook → 声明式映射 → map_hook → 目标创建/写边/Σ → create_hook`（异常/非法 patch 整单回滚，`DeriveResult.hooks` 追踪）；contract 发布校验按 stage/kind 拒绝（`DOC_FLOW_HOOK_UNAVAILABLE`），包 plan/apply 仅携带 hook ID、缺注册项 fail-closed；simulate dry-run 执行 check/map、`create_hook` 标记 skipped+warning 零写入，validate 返回 hook 可用性；`doc_flow_rule_fields` 三 hook 字段转为 consumed；测试 `test_doc_flow_runtime_hooks.py` 9 passed、contract 14/package 19/API 17/validation 6/service 13/admin 9/seed 5/guard 4/core 30/m10a 9/audit 4/governance 4 passed。
- [x] **S6 CAP-10 盘点与试点**：盘点文档 `docs/specs/research-doc-flow-create-from-inventory-2026-12-22.md` 覆盖全部 18 个 `create_from_*` 服务（A 0 / B 11 / C 7）；用户选定销售领域，试点冻结为销售履约 `freight_order.create_from_delivery`（B）：新增规则 `delivery_to_freight_order_line`（platform_baseline + `delivery.yaml` pools + `v675` 幂等迁移）、内置注册 hook `doc_flow.hook.delivery_freight_line_map`（计费数量/单价/说明公式）、`FreightOrderService` 经统一规则运行（`build_mapping_plan`/`build_row_data` + `run_map_hook`）产出运费单行并由 feature flag `DOC_FLOW_PILOT_FREIGHT_FROM_DELIVERY`（默认 false）切换，规则/hook 缺失 fail-closed `FRT_RULE_UNAVAILABLE`；parity 测试 `test_doc_flow_pilot_freight_parity.py` 8 passed（默认/覆盖/零估算/错误/回滚/缺规则/v675 迁移）；客户发票三条链路归 C 待 S7 表单服务后再评估 B。
- [x] **S7 对标策略补齐（P1）**：[x] S7-01 additive 字段（`selection_conditions/sort_by/aggregation/form_services/base_version/base_hash`，v676）；[x] S7-02 类型映射（`doc_flow_type_fields.py`，`/sources` 类型过滤、来源不匹配拒绝、目标默认、旧规则无物理字段兼容）；[x] S7-03 选单/追加过滤与排序（`/sources/query`、`query_sources`、安全表达式静态校验、批量稳定排序、simulate 过滤排序）；[x] S7-04 合并聚合（sum/avg/count/min/max/join、split_key 分组、首行 warning、数量守恒 fail-closed、旧 merge 字段拒绝并给 aggregation fix_hint、simulate 聚合结果）；[x] S7-05 有序表单服务（`set_value/set_expr/round_decimal`）；[x] S7-06 基线元数据/过期标记/复制草稿/XML 往返/基线 diff；[x] S7-07 工作台（高级字段、hook 注册表下拉、基线只读快照与 diff、XML、复制、废弃提示；Vitest 5 passed）；[x] S7-08 字段守卫 6 个 known_dead 清零，`test_doc_flow_strategies.py` 4 passed、admin 10 passed、API 19 passed、runtime hooks 9 passed、contract 14 passed、guard 4 passed。
- [x] **S8 评估项（P2）**：输出 `research-doc-flow-s8-evaluation-2026-12-22.md`，在 `trigger_gates.yaml` 登记 `TG-L25-S8-01..04` 4 项 manual pending 门禁（仅登记，不改运行代码），`test_trigger_gates.py` 5 passed。
- [x] **S9-0 决策冻结 + S9-1 只读基础**：逆向/红字与退货正向规格 [spec-doc-flow-reversal-return-2026-12-22.md](./specs/spec-doc-flow-reversal-return-2026-12-22.md) 更新至 v2.5，§10 冻结 Q-RR-01..09 并登记单一事实前置缺口；新增声明式指标 `meta/config/doc_flow_metrics.yaml`（7 指标：consumed/red/reversed/counter/returned/reversible/returnable）与通用校验/执行器 `meta/core/doc_flow_metrics.py`（无域硬编码分支、批量单 SQL、租户/池隔离、严格模式、legacy 兼容）；消费公式收敛到 `SIGNED_ACTIVE_SUM_SQL`/`signed_edge_qty`（视图/`pool_consumed`/对账/服务聚合）；新增只读预检 `meta/core/doc_flow_preview.py` 与 API `POST /api/v2/doc-flow/metrics/query`、`/reversal/preview`、`/returnable/preview`（零写入）；`returned/returnable` 缺 `biz_ref_*` 结构化列时 fail-closed 返回 `basis_unresolved`。测试 `test_doc_flow_metrics.py` + `test_doc_flow_metrics_api.py` 22 passed；doc_flow 回归 150 passed + 17 文件 176 passed，既有 3 文件失败已修复（`doc_flow_schema` 默认池表补 `delivery`、`doc_flow_rule_store.upsert_rules` 存量表补 `(tenant_id,rule_id)` 唯一索引、`test_doc_flow_trace` fixture 补 `INSTANCE_CODE`；复跑 registry/edges/trace 50 passed，seed/guard 9 passed）；`lint_tests --changed`、`check_agent_knowledge --strict` 通过。
- [x] **S9-2..S9-4 写入与场景（前置 A1–A3 + S9-2a/S9-2c/S9-3/S9-4 已落码）**：先完成 single-fact 结构化身份 additive 迁移评审（`doc_flow_edges` 补 `biz_ref_type/biz_ref_id`；legacy A 档原地 `status='reversed'`/级联与 `derive_key` 前缀迁移方案），再落规则 D7 字段全链路（`edge_kind/idem_key_fields/reversal_anchor/origin_ref_fields/return_base_field` → schema/store/hash/seed/customizing/diff/XML/UI）；随后实现声明式红字/部分冲销派生写路径、退货正向来源守卫/可退量写入守卫与工作台预览；写路径复用 metrics 严格模式（超量/基准不可解析整单回滚）。**细化方案（A1 评审包/A2 v677 边表迁移/A3 legacy 切换、S9-2a..d、S9-3、S9-4）见 S9 规格 §11**。
  - [x] 前置 A1–A3（`doc_flow_identity.py` 唯一编码/解码入口 + `v677__doc_flow_edge_identity_and_indexes` 补 `biz_ref_type/biz_ref_id` 与 `idx_doc_flow_edges_biz_ref`/`idx_doc_flow_edges_reverses`/`idx_doc_flow_edge_metrics` + `doc_flow_schema` 同步 + `append_reversal/append_counter/append_red_ink` 结构化追加原语：原边不改/不级联/无前缀身份/重放幂等/守恒 fail-closed/legacy 缺列 fail-closed；`test_doc_flow_identity_append.py` 7 passed，legacy reversal 54 passed）。
  - [x] S9-2a 规则字段全链路：`doc_flow_rule.yaml` + `v678__doc_flow_rule_s9_fields`（edge_kind/reversal_anchor/idem_key_fields/origin_ref_fields/return_base_field）+ store/contract/normalize/hash + `doc_flow_rule_fields` 消费者 + 发布校验 V-RR-01..09（含 fix_hint）+ 工作台 contract 动态枚举/schema 字段；`test_doc_flow_rule_s9_fields.py` 9 passed、guard 4 passed、contract/validation/seed/admin 回归通过。
  - [x] S9-2c/S9-3 写路径与守卫：`derive()` 按 `edge_kind` 分支（red_ink/counter 经统一追加原语，目标单+事实同事务，守恒/重放/下游阻断/force 审计）；`derive_batch`/`/derive` 对逆向规则 fail-closed 拒绝 `DOC_FLOW_REVERSAL_BATCH_UNSUPPORTED`（防绕过原语写 normal 边）；normal 退货正向 `origin_ref_fields/return_base_field` 严格消费 metrics `returnable`（超退/缺引用/基准不可解析 fail-closed 整单回滚）；`adjust_apply`/退货派生写 `audit_logs` details（原边/新边/档位/锚/qty/pool/downstream/forced/reason/idempotent/trace_id）；`test_doc_flow_s9_write_paths.py` 11 passed。
  - [x] S9-4 元数据/UI 收口：`/adjust/preview`、`/adjust/apply`（U4-02，normal 调增 / 逆向调减，force 必填原因，服务端审计注入）+ error_codes/fix_hints 注册；`DocFlowAdjustPanel` 写开关（默认只读）+ `DocFlowRuleWorkbench` schema 驱动字段渲染 + `flow_direction` 只读派生展示；Vitest DocFlow 6 文件 59 passed。
  - [x] S9-2d 场景回归与证据：`docs/playbooks/doc-flow-rule-management.md` 补 §5 逆向/红字/退货操作与 §6 AC-RR 证据汇总；`test_doc_flow_s9_b1_b3.py` 2 passed；`check_agent_knowledge --strict` 通过；AC-RR-13 试点 parity 待业务元数据冻结。
  - [x] **Trace/单据流展示 T1–T6（v2.17 已落码并回归）**：见 S9 规格 §12/§12.8（`doc_flow_projection.py` 只读投影 + 唯一 `doc_flow_legacy_adapter.py` + 声明式 sign/流向元数据单 owner + v679 消耗视图重建 + trace v2 图关系归并/facts/租户谓词 + `/edges expand/edge_ids` + TracePanel S9/错误空态、AdjustPanel 规则/tier/写能力闭环、PreviewPanel 多目标/状态清理、RuleWorkbench widget/分组/JSON 即校）；审视结论见 §12.7。
  - [x] **全量遗漏复查补充（v2.18）**：见 S9 规格 §12.9（预检与追加原语对齐：红字原边 reversal 可预检/力冲阻断可见；预检/调整原边租户过滤；edge_ids 逐边 BO 鉴权；调整面板预览/提交同构及 force/reason/规则变更失效；legacy 红字前缀委托唯一适配器；trace DTO 字段快照断言；playbook §5 同步）。已决策落地：Q-T3 `/capabilities` + DetailPage 写能力接线、TracePanel facts 截断下钻≤200、`/edges?expand` 1000 上限、AC-RR-16 10 万边基准脚本（`scripts/doc_flow_scale_bench.py`，基线已记录、非阻断告警）。剩余待业务/性能/产品项：AC-RR-13 销售退货影子试点（待业务冻结字段，flag 保持 false）、AC-RR-16 正式 SLA/优化方案确认、B3 保持平台基线（不做租户覆盖）、T6 保持增量统一（不做全站重构）。
- [x] **S9-1 补充待办（非阻断，B1/B2 已落、B3 只读快照已落）**：B1 覆盖索引 EXPLAIN 命中 `idx_doc_flow_edge_metrics`/`idx_doc_flow_edges_biz_ref`/`idx_doc_flow_edges_reverses`（`test_doc_flow_s9_b1_b3.py`；10 万边基准留待压测）；B2 `list_sources`/`query_sources` 消耗视图 join 补 `c.tenant_id` 谓词（`test_doc_flow_s9_write_paths.py` 跨租户隔离用例）；B3 `GET /api/v2/doc-flow/metrics/snapshot` 只读规范化快照 + `base_hash` + V-RR-10 校验（包 manifest 全量/租户覆盖按 Q-RR-07 暂缓）。**细化动作见 S9 规格 §11.2（B1/B2/B3）**。
- [x] **S9-5 通用推拉生单/编辑调整工作台 UI（v2.20 收口）**：统一派生工作台覆盖 push/pull 入口、多规则选择、create/append、BO 元数据字段编辑与锁定、数量/合拆预览、simulate 零写入预检、生单后追加补偿式调整（依赖 S9-2/S9-3 写开关）；DetailPage 对已保存目标单提供 append 拉上游入口（服务端按前置条件/头上下文/未结量/已挂本单过滤候选，见 §11.6.5.1）；列表多选按服务端 `split_key` 分组卡片展示、`merge_key/aggregation` 合并预览、`group_overrides` 组头覆盖与整批事务提交（见 §11.6.5.2）；替换 `GenericObjectList` 首规则硬匹配与 `DocFlowDerivePanel` 固定 create；U1–U5 切片与契约见 S9 规格 §11.6，元数据模型驱动审视与可执行任务（M1–M9 校准、S9-5-U1-01..U5-01、门禁）见 §11.6.11。
  - [x] S9-5-U1 只读契约：`doc_flow_workbench_contract.py` 自动 DTO/校验器、`/rules/effective` 派生能力位、`/sources/query` target 上下文与统一候选过滤、`/rules/simulate` groups 草稿复算、错误码/fix_hint 注册、契约/守卫/零写入/租户测试（`98b2e6b8`）。
  - [x] S9-5-U2 工作台骨架与入口：`docFlowService.js` 通用方法、derive/ 基础组件、`GenericObjectList` 灰度切换、`DetailPageContent` 已保存 append 入口、权限全量消费 DTO（`83ac664a`）。
  - [x] S9-5-U3 编辑/数量/预览/提交：BO 元数据字段控件、双列数量/组头批量填充与 `group_overrides`、预览/提交同构与失败定位、`/derive` 写侧复验/逐源行写边/幂等/审计、旧路径回归（`55abd54f`、`9370e2d4`；真实写库写路径回归见 `test_doc_flow_s9_write_paths.py` 11 passed + 审计 details 用例）。
  - [x] 能力闭环补齐（v2.20）：`docFlowWorkbench` 默认开启（列表页 push/pull/多规则/合拆单默认可用）；DetailPage append 传递 `head_context`，`query_sources` 按 `split_key` 标灰头上下文不匹配候选，`/derive` 事务内同源复验条件/类型/头上下文（失败 409 零写入）；`DocFlowQtyPlan` 展示服务端 `target_fields` 合并目标字段；测试见规格 §12.11。
  - [x] S9-5-U4 生单后调整面板：只读 metrics/reversal/returnable 预检与 legacy 只读入口（`61ce8b54`）；U4-02 调整命令 `/adjust/preview` + `/adjust/apply`（normal 调增经 derive、调减经 append 原语同事务、重放幂等、force 必填原因/审计、禁止 UPDATE 分配量）+ `DocFlowAdjustPanel` 写开关（默认只读）与前端测试。
  - [x] S9-5-U5 规则配置 UI 扩展：playbook 操作步骤/禁止直改边说明（`9370e2d4`）；U5-01 `DocFlowRuleWorkbench` 按 effective DTO `configurable_fields/enums` 动态渲染 S9-2a 新字段（无硬编码字段/枚举）、校验失败禁用发布、JSON 草稿回写；Vitest 6 passed。
- 验收：按 spec §6 AC-01–AC-20；S7 需真实消费所有新增字段，不允许再出现“声明不消费”的伪元数据；S9 按逆向/退货规格 AC-RR-01..18（S9-1 只读部分已覆盖，其余随 S9-2..S9-4 验收）。

---

## L24: 主数据治理全量盘点与 Backlog（2026-12-22 盘点 + 首轮执行）

> 来源：对全部 schema 的主数据画像以及运行态健康、种子与门禁的综合盘点；2026-12-22 已执行 24.2/24.4/24.5，其余保持 backlog。
> 关联：`docs/specs/research-ps-masterdata-head-products-2026-12-21.md`、`docs/specs/spec-masterdata-enterprise-followup-2026-12-18.md`（EM-P2-1）。

### 当前基线（已具备，勿重复建设）

- 105 个 `required_first_batch` 对象均具备 `master_data_profile` 与 `ui_view_config`；`masterdata_registry --check`、`lint_metamodel --master-data`、`masterdata_meta_gate --strict` 均通过。
- 画像分布：kind `business 38 / core 25 / configuration 32 / reference 10`；sharing `tenant 103 / shared 2`（`reason_code`、`stock_segment_stocking_policy`，与共享表白名单/tenancy 一致；`org_functions` 的 tenancy exempt 属允许口径）。
- 域覆盖：17 个声明域中 15 个有对象；`procurement`、`configuration` 当前为 0；`contract` 首批 7 个（合同类型 + 返利协议配置）。
- MDM 采用：12 个对象具备 `cde_fields`/`mastered_by`，13 个具备 `dq_rules`；18 个对象显式 `change_fields`，其余默认按 CDE 生效。
- 健康指标：14 个 collector 域、29 张业务表有运行态指标（新增 item/finance/organization/workforce/retail/warehouse/platform_reference 7 个域）。

### Backlog（按需立项）

- [ ] **24.1 PS 项目模板 / WBS 模板与编码掩码**：来自头部产品研究（SAP/Oracle/Workday）；WBS 模板、项目模板与项目/任务编码掩码需业务确认后单独设计（模板对象、版本化、类型绑定、实例化复制与编码生成复用 `number_sequence`/`document_type`），未立项前不新增 schema。
- [x] **24.2 全量主数据候选纳管（EM-P2-1）**：22 个 `semantics.category=master_data` 已补齐 `master_data_profile` 并纳入 `required_first_batch`（benefit_* 10、payroll_* 2、skill_* 4、rating_scale* 2、expense_budget、expense_corporate_card、asset_financial_link、contract_type；域归属 workforce/finance/asset/contract）。
- [ ] **24.3 配置/参考候选边界评估**：40 个 `business_config`/`configuration` 未纳管对象（含 `task_template`、`wave_template`、`expense_policy`、`decision_*`、`customer_credit_profile`、`fulfillment_routing_rule`、`piece_rate_rule*`、agent/governance/release 配置等）；先裁定「配置主数据 vs 平台内部运行配置」，禁止把运行配置误登记为主数据。
- [x] **24.4 分类冲突处理**：6 个 `bo_category=master_data` 的返利对象已纳入 `contract` 域画像（`rebate_contract` business，其余 `rebate_contract_type`/条件/资格/日历为 configuration）；语义分类冲突如后续要调整 `semantics.category` 再按业务口径单独处理。
- [x] **24.5 健康指标扩容**：新增 item/finance/organization/workforce/retail/warehouse/platform_reference 7 个 collector 域，覆盖 `item_group`/`item_type`/`org_parent_orphan`/`employee_*`/`store_profile_location`/`inventory_policy`/`reason_code`/`document_type` 等只读指标；`party`/`production`/`asset`/`quality`/`transport` 等仍按域逐步细化。
- [ ] **24.6 存量门禁清理**：MG-04 的 `expense_budget`/`expense_corporate_card` 权限种子已改为显式字面量声明并通过 MG-04；仍余 MG-03 5 个历史 seed YAML 未声明 migration/table/natural_key（`pricing`、`reverse_policy`、`strategic_contract_clause_triggers`、`tm_masterdata`、`wms_masterdata`）、MG-04 基线中的 `pack_spec` 权限种子与历史迁移菜单、MG-07 的 `equipment_status_service` 枚举副本告警。
- 验收：按项触发立项；未触发时保持 backlog，不改变当前 105 个首批对象与门禁结果。

---

## 跟踪 / 提醒

- [ ] 每月回顾进度 (推荐在月度 ops 会议)
- [ ] 每次类似 bug 复盘后, 检查是否需要新增 L 条目
- [ ] 标注 P0/L1 = 季度计划, P2/L2-3 = 半年计划, L4-7 = 明年计划
- [ ] **新增长期**: L8-L14 来自 2026-07-13 部署事件复盘, 建议下次 sprint 评估
- [ ] **新增长期**: L18 来自元模型驱动架构评估（P0 优先 18.1/18.2）
- [ ] **新增长期**: L19 期初建模（19.1.1/19.1.2/19.1.3 已完成；19.2.x 等财务立项）
- [x] **新增长期**: L20 租户级类型字典 / 转单规则（2026-12-20 更新；20.1/20.2/20.3/20.4/20.5/20.6 已完成；运行时包交付、AI-L4r/AI-L6r/AI-L8/AI-L9r 与 CD-6 属性三层 provenance 已落，遗留风险见 20.6）
- [ ] **新增长期**: L21 规则模型收尾受控项（2026-12-19 记录；M9c-1/2、M10b-1+、扩展启动清单未排期；21.4 where-used 索引已完成，`packages` 分组已由 23.16 恢复）
- [ ] **新增长期**: L22 多租户 SaaS Transport 控制面与 AI Agent 治理（2026-12-20 评审已确认；Phase 0 完成 `e9fe4fa5`/`bdb76a2b`，Phase 1 完成 PR-1.1 `7c3b7beb`、PR-1.2 `446efa22`、PR-1.3 `ca887eb7`、PR-1.4/1.5 `763be488`、PR-1.6 `b3a51348`、PR-1.7 `6d565196`；Phase 2/3 待触发）
- [x] **新增长期**: L23 近两天基础设施补齐任务清单（2026-12-21 全面审视；A 迁移去重与契约、B rollout/rollback 真实执行、C 质量 P2 运营化、D 配置平面、E Registry/审批/观测、F 受控待办均已完成；收尾复审登记的 live E2E/SLO 推送/周期 WORM/初始化种子/MGI 合并行见 L23 补充待办）
- [x] **新增长期**: L24 智能体知识入口治理（阶段 0–4 已落码；Skill 薄封装留待评估）
- [x] **新增长期**: L25 DocFlow 元数据驱动与平台能力补齐（spec 2026-12-22；S0–S7 已落码，S7-01~08 完成，S7-07 Vitest 5 passed；S8 评估备忘 + 4 项 trigger_gates 已登记，运行逻辑未改；S9-0/S9-1 只读基础已落码，S9-2 写入因结构化身份前置阻断待办）

---