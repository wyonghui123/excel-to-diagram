# AGENT_INDEX - 5 分钟定位任何规范 (按任务分类)

> **唯一入口** - 不按文档类型，按 **"我要做什么"** 分类。
>
> **创建**: 2026-07-04 | **维护**: dev-agent
> **替代**: 旧 `RULES_INDEX.md`（按文档分类的索引，已弃用）
>
> **重要提示**:
> - **本文件是索引，不是待读清单。** 下表列的是候选文件；一次任务只读与当前任务直接相关的 **1–2 个**文件，其余仅按标题跳过。整篇通读会注入数十 KB 无关规则。
> - 本文件位于项目分支内 (`.trae/rules/AGENT_INDEX.md`)
> - 引用文件使用相对路径，**必须在仓库根目录执行才有效**
> - 跨 worktree / 跨全局规则时使用绝对路径

---

## 🚀 我是新 Agent (5 步快速开始)

| 步骤 | 操作 | 文档 (相对路径) |
|------|------|----------------|
| 1 | 读 workspace 铁律与会话提醒 | `d:\filework\.trae\rules\IRON-RULES-CHEATSHEET.md` + `SESSION_REMINDER.md` |
| 2 | 读项目行为指引 (测试入口 / 服务 / 多 Agent) | `AGENTS.md` (项目根) |
| 3 | 查环境/端口/worktree 与工具目录 | `docs/agent/ENV_AND_PORTS.md` + `docs/agent/TOOLS.md` |
| 4 | 查文档总导航 / 多 Agent 编排 | `docs/INDEX.md` + `.trae/rules/scenarios/7-ai-collaboration/multi-agent-coordination.md` |
| 5 | 写 spec.md (cp spec_template.md) | `d:\filework\spec_template.md` |

**禁止事项**: 不要读 `.deprecated/`、`RULES_INDEX.md` (按文档分类已弃用)。

