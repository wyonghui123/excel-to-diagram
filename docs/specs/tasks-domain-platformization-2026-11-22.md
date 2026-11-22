# 任务清单：平台化机制层（DP-01）

> 配套 spec：`spec-domain-platformization-2026-11-22.md`
> 本文件只覆盖 DP-01A~E 与 DP-08 的可执行细节；DP-02~07 见 spec 第 4 节。

## 执行约定

- 每步一个 commit，只 `git add` 本步文件。
- 先跑新增测试，再跑受影响回归；入口 `python d:\filework\test.py --single <path>`。
- 提交信息：`<type>(platform-modeling): DP-01X ... [pm-authorized]`。
- **顺序不可乱**：A → B → C → D → E；D 依赖 A/B 清零，否则存量测试全红。

---

## DP-01A 补齐 seeds 白名单

**文件**：`meta/core/declaration_schema.py`

**改动**
1. `KNOWN_KEYS['seeds']` 增补 `approval`。
2. `seeds.type_item` 白名单增补：
   `document_role`、`direction`、`numbering`、`description`、`delivery_relevant`。

**验收**
```powershell
python d:\filework\test.py --single meta/tests/test_declaration_gate.py
```
再用一次性脚本确认 `supplier_negotiation.yaml` 的 ERROR 数为 0（临时脚本用完即删）。

**完成判据**：gate 测试全绿；3 个寻源 YAML issues 为 0。

---

## DP-01B 全量闸门 CLI + 测试

**新文件**：`meta/tools/declaration_gate.py`

```python
# 伪代码骨架
def collect_errors(schema_dir=None):
    """遍历全部 YAML，返回 [(文件名, path, message), ...]。"""

def main(argv=None) -> int:
    errors = collect_errors()
    for name, path, message in errors:
        print('ERROR %s %s %s' % (name, path, message))
    print('YAML 声明错误: %d' % len(errors))
    return 1 if errors else 0
```

要点：
- 目录取 `meta.core.yaml_loader.get_yaml_schema_dir()`。
- 非对象配置（无 `id` 且无 `fields`，如 `hierarchy_a`）由 `validate_declaration` 自动跳过。
- 不 import 业务 app，避免副作用。

**新测试**：`meta/tests/test_declaration_gate_full.py`

```python
@pytest.mark.parametrize('path', sorted(Path(get_yaml_schema_dir()).glob('*.yaml')),
                         ids=lambda p: p.name)
def test_schema_declaration_clean(path):
    data = yaml.safe_load(path.read_text(encoding='utf-8')) or {}
    errors = [i for i in validate_declaration(data, source=path.name) if i.level == ERROR]
    assert not errors, [(e.path, e.message) for e in errors]
```

**验收**
```powershell
python -m meta.tools.declaration_gate          # 退出码 0
python d:\filework\test.py --single meta/tests/test_declaration_gate_full.py
```

**注意**：若全量扫描发现存量 ERROR（非本批引入），先在 `PENDING_DECLARATION_ERRORS`
（测试内显式字典，含 YAML 名 + 键 + 原因）登记，避免阻塞；不得默默跳过。

---

## DP-01C consumer 覆盖检查

**文件**：`meta/tools/declaration_gate.py`、`meta/tests/test_declaration_gate_full.py`

**说明**：`declaration_consumers` 已内置 `unconsumed_keys()`、`PLANNED`、
`DOCUMENTATION_ONLY`，且 `test_declaration_consumers.py` 已断言
`unconsumed_keys() == PLANNED`。本步只接入门禁，不新建挂账结构。

**改动**
1. `collect_consumer_errors()`：过滤 `PLANNED` 后返回未登记消费者的键。
2. `declaration_gate.main()` 汇总，非空即退出码 1。
3. 测试并入 `test_declaration_gate_full.py`：
   - 正常态为空；
   - monkeypatch 删除 `CONSUMERS['seeds']` → 必须点名 `seeds.approval`。

