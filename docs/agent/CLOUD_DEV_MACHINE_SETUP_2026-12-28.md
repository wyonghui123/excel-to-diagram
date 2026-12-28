# 腾讯云开发机 Setup 交接文档（2026-12-28）

> 用途：把当前 Windows 开发环境（`D:\filework`）完整复刻到腾讯云轻量应用服务器，供另一个智能体执行 setup。
> 目标机信息来自用户提供的腾讯云控制台截图；未确认项已标「待探测」，执行时先探测再动手。

---

## 1. 目标机信息（腾讯云轻量应用服务器）

| 项 | 值 |
|---|---|
| 实例名称 | Node.js-Lcdp |
| 实例 ID | lhins-6pu2wu1q |
| 地域 | 上海（上海五区） |
| 公网 IPv4 | 124.222.45.240 |
| 套餐 | 特惠型实例 |
| 规格 | 4 核 vCPU / 4 GB 内存 / 40 GB SSD 云硬盘 |
| 流量/带宽 | 300 GB/月，3 Mbps |
| 到期时间 | 2027-04-07 10:30:39 |
| 镜像 | 名称含「Node.js」（预装 Node.js 的 Lighthouse 镜像，**具体 OS 版本待探测**） |

**执行前先探测**（不要假设发行版）：

```bash
cat /etc/os-release
uname -m
free -h && df -h / && nproc
node -v && npm -v 2>/dev/null || echo "no node"
python3 --version 2>/dev/null || echo "no python3"
```

> 资源提示：4 GB 内存对「PG + pytest 套件」偏紧，建议加 4 GB swap；40 GB 盘需控制缓存/临时文件体积（见 §8）。

---

## 2. 本地 Windows 基线环境（要复刻的现状）

| 组件 | 当前 Windows 开发机 | Linux 目标机建议 |
|---|---|---|
| OS | Windows（Git Bash + PowerShell 5） | Linux（按 `/etc/os-release` 实际发行版，以下以 Ubuntu 22.04/24.04 为例） |
| 工作区根 | `D:\filework` | `/opt/filework`（与 `D:\filework` 同构） |
| 主仓库 | `D:\filework\excel-to-diagram`（git 仓） | `/opt/filework/excel-to-diagram` |
| 远端 | `git@github.com:wyonghui123/excel-to-diagram.git`（分支 `main`） | 同（需 SSH key 或 HTTPS + PAT） |
| git 身份 | `Dev Agent (V061 staging)` / `dev@archworkspace.local` | 建议沿用或按用户要求设置 |
| Python | 3.14.3（`C:\Users\Administrator\AppData\Local\Python\pythoncore-3.14-64\python.exe`） | 3.12+（Ubuntu 24.04 自带 3.12；建议 venv 安装依赖），Windows 3.14 已验证 |
| Python 依赖 | `requirements.txt`（运行）+ `requirements-dev.txt`（测试/检查） | 同，`pip install -r requirements-dev.txt` |
| Node / npm | v24.14.0 / 11.9.0（前端 Vite/Vue + Vitest/Playwright） | 镜像已带 Node，确认 ≥ 20（建议 22/24） |
| Git | 2.53.0 | 任意较新版本（apt 默认即可） |
| PostgreSQL | **17.5**，安装在 `D:\pg\17\pgsql`，数据目录 `D:\pg\data`，端口 5432，监听 `127.0.0.1`，服务名 `pg17-meta`，认证 `trust` | PostgreSQL **17**（最低要求 `MIN_PG_VERSION=15`，见 `meta/core/pg_rls.py`；建议装 17 与本地一致） |
| PG 初始化 | `D:\pg\bootstrap.sql` + `D:\pg\grants.sql`（见 §5） | 用同样两份 SQL 初始化 |
| 测试入口 | `python d:\filework\test.py ...`（兼容包装，真源 `scripts/test_entry.py`） | 在 `/opt/filework/test.py` 放同一包装器（见 §4.5）或直接 `python scripts/test_entry.py ...` |

### 2.1 仓库外、不入 git 但需要复刻的文件

