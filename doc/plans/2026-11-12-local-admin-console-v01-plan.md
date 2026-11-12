# WSL Local Admin Console v0.1 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 在 WSL 提供不上传业务数据的本地管理台，贯通输入登记、受控构建、状态/日志、验收和有界图谱浏览。

**Architecture:** 一个 loopback Python 服务、独立 SQLite 管理状态、单 Worker 和独立构建进程组。复用现有重建/发布，不引入第二套图谱事实生成逻辑。

**Tech Stack:** Python 3.11+ 标准库、SQLite、WSL Linux 进程组、原生 HTML/CSS/JS。

**Spec:** `doc/designs/2026-11-12-local-admin-console-v01-design.md`

## Global Constraints

- 服务仅 127.0.0.1:8766，前端本地资源；无源码/APK/JAR/图谱/日志外传。
- 运行时无新增第三方依赖；用户终端允许联网安装工具，任务不自动安装或升级。
- 单个运行任务，FIFO；取消 TERM 后 10 秒仍存活才 KILL；不承诺断点续跑。
- JSON 请求不超过 64 KiB；日志单次 64 KiB、每任务持久化最多 50 MiB；任务分页最多 100。
- 图搜索 60 条/页；子图深度 4、节点 1000、边 5000；画布 80 节点/400 边。
- 管理状态不写 graph DB；解析器能力与来源精度保持原状；所有版本/报告展示真实身份。
- 产品代码在 project/，随受管 payload 安装；不依赖 Windows checkout。
- 不在本次开发自动全量重建真实 AOSP、不删除历史/输入、不部署 Sites。

## Review Focus

1. 合法路径预检后被软链接替换：使用前重新检查，越界必须拒绝。
2. 构建完成发布与取消同一时刻发生：按实际 commit identity 判定，不误报已回滚。
3. 外部网页或 DNS rebinding：未授权 GET、伪 Host、跨域写操作均不可获取数据或启动任务。
4. 服务重启且旧构建进程仍存活：不得重复启动或按过期 PID 杀错进程。
5. 构建失败但旧报告存在：不将旧 build_id 作为当前成功，不混合查询版本。

---

## Task 1: 本地项目、路径策略和持久任务状态

**Files:** Create `project/admin_console/{__init__,models,store,paths}.py`; Test `project/tests/unit/test_admin_store.py`, `test_admin_paths.py`.

**Interfaces:** `PathPolicy(allowed_roots: tuple[Path,...]).resolve(path: str, *, kind: str) -> Path`; `AdminStore(path: Path)` 提供 `create_project(name, install_root, inputs) -> dict`、`enqueue(project_id, frozen_config) -> dict`、`claim_next() -> dict | None`、`transition(job_id, expected, target, details) -> bool`、`list_jobs(limit, cursor) -> dict`。外部 ID 为 UUID，时间 UTC，数据库事务保护领取。

- [ ] RED：测试根外路径、软链接逃逸、预检后替换、NUL/URL/相对路径被拒绝；同一真实 install_root 不可重复登记。
- [ ] RED：测试配置冻结、重启保留、两连接同时领取只能成功一个、非法状态转换拒绝、分页边界。
- [ ] Run `.venv/bin/python -m pytest -q tests/unit/test_admin_store.py tests/unit/test_admin_paths.py`，确认失败源于缺功能。
- [ ] 实现最小 SQLite schema、参数化 SQL、事务和 realpath 策略；不读任意用户目录。
- [ ] 同命令 GREEN，运行 project 完整 pytest，提交 `feat(admin): add local project and job state`。

## Task 2: 预检和固定构建命令

**Files:** Create `project/admin_console/{preflight,commands}.py`; Test `project/tests/unit/test_admin_preflight.py`.

**Interfaces:** `preflight(project: dict, policy: PathPolicy) -> dict` 返回 checks、blocking、degraded；`build_command(project: dict, job_dir: Path) -> tuple[list[str], dict[str,str]]` 返回固定 argv 和清理后的 env。仅接受 source/vendor/decompiled/verified CodeQL 输入，不允许自定义 executable、shell、env。

- [ ] RED：测试缺安装、缺 JADX、无 CodeQL 时的 blocked/degraded 区别；参数中 Shell 元字符不执行；BASH_ENV/ENV/PYTHONPATH 不继承。
- [ ] RED：测试冻结配置写出后通过现有 workspace loader 验证；decompiled_source 作为源码仓库登记且标明输入来源，不再次反编译。
- [ ] Run 新测试确认 RED；实现工具只读版本检查与参数白名单。
- [ ] GREEN，完整 pytest，提交 `feat(admin): preflight inputs and freeze rebuild arguments`。

## Task 3: 构建互斥和结构化阶段事件

**Files:** Create `project/workspace/build_events.py`; Modify `project/scripts/rebuild_all.sh`; Test `project/tests/integration/test_admin_build_lock.py`, `project/tests/unit/test_build_events.py`，补充根安装契约。

**Interfaces:** 复用现有 `data/.rebuild.lock` / `flock -n 9`，管理父进程不重复持锁。`emit_event(path: Path, job_id: str, phase: str, state: str, build_id: str | None = None) -> None` 输出 schema-v1 本地 JSONL，state 为 started/completed/failed。脚本通过受控 ADMIN_EVENT_FILE/ADMIN_JOB_ID 输出，在创建 staging 后报告实际 build_id，未设置时原 CLI 行为不变。