**全局规范** (跨项目生效): `d:\filework\.trae\rules\`

---

## 🔨 我要做开发任务 (dev-agent)

| 任务 | 必读文档 |
|------|----------|
| **理解 dev-agent 完整工作流** | `.trae/rules/scenarios/5-development/development-workflow.md` |
| **跑并行 + 集成** | `.trae/rules/scenarios/7-ai-collaboration/multi-agent-coordination.md` |
| **写 HANDOVER 文档** | `.trae/templates/DEPLOY_HANDOVER.template.md` |
| **了解 spec.md 白名单** | `.trae/rules/scenarios/7-ai-collaboration/multi-agent-coordination.md` § L4 |
| **学习编码规范** | `.trae/rules/core/coding-standards.md` |
| **UI 样式规范** | `.trae/rules/core/ui-standards.md` |
| **了解项目设计原则** | `.trae/rules/core/agent-roles.md` |
| **改后端服务先查平台分层（L0–L5）+ 域轴** | `AGENTS.md` §8 + `meta/tests/layering_baseline.json` 的 `layers` 段（管依赖方向）+ `domains` 段（管业务归属） |
| **新增/改后端服务用通用能力**（分页 / IN / 租户查询 / 建单 / 用户上下文 / 校验报错） | `meta/services/INDEX.md`「通用能力 SSOT」+ `AGENTS.md`「通用能力用 core 单点」 |
| **改前端 / 图表代码先查前端分层（FE-L0/L1/L2）** | `docs/adr/ADR-0001-frontend-layering.md` §2（层与 `platform/diagram/{mermaid,ui,data}` 归属）+ 守卫 `meta/tests/architecture/test_frontend_layering_guard.py`（11 条，`--all` 必跑）；搬迁须同步重映射 `meta/tests/code_size_baseline.json` |

---

## 🚢 我要部署 / 集成

| 任务 | 必读文档 |
|------|----------|
| **集成阶段 (integration + 主服务)** | `docs/AGENT_INFRA.md` |
| **服务管理命令** | `.trae/rules/service-management-rules.md` |
| **核心 server 管理规范** | `.trae/rules/scenarios/1-remote-server-ops/server-management.md` |
| **了解 release 工作流** | `.trae/rules/scenarios/2-deploy/release-sync-workflow.md` |
| **写 HANDOVER (开发智能体)** | `.trae/templates/DEPLOY_HANDOVER.template.md` |
| **看 HANDOVER 历史案例 (PM)** | `docs/DEPLOY_HANDOVER_V007_43.md`, `docs/DEPLOY_HANDOVER_V007_44.md` |
| **🆕 远端 DB 同步 (拉/推 staging + production)** | `.trae/rules/remote-db-sync.md` + [`tools/REMOTE_DB_OPS.md`](../../tools/REMOTE_DB_OPS.md) |

**关键脚本**:
- `scripts/service_manager.ps1` - 统一服务管理
- `scripts/start.ps1` - 启动包装
- `scripts/build-deploy-package.sh` - 部署打包 (唯一)
- `scripts/sync-integration-db.ps1` - integration DB 同步 (8 步 + 备份)
- `scripts/check_rules_consistency.py` - 规范一致性检查 (新增)
- **`tools/pull_db.py` + `tools/push_db.py`** - 远端 SQLite 同步 (一行命令搞定, 见 `tools/REMOTE_DB_OPS.md`)

---

## 🐛 我要调试

| 任务 | 必读文档 |
|------|----------|
| **调试铁律 (4 必跑 + 5 禁止 + 5 必做)** | `.trae/rules/scenarios/6-test-debug/debug-infrastructure-onboarding.md` |
| **完整调试规范** | `.trae/rules/debug-infrastructure-v20260621.md` |
| **sandbox 安全调试** | `.trae/rules/sandbox-safe-debugging.md` |
| **表单渲染问题排查 (7 铁律)** | `.trae/rules/core/form-debugging.md` |

**关键工具** (`scripts/debug/`):
- `env/diagnose.py` - 综合诊断 (Step 1)
- `restart/restart_safe.py verify` - 后端状态 (Step 2)
- `log/extractor.py --pattern X --tail 50` - 日志提取 (Step 3)
- `inspect/user_context.py` - 用户上下文
- `inspect/table_schema.py --check-code-fields` - 字段映射
- `inspect/code_map.py --type reference` - 代码引用
- **`tools/pull_db.py`** - 拉远端 DB 到本地调试 (staging/production 一行命令, 见 `tools/REMOTE_DB_OPS.md`)

---

## 🤖 我要做多 Agent 协作

| 任务 | 必读文档 |
|------|----------|
| **L1-L6 沙箱检测** | `.trae/rules/scenarios/7-ai-collaboration/multi-agent-coordination.md` |
| **基础设施 V2.1 (13 铁律)** | `.trae/rules/multi-agent-infrastructure-v20260620-v2.md` |
| **E2E 简化方案** | `.trae/rules/e2e-simplification.md` |
| **Agent Bootstrap 5 步** | `.trae/rules/scenarios/5-development/agent-bootstrap.md` |

**铁律速查**:
- **L1** Worktree: 必须 `agent_bootstrap.ps1`
- **L2** NoMain: 禁主工作树 commit/stash
- **L3** NoStash0: 禁碰 `stash@{0}` (用变量转!)
- **L4** Status: commit 前看 `.agent-status.json`
- **L5** Port: agent worktree/test 用 `AGENT_PORT 3011–3019`，主实例 3010；**另** `service_manager.py` 私有槽位从 3026/3031 起（两套体系，见 `docs/agent/ENV_AND_PORTS.md`）
- **L6** Service: 禁动共享主服务（默认 FE 3006 / BE 3010，端口真源 `scripts/ports.json`）

---

## 🏛️ 我要做治理 / 质量门禁 / 运维控制面

| 任务 | 入口 |
|------|------|
| **通用任务 Playbook 路由** | `docs/playbooks/INDEX.md` |
| **知识准入/规则增长控制** | `docs/agent/KNOWLEDGE_POLICY.md` |
| **工具目录（迁移/门禁/巡检/种子/审计）** | `docs/agent/TOOLS.md` |
| **环境/端口/worktree 总表** | `docs/agent/ENV_AND_PORTS.md` |
| **Migration / Schema 门禁** | `docs/MIGRATION_GUIDE.md` + `python -m meta.tools.metadata_gate` |
| **质量门禁就绪/启用/回滚** | `docs/runbooks/quality-gate-enablement.md` + `python -m meta.tools.gate_readiness --json` |
| **质量门禁初始化种子** | `python -m meta.tools.quality_gate_seed --input <yaml> --db <db> --json` |
| **受控待办触发评估** | `meta/config/trigger_gates.yaml` + `python -m meta.tools.trigger_gates --json` |
| **治理巡检/告警/过期审批/WORM** | `docs/agent/TOOLS.md`（governance_ops_inspect / governance_approval_expire / governance_audit_worm） |
| **规格/TODO/台账** | `docs/specs/INDEX.md`、`docs/TODO_LONGTERM.md`、`docs/masterdata/open-confirmations.yaml` |

## 🧪 我要写测试

| 任务 | 必读文档 |
|------|----------|
| **E2E 核心经验 (12 条 CRITICAL)** | `.trae/rules/core/e2e-testing.md` |
| **E2E 完整规范 (v2 简化)** | `.trae/rules/e2e-simplification.md` |
| **测试铁律 (test_rules)** | `.trae/rules/test_rules.md` |
| **测试数据规范 (D01-D08)** | `.trae/rules/test-data-rules.md` |
| **测试可观测性** | `.trae/rules/test-observability-rules.md` |

**铁律**:
- 禁止 `pytest` → 必须 `python d:\filework\test.py`
- 禁止 `npm run dev` / `python dev.py` → 必须 `service_manager.ps1`
- PowerShell `curl` 是 `Invoke-WebRequest` 别名 → 用 `curl.exe`

---

## 🎨 我要做 UI / 样式

| 任务 | 必读文档 |
|------|----------|
| **YonDesign 设计规范** | `.trae/rules/core/ui-standards.md` |
| **设计决策清单** | `src/styles/DESIGN_CHECKLIST.md` |
| **设计常量** | `src/styles/YON_DESIGN_CONSTANTS.md` |
| **EP 组件指南** | `src/styles/YON_EP_GUIDE.md` |
| **三层组件架构** | `.trae/rules/core/component-layers.md` |
| **组件治理** | `.trae/rules/component-governance.md` |

**组件选择决策树**:
```
业务对象页面? → MetaListPage / DetailPage (YAML 驱动)
需要自定义组件? → App* 基础组件
需要业务逻辑? → Meta* 业务组件
```

---

## 🔧 我要做 PowerShell 操作

| 任务 | 必读文档 |
|------|----------|
| **PowerShell 完整规范** | `.trae/rules/powershell-execution-guide.md` |
| **PowerShell 语法速查** | `.trae/rules/powershell-curl-alias.md` |
| **终端交互 prompt** | `.trae/rules/terminal-interactive-prompt.md` |

**3 大铁律**:
1. 禁 `curl` → 用 `curl.exe` / `Invoke-RestMethod`
2. `stash@{0}` 必须用变量: `$r='stash@{0}'; git stash show $r`
3. `head -N` 不存在 → 用 `Select-Object -First N`

---

## 🔍 我要检查规范一致性

| 任务 | 命令 |
|------|------|
| **活跃知识/入口/工具目录/spec 索引** | `python scripts/check_agent_knowledge.py --strict` |
| **死链/双版本/过期引用** | `python scripts/check_rules_consistency.py` |
| **仅死链** | `python scripts/check_rules_consistency.py --deadlinks` |
| **CI 严格模式（规则目录）** | `python scripts/check_rules_consistency.py --strict` |

---

## 📚 我要查规范目录 / 历史

| 任务 | 必读文档 |
|------|----------|
| **历史归档 (archive/)** | `.trae/rules/archive/` (备用) |
| **废弃规范已清理** | 废弃规则已随 2026-11-14 收敛清理，无 `.deprecated/` 目录 |
| **全局规范** | `d:\filework\.trae\rules\` (跨项目) |

---

## 🚨 出错时

| 错误 | 解决方案 |
|------|----------|
| 找不到 `RULES_INDEX.md` 引用的文件 | RULES_INDEX.md 已弃用, 用本 AGENT_INDEX.md |
| 找不到 `AGENT_GUIDELINES.md` | 已合并为指针，正式规则看 `AGENTS.md` |
| `agent_bootstrap.ps1` 不存在 | 手动 `git worktree add -b <branch> ../<wt>` |
| pre-commit 缺 spec.md | `cp d:\filework\spec_template.md ./spec.md` |
| pre-commit 缺 L1/L2/L3 | commit message 头部加 `L1-Worktree: yes` 等 |
| 浏览器测试想用 MCP | **[X] 禁止** - 改用 `PlaywrightCLI` |

---

## 📋 5 分钟完整路径

```
新 Agent
  ↓
workspace 铁律 + SESSION_REMINDER   ← d:\filework\.trae\rules\（全局真源）
  ↓
AGENTS.md（项目硬规则）             ← 项目根
  ↓
ENV_AND_PORTS + TOOLS               ← docs/agent/
  ↓
AGENT_INDEX（按任务路由）           ← .trae/rules/AGENT_INDEX.md
  ↓
docs/playbooks/INDEX（选任务卡）     ← docs/playbooks/INDEX.md
  ↓
对应 spec/runbook/测试 → 工具执行     → 开始任务
```

---

## 维护规则

- **本文件是唯一索引入口** - RULES_INDEX.md 已弃用
- **新增规范时**: 加到对应任务分类下，不要新开"按文档类型"分类
- **每月检查**: `python scripts/check_rules_consistency.py` 检测死链/双版本
- **跨 worktree 引用**: 用 `d:\filework\...` 绝对路径并加注 "全局" 或 "项目根"

---

**创建**: 2026-07-04
**版本**: v1.1 (修复 v1.0 中 5 个死链引用)
**作者**: dev-agent
**替代**: 旧 RULES_INDEX.md