| 路径 | 内容 | 处理方式 |
|---|---|---|
| `/opt/filework/test.py` | 统一测试入口兼容包装（指向 `excel-to-diagram/scripts/test_entry.py`） | 见 §4.5 重新创建 |
| `/opt/filework/.trae/rules/` | 工作区级规则 4 份：`IRON-RULES-CHEATSHEET.md`、`SESSION_REMINDER.md`、`START_HERE.md`、`RULES_INDEX.md` | 仓库内已有 `excel-to-diagram/.trae/rules/` + `AGENTS.md`；若新机用 Trae，向用户索取这 4 份（源：Windows `D:\filework\.trae\rules\`）拷到 `/opt/filework/.trae/rules/` |
| `.env`（仓库根，git 未跟踪） | 本地开发配置（键名见 `.env.example`：`VITE_DEV_PORT`、`FLASK_PORT`、`JWT_SECRET_KEY`、`DB_BACKEND` 等） | `cp .env.example .env`，端口留空走 `scripts/ports.json` 真源（FE=3006 / BE=3010）；AI/飞书密钥按需向用户索取 |
| `test_temp/`、`.runtime/`、`.platform_seed_cache/` | 运行期/测试临时目录（gitignore） | 自动生成，无需拷贝 |

### 2.2 仓库关键约定（setup 后必须知道）

- **测试唯一入口**：`python /opt/filework/test.py --file <path>`（或 `python scripts/test_entry.py --db sqlite|pg --file ...`）；**禁止直接 `pytest` / `python -m pytest`**（铁律 L1）。
- **端口唯一真源**：`scripts/ports.json`（FE=3006，BE=3010，wms_exec=3040 等）；任何代码不得硬编码端口。
- **多 Agent 隔离**：独立 worktree（`git worktree add -b <name> ../<name>-worktree main`），测试用 `AGENT_SLOT` 环境变量隔离 PG schema（slot0 共享，slotN 私有，前缀 `t_slotN_`）；改后端需重启服务时走 `python scripts/service_manager.py acquire-session / start --slot N / release-session --slot N`。
- **PG 测试库**：`meta_test`，测试 DSN 固定形态 `postgresql://meta_migrator@127.0.0.1:5432/meta_test`（无密码 → 需 `pg_hba.conf` 对 127.0.0.1 开 `trust`）。
- **P2 全量测试 PG 适配**：进度与剩余待办见 `docs/specs/spec-tenant-pg-rls-2026-12-16/plan-full-suite-pg-adaptation-2026-12-18.md`（§11/§12）与交接单 `docs/specs/spec-tenant-pg-rls-2026-12-16/handover-p2-remaining-pool-2026-12-28.md`。

---

## 3. 目标机 Setup 步骤（给执行智能体，Ubuntu 系为例）

> 非 root 用户请在命令前加 `sudo`；若镜像是 Debian/CentOS，用对应包管理器替换 apt 命令并先探测包名。

### 3.0 基础环境

```bash
sudo apt-get update
sudo apt-get install -y git curl ca-certificates build-essential pkg-config \
  python3 python3-venv python3-dev libpq-dev
# 4GB 内存加 swap（可选但推荐）
sudo fallocate -l 4G /swapfile && sudo chmod 600 /swapfile && sudo mkswap /swapfile && sudo swapon /swapfile
echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab
```

### 3.1 安装 PostgreSQL 17（与本地一致；最低 15）

Ubuntu 官方源可能只有 16，推荐加 PGDG 源装 17：

```bash
sudo apt-get install -y postgresql-common
sudo /usr/share/postgresql-common/pgdg/apt.postgresql.org.sh -y
sudo apt-get install -y postgresql-17 postgresql-client-17
sudo systemctl enable --now postgresql
psql --version   # 期望 17.x
```

> 若镜像源受限装不上 17，Ubuntu 24.04 自带 `postgresql-16` 也可（`MIN_PG_VERSION=15`），但需在文档/交接里注明版本差异。

### 3.2 配置认证与初始化（对齐本地 `pg_hba.conf` 与两份 SQL）

1. 编辑 `/etc/postgresql/17/main/pg_hba.conf`，确保本机 trust（本地 Windows 即 `local all all trust` + `host all all 127.0.0.1/32 trust`）：
   ```
   local   all             all                                     trust
   host    all             all             127.0.0.1/32            trust
   host    all             all             ::1/128                 trust
   ```
2. 执行初始化 SQL（**必须在 `meta_test` 库存在之前建角色，顺序不能反**）：

