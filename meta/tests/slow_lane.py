# -*- coding: utf-8 -*-
"""slow 车道判定：耗时画像 + 静态豁免 → pytest slow 标记。

从 ``meta/tests/conftest.py``（原 1813~1993 行）抽出，规则与阈值集中在此文件；
conftest 只保留 ``_PROJECT_ROOT`` 与一个薄适配调用，改 slow 口径不必再动全局 conftest。

判定口径（搬迁自 conftest，未改变行为）：
1. 画像 >= ``_SLOW_DURATION_THRESHOLD`` 的文件 + ``_SLOW_TEST_FILES_ENV`` +
   ``_SLOW_TEST_DIRS`` 统一加 ``pytest.mark.slow``。
2. 运行时画像 ``test_temp/test_durations.json`` 覆盖仓内基线 80% 以上（=至少一轮
   完整实测）时取代基线；覆盖不足（局部 ``--file`` 跑、干净检出）时与基线并集，
   保证跳过清单可复现。
3. ``--fast`` 用 ``-m 'not slow'`` 跳过该车道，``--slow`` 只跑该车道，两段覆盖全量。
"""
import json
import os
import sys
from datetime import datetime

import pytest

# [TEST-EFF P2-3] 慢文件清单的单一来源 = 耗时画像（见 _SLOW_DURATION_THRESHOLD）。
# 旧的人工登记表 _SLOW_TEST_FILES 已删除：14 条里 2 条文件已不存在、7 条实测 <20s，
# 剩下 5 条 >=20s 的已被 baseline/实测画像全覆盖。人工表只会随文件改名/拆分腐化，
# 且与画像口径互相冲突（同一文件两处判定）。
#
# [TEST-EFF P2-3b 2026-12-11] 静态表原样删除会把 4 个「环境依赖」重文件也放回 --fast：
# 它们的用例在本机无数据/无服务时会在 setup 里几百毫秒内 skip 掉，画像因此记成
# 0.2~19.8s（其中 3 个 <1s，历史登记口径是 >=55s/文件）。这类文件的耗时不可由
# 画像判定，只能静态豁免；除这 4 条外不再保留任何人工耗时条目。
_SLOW_TEST_FILES_ENV = {
    # 全域扫描类: 依赖用例自建数据, 无数据时 0.5~0.3s 全 skip
    'meta/tests/_consolidated/test_p1_custom_domains.py',
    'meta/tests/api/test_object_meta_all.py',
    # BO 数据依赖: 259/286 行 "Business object 1 not found" 直接 skip
    'meta/tests/interceptors/test_validation_interceptors.py',
    # 实测 19.8s 贴阈值, 并发下被压低到阈值以下, 属测量噪声而非真快
    'meta/tests/api/test_action_api.py',
}

# [TEST-EFF P0-2] 实测整体偏慢的目录组（按前缀匹配，覆盖目录内全部文件）。
# e2e/bo_action 依赖后端服务、migrations/post_v2_1/m8 为重量级集成用例，
# --fast（-m 'not slow'）时应整组跳过，而不是逐个登记。
_SLOW_TEST_DIRS = (
    'meta/tests/e2e/bo_action/',
    'meta/tests/m8/',
    'meta/tests/migrations/',
    'meta/tests/post_v2_1/',
)