- [ ] RED：两个真实进程争用同一安装根时第二个拒绝；不同安装根不互斥；结束/异常释放锁。
- [ ] RED：测试 CLI 和管理命令都受同一个锁约束；事件只在对应阶段完成后发 completed，失败不得发 publish completed。
- [ ] RED：测试 FD 9 在后代构建进程仍活跃时保持互斥，重启探测以真实锁占用为准，不按文件存在判断。
- [ ] Run 定向 pytest 确认 RED；接入脚本事件，复用现有锁并保持 EXIT/ERR trap 恢复语义。
- [ ] GREEN；`bash -n scripts/rebuild_all.sh`；完整 project 和根安装契约 pytest；提交 `feat(build): share local build lock and stage events`。

## Task 4: Worker、取消、日志和重启恢复

**Files:** Create `project/admin_console/{worker,job_logs,build_results}.py`; Test `project/tests/integration/test_admin_worker.py`.

**Interfaces:** `Worker(store, policy).run_once() -> bool`；`request_cancel(job_id) -> dict`；`read_log(job_id, offset, limit=65536) -> dict`；`inspect_result(project, job, exit_code) -> dict`。测试 runner 在测试 fixture 中实现，不向 HTTP 暴露任意命令执行接口。

- [ ] RED：真实临时进程验证 FIFO、仅一个运行任务、stdout/stderr 持续排空、日志截断及游标。
- [ ] RED：验证取消进程组、TERM 宽限、退出后不再 KILL；已发布但收到取消按实际 build identity 返回成功/发布事实。
- [ ] RED：重启遗留任务变 interrupted，不按旧 PID 杀进程；遗留锁存在禁止领取下一任务。
- [ ] RED：退出 0 但报告缺失/旧 build_id 不能成功；本任务无发布事件而外部 CLI 更新 live 时不得误认成功；核对 job_id/build_id，失败不修改 live graph。
- [ ] Run 集成测试确认 RED；实现固定 argv、独立 session、单调时钟超时及结果核验。
- [ ] GREEN，完整 pytest，提交 `feat(admin): run and monitor isolated rebuild jobs`。

## Task 5: 本地认证 API 与只读图谱查询

**Files:** Create `project/admin_console/{server,security,graph_queries,cli}.py`; Test `project/tests/integration/test_admin_http.py`, `test_admin_graph.py`.

**Interfaces:** CLI `python -m admin_console.cli --project-root PATH --allow-root PATH [--allow-root PATH] [--port 8766]`。API 路由遵循设计；仅 loopback。图谱接口使用已登记 project_id，不接受数据库路径或 SQL。`search_symbols(database, query, cursor, limit) -> dict`；子图复用 `workspace.export_graph.export_graph`，外层只读连接/身份核验防混版。

- [ ] RED：未授权 GET、跨域 POST、伪 Host、缺 CSRF、错误 Content-Type、上传、超大 JSON、静态路径穿越均拒绝。
- [ ] RED：入口 token 只用一次、不入日志；会话 cookie flags；重启失效；前端移除 fragment。
- [ ] RED：active 符号搜索、分页、未知/歧义 root、超限参数、数据库替换时 build_id 不混合；管理 API 不写 graph DB。
- [ ] Run 测试确认 RED；实现标准库 HTTP 适配和服务端白名单，日志不输出 token/源码正文。
- [ ] GREEN，完整 pytest，提交 `feat(admin): expose authenticated loopback management API`。

## Task 6: 本地管理前端和受管安装

**Files:** Create `project/admin_console/static/{index.html,styles.css,app.js}`、前端纯函数测试；Modify 安装 manifest/README/相关安装契约（以 scripts/install_project.py 的实际清单为准）。现有 web/graph-explorer 不删除。

**Interfaces:** 同源 `/api/v1`，项目选择与 build_id 为全部视图共同上下文；短轮询可取消，终止状态停止轮询。前端不保存 token/源码到 localStorage，不嵌入外部资源。

- [ ] RED：前端状态测试覆盖 stale polling、取消竞态、截断日志、degraded、不存在 bundle/回滚入口不可点击、切换项目不混合结果。
- [ ] RED：安装后 Python 模块和静态页都存在，升级不覆盖 data/admin 或本地输入；入口不依赖 D: 盘。
- [ ] Run Node/pytest 定向测试确认 RED；实现项目、预检、任务、结果和图谱五个视图，复用现有图渲染逻辑但不复制事实查询。
- [ ] GREEN；浏览器真实 fixture 流程：登记 -> 预检 -> 排队 -> 日志 -> 验收 -> 搜索/展开 -> 证据；检查网络仅 localhost，截图检查可读性及错误状态。
- [ ] 完整 project/root/Node suites，提交 `feat(admin): ship local console with managed installation`。

## Task 7: WSL 部署验证与收尾

**Files:** Update `README.md`、`doc/architecture/local-admin-console.md`、本计划完成记录。

- [ ] 独立全分支审查，安全与发布语义为强制门禁；重要问题通过 RED->GREEN 修复。
- [ ] 临时 WSL 安装路径执行 fresh/upgrade/verify，验证状态保留；不得覆盖现有生产安装或自动启动 AOSP 构建。
- [ ] 在 WSL 启动管理服务，Windows 浏览器通过 localhost 完成实际访问验证；浏览器自动化不可用则明确列为未验收而非通过。
- [ ] 文档给出启动、停止、允许目录、日志/状态位置、备份、认证和网络限制；区分 fixture 验收与真实 AOSP 构图。
- [ ] 汇报实际测试数字/限制，Git 提交后依用户长期要求本地合入 main；不 push、不发布 Sites。

## 独立后续工作

`doc/designs/2026-11-09-web-graph-bundle-v01-design.md` 的全量分片包尚未实现，需独立计划与投影/发布恢复测试。管理台可用不代表所有语言/CodeQL 精确语义可用；按实际 capability report 展示。完整历史回滚与纠错 UI 保持关闭，直到对应安全接口实现。
