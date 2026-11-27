# 数据库应用大实验 · 智能商品与库存管理系统

题目四（商品与库存管理）+ 智能功能方向 B（中文语义搜索），交付形态为 **B/S（浏览器 + FastAPI 服务端）**。

数据库主体使用 **seekdb**：业务表、`VECTOR(512)` 向量列、`ik` 中文全文索引都在同一个引擎里，
业务数据与检索数据同源、同事务更新，不存在"向量库与业务库两份数据要同步"的问题。

---

## 1. 环境（均已在本机实测通过）

| 组件 | 版本 | 说明 |
| --- | --- | --- |
| 宿主 | Windows 10/11 x64 | 开发、浏览器、代码仓库都在 Windows 侧 |
| 运行环境 | **WSL2 + Ubuntu 24.04.5 LTS** | 发行版名 `Ubuntu-24.04`，与指导书一致 |
| Python | **3.12.3** | Ubuntu 24.04 自带 |
| seekdb | **pyseekdb / pylibseekdb 1.4.0.post1** | 课程固定版本 |
| 语义模型 | **BAAI/bge-small-zh-v1.5（512 维，CPU）** | 与实验3 完全同源 |
| 深度学习 | torch 2.15.0+cpu、sentence-transformers 6.1.0 | CPU 推理足够 |
| Web | FastAPI 0.165.0 + uvicorn 0.54.0 + Jinja2 3.1.6 | **无前端构建步骤** |

三个互相隔离的虚拟环境（都在 WSL 的 ext4 上）：

| venv | 用途 |
| --- | --- |
| `~/seekdb-labs/lab0/.venv` | 实验0 |
| `~/seekdb-labs/lab3/.venv` | 实验3 |
| `~/seekdb-labs/app/.venv` | 本综合应用 |

模型与数据：

```text
~/seekdb-labs/models/bge-small-zh-v1.5/    # 本地 BGE 模型（离线加载）
~/seekdb-labs/app-data/app.db              # 应用数据库目录（必须在 ext4！）
```

---

## 2. 目录结构

