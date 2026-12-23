# 智能商品与库存管理系统

> 数智系统综合应用实验 · 题目四（智能商品与库存管理系统）+ 智能功能方向 B（中文语义搜索）
> 交付形态：B/S（浏览器/服务器），纯离线运行，不依赖任何外部 API。
> 本 README 同时作为课程提交包中的运行说明。

## 1. 环境与配置

### 1.1 运行环境

| 项 | 版本 / 说明 |
| --- | --- |
| 运行环境 | WSL2 + Ubuntu 24.04（代码在 Windows 侧，经 `/mnt/f/db-lab` 在 WSL 内运行） |
| 语言 | Python 3.12 |
| 数据库 | **seekdb 1.4.0.post1**（MySQL 兼容模式，嵌入式运行，单进程） |
| 向量检索 | 库内 `VECTOR(512)` 列 + HNSW 索引（`DISTANCE=l2`，向量已做 L2 归一化） |
| 全文检索 | 库内 `FULLTEXT` 索引 + ik 中文分词 |
| 语义模型 | `bge-small-zh-v1.5`（本地权重，512 维；Query 加检索指令、Passage 不加） |
| Web 框架 | FastAPI 0.165 + Jinja2 服务端渲染（无前端构建步骤） |
| 密码存储 | scrypt 加盐散列（标准库，不保存明文） |

依赖清单见 `requirements.txt`，测试依赖见 `requirements-dev.txt`。

> 注意：seekdb 的数据目录必须位于 ext4 文件系统（本项目默认为 `~/seekdb-labs/app-data/app.db`），
> 放在 `/mnt/f` 下会打不开库。seekdb 是嵌入式单进程，同一数据目录不能被多个进程同时打开；
> 初始化、测试前应先停止服务，服务的 uvicorn 也不要开多 worker。

### 1.2 新机器的一次性准备

本项目默认代码位于 Windows 侧 `F:\db-lab`（WSL 内 `/mnt/f/db-lab`），WSL 发行版为 `Ubuntu-24.04`，用户为 `student`。在已安装 WSL2 与 Ubuntu 24.04 的机器上，可依次运行仓库中的一次性脚本：

```powershell
# ① 系统级准备（root，一次；创建 student、配置软件源、安装 python3-venv 等）
wsl -d Ubuntu-24.04 -u root -- bash /mnt/f/db-lab/scripts/wsl_provision_root.sh

# ② 模型与课程实验环境（student，一次；创建 lab0/lab3 venv 并下载 BGE 模型）
wsl -d Ubuntu-24.04 -u student -- bash /mnt/f/db-lab/scripts/wsl_provision_user.sh

# ③ 应用环境（student，一次；创建应用 venv 并安装后端/向量依赖）
wsl -d Ubuntu-24.04 -u student -- bash /mnt/f/db-lab/scripts/wsl_provision_app.sh
```

如果只需手工重建应用 venv（模型已下载），等价步骤如下（在 WSL 中执行）：

```bash
python3 -m venv ~/seekdb-labs/app/.venv
~/seekdb-labs/app/.venv/bin/pip install torch --index-url https://download.pytorch.org/whl/cpu
~/seekdb-labs/app/.venv/bin/pip install -r /mnt/f/db-lab/requirements.txt
~/seekdb-labs/app/.venv/bin/pip install -r /mnt/f/db-lab/requirements-dev.txt
```

- BGE 模型位置：`~/seekdb-labs/models/bge-small-zh-v1.5`（512 维）。
- 运行数据的默认目录：`~/seekdb-labs/app-data/app.db`（必须在 WSL 的 ext4 上）。
- 如果代码或发行版不在默认位置，需要同步修改 `scripts/run_app.sh` 中的 `APP_DIR`，并通过环境变量 `DBLAB_WSL_DISTRO` 指定 WSL 发行版。

### 1.3 配置方法

配置模板是仓库根目录的 `.env.example`。所有配置项都有默认值，不创建 `.env` 也能运行；需要改路径或端口时，复制一份再修改：

```powershell
Copy-Item F:\db-lab\.env.example F:\db-lab\.env
```

| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| `DBLAB_DATA_DIR` | `~/seekdb-labs/app-data/app.db` | seekdb 数据目录；必须位于 WSL ext4，不能放在 `/mnt/f` |
| `DBLAB_DB_NAME` | `shop` | 业务库名 |
| `DBLAB_MODEL_PATH` | `~/seekdb-labs/models/bge-small-zh-v1.5` | 本地 BGE 模型目录 |
| `DBLAB_EMBED_DIM` | `512` | 向量维度 |
| `DBLAB_QUERY_INSTRUCTION` | `为这个句子生成表示以用于检索相关文章：` | 查询向量使用的指令前缀 |
| `DBLAB_HOST` | `0.0.0.0` | 服务监听地址 |
| `DBLAB_PORT` | `8000` | 服务端口 |
| `DBLAB_RELOAD` | `0` | 是否开启 uvicorn 热重载；嵌入式数据库会随进程重启，仅开发时使用 |