**验收**：`python -m meta.tools.declaration_gate` 退出码 0；单测全绿。

---

## DP-01D 默认 enforce + 启动自检

**文件**：`meta/tests/conftest.py`、`meta/server.py`

**改动**
1. `conftest.py` 的 `apply_early_flags()` 之后：
```python
# [DP-01D] 声明闸门默认 enforce；显式设置 METADATA_CONTRACT=warn 可放宽
os.environ.setdefault('METADATA_CONTRACT', 'enforce')
```
2. `create_app()` 返回前调用：
```python
# [DP-01D] 启动自检：声明键非法则拒绝启动
if os.environ.get('DECLARATION_GATE_ON_START', '1') != '0':
    from meta.tools.declaration_gate import collect_errors
    errors = collect_errors()
    if errors:
        raise RuntimeError('声明闸门失败: %d 条，首条 %s' % (len(errors), errors[0]))
```

**验收**
1. 正常启动：`python d:\filework\test.py --single meta/tests/test_smoke*.py`（或现有最轻测试）。
2. 反向验证（临时）：在临时 YAML 写未知键 → 测试红/启动抛错；删除后恢复。
3. `test_declaration_gate.py` 全绿（warn 用例通过 `delenv` 仍生效）。

**风险**：此步之后，任何未登记键都会阻断启动。必须确认 DP-01A/B 已清零。

---

## DP-01E pre-commit 接入

**文件**：`.pre-commit-config.yaml`

**新增 hook**
```yaml
      - id: declaration-gate
        name: Declaration gate (schema keys + consumer coverage)
        entry: python -m meta.tools.declaration_gate
        language: system
        pass_filenames: false
        files: ^(meta/schemas/.*\.ya?ml|meta/core/declaration_(schema|consumers)\.py)$
        stages: [pre-commit]
```

**验收**
```powershell
python -m pre_commit run declaration-gate --files meta/schemas/supplier_negotiation.yaml
```
- 正常：退出码 0（本机 `pre-commit` CLI 未安装时用 `python -m pre_commit`）。
- 临时加未知键：退出码 1 并指出键路径。

---

## DP-08 BO 脚手架

**新文件**：`meta/tools/new_bo.py`

**作用**：`python -m meta.tools.new_bo --id demo_bo --name 演示对象 --kind document`
生成：
1. `meta/schemas/<id>.yaml`（只含已登记键的最小骨架）；
2. `meta/migrations/vNNN__<id>_init.py`（空迁移，取当前最大版本 +1）；
3. `meta/tests/test_<id>_declaration.py`（gate 断言）。

**验收**：生成后 `python -m meta.tools.declaration_gate` 退出码 0；删除生成物。

---

## 总验收

| 检查 | 命令 | 期望 |
|---|---|---|
| 声明键 | `python -m meta.tools.declaration_gate` | 0 错误，退出码 0 |
| 全量测试 | `python d:\filework\test.py --single meta/tests/test_declaration_gate_full.py` | 全绿 |
| consumer 覆盖 | 同上 + `test_consumer_coverage.py` | 全绿 |
| enforce | `test_declaration_gate.py` | 全绿 |
| pre-commit | `pre-commit run declaration-gate` | 0 |
| 回归 | `test_seed_approval.py`、`test_seeds_multi_numbering.py` | 全绿 |

## 停止条件

1. DP-01A 后仍有无法归因的存量 ERROR → 停止，先登记 `PENDING_DECLARATION_ERRORS` 并报告。
2. DP-01D 导致超过 20 个既有测试失败 → 回滚该步，保留 A/B/C。
3. pre-commit 环境未安装（`pre-commit` 命令不存在）→ 跳过 E，在总验收中标注。

## 回滚

- 代码回滚：`git revert <hash>`（每步独立 commit）。
- D 步可临时 `METADATA_CONTRACT=warn` / `DECLARATION_GATE_ON_START=0` 关闭，无需回滚代码。