```bash
sudo -u postgres psql -v ON_ERROR_STOP=1 <<'SQL'
CREATE ROLE meta_migrator LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
CREATE ROLE meta_app      LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
CREATE ROLE meta_ops      LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
CREATE DATABASE meta_test OWNER meta_migrator ENCODING 'UTF8';
SQL

sudo -u postgres psql -v ON_ERROR_STOP=1 -d meta_test <<'SQL'
GRANT CONNECT ON DATABASE meta_test TO meta_app, meta_ops;
GRANT USAGE ON SCHEMA public TO meta_app, meta_ops;
ALTER DEFAULT PRIVILEGES FOR ROLE meta_migrator IN SCHEMA public
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO meta_app;
ALTER DEFAULT PRIVILEGES FOR ROLE meta_migrator IN SCHEMA public
    GRANT USAGE, SELECT ON SEQUENCES TO meta_app;
ALTER DEFAULT PRIVILEGES FOR ROLE meta_migrator IN SCHEMA public
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO meta_ops;
ALTER DEFAULT PRIVILEGES FOR ROLE meta_migrator IN SCHEMA public
    GRANT USAGE, SELECT ON SEQUENCES TO meta_ops;
SQL

sudo systemctl reload postgresql
psql "postgresql://meta_migrator@127.0.0.1:5432/meta_test" -c 'select current_user, current_database(), version();'
```

> 若重载后仍要求密码：确认 `pg_hba.conf` 修改的是实际集群（`/etc/postgresql/17/main/`），并 `sudo systemctl restart postgresql`。
> 不需要安装任何 PG 扩展（本地未使用 `CREATE EXTENSION`）。
> 备注：本地 Windows 另配有 Windows 服务 `pg17-meta`（`pg_ctl -D D:\pg\data -l pg_ctl.log start` 注册而来）；Linux 用系统 `postgresql.service` 即可。

### 3.3 Python 环境

```bash
sudo mkdir -p /opt/filework && sudo chown -R "$USER":"$USER" /opt/filework
python3 --version   # 需 >= 3.10，建议 3.12+（Windows 基线为 3.14.3）
python3 -m venv /opt/filework/.venv
source /opt/filework/.venv/bin/activate
python -m pip install -U pip
# 克隆后执行（见 3.4）：
# python -m pip install -r /opt/filework/excel-to-diagram/requirements-dev.txt
```

> `requirements-dev.txt` 已 `-r requirements.txt`；包含 `psycopg2-binary`、`pytest`（仅作库被 `test_entry.py` 调用，**不要直接执行 pytest**）、`playwright`、`locust`、`ruff`。
> 若需要跑浏览器 E2E：`python -m playwright install --with-deps chromium`（磁盘约 +500MB，按需）。

### 3.4 克隆仓库

```bash
# 方式 A：SSH（推荐，需先在 GitHub 配置该机公钥：ssh-keygen -t ed25519 -C "dev@archworkspace.local" 后把 ~/.ssh/id_ed25519.pub 交给用户添加 Deploy Key / 账号 key）
git clone git@github.com:wyonghui123/excel-to-diagram.git /opt/filework/excel-to-diagram

# 方式 B：HTTPS + PAT
# git clone https://github.com/wyonghui123/excel-to-diagram.git /opt/filework/excel-to-diagram

cd /opt/filework/excel-to-diagram
git config user.name "Dev Agent (V061 staging)"
git config user.email "dev@archworkspace.local"
git log --oneline -1   # 期望在 main 最新提交（本文档提交之后）
source /opt/filework/.venv/bin/activate
python -m pip install -r requirements-dev.txt
# 前端（可选，仅前端开发/构建需要；镜像已带 node/npm）
npm ci   # 若 lock 冲突可用 npm install
```

### 3.5 创建测试入口包装器 `/opt/filework/test.py`

与 Windows `D:\filework\test.py` 完全同构（仓库外文件，不在 git 内）：

```python
# -*- coding: utf-8 -*-
"""统一测试入口 (兼容包装)。

真源已入库: excel-to-diagram/scripts/test_entry.py (2026-11-30)。
用法: python /opt/filework/test.py --all|--failed|--file <path>|--changed|--status
"""
import runpy
import sys
from pathlib import Path

_TARGET = Path(__file__).with_name('excel-to-diagram') / 'scripts' / 'test_entry.py'

if __name__ == '__main__':
    if not _TARGET.is_file():
        sys.exit(f'[TEST-ENTRY] 真源缺失: {_TARGET}')
    runpy.run_path(str(_TARGET), run_name='__main__')
```

### 3.6 环境变量约定（测试/PG）

