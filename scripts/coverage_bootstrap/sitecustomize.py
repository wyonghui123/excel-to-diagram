# -*- coding: utf-8 -*-
"""[v5.46 T6] coverage 进程级引导（配合 COVERAGE_PROCESS_START）

放在 `scripts/coverage_bootstrap/` 而不是仓库根：Python 会在启动时自动导入
sys.path 上的 `sitecustomize`，若放在仓库根，任何从根目录起的 python 进程都会
被导入；只在本目录进入 PYTHONPATH 时才生效，避免污染日常开发/服务进程。

行为：仅当环境变量 COVERAGE_PROCESS_START 存在时启动 coverage，
其余情况完全 no-op（coverage 未安装时静默跳过，不影响测试本身）。
"""

import os

if os.environ.get('COVERAGE_PROCESS_START'):
    try:
        import coverage
    except ImportError:  # pragma: no cover - 未安装覆盖率工具时不影响测试
        pass
    else:
        coverage.process_startup()