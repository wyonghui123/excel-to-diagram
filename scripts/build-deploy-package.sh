#!/usr/bin/env bash
# [2026-12-17 A7] 部署打包入口（薄封装，唯一实现 = tools/lib/package_core.py）
# 用法示例:
#   bash scripts/build-deploy-package.sh --skip-frontend
#   bash scripts/build-deploy-package.sh --env staging --version deploy-v20261217_000000_001
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"
export PYTHONPATH="$REPO_ROOT/tools${PYTHONPATH:+:$PYTHONPATH}"
PY="${PYTHON:-python3}"
exec "$PY" -m tools.lib.package_core build --repo-root "$REPO_ROOT" "$@"