```text
F:\db-lab\
├─ app\                     # FastAPI 应用（代码在 Windows 侧，WSL 里通过 /mnt/f/db-lab 运行）
│   ├─ main.py              # 路由：登录/检索/商品/分类/供应商/入库单/用户管理
│   ├─ auth.py              # 会话、当前用户、角色守卫、改密
│   ├─ services.py          # 业务服务层：CRUD + 校验 + 数据库错误翻译 + 入库单事务
│   ├─ inventory.py         # 库存变更唯一入口（条件 UPDATE + 写流水）
│   ├─ idempotency.py       # 防重复提交：服务端一次性表单令牌
│   ├─ db.py                # 嵌入式 seekdb 启动 + PyMySQL 连接与事务封装
│   ├─ embedding.py         # BGE 模型封装（Query 加指令，Passage 不加）
│   ├─ security.py          # 口令散列与校验（scrypt，无第三方依赖）
│   ├─ config.py            # 全部路径/端口可用环境变量覆盖
│   ├─ templates\ static\   # 服务端渲染页面与样式
├─ seed\
│   └─ products_seed.py     # 200 条商品的可维护清单（向量在初始化时生成）
├─ labs\
│   ├─ lab0\                # 实验0 教学脚本（从指导书原样抽取）
│   └─ lab3\                # 实验3 教学脚本 00→09（原样抽取）
├─ sql\
│   ├─ 01_schema.sql        # 建表脚本（11 张表：PK/FK/CHECK/UNIQUE/向量索引/全文索引）
│   ├─ 02_seed.sql          # 静态种子（角色 3、分类 12、供应商 12）
│   ├─ 03_queries.sql       # 12 条关键业务查询（JOIN/聚合/Top-N/台账/检索/对账）
│   └─ 04_views.sql         # 3 个视图（在售商品/低库存预警/库存对账）
├─ scripts\
│   ├─ extract_lab_scripts.py        # 从 docx 抽取教学代码
│   ├─ wsl_provision_root.sh         # 发行版级准备（用户/镜像/基础包）
│   ├─ wsl_provision_user.sh         # lab0/lab3 的 venv + 依赖 + 模型下载
│   ├─ wsl_provision_app.sh          # 应用 venv
│   ├─ sync_labs.sh                  # 把 labs 同步到 ext4 家目录再运行
│   ├─ init_app_db.py                # 建库建表 + 灌数据（用户/商品/供货/单据/流水）+ 向量 + 自检
│   ├─ verify_schema.py              # A3/A4 验收：独立库建表 + 26 项约束与 ENUM 回归断言
│   ├─ explain_index.py              # A4 证据：9 组 SQL 的「用/不用索引」EXPLAIN 对照
│   ├─ run_queries.py                # B3：执行 03_queries.sql 全部查询并产出结果证据
│   ├─ verify_views.py               # B4：建视图 + 9 项行为断言 + 生成证据
│   ├─ gen_data_dictionary.py        # A7：从库内元数据生成 docs/数据字典.md
│   ├─ test_auth.py                  # C1–C3：认证与权限集成测试（32 项）
│   ├─ test_business.py              # D1–D2：CRUD 与入库事务集成测试（48 项，跑在库副本上）
│   ├─ test_outbound.py              # D3–D4：出库与退货冲销集成测试（38 项，跑在库副本上）
│   ├─ test_ledger_stats.py          # D5–D7：台账/看板/防重复提交测试（42 项，跑在库副本上）
│   ├─ bench_ledger.py               # G6：台账分页的索引收益（5 万条流水，跑在库副本上）
│   ├─ eval_search.py                # E5：检索效果评测（51 条标注，Top-1/Top-3/MRR）
│   ├─ check_similar.py              # E4：相似商品抽样证据
│   ├─ list_indexes.py               # 导出全部索引清单（文档与实际库对账）
│   ├─ probe_*.py                    # 引擎能力探测（语法/外键/ENUM 索引/EXPLAIN/检索质量）
│   ├─ check_design_doc.py           # 设计文档结构自检（表格/mermaid/引用）
│   ├─ check_doc_counts.py           # 文档行数与编号一致性自检
│   ├─ run_app.sh / start_app.ps1    # 启动 B/S 服务（Windows 侧一条命令）
│   ├─ run_lab3.sh                   # 按顺序跑实验3 的 00→09
│   └─ patch_lab3_step06_output.py   # 修指导书 06/07 字段名不一致（详见 §6）
├─ docs\                            # 设计文档/数据字典/测试证据（**仅本地保留，不随本仓库分发**）

├─ 手工测试用例.md                # G2：33 条手工用例（前置 + 步骤 + 预期 + 自动化覆盖）
├─ 演示脚本.md                    # G3：15 分钟演示时间轴、逐步操作与备用方案
│   ├─ 实验记录.md                    # 实验0/3 复现记录
│   ├─ 报告素材\A3-ddl\               # 建表证据（含每张表 SHOW CREATE TABLE 全文）
│   ├─ 报告素材\A4-index\             # 索引 EXPLAIN 对照证据
│   ├─ 报告素材\B2-seed\              # 种子数据自检结果 seed-summary.json
│   ├─ 报告素材\B3-queries\           # 12 条关键查询的执行结果
│   ├─ 报告素材\B4-views\             # 视图定义与验证证据
│   ├─ 报告素材\C1-auth\              # 认证与权限测试证据
│   ├─ 报告素材\D1-D2-crud\           # CRUD 与入库事务测试证据
│   ├─ 报告素材\D3-D4-outbound\       # 出库与退货冲销测试证据
│   ├─ 报告素材\D5-D7-ledger\         # 台账/看板/防重复提交测试证据
│   ├─ 报告素材\E4-similar\           # 相似商品抽样
│   ├─ 报告素材\E5-eval\              # 检索评测（51 条标注）
│   ├─ 报告素材\E6-permissions\       # 权限感知测试
│   ├─ 报告素材\G1-pytest\            # pytest 回归
│   ├─ 报告素材\G6-perf\              # 台账分页索引收益
│   ├─ lab3-output\                  # 实验3 结果 JSON
│   └─ 【模板】…实验报告.docx          # 学校报告模板（排版必须照它）
├─ logs\                    # 运行日志（.gitignore）
├─ .env.example             # 配置模板（真实 .env 不入库）
└─ requirements.txt
```