`DBLAB_SKIP_INDEX_REFRESH=1` 可在批量导入或压测时临时跳过向量索引刷新；`DBLAB_SCHEMA`、`DBLAB_SEED` 可覆盖建表脚本和种子脚本路径，一般保持默认即可。

## 2. 功能

### 2.1 认证与权限

三个角色，权限一律在服务端校验（不依赖前端隐藏菜单）：

| 角色 | 可见范围 | 额外能力 |
| --- | --- | --- |
| 管理员 `admin` | 全部数据与功能 | 用户管理、供应商成本、SQL 查询台 |
| 仓库操作员 `operator` | 商品 / 供应商 / 单据 / 台账 / 看板 | 看不到供货价，进不了用户管理 |
| 查询用户 `viewer` | 仅**在售**商品 | 库存只显示「有货 / 紧张 / 无货」，看不到精确数量 |

隔离分三层：行级（`viewer` 仅 `on_sale`）、列级（成本、库存数量按角色投影）、
可观测（越权访问记录审计日志）。

### 2.2 业务功能

- **主数据管理**：分类、供应商、商品的增删改查；新建或修改描述时重建语义向量；
  删除受外键保护（被单据或流水引用时提示改为「下架」）。
- **采购入库**：建单为草稿（不动库存）→ 确认时在**同一事务**内改库存并写流水；支持作废、删除草稿。
- **销售 / 领料出库**：确认前整体预检库存，任一行不足则**整单回滚**；并发下由条件更新兜底。
- **退货入库**：引用原出库单冲销，单价取原单，累计退货量不得超过已出库量。
- **库存台账**：按商品查看流水，展示期初、期间入库/出库、期末与逐行累计结存，支持日期区间与分页。
- **统计看板**：库存总量与金额、低库存预警、近 30 天出入库趋势、出库 Top10、分类分布。
- **防重复提交**：创建类表单使用服务端一次性令牌，双击提交只会落一张单。

### 2.3 智能检索（方向 B）

- **语义检索**：自然语言 → BGE 向量 → HNSW 近邻；支持分类、价格区间、只看有货等过滤（过滤下推到 SQL）。
- **关键词检索**：ik 分词全文索引，按相关度排序。
- **混合检索**：语义与关键词两路名次用 RRF 融合，结果标注命中来源（语义 / 关键词 / 两者）。
- **相似商品**：商品详情页给出向量近邻 Top-5，用于关联推荐。
- **数据同步**：写入后同步刷新向量索引，商品改完即可被检索到。

### 2.4 辅助能力

- **SQL 查询台**（仅管理员）：执行 12 条预设查询（多表 JOIN、聚合、Top-N、窗口函数、语义检索、
  全文检索、对账），只接受预设编号，不接受自由 SQL。

## 3. 架构

```text
浏览器
  │  HTTP（表单 / JSON）
  ▼
FastAPI 路由层（app/main.py）          认证、权限依赖、页面与接口
  │
  ├─ 业务服务层（app/services.py）      校验、事务、错误翻译、检索与统计
  │     ├─ 库存变更唯一入口（app/inventory.py）：条件 UPDATE + 写流水
  │     ├─ 防重复提交（app/idempotency.py）：一次性令牌
  │     └─ 预设查询白名单（app/presets.py）
  │
  ├─ 语义编码（app/embedding.py）        BGE 模型封装
  │
  ▼
seekdb（嵌入式，单进程）
  ├─ 11 张业务表（ORGANIZATION = HEAP）
  ├─ 向量索引（products.embedding，HNSW）
  └─ 全文索引（products 名称与描述，ik 中文分词）
```

设计要点：

1. **向量与业务数据同库同表**：检索结果与价格、库存处在同一视图内，不存在「向量库与业务库两套数据」的同步问题。
2. **库存只能经流水变更**：所有出入库都走 `apply_movement`（条件更新 + 写不可变流水），
   `Σ 流水 = 库存` 由自动化断言守护。
3. **单据状态机**：草稿 → 已确认 / 已作废；已确认单据不允许物理删除，需要更正时通过退货冲销或调整流水处理。
4. **权限在服务端**：路由依赖 + SQL 条件 + 字段投影，越权请求返回 403 并留审计日志。

