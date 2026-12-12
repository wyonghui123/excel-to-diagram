# -*- coding: utf-8 -*-
"""把运行时耗时画像合并进仓内基线（工具生成，禁止手改）。

用法::

    python scripts/update_duration_baseline.py            # 合并 test_temp/test_durations.json
    python scripts/update_duration_baseline.py --dry-run  # 只打印摘要，不写回
    python scripts/update_duration_baseline.py --digits 2 # 数值保留位数（默认 2）

口径（与 ``meta/tests/duration_profile.py`` 一致）:
  - 只认正数秒，键统一为相对路径正斜杠；
  - 排除 ``meta/tests/performance/``（独立车道，不参与 slow 判定）；
  - 实测键覆盖基线同名键，未覆盖键保留旧值（并集）；
  - 基线原有键全部保留（含 0.0 占位与 performance/ 旁路权重，不因过滤而丢失）；
  - 内容无变化时不改 ``generated_at``，避免纯时间戳噪声 diff。
"""
import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from meta.tests.duration_profile import (  # noqa: E402
    BASELINE_PROFILE_REL,
    EXCLUDED_PREFIX,
    RUNTIME_PROFILE_REL,
    load_profile,
)

#: 与 meta/tests/slow_lane.py 的 P0-4 决策保持一致（阈值不得降到 10s）
THRESHOLD_SECONDS = 20.0
TOP_N = 0


def _raw_files(path):
    """读取画像原始 ``files`` 映射（保留 0.0 与 performance/ 等旁路条目）。"""
    try:
        with open(path, 'r', encoding='utf-8') as handle:
            data = json.load(handle)
    except Exception:
        return {}
    raw = data.get('files', data) if isinstance(data, dict) else {}
    if not isinstance(raw, dict):
        return {}
    result = {}
    for key, value in raw.items():
        if not isinstance(value, (int, float)):
            continue
        result[str(key).replace('\\', '/')] = float(value)
    return result


def _rounded(value, digits):
    return round(float(value), digits)


def merge_profiles(baseline, runtime, digits):
    """实测覆盖同名键、保留未覆盖旧值；返回 (merged, updated, added)。"""
    merged = dict(baseline)
    updated = added = 0
    for key, value in runtime.items():
        value = _rounded(value, digits)
        if key in merged and abs(merged[key] - value) < 1e-9:
            continue
        if key in merged:
            updated += 1
        else:
            added += 1
        merged[key] = value
    return merged, updated, added


def _slow_preview(files, limit=8):
    slow = sorted(((k, v) for k, v in files.items()
                   if v >= THRESHOLD_SECONDS and not k.startswith(EXCLUDED_PREFIX)),
                  key=lambda item: item[1], reverse=True)
    return slow[:limit], len(slow)


def main(argv=None):
    parser = argparse.ArgumentParser(description='合并运行时耗时画像到仓内基线')
    parser.add_argument('--runtime', default=str(PROJECT_ROOT / RUNTIME_PROFILE_REL),
                        help='运行时画像路径（默认 test_temp/test_durations.json）')
    parser.add_argument('--baseline', default=str(PROJECT_ROOT / BASELINE_PROFILE_REL),
                        help='仓内基线路径（默认 meta/tests/duration_baseline.json）')
    parser.add_argument('--digits', type=int, default=2, help='耗时保留小数位，默认 2')
    parser.add_argument('--dry-run', action='store_true', help='只打印摘要，不写回文件')
    args = parser.parse_args(argv)

    runtime_path = Path(args.runtime)
    baseline_path = Path(args.baseline)
    runtime = load_profile(runtime_path)
    # 基线保留全部原始键（含 0.0 占位与 performance/ 旁路权重），只对实测值过滤
    baseline = _raw_files(baseline_path)
    if not runtime:
        print('[baseline] 运行时画像为空或不可读: %s' % runtime_path)
        return 1

    merged, updated, added = merge_profiles(baseline, runtime, args.digits)
    kept = len(merged) - updated - added
    print('[baseline] 实测 %d 条，更新 %d，新增 %d，保留旧值 %d，合计 %d'
          % (len(runtime), updated, added, kept, len(merged)))

    changed = merged != baseline
    slow_preview, slow_total = _slow_preview(merged)
    print('[baseline] ≥%.0fs 文件 %d 个（前 %d）:' % (THRESHOLD_SECONDS, slow_total,
                                                 len(slow_preview)))
    for rel, seconds in slow_preview:
        print('  %6.2fs  %s' % (seconds, rel))

    if not changed:
        print('[baseline] 无变化，保持 generated_at 不变')
        return 0
    if args.dry_run:
        print('[baseline] dry-run：未写回')
        return 0

    # 保持基线原有键序，新增键按字典序追加，避免无意义的重排 diff
    ordered = [k for k in baseline if k in merged]
    ordered += sorted(k for k in merged if k not in baseline)
    payload = {
        'generated_at': datetime.now().isoformat(timespec='seconds'),
        'source': 'scripts/update_duration_baseline.py 合并 %s（并集，保留未覆盖旧值）'
                  % Path(RUNTIME_PROFILE_REL),
        'threshold_seconds': THRESHOLD_SECONDS,
        'top_n': TOP_N,
        'profiled_files': len(merged),
        'files': {k: merged[k] for k in ordered},
    }
    baseline_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print('[baseline] 已写回 %s（profiled_files=%d）' % (baseline_path, len(merged)))
    return 0


if __name__ == '__main__':
    sys.exit(main())