---

## 3. 首次安装（换一台机器时照做）

```powershell
# ① 导入 Ubuntu-24.04（不需要 Store，直接导入官方 rootfs，避免 raw.githubusercontent 超时）
#    镜像地址：https://cdimages.ubuntu.com/ubuntu-wsl/noble/daily-live/current/noble-wsl-amd64.wsl
wsl --import Ubuntu-24.04 F:\wsl\Ubuntu-24.04 F:\wsl-images\noble-wsl-amd64.wsl --version 2

# ② 发行版级准备（建 student 用户、apt/pip 换清华源、装 python3-venv）
wsl -d Ubuntu-24.04 -u root -- bash /mnt/f/db-lab/scripts/wsl_provision_root.sh

# ③ 实验环境的 venv + 依赖 + 本地模型
wsl -d Ubuntu-24.04 -u student -- bash /mnt/f/db-lab/scripts/wsl_provision_user.sh

# ④ 应用环境的 venv
wsl -d Ubuntu-24.04 -u student -- bash /mnt/f/db-lab/scripts/wsl_provision_app.sh
```

> `wsl --list --online` 在本机会因 `raw.githubusercontent.com` 超时而失败，所以用"下载 .wsl 镜像 + `--import`"的方式安装，不依赖 Microsoft Store。

---

## 4. 运行 B/S 应用

```powershell
# 首次：初始化数据库（建库建表 + 12 条演示商品 + 512 维向量）
wsl -d Ubuntu-24.04 -u student -- /home/student/seekdb-labs/app/.venv/bin/python /mnt/f/db-lab/scripts/init_app_db.py --reset

# 启动服务（此窗口保持前台运行）
powershell -ExecutionPolicy Bypass -File F:\db-lab\scripts\start_app.ps1
# 需要热重载时： -File ... -Reload
```

### 测试怎么跑

```bash
# 快速回归（约 30 秒，16 项主链路；自动复制数据库副本，跑完删除）
~/seekdb-labs/app/.venv/bin/python -m pytest -v

# 完整验收套件（242 项，每个套件都会在本地写自己的证据文件到 docs/报告素材/（不随仓库分发））
for s in test_auth test_business test_outbound test_ledger_stats test_search test_permissions; do
  ~/seekdb-labs/app/.venv/bin/python scripts/$s.py
done
```

两者分工：`pytest` 是改完代码就跑的快检；`scripts/test_*.py` 是带证据生成的验收套件，
跑完把结果写进本地的 `docs/报告素材/<步骤>/`，报告里直接引用（该目录被 .gitignore 忽略）。

然后浏览器打开 **http://localhost:8000** ：

- `/login` 登录页：除 `/healthz` 外所有页面都要求登录，未登录一律 302 到登录页
- `/` 商品列表（viewer 只能看到在售商品，行级隔离写在 SQL 里）
- `/?q=适合宿舍用的便携小台灯&mode=semantic` 检索页：语义 / 关键词 / 混合三种模式，支持分类、
  价格区间、只看有货、返回条数等过滤（过滤在 SQL 里下推，不是取回结果再筛）
- `/api/search?q=...&mode=hybrid&category_id=3&price_min=10&price_max=100&in_stock=1&top_k=5`
  JSON 接口（未登录返回 302；参数非法返回 400）
- `/me/password` 修改自己的口令
- `/admin/users` 用户管理（仅管理员；其他人直接访问会拿到 403 页面）
- `/products` 商品管理（管理员可增删改；操作员只读）
- `/categories`、`/suppliers` 分类与供应商（新增/删除仅管理员；供应商页面**供货价列只对管理员渲染**）
- `/inbound` 入库单列表 → `/inbound/new` 新建草稿 → `/inbound/{id}` 详情页确认/作废/删除
- `/outbound` 出库单（销售出库 / 领料出库）→ 确认时校验库存，任何一行不足**整单回滚**
- `/inbound/return/{出库单id}` 退货入库（引用原出库单、单价取原单、累计可退量限制）
- `/products/{id}` 商品详情（字段随角色变化：viewer 只看到「有货/紧张/无货」，operator 看到精确库存与台账入口，admin 再加供货价）
- `/admin/query` SQL 查询台（仅管理员；只执行 12 条白名单预设查询，不接受自由 SQL）
- `/dashboard` 统计看板（总量/金额/低库存预警/30 天出入库趋势/出库 Top10/分类分布；成本口径仅管理员）
- `/products/{id}/ledger` 库存台账（期初 + 期间流水 + 期末，支持日期区间与分页）
- `/healthz` 数据库/模型健康检查（无需登录，便于运维探活）

WSL2 会把 WSL 内 `0.0.0.0:8000` 自动映射到 Windows 的 `localhost:8000`，不需要配端口转发或防火墙。

### 演示数据与初始账号

`init_app_db.py --reset` 会重建并灌入一套完整业务数据（可重复执行，结果确定——随机数种子固定为 20261126）：

| 对象 | 规模 |
| --- | --- |
| 商品 | **200** 条（12 个类目，每条含 BGE 512 维向量） |
| 分类 / 供应商 | 12 / 12 |
| 供货关系 | 230 条（每商品 1 个主供应商 + 30 个次供应商） |
| 入库单 | 30 张（27 已确认 + 3 草稿）+ 5 张退货入库 |
| 出库单 | 30 张（27 已确认 + 3 草稿） |
| 库存流水 | 331 条（期初 adjust 199 条 + 单据流水），满足 `Σqty_delta = products.stock` |
| 用户 | 6 个（3 个角色各 2 个），初始口令统一为 `Lab@2026` |

| 账号 | 角色 | 能做什么 |
| --- | --- | --- |
| `admin1` / `admin2` | 管理员 | 全部功能（含成本查看、用户管理、SQL 查询台） |
| `op1` / `op2` | 仓库操作员 | 出入库、退货、台账、预警；看不到供货成本 |
| `view1` / `view2` | 查询用户 | 只读在售商品与语义检索 |

### 实测效果（200 条商品）

| 自然语言查询 | Top-1 结果 | L2 距离 |
| --- | --- | --- |
| 适合宿舍用的便携小台灯 | 宿舍便携LED小台灯（¥39.9，库存 25） | 0.7130 |
| 宿舍晚上敲键盘不想吵到室友 | 静音机械键盘（¥299，库存 10） | 0.8715 |
| 给猫玩的玩具 | 猫玩具球（¥19，库存 45） | 0.8803 |
| 厨房空间小想省地方的收纳 | 调料收纳架（¥55，库存 18） | 0.8669 |
| 夏天宿舍太热想降温 | USB桌面小风扇（¥35，库存 45） | 0.9260 |

> 最后一条是数据驱动迭代的例子：首轮"小太阳取暖器"排第一，原因是风扇文案只写了"风速"没写"降温/夏天"；
> 给三个风扇类商品补上"吹风降温 / 夏天降温 / 配合空调降温"后，风扇正确排到第一。
> 这个迭代过程可以直接写进报告的"检索质量分析"。

---

## 5. 复现实验0 与实验3

教学脚本从指导书 docx **原样抽取**（`scripts/extract_lab_scripts.py`），未做逻辑改动。

```bash
# 实验0
bash /mnt/f/db-lab/scripts/sync_labs.sh
cd ~/seekdb-labs/lab0 && ~/seekdb-labs/lab0/.venv/bin/python 00_check_env.py
~/seekdb-labs/lab0/.venv/bin/python 01_seekdb_basics.py     # 输出与指导书第 19 节逐条一致

# 实验3（00→09，日志落在 /mnt/f/db-lab/logs/lab3/）
bash /mnt/f/db-lab/scripts/run_lab3.sh
```

实验3 关键指标（本机实测，与指导书参考值完全一致）：