# [TEST-EFF P0-1 2026-12-10] 慢文件清单动态化。
# 静态集合只覆盖了历史报告里的人工条目，实测 Top 慢文件中有 8 个从未被标记，
# 导致 --fast（-m 'not slow'）仍要付这几分钟。改动：从 baseline/实测画像取重文件。
#
# [TEST-EFF P0-4 2026-12-11] 阈值 5s + Top150 会把 slow 车道撑成近似全量。
# 实测 5s 阈值命中 389/1258 文件（基线总耗时 5688s 的绝大部分），再叠加 4 个慢目录，
# `--slow` 收集到 13165 条用例、墙钟 88 分钟仍未跑完尾 12 个, 与「重文件独立车道」
# 的初衷相反（普通 5~10s 文件在 2 worker 下本可被 --fast 高效吸收）。
# 收紧为明确的重文件口径：只认 >=20s 的文件（基线 52 个 / 2713s，覆盖基线 48% 时间），
# 取消 Top-N 补齐（Top-N 是「凑数」机制, 会把中等文件也拖进 slow）。
_SLOW_DURATION_THRESHOLD = 20.0
_SLOW_TOP_N = 0
_DURATION_PROFILE_FILE = os.path.join('test_temp', 'test_durations.json')
# [TEST-EFF P0-1b 2026-12-11] 仓内耗时基线。
# test_temp/test_durations.json 是运行时产物，干净 worktree / CI 首次跑必然缺失，
# 此时 --fast 只剩静态清单（96 文件 / 321s），相对 1258 文件 / 6309s 的全量只省 5%，
# 等于退化成全量。基线把一次全量实测结果入库，保证 --fast 在任何干净检出上
# 都跳过同一批慢文件；运行时画像继续叠加，用于吸收本机最新变化。
_DURATION_BASELINE_FILE = os.path.join('meta', 'tests', 'duration_baseline.json')
_BASELINE_MAX_AGE_DAYS = 60
# [TEST-EFF P0-5 2026-12-11] 运行时画像覆盖基线文件数的比例达到该值，视为一轮
# 完整实测，直接取代历史并集。实测：基线∪历史 6374s 与最新热态画像 4589s 差 28%，
# 191 个文件已降到基线的一半以下（ref_graph 65.9s→5.7s），但并集把它们永久钉在
# 慢车道；这就是 --slow 里长期混着「早就不慢」文件的原因。
_SLOW_RUNTIME_COVERAGE_MIN = 0.8
# 运行时画像里耗时 < 该值的文件不足以证明「变快」：整文件被 skip / 环境缺省时
# 也会测出接近 0，若据此从慢车道除名，等环境恢复后它会在 --fast 车道里重新变重。
# 实测 ref_graph 65.9s→5.7s、auth_granular 36.8s→5.1s 这类真实提速都 >=2s。
_SLOW_DEMOTION_MIN_SECONDS = 2.0

_MEASURED_SLOW_CACHE = {}   # {项目根: slow 相对路径集合}
_BASELINE_AGE_WARNED = set()


def _profile_measurements(path):
    """读取一份耗时画像，返回 {相对路径: 秒}（正斜杠）。

    画像缺失/损坏/格式不符时返回空字典（不抛异常，不影响另一份画像）。
    performance/ 不参与 slow 判定：它走 --perf 独立车道（入口已 --ignore）。
    解析口径唯一真源：``meta/tests/duration_profile.py``（test_entry 分批共用）。
    """
    from meta.tests.duration_profile import load_profile
    return load_profile(path)


def _slow_files_from_measurements(measured):
    """从 {相对路径: 秒} 取「>=阈值」的文件集合（_SLOW_TOP_N>0 时补 Top-N）。"""
    slow = {rel for rel, seconds in measured.items()
            if seconds >= _SLOW_DURATION_THRESHOLD}
    for rel, _ in sorted(measured.items(), key=lambda kv: kv[1],
                         reverse=True)[:_SLOW_TOP_N]:
        slow.add(rel)
    return slow


def safe_stderr_print(msg):
    """Cross-platform stderr print: force UTF-8 to avoid PowerShell mojibake.

    [P0 v3.18+] Error messages must use UTF-8 encoding.
    Without reconfigure, Windows PowerShell (default GBK) renders CJK as garbled text.
    """
    try:
        if hasattr(sys.stderr, 'reconfigure'):
            sys.stderr.reconfigure(encoding='utf-8', errors='replace')
    except Exception:
        pass
    try:
        print(msg, file=sys.stderr, flush=True)
    except UnicodeEncodeError:
        print(msg.encode('ascii', errors='replace').decode('ascii'), file=sys.stderr)


