---
owner: platform
last_verified: 2026-12-21
source_of_truth:
  - scripts/
  - meta/tools/
---

# Agent 工具目录（Tier-1 发现入口）

> 只登记常用/关键入口，详细用法看工具 `--help` 或对应测试/runbook；新增 Tier-1 工具必须同步本表，否则 `scripts/check_agent_knowledge.py --strict` 失败。
> 统一约定：优先 `--json` + 固定退出码；`0=通过/健康`、`1=门禁阻断/发现告警`、`2=配置或运行异常`（具体以各工具 docstring 为准）。

| 任务 | 入口命令 | 证据/测试 | 说明 |
|---|---|---|---|
| 会话环境体检 | `python scripts/service_manager.py doctor` | `scripts/service_manager.py` | 端口/服务/锁/状态文件 |
| 统一测试入口 | `python d:\filework\test.py --failed\|--all\|--single\|--file` | `scripts/test_entry.py` | 禁直接 pytest；`--all` 后须 `--failed` 确认 |
| 知识/规范健康检查 | `python scripts/check_agent_knowledge.py --strict` | `meta/tests/tools/test_agent_knowledge.py` | 活跃入口死链、旧入口标记、工具登记、spec 索引 |
| 规范一致性检查 | `python scripts/check_rules_consistency.py --strict` | `scripts/check_rules_consistency.py` | 规则目录死链/双版本/关键 SOP |
| 规格索引生成/校验 | `python scripts/gen_specs_index.py` / `--check` | `docs/specs/INDEX.md` | 禁止手改索引计数 |
| 元数据/迁移门禁 | `python -m meta.tools.metadata_gate` | `meta/tests/tools/` | 迁移/结构门禁聚合 |
| 质量门禁就绪 | `python -m meta.tools.gate_readiness --json` | `meta/tests/tools/test_gate_readiness.py` | 唯一配置 `meta/config/gate_readiness.yaml` |
| 质量门禁初始化种子 | `python -m meta.tools.quality_gate_seed --input <yaml> --db <db> --json` | `meta/tests/tools/test_quality_gate_seed.py` | 默认 dry-run；`--apply` 需 `status: confirmed` |
| 触发门禁评估 | `python -m meta.tools.trigger_gates --json` | `meta/tests/tools/test_trigger_gates.py` | 唯一配置 `meta/config/trigger_gates.yaml` |
| DocFlow 规则声明种子校验/同步 | `python -m meta.tools.doc_flow_rule_seed --check\|--apply --json` | `meta/tests/service/doc_flow/test_doc_flow_rule_seed.py` | 平台基线声明目录 `meta/config/doc_flow_rules/`；默认不覆盖已有规则，`--sync` 显式审批 |
| DocFlow 工作台/回归入口 | `python d:\filework\test.py --file meta/tests/service/doc_flow/test_doc_flow_strategies.py` | `meta/tests/service/doc_flow/`、`src/components/business/DocFlow/__tests__/` | 管理/校验/回滚/策略/试点与 S8 门禁，详见 `docs/playbooks/doc-flow-rule-management.md` |
| 过期审批批量处置 | `python -m meta.tools.governance_approval_expire --json` | `meta/tests/service/governance/test_approval_policy_service.py` | 幂等转 expired + 告警 |
| 审计不可变/WORM | `python -m meta.tools.governance_audit_worm --ensure-triggers --verify --archive --json` | `tools/tests/test_package_delivery_ops.py` | append-only 触发器与链式归档 |
| 治理运营巡检/推送 | `python -m meta.tools.governance_ops_inspect --json --push --fail-on-alert` | `meta/tests/tools/test_governance_ops_inspect.py` | 复用健康摘要/告警映射/`alert_monitor.send_im` |
| Flag 消费守卫 | `python -m meta.tools.flag_consumer_guard` | `meta/tests/architecture/test_flag_consumer_guard.py` | 禁止 legacy flag 调用 |
| 规则模型审计 | `python -m meta.tools.rule_model_audit --strict` | `meta/tools/rule_model_audit.py` | 规则模型受控项检查 |
| 环境拓扑校验 | `python -m tools.validate_deploy_topology --scan-all` | `tools/tests/test_topology_single_loader.py` | 环境端点/凭据一致性扫描 |

## 相关路由

- 环境/端口/工作树：`docs/agent/ENV_AND_PORTS.md`
- 任务 Playbook 路由：`docs/playbooks/INDEX.md`
- 知识准入与维护：`docs/agent/KNOWLEDGE_POLICY.md`
- 空白 Agent 演练：`docs/agent/BLANK_AGENT_DRILL_2026-12-21.md`
- 文档门户：`docs/INDEX.md`
- 规则任务路由：`.trae/rules/AGENT_INDEX.md`
- 测试路由：`docs/testing/README.md`
- 质量门禁启用 runbook：`docs/runbooks/quality-gate-enablement.md`