| 指标 | Original | Colloquial | Semantic Rewrite |
| --- | --- | --- | --- |
| Recall@1 | 0.5000 | 0.5000 | 0.4000 |
| Recall@5 | 1.0000 | 0.9750 | 1.0000 |
| Hit@1 | 1.0000 | 1.0000 | 0.8000 |
| MRR@10 | 1.0000 | 1.0000 | 0.9000 |

语义检索 vs 字符 n-gram 词面基线（Original）：R@3 `0.9750 vs 0.6750`，H@1 `1.0000 vs 0.6000`，MRR `1.0000 vs 0.7458`；
60 个 Query 变体中语义更好 19 次、词面更好 1 次、相同 40 次。明细见 `docs/lab3-output/`。

---

## 6. 已知问题与踩坑记录（都已验证并处理）

| # | 现象 | 原因 | 处理 |
| --- | --- | --- | --- |
| 1 | 在 `/mnt/f`（Windows 盘）下 `seekdb_open failed: code=-1` | drvfs/9p 文件系统不支持 seekdb 需要的文件语义 | **数据目录一律放 ext4**（`~/seekdb-labs/app-data/`），代码仍放 Windows 侧 |
| 2 | `pip install` 报 `getaddrinfo failed` | 本机 pip 默认源 `pmirrors.tuna.tsinghua.edu.cn` 已无 DNS | 换 `https://pypi.tuna.tsinghua.edu.cn/simple`（写进 `/etc/pip.conf`） |
| 3 | `wsl --list --online` 超时 | `raw.githubusercontent.com` 访问不稳定 | 用 `cdimages.ubuntu.com` 的 `.wsl` 镜像 + `wsl --import` |
| 4 | 实验3 步骤 07/08 报 `KeyError: 'query_text'` | 指导书 06 写出的字段名是 `text`，07/08 读的是 `query_text` | 不改教学代码，用 `patch_lab3_step06_output.py` 补别名后继续 |
| 5 | 插入后立刻 `APPROXIMATE` 查询返回 0 行 | 向量索引是"增量 + 快照"两级 HNSW，`SYNC_MODE=ASYNC`，写入后异步合并 | 批量写入后调用 `CALL dbms_index_manager.REFRESH()`。实测（WSL + seekdb 1.4.0.post1，200 条商品）：单行更新后新向量约 0.35 s 可见、旧向量约 0.05 s 消失；预热后刷新 0.2–0.8 s，200→5000 行基本不随行数增长；编辑商品端到端 0.93–0.99 s。进程刚启动后的首次刷新更慢（实测 1.3–19 s），故**应用启动时预热一次**（实测 0.41 s）；刷新失败只记警告并提示"检索可能短暂滞后"，不把已保存的修改报成失败。数据见 `docs/报告素材/M1-M3-index-latency/` |
| 6 | `INSERT` 向量列报 `Operand should contain 1 column(s)` | PyMySQL 把 list 渲染成 `(a,b,c)`，而 VECTOR 列要字符串字面量 | 统一用 `db.vector_literal()` 生成 `'[0.1,0.2,...]'` |
| 7 | CHECK 约束报错出现在 `execute` 而非 `commit` | seekdb 即时校验 | 事务层在 `execute` 周围 catch（`db.transaction()` 已处理回滚） |
| 8 | `WHERE status='on_sale'` 报 `Invalid argument (1210)`，连 `EXPLAIN` 都失败 | **ENUM 列进了索引**：只要索引被选中、且对 ENUM 列做 `=`/`IN`，引擎就报 1210；ENUM 移出索引后正常 | 所有 ENUM 列一律不建索引（它们只有 2~3 个取值，本就不该建）。复现：`scripts/probe_enum_index.py`、`probe_enum_index2.py`；回归断言在 `verify_schema.py` §5.1 |
| 9 | `ORDER BY l2_distance(..., (SELECT ...)) APPROXIMATE` 报 `Using vector index without column ref or vector const expr` | 近似检索要求**查询向量是字面量或列引用**，不能是子查询 | 应用把 BGE 向量作为参数（字面量）传入；`sql/03_queries.sql` 的 Q9 用精确排序以便直接执行，并在注释里给出近似写法 |
| 10 | 台账的累计结存与 `qty_after` 不一致 | 种子数据的 `created_at` 是随机的，而 `qty_after` 按插入顺序累积——**写入顺序必须与时间顺序一致** | 种子改成"先规划再按时间升序写入"，期初流水固定在最早期；`init_app_db.py` 增加窗口函数断言（`SUM() OVER` vs `qty_after`） |
| 11 | 连续两次建入库单报"已存在（唯一约束冲突）" | 单号用"秒级时间戳 + 操作员"生成，同一秒内建两张单会撞 `UNIQUE(order_no)` | 单号改为"时间 + 4 位随机"（`services._gen_order_no`），唯一键仍作为并发兜底 |
| 12 | 表单字段名写成 `_token` 时应用启动直接报 `PydanticUserError: Fields must not use names with leading underscores` | FastAPI 用 Pydantic 生成表单模型，字段名不能以下划线开头 | 表单字段改名 `form_token`（比用 alias 绕开更直观） |
| 13 | 台账按日期过滤后，累计结存与 `qty_after` 对不上 | 窗口函数只算"过滤后剩下的行"时，区间内第一行的结存会从 0 起算 | 子查询里先对**全历史**做 `SUM() OVER`，外层再按时间过滤；测试断言每行累计结存 = `qty_after` |
| 14 | 检索 SQL 加了一列 `safety_stock` 后，接口报 `could not convert string to float: 'on_sale'` | 代码按**位置**取列（`r[8]`），SELECT 里插入新列后下标整体后移 | 加列时同步改下标，并在注释里写清列顺序（例如 `distance` 是第 10 列 = 索引 9）；更稳的做法是让游标返回 dict |
| 15 | 相似商品 Top-1 偶尔跨类（如"USB桌面小风扇"推荐出"夹子式书桌台灯"） | BGE-small 抓到的是"桌面/USB/宿舍"场景相似，而不是品类相似；小模型对细粒度品类区分有限 | 不通过改数据掩盖：报告里作为效果边界说明；工程上可在候选集上加类目过滤或重排（本课程数据量下未做）。同类情况见 `docs/报告素材/E4-similar/` |

