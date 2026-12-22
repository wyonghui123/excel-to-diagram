# -*- coding: utf-8 -*-
"""[OMC-M2 2026-12-22] 组织域模型 lint 别名入口：委托 metadata_model_lint。

用法::

    python -m meta.tools.org_model_lint
    python -m meta.tools.org_model_lint --json
"""
from __future__ import annotations

import sys

from meta.tools.metadata_model_lint import main, run_lint  # noqa: F401


if __name__ == '__main__':
    sys.exit(main())
