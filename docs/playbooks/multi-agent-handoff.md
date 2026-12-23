---
owner: platform
last_verified: 2026-12-21
source_of_truth:
  - scripts/agent_bootstrap.ps1
  - scripts/service_manager.py
  - docs/agent/ENV_AND_PORTS.md
---

# Playbook：多 Agent / Worktree / 交接

## 触发条件
开新 Agent、创建 worktree、端口隔离、提交/合并、清理工作树、交接上下文。

## 先决检查
1. 读 workspace `.trae/rules/IRON-RULES-CHEATSHEET.md` 与 `agent-ops.md`；
2. 查 [ENV_AND_PORTS.md](../agent/ENV_AND_PORTS.md) 和 `git worktree list`；
3. 确认主工作树是否有其他 Agent 未提交改动，禁止在主工作树 commit/stash；
4. 改后端需重启验证时准备私有槽位（`acquire-session`）。

## 执行路径
1. 启动：`scripts/agent_bootstrap.ps1 -AgentName <name> -Port <3011-3019>` 创建 `<name>-worktree` 与分支；
2. 在独立 worktree 内开发/测试，提交前验证 `git status --short` 与 `git log --oneline -1`；
3. 交接时在 TODO/spec 写清：改动内容、测试证据、提交号、未完成项/阻塞、owner；
4. 合并后两端验证（`git log -S<特征字符串>` / 测试），清理 worktree 与已合并分支；
5. 知识变更遵循 [KNOWLEDGE_POLICY.md](../agent/KNOWLEDGE_POLICY.md)，并运行知识健康检查。

## 验证/证据
```powershell
python scripts/service_manager.py doctor
python scripts/check_agent_knowledge.py --strict
git worktree list
git status --short
git log --oneline -1
```

## 回滚 / 停止
- 不 `cd /d`、不用 `&&`、不 `echo > file`（用 Write）、不直接 pytest；
- 不重启共享 slot0 服务；不删除/覆盖其他 Agent 工作；
- 合并冲突/未提交改动归属不清时停止并问人类。

## 相关链接
[ENV_AND_PORTS.md](../agent/ENV_AND_PORTS.md)、[docs/testing/README.md](../testing/README.md)、[docs/agent/TOOLS.md](../agent/TOOLS.md)