---

## 7. 进度与下一步

已完成：

1. 环境全部落地并实测：WSL Ubuntu-24.04 + Python 3.12 + 手册固定版本依赖 + 本地 BGE；
2. 实验0、实验3 全部脚本原样跑通，指标与指导书一致；
3. B/S 骨架跑通：浏览器 → FastAPI → 嵌入式 seekdb → BGE 向量 → 语义检索结果页；
4. **数据库设计 A1–A7 完成**：11 张表 DDL、角色权限矩阵、ER 图、关系模式、索引设计与 EXPLAIN 证据、
   视图、数据字典（`docs/数据库设计.md` + `docs/数据字典.md`）；
5. **数据层 B1–B4 完成**：建表脚本接入应用；200 条商品 + 12 类目 + 12 供应商 + 230 条供货关系
   + 65 张单据 + 331 条库存流水，自检 21 项全过（库存恒等式、台账累计结存、语义检索抽检）；
   12 条关键业务查询跑通（`sql/03_queries.sql` + `docs/报告素材/B3-queries/`）；
   3 个视图（`sql/04_views.sql`）9 项断言全过。
6. **认证与权限 C1–C4 完成**：签名 Cookie 会话（登录/登出/自助改密）、三角色服务端守卫、
   管理员用户管理（新增/重置/停用）；32 项集成测试全 PASS，含"绕过菜单直接 POST"的越权用例
   （`docs/报告素材/C1-auth/auth-test.md`）；数据隔离到行级（viewer 仅在售商品）与列级
   （供货价只有管理员能查）。
7. **业务功能 D1–D4 完成**：
   - D1 商品/分类/供应商 CRUD（服务端校验 + 数据库错误翻译 + 删除保护），商品改名/改描述时同事务重建语义向量；
   - D2 采购入库"草稿不动库存 → 确认同事务改库存+写流水"，含重复确认防护、金额与明细核对、作废与删除草稿；
   - D3 出库（销售/领料）确认前**整体预检**库存，任一行不足则**整单回滚**（不会扣一半）；
   - D4 退货入库引用原出库单，单价取原单，累计可退量 = 已出量 − 已退量（含草稿），防止超退。
   合计 48 + 38 项集成测试全 PASS（`docs/报告素材/D1-D2-crud/`、`D3-D4-outbound/`）。
