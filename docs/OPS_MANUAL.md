# 运维手册（拓扑真源版）

> 更新：2026-12-17（A6 重写）
>
> 本文只描述**操作方法与真源入口**，不再记录任何具体 IP、端口、路径或明文凭据。
> 环境事实的唯一真源是 [`tools/config/deploy_topology.yaml`](../tools/config/deploy_topology.yaml)，
> 通过统一加载器 `tools/lib/deploy_topology.py` 读取。旧版含硬编码端点/默认 secret 的手册已由本文件替换（历史见 git）。

## 1. 环境事实查询（唯一入口）

```bash
# 查看某环境的完整拓扑（host / services / paths / db / state_files / 告警等）
python -m tools.lib.deploy_topology show production
python -m tools.lib.deploy_topology show staging
python -m tools.lib.deploy_topology show local

# JSON 输出供脚本消费
python tools/validate_deploy_topology.py --json
```

- 任何脚本、文档、CI 不得复制粘贴具体端口/IP/部署路径；一律调用上述命令或 `DeployTarget.from_name(env)`。
- 环境归属、服务清单、健康检查端点、路径、备份与告警配置均从拓扑派生。
- **拓扑边界（外部依赖）**：`dbops_audit_service`、`deploy_service`、`research-portal`、`prometheus-node-exporter` 是主机级外部/平台服务，不纳入 `deploy_topology` 控制面；其进程-端口归属只在 `docs/PROCESS_REGISTRY.md` 维护，勿把它们加入发布/健康门控或告警拓扑。

## 2. 凭据与密钥管理（12-Factor）

- 仓库内**禁止**出现任何真实 secret、口令、token、默认 formula 或生产 IP。
- 运行时由部署环境注入环境变量；文档与配置只允许占位符（`CHANGE_ME` / `<从环境变量 XXX 读取>`）。
- 主要环境变量（仅列名称，不含值）：
  - 网关/运维：`STAGING_GW_SECRET`、`PROD_GW_SECRET`（兼容 `GW_SECRET`）、`ADMIN_USERNAME`、`ADMIN_PASSWORD`
  - 应用：`JWT_SECRET_KEY`、`CORS_ALLOWED_ORIGINS`
  - 告警：`LARK_APP_ID`、`LARK_APP_SECRET`、`LARK_CHAT_ID`、`ALERT_REVERSE_WEBHOOK`、`ALERT_REVERSE_SECRET`、`ALERT_HEARTBEAT_PATH`（可选覆盖）
- 缺少必需凭据时程序必须 fail-fast（退出码 2），禁止回落到默认值。

## 3. 发布与回滚

- 发布前校验：`python -m tools.lib.release_gate` 相关检查由发布入口调用；发布记录 append-only 到拓扑 `paths.state_root` 下的 `release_history.jsonl`。
- 生产/预发发布：使用 `tools/staging_round.py` 对应子命令；回滚使用 `--rollback --to last-good`（MANIFEST 损坏即中止，DB 默认只前滚，需显式 `--allow-db-forward-only`）。
- 发布/回滚审批与凭据缺失均为 exit 2，不产生半成品变更。

## 4. 健康检查

```bash
# 按环境执行（拓扑派生路径/服务/端点）
HEALTH_CHECK_ENV=production bash scripts/health-check.sh
HEALTH_CHECK_ENV=staging bash scripts/health-check.sh
```

- 健康检查读取拓扑，不再读取旧 `server-prod.toml`。
- 控制面服务未部署时按拓扑 `status` 给出 WARN，不伪装成健康。

## 5. 告警与心跳

- 监控配置：`tools/alert_monitor_config.json`（明文凭据一律用 `<从环境变量 ... 读取>` 占位）。
- 心跳文件路径：拓扑 `state_files.heartbeat`（可用 `--heartbeat-path` 或 `ALERT_HEARTBEAT_PATH` 覆盖）。
- 反向告警阈值：心跳过期阈值为 `2 × alert.interval_sec`；Prometheus 规则见 `config/monitoring/prometheus-alerts.yml`。
- Prometheus 采集配置由拓扑生成，禁止手改：

```bash
# 重新生成 config/monitoring/prometheus.yml（目标来自拓扑 services/health_check）
python tools/gen_monitoring_targets.py --env production --write

# 漂移校验（CI/schema-check 调用；不一致 exit 1）
python tools/gen_monitoring_targets.py --check
```

- 说明：旧版采集配置中无拓扑声明的 admin 与 pushgateway 两个采集任务已移除（对应旧端口失效），其 AdminDown 告警规则同步清理；控制面 log/core/observability/ops_scheduler/health_supervisor 全部按拓扑纳入采集与告警。
- Windows 计划任务重建（以管理员身份执行）：

```powershell
powershell -ExecutionPolicy Bypass -File tools\alert_task_register.ps1 -DryRun
powershell -ExecutionPolicy Bypass -File tools\alert_task_register.ps1
schtasks /query /tn \yonaa_alert_monitor /v
schtasks /query /tn \yonaa_alert_reverse /v
```

## 6. 安全与一致性校验

```bash
# 明文凭据 / 硬编码 IP 端口扫描（唯一入口）
python tools/validate_deploy_topology.py --scan-all

# 拓扑结构与后端声明校验
python tools/validate_deploy_topology.py

# 文档一致性（严格）
python scripts/check_rules_consistency.py --strict
```

## 7. 备份与恢复演练（A9）

- 环境事实（备份根目录、异地副本目录、状态目录、DB 路径/后端）统一由拓扑派生：
  `python3 tools/lib/backup_ops.py topology-env --env production`。
- 备份执行：`scripts/backup.sh --type full|db|app|config [--retention N]`。成功/失败均写入状态目录下 `backup_status.json`（含 `sha256`、大小、后端、保留策略、最近 full/db 成功时间、`offsite_copied/offsite_artifact/offsite_sha256`）；产物同时复制到拓扑异地目录并校验 sha256。
- 定时任务：`bash scripts/backup-scheduler.sh install|remove|status|check`（`--check` 只读校验）。安装后校验 cron 文件权限 0644/属主 root、计划语法、包含 full+db+周期演练任务，并写 `backup_scheduler_status.json`。
- 恢复演练：`python3 scripts/recover_db.py --drill --report var/drills/<date>-restore-drill.json`（SQLite 临时副本恢复 + `integrity_check`；PG 临时库恢复 + 行数比对），报告记录实测 RTO/RPO、校验结果与后端；周期任务每月归档到 `var/drills/`。
- 告警：`tools/alert_monitor_v0760.py` 的 `backup_status` 检查（15min）读取 `backup_status.json`，超过阈值（>26h 无 full、>2h 无 db、最近失败、异地副本缺失/sha 不一致）走现有告警通道外发；可用 `BACKUP_STATUS_PATH` 覆盖状态文件路径。

## 8. 废弃说明

- `config/environment/server-prod.toml` 已标 DEPRECATED，仅为旧 shell 脚本只读兼容保留；新代码禁止读取，迁移目标为拓扑 CLI。
- 旧的固定 worktree/端口约定不再作为操作依据；worktree 使用临时端口由 `AGENT_PORT` 分配，端口真源见 `scripts/ports.json`（本地开发）与部署拓扑（staging/production）。
