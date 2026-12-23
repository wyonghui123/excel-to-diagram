---
owner: platform
last_verified: 2026-12-21
source_of_truth:
  - docs/testing/README.md
  - scripts/test_entry.py
---

# Playbook：测试与修复失败

## 触发条件
运行测试、修复 `--failed`、补测试覆盖、验证改动。

## 先决检查
1. `python scripts/service_manager.py doctor`
2. 必读 [docs/testing/README.md](../testing/README.md)；
3. 确认测试入口只能用 `python d:\filework\test.py`，禁止直接 `pytest`。

## 执行路径
1. 单文件复现：`python d:\filework\test.py --root <worktree> --file <test_path>`；
2. 读取真实失败原因，不猜；涉及 raw SQL 的测试需按约定加 `ALLOW_RAW_SQL` 说明；
3. 修复实现或测试夹具，保持断言强度；
4. 回归失败集：修复后跑 `--failed`，不要反复 `--all`（`--all` 有并发假失败，须再 `--failed` 确认）；
5. 提交前检查 `git status --short` 与新增未跟踪文件。

## 验证/证据
```powershell
python d:\filework\test.py --root <worktree> --file <test_path>
python d:\filework\test.py --failed
python d:\filework\test.py --all
python d:\filework\test.py --failed
```
必要时补 `python -m lint_tests --changed --baseline meta\tests\lint_baseline.json --fail-on medium`。

## 回滚 / 停止
- 禁止为了绿灯删除/弱化测试、跳过断言、改基线掩盖问题；
- 需要重启后端验证时，先 `acquire-session` 拿私有槽位，不得重启共享 slot0；
- 环境异常先 `doctor`，不要手写诊断脚本或反复重试同一条失败命令。

## 相关链接
[docs/testing/README.md](../testing/README.md)、[docs/agent/TOOLS.md](../agent/TOOLS.md)