8. **台账 / 看板 / 防重复提交 D5–D7 完成**：
   - D5 库存台账：`SUM() OVER (ORDER BY created_at, id)` 在**全历史**上算累计结存再按区间截取，
     保证每行累计结存 = 流水的 `qty_after`；支持日期区间、分页，期初/期末与当前库存对得上；
   - D6 统计看板：总量/库存金额/低库存预警/近 30 天按日出入库趋势/出库 Top10/分类分布，
     成本口径仅管理员可见（与供货价的列级隔离一致）；
   - D7 防重复提交：服务端一次性表单令牌（内存 + 线程锁 + TTL），双击建单只落一张；
     配合"确认操作的条件 UPDATE"构成两层防护。
   42 项集成测试全 PASS（`docs/报告素材/D5-D7-ledger/`）。
9. **语义检索 E1–E3 完成**：
   - E1 向量随业务同步：新建、改描述、删除都会刷新索引（刷新失败只警告不报错），
     下架商品保留向量但按 `status` 过滤（viewer 不可见，admin 可见）；
   - E2 检索页：三种模式切换、分类/价格/只看有货/返回条数过滤、相似度与耗时展示、
     空结果引导、参数非法时给提示而不是 500；
   - E3 混合检索：语义 top-N 与关键词 top-N 用 **RRF（k=60）** 融合，结果标注
     "语义#x + 关键词#y / 仅语义 / 仅关键词"，不依赖两种分数的量纲。
   41 项集成测试全 PASS（`docs/报告素材/E1-E3-search/`）。

下一步：权限感知检索细化（E6）、测试与验收（G）。

---

## 8. 仓库说明与协作

远程仓库：<https://github.com/ricksk021/db-app-lab>（Public）

**入库的内容**：应用代码（`app/`）、教学实验脚本（`labs/`）、环境与运行脚本（`scripts/`）、
文档与实验留档（`docs/`，含报告模板与实验3 结果）、`README`、`requirements.txt`、`.env.example`、
`.gitignore`、`.gitattributes`、任务书 `数据库应用实验要求.md`。

**刻意不入库的内容**（`.gitignore` 已覆盖）：

| 内容 | 原因 |
| --- | --- |
| `docs/SeekDB_实验*.docx` | 任课教师的**教学内容**（含讲解与参考结果），避免在公开仓库二次分发；本地保留，需要时从课程站获取 |
| `_notes/` | 私人的交接文档（环境、工作流、计划、进度），只给作者与 AI 看 |
| `data/`、`*.db`、`labs/**/seekdb_lab*.db/` | seekdb 运行时数据目录（体积大、与机器绑定），且必须放在 WSL ext4 上 |
| `logs/`、`*.log` | 运行日志，含本机路径与时序，无仓库价值 |
| `.venv/`、`__pycache__/`、`*.pyc` | 虚拟环境与字节码 |
| `.env` | 任何密钥/本机路径覆盖值只留在本机，仓库只有 `.env.example` |
| `labs/**/output/` | 实验中间产物；摘要结果已留档到 `docs/lab3-output/` |

> 报告模板 `docs/【模板】数据库应用系统设计实验报告（实验三：应用系统部分）.docx` **是入库的**：
> 它是空白表格，排版（宋体小四、1.5 倍行距、目录样式）必须照它来，队友需要它才能格式合规。

**日常协作流程**：

```powershell
cd F:\db-lab
git status                       # 提交前务必看一眼，确认没有 .db / .docx / .env 混进来
git add -A
git commit -m "feat: ..."
git pull --rebase                # 两人协作时先同步
git push
```

> 注意：`git add -A` 之后请扫一眼 `git status --short`。如果看到 `docs/SeekDB_*.docx` 或任何 `*.db`，
> 说明 `.gitignore` 被绕过（例如用了 `git add -f`），应当 `git rm --cached` 撤销。