| 变量 | 值 | 说明 |
|---|---|---|
| `TEST_PG_DSN` | `postgresql://meta_migrator@127.0.0.1:5432/meta_test` | PG 测试 DSN（测试命名空间，勿与运行时 `PG_DSN`/`DB_BACKEND` 混用） |
| `P2_SESSION_SEED` | `1` | 复用 session 级种子模板，大幅加速 PG 套件；首次会构建模板 |
| `AGENT_SLOT` | 单 agent 可不设（=0）；多 agent 并行各自设 `15`/`16`… | PG 测试 schema 前缀隔离（slot0 `t_`，slotN `t_slotN_`） |
| `TEST_STALL_TIMEOUT` | `1200` | 套件卡死超时（秒） |
| `PYTHONUTF8` | `1` | Windows 必需；Linux 默认 UTF-8，可不设 |
| 勿手动设置 | `TEST_DB_BACKEND` | 由 `test_entry.py` 按 `--db` 注入；测试不继承运行时 `DB_BACKEND` |

### 3.7 冒烟验证（setup 完成判据）

在 `/opt/filework/excel-to-diagram`、已激活 venv：

```bash
# 1) SQLite 冒烟（应 exit 0，json 中 failed=0）
python /opt/filework/test.py --db sqlite \
  --file "meta/tests/tools/test_transaction_ops_check.py" \
  --json /tmp/smoke_sqlite.json --port 3070 --force --timeout 300 --no-perf-gate

# 2) PG 冒烟（应 exit 0，failed=0；该文件为 PG 直通用例）
TEST_PG_DSN='postgresql://meta_migrator@127.0.0.1:5432/meta_test' P2_SESSION_SEED=1 \
python /opt/filework/test.py --db pg \
  --file "meta/tests/service/status/test_status_derivation.py" \
  --json /tmp/smoke_pg.json --port 3070 --force --timeout 300 --no-perf-gate

# 3) 门禁自检
python scripts/lint_tests.py --changed --baseline meta/tests/lint_baseline.json --fail-on medium --sqlite-patterns
python scripts/gen_specs_index.py --check
python scripts/service_manager.py doctor   # 端口/服务/锁体检（无服务时给出提示属正常）
```

- 查看结果：`cat /tmp/smoke_sqlite.json`（字段 `total/passed/failed/errors/skipped/aborted/exit_code`）；失败明细在同目录 `test_failed_<trace_id>.jsonl`。
- 跑完后确认 PG 未残留测试 schema（测试 teardown 自动回收；异常中断可用 `meta/tests/pg_test_provider.py` 的清理入口/`sweep_orphan_schemas`）。
- 若 PG 冒烟报 `schema` 相关错误：检查 `AGENT_SLOT` 是否与残留模板冲突，换 slot 或清理残留 schema 重试。

---

## 4. 测试运行速查（与 Windows 一致）

```bash
cd /opt/filework/excel-to-diagram
source /opt/filework/.venv/bin/activate
# SQLite
env -u TEST_PG_DSN -u SQLITE_DB_PATH -u ARCH_DB_PATH -u P2_SESSION_SEED \
  python scripts/test_entry.py --db sqlite --file "meta/tests/a.py,meta/tests/b.py" \
  --json test_temp/g1.json --port 3070 --force --timeout 300 --no-perf-gate
# PG
TEST_PG_DSN='postgresql://meta_migrator@127.0.0.1:5432/meta_test' P2_SESSION_SEED=1 \
  python scripts/test_entry.py --db pg --file "meta/tests/a.py,meta/tests/b.py" \
  --json test_temp/pg.json --port 3070 --force --timeout 600 --no-perf-gate
```

- `--file` 支持逗号分隔多文件；`--json` 落 `test_temp/`（gitignore）。
- PG 闸门要求文件已在 `meta/core/db_backends.py::TEST_READY_FILES[BACKEND_PG]` 登记，否则 exit 2；整文件 SQLite 专有夹具登记 `SQLITE_ONLY_TESTS`（PG 下 skipped、exit 0）。
- `test_temp/` 目录需存在：`mkdir -p test_temp`。
- 日志重定向在 Linux 用普通 `> file 2>&1` 即可（UTF-8；Windows 的 UTF-16 `*>` 仅 PowerShell 需要）。

---

## 5. 数据库初始化 SQL（与本地 `D:\pg\bootstrap.sql` / `grants.sql` 一致）

`bootstrap.sql`：

```sql
-- Local dev bootstrap: 3-role model per spec (meta_migrator / meta_app / meta_ops)
CREATE ROLE meta_migrator LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
CREATE ROLE meta_app      LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
CREATE ROLE meta_ops      LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
CREATE DATABASE meta_test OWNER meta_migrator ENCODING 'UTF8';
```