def _warn_baseline_age(project_root):
    """基线超过 _BASELINE_MAX_AGE_DAYS 天时提示刷新（每个进程只提示一次）。"""
    if project_root in _BASELINE_AGE_WARNED:
        return
    _BASELINE_AGE_WARNED.add(project_root)
    try:
        with open(os.path.join(project_root, _DURATION_BASELINE_FILE),
                  'r', encoding='utf-8') as f:
            generated_at = json.load(f).get('generated_at')
        age_days = (datetime.now() - datetime.fromisoformat(generated_at)).days
    except Exception:
        return
    if age_days > _BASELINE_MAX_AGE_DAYS:
        safe_stderr_print(
            f'[TEST-EFF] 耗时基线已 {age_days} 天未更新: {_DURATION_BASELINE_FILE} '
            f'(阈值 {_BASELINE_MAX_AGE_DAYS} 天; 重跑全量后重新生成)'
        )


def load_measured_slow_files(project_root):
    """返回需标记 slow 的相对路径集合。

    优先级：覆盖足够广的运行时画像（一轮完整实测）> 仓内基线；运行时画像不足
    一个完整轮次（局部 --file 跑、刚清理过）时才与基线并集，保证干净检出也有
    可复现的跳过清单。TEST_SLOW_STALE_BASELINE=1 可强制回到「永远并集」的旧行为。
    """
    cached = _MEASURED_SLOW_CACHE.get(project_root)
    if cached is not None:
        return cached
    slow = set()
    if os.environ.get('TEST_SLOW_DYNAMIC') == '0':
        _MEASURED_SLOW_CACHE[project_root] = slow
        return slow
    baseline = _profile_measurements(
        os.path.join(project_root, _DURATION_BASELINE_FILE))
    runtime = _profile_measurements(
        os.path.join(project_root, _DURATION_PROFILE_FILE))
    if baseline:
        _warn_baseline_age(project_root)
    # 运行时画像覆盖基线 80% 以上 = 至少一轮完整实测，可取代历史并集；
    # 局部 --file 跑出来的画像不足，退回并集，保证判定不会因采样面小而过窄。
    coverage_ok = bool(baseline) and (
        len(set(runtime) & set(baseline))
        >= _SLOW_RUNTIME_COVERAGE_MIN * len(baseline))
    if os.environ.get('TEST_SLOW_STALE_BASELINE') == '1' or not coverage_ok:
        slow |= _slow_files_from_measurements(baseline)
        slow |= _slow_files_from_measurements(runtime)
    else:
        slow |= _slow_files_from_measurements(runtime)
        # 画像里 <2s 的文件不当作「已提速」，保留基线里的慢判定（见常量说明）。
        slow |= {
            rel for rel, seconds in baseline.items()
            if seconds >= _SLOW_DURATION_THRESHOLD
            and runtime.get(rel, 0.0) < _SLOW_DEMOTION_MIN_SECONDS
        }
    _MEASURED_SLOW_CACHE[project_root] = slow
    return slow


def mark_slow_files(items, project_root):
    """给耗时画像（>=阈值）+ _SLOW_TEST_FILES_ENV + _SLOW_TEST_DIRS 统一加 slow 标记 (幂等)。

    TEST_SLOW_DYNAMIC=0 只关闭画像部分，环境豁免（静态表/目录）始终生效。
    """
    slow_rels = load_measured_slow_files(project_root) | set(_SLOW_TEST_FILES_ENV)
    if not slow_rels and not _SLOW_TEST_DIRS:
        return
    slow_paths = {
        os.path.normcase(os.path.join(project_root, rel))
        for rel in slow_rels
    }
    slow_dirs = tuple(
        os.path.normcase(os.path.join(project_root, rel))
        for rel in _SLOW_TEST_DIRS
    )
    for item in items:
        filepath = os.path.normcase(str(item.fspath))
        if filepath in slow_paths or (slow_dirs and filepath.startswith(slow_dirs)):
            item.add_marker(pytest.mark.slow)