## 4. 目录结构

```text
app/       应用代码
  main.py          路由（页面 + JSON 接口）
  services.py      业务服务层（CRUD、单据事务、检索、统计、台账）
  inventory.py     库存变更唯一入口
  auth.py          会话与角色守卫
  idempotency.py   防重复提交令牌
  presets.py       SQL 查询台白名单
  db.py            嵌入式 seekdb 启动与连接封装
  embedding.py     BGE 模型封装
  templates/ static/  服务端渲染页面与样式
sql/       DDL、静态种子、12 条关键查询、3 个视图
seed/      200 条商品种子数据、检索评测集
scripts/   初始化、环境准备、验证、压测与验收脚本
tests/     pytest 快速回归
labs/      教学实验 0 与实验 3 的脚本
```

本仓库（以及课程提交包中的 `db-lab/`）只包含源代码与运行说明。课程提交包根目录另有 `提交材料/`，包含数据库设计文档、SQL 文件、系统功能说明与测试材料；Git 仓库不包含这些文档。

## 5. 初始化与启动

```powershell
# ① 初始化数据库（建库建表 + 200 条商品 + 向量 + 演示单据，可重复执行）
#    注意：会重建数据目录，执行前请先停止服务
wsl -d Ubuntu-24.04 -u student -- /home/student/seekdb-labs/app/.venv/bin/python /mnt/f/db-lab/scripts/init_app_db.py --reset

# ② 启动服务（窗口保持前台，约 10~15 秒完成模型加载与索引预热）
powershell -ExecutionPolicy Bypass -File F:\db-lab\scripts\start_app.ps1
```

也可以直接在 WSL 中启动：

```bash
bash /mnt/f/db-lab/scripts/run_app.sh
```

浏览器打开 <http://localhost:8000>。演示账号（口令均为 `Lab@2026`）：

| 账号 | 角色 |
| --- | --- |
| `admin1` | 管理员 |
| `op1` | 仓库操作员 |
| `view1` | 查询用户 |

健康检查：<http://localhost:8000/healthz> 返回数据库状态、模型维度与商品数。开发时可用 `start_app.ps1 -Reload` 开启热重载。

## 6. 测试

```bash
# 在 WSL 中执行；快速回归约 30–40 秒。测试夹具会自动复制数据库副本，跑完删除，不影响演示库
cd /mnt/f/db-lab
~/seekdb-labs/app/.venv/bin/python -m pytest -v

# 业务验收脚本（每个脚本运行后生成本地测试结果文件，不修改演示库数据）
for s in test_auth test_business test_outbound test_ledger_stats test_search test_permissions test_console_errors; do
  ~/seekdb-labs/app/.venv/bin/python scripts/$s.py
done
```

- 运行测试前应停止应用服务；pytest 与多数验收脚本使用数据库副本，认证脚本会直接使用主库并清理临时账号。
- 脚本写出的本地结果属于运行产物；课程提交包中的整理版测试材料见 `提交材料/05-测试材料/`。
- 演示前可运行 `scripts/demo_preflight.py` 做一次环境自检（16 项，覆盖数据量、账号、模型、示例查询与权限）。

## 7. 演示数据规模

商品 200、分类 12、供应商 12、供货关系 230、入库单 35、出库单 30、库存流水 331、用户 6。
种子数据由固定随机种子确定性生成，重复执行结果一致。

## 8. 课程提交包说明

课程提交包由平台上的三个上传项组成：实验报告、代码压缩包、演示视频。本压缩包内的目录结构如下：

| 课程提交内容 | 位置 |
| --- | --- |
| 1 源代码与运行说明 | 压缩包根目录的 `db-lab/`，运行说明即本 README |
| 2 数据库设计文档 | `提交材料/02-数据库设计文档/` |
| 3 SQL 文件 | `提交材料/03-SQL文件/`（代码运行所用 SQL 另在 `db-lab/sql/`） |
| 4 系统功能说明 | `提交材料/04-系统功能说明/` |
| 5 测试材料 | `提交材料/05-测试材料/` |
| 6 演示材料 | 实验报告 7.2 的系统截图；演示视频在平台单独上传 |

- 压缩包根目录还有 `提交说明.md` 作为总索引；实验报告和视频不放入压缩包。
- 压缩包解压到 `F:\` 后，代码位于 `F:\db-lab`，提交材料位于 `F:\提交材料`。
- GitHub 仓库只保存本仓库内容，不提交 `提交材料/` 与数据库设计文档。