`grants.sql`（`\c meta_test` 后执行）：

```sql
GRANT CONNECT ON DATABASE meta_test TO meta_app, meta_ops;
GRANT USAGE ON SCHEMA public TO meta_app, meta_ops;
ALTER DEFAULT PRIVILEGES FOR ROLE meta_migrator IN SCHEMA public
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO meta_app;
ALTER DEFAULT PRIVILEGES FOR ROLE meta_migrator IN SCHEMA public
    GRANT USAGE, SELECT ON SEQUENCES TO meta_app;
ALTER DEFAULT PRIVILEGES FOR ROLE meta_migrator IN SCHEMA public
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO meta_ops;
ALTER DEFAULT PRIVILEGES FOR ROLE meta_migrator IN SCHEMA public
    GRANT USAGE, SELECT ON SEQUENCES TO meta_ops;
```

---

## 6. Linux 与 Windows 差异注意点

1. **规则中 Windows 专属条目在 Linux 不适用**：PowerShell `curl` 别名、`Get-Process`、`taskkill`、`*> file` UTF-16 日志等是 Windows 约束；Linux 直接用 bash 工具链即可。
2. **仍生效的铁律**：禁直接 `pytest`（统一走 `test.py`/`test_entry.py`）；禁在 main 主工作树直接 commit 多 Agent 并行工作（用 worktree）；禁修改 `stash@{0}`。
3. **路径**：规则/文档里的 `d:\filework\...` 映射为 `/opt/filework/...`；仓库内脚本若出现反斜杠路径或 `.ps1` 入口，Linux 优先用 `.py`/`.sh` 等价入口；`agent_bootstrap.ps1` 在 Linux 不可用 → 直接 `git worktree add -b <name> ../<name>-worktree main` 手动建 worktree，端口/schema 隔离用 `AGENT_PORT`/`AGENT_SLOT`。
4. **PG 认证**：本地 Windows 是 trust；Linux 若保持 trust 即可无密码 DSN（与 `TEST_PG_DSN` 形态一致）；若改为 `scram-sha-256`，需给角色设密码并改 DSN（会与既有文档/测试约定不一致，**不建议**）。
5. **文件换行/编码**：仓库以 LF 为主；Linux 默认 UTF-8，`PYTHONUTF8` 可不设。
6. **大小写敏感**：Linux 文件系统区分大小写，import 路径必须与文件名完全一致（Windows 不敏感可能掩盖问题）。
7. **资源**：4 GB 内存务必开 swap；40 GB 盘建议定期清理 `test_temp/`、`/tmp`、旧 worktree、PG 残留测试 schema。

---

## 7. 验收清单（Setup 完成标准）

- [ ] `cat /etc/os-release` 已记录实际发行版与版本
- [ ] `python3 --version` ≥ 3.12（venv 已建：`/opt/filework/.venv`）
- [ ] `node -v` / `npm -v` 正常（≥ Node 20；前端按需 `npm ci`）
- [ ] `psql --version` 为 17.x（或注明 16.x 差异）
- [ ] `psql "postgresql://meta_migrator@127.0.0.1:5432/meta_test" -c 'select 1'` 成功（无密码）
- [ ] 仓库克隆在 `/opt/filework/excel-to-diagram`，`git log --oneline -1` 为 main 最新
- [ ] `pip install -r requirements-dev.txt` 成功
- [ ] `/opt/filework/test.py` 包装器已创建
- [ ] §3.7 的 SQLite 冒烟与 PG 冒烟均 exit 0、`failed=0`
- [ ] `lint_tests.py` 与 `gen_specs_index.py --check` 通过
- [ ] 已记录「与本文档的差异项」（如 PG 版本、Python 版本、OS 包管理器）并回报用户

---

## 8. 后续开发入口（Setup 后接手任务）

1. 先读 `AGENTS.md`（仓库根）+ `.trae/rules/`（仓库内）+ `docs/agent/ENV_AND_PORTS.md`。
2. P2 待办池（58 文件，批 120 起）：`docs/specs/spec-tenant-pg-rls-2026-12-16/handover-p2-remaining-pool-2026-12-28.md`（含每批流程、命令、修复套路、禁区）。
3. 进度真源：`docs/specs/spec-tenant-pg-rls-2026-12-16/plan-full-suite-pg-adaptation-2026-12-18.md`（§1 基线 / §11 批次记录 / §12 变更记录）。
4. 会话体检：`python scripts/service_manager.py doctor`。
