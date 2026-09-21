# Snapshot + Incremental Updater v0.1 设计

状态：待书面审阅

日期：2026-09-21

适用项目：Android Context Intelligence

## 1. 目标

在不削弱现有全量重建、来源验证、语义指纹和原子发布门禁的前提下，为 Android Context Intelligence 增加可解释、可回滚、可与全量结果对照验证的源码快照和增量更新能力。

本阶段解决四个问题：

1. 精确描述一次图谱构建使用了哪些仓库、文件、配置、解析器、语义版本和可选构建输入；
2. 比较已发布快照与当前输入，形成确定性的新增、修改、删除及失效计划；
3. 只重算能够证明安全的最小范围，并正确删除失去全部来源的事实；
4. 用全量重建作为 correctness oracle，证明增量结果与相同输入的全量结果语义等价。

v0.1 的首要目标是正确性和可解释性，不以固定性能提升作为验收条件。全量重建继续作为默认模式；增量模式必须显式启用，直到真实 AOSP 验收通过后才讨论改变默认行为。

## 2. 现有基础与约束

本设计直接复用现有能力：

- `workspace.build_publish` 提供 staging、验证、发布 journal、回滚和恢复；
- `source-scope-validation.json` 绑定 analysis scope、启用仓库和发布范围；
- `provenance.json` 记录仓库 revision、inventory、配置、工具和语义流水线身份；
- `semantic-fingerprints.json` 对核心图、调用/数据流、correction/effective view 等分组计算规范化指纹；
- `extraction_run`、typed semantic tables 和 correction lifecycle 保存高精度提取与人工纠错证据；
- Native/JNI/Build pipeline 已使用一致的 SQLite `Connection.backup()`，并在替换数据库前执行验证；
- `rebuild_all.sh` 是唯一规范重建入口。

因此 v0.1 不创建第二套数据库发布器，不直接原地改写 live DB，也不绕过现有 source-scope、provenance、correction 或 strict-capability 门禁。

## 3. 明确不做

v0.1 不实现或不宣称支持：

- 常驻文件监听器、daemon、Git hook 或 `repo sync` hook；
- 分布式缓存、远程执行或跨机器增量缓存共享；
- 对未知解析器依赖关系做推测性的文件级复用；
- 仅凭路径或时间戳判断内容未变化；
- 在 live DB 上执行增量 patch；
- 忽略 provenance 的近似删除或引用计数猜测；
- 把增量 fixture 通过描述为完整 AOSP 已验证；
- MCP、Web 服务或 Sourcegraph/Kythe 集成；
- 新增精确调用图、Native Binder 或运行时语义解析器。

## 4. 方案选择

### 4.1 方案 A：报告级缓存

缓存各 collector 的 JSON/JSONL 输出；文件不变时复制旧报告，再从全部报告重建数据库。实现风险较低，但数据库 materialization、全局 linking 和 validation 仍近似全量，删除语义也无法独立验证。

### 4.2 方案 B：来源拥有权驱动的 staging DB 增量更新

从已发布数据库创建一致性备份，在 staging DB 中撤销失效来源、重算受影响 capability、清理失去全部来源的事实，然后执行完整门禁并原子发布。它能同时解决删除、共享事实和 correction 复核，是本设计采用的方案。

### 4.3 方案 C：事件溯源图存储

将所有事实变更写入追加式事件日志，再按快照投影视图。长期可追溯性最好，但会重写当前 SQLite materializer、查询和发布模型，超出 v0.1 范围。

采用方案 B，并允许后续在不改变外部命令的前提下增加报告缓存。所有复用决定必须由快照身份和失效矩阵证明，而不是因为旧文件“看起来可用”。

## 5. 快照身份

### 5.1 快照组成

`snapshot_id` 是下列规范化内容的 SHA-256：

```text
snapshot schema version
analysis_scope / full_aosp_coverage
platform identity
enabled repository identities
repository include/exclude/language filters
per-file identity and content hash
source_roots.default/local.toml hashes
parser_registry.toml hash
build_inputs configuration and artifact hashes
correction set hash
database schema migration set hash
extractor / grammar / semantic-profile identities
TARGET_PRODUCT / TARGET_BUILD_VARIANT when present
```

时间戳、绝对安装路径、build ID 和临时目录不参与 `snapshot_id`。同一逻辑输入在不同机器上必须得到同一快照身份。

### 5.2 文件身份

源码文件身份为：

```text
repository logical name + normalized repository-relative path
```

每条记录至少包含：

```text
repository
relative_path
workspace_path
language
size
sha256
git revision
repository dirty state
```

内容哈希是权威变化依据；mtime 只可作为扫描优化提示，不进入正确性判断。路径改变默认表示一次删除加一次新增。即使内容相同，也不自动推断 rename，因为 path 参与大量定义和 provenance 身份；以后只有在事实身份模型证明安全时才可增加显式 move 优化。

### 5.3 输出文件

每次 staged build 生成并验证：

```text
data/workspace/source-snapshot.json
data/workspace/incremental-plan.json
data/workspace/incremental-report.json
```

三个文件都有独立 `schema_version`、规范化排序和 payload fingerprint。它们随数据库一起原子发布，并进入 `build-manifest.json` 和 `provenance.json`。

## 6. 数据模型

新增 migration，建立以下表。表名使用单数，与现有 schema 保持一致。

### 6.1 `source_snapshot`

```sql
CREATE TABLE source_snapshot (
  snapshot_id TEXT PRIMARY KEY,
  parent_snapshot_id TEXT REFERENCES source_snapshot(snapshot_id),
  build_id TEXT NOT NULL,
  analysis_scope TEXT NOT NULL,
  platform_identity TEXT,
  schema_fingerprint TEXT NOT NULL,
  config_fingerprint TEXT NOT NULL,
  parser_fingerprint TEXT NOT NULL,
  correction_fingerprint TEXT NOT NULL,
  build_input_fingerprint TEXT NOT NULL,
  semantic_fingerprint TEXT NOT NULL,
  status TEXT NOT NULL,
  created_at TEXT NOT NULL,
  properties_json TEXT NOT NULL DEFAULT '{}'
);
```

`created_at` 不参与快照或语义指纹。只有验证完成并发布的快照状态可为 `published`。

### 6.2 `source_file_state`

```sql
CREATE TABLE source_file_state (
  snapshot_id TEXT NOT NULL REFERENCES source_snapshot(snapshot_id),
  repository TEXT NOT NULL,
  relative_path TEXT NOT NULL,
  workspace_path TEXT NOT NULL,
  language TEXT NOT NULL,
  content_hash TEXT NOT NULL,
  size_bytes INTEGER NOT NULL,
  source_revision TEXT,
  properties_json TEXT NOT NULL DEFAULT '{}',
  PRIMARY KEY(snapshot_id, repository, relative_path)
);
```

该表保存已发布输入状态，不替代仓库级 provenance。

### 6.3 `fact_origin`

```sql
CREATE TABLE fact_origin (
  fact_uri TEXT NOT NULL,
  fact_kind TEXT NOT NULL,
  capability TEXT NOT NULL,
  repository TEXT NOT NULL,
  relative_path TEXT NOT NULL,
  input_hash TEXT NOT NULL,
  extractor TEXT NOT NULL,
  extractor_version TEXT NOT NULL,
  semantic_profile_version TEXT NOT NULL,
  source_revision TEXT,
  evidence_kind TEXT NOT NULL,
  details_json TEXT NOT NULL DEFAULT '{}',
  PRIMARY KEY(
    fact_uri, capability, repository, relative_path,
    extractor, extractor_version, semantic_profile_version
  )
);
```

`fact_uri` 使用稳定 URI 指向 node、edge 或 typed semantic row。`fact_origin` 表达“哪一个输入和 extractor 证明了这个事实”，不是事实内容的副本。一个事实可以有多个 origin。

### 6.4 `incremental_run` 与 `incremental_task`

它们记录 parent/target snapshot、执行模式、计划指纹、结果、计数、耗时和失败原因。task 粒度为 capability 加 scope，不承诺每种能力都支持文件级更新。

状态必须使用受约束枚举，例如：

```text
planned / running / reused / recomputed / deleted / failed / verified
```

## 7. 事实拥有权与删除语义

### 7.1 写入规则

所有正式 materializer 在同一事务中完成：

1. upsert node、edge 或 typed semantic row；
2. upsert 对应 `fact_origin`；
3. 写入 extractor、semantic profile、source revision 和 evidence kind；
4. 提交前运行该 capability 的结构校验。

旧导入器如果尚未写出可追踪 origin，则该 capability 在 v0.1 中只能做 capability 级全量重算，不能伪装成文件级增量。

### 7.2 撤销规则

文件删除、修改或 capability 失效时：

1. 根据旧 `source_file_state` 找到对应 origin；
2. 删除或标记失效的 origin；
3. 若事实仍有其他有效 origin，保留事实；
4. 若 origin 数为零，先将事实加入 stale 集合；
5. 按 typed dependent rows、edge、definition node、logical node 的依赖顺序删除孤立事实；
6. 重新计算 logical symbol 的 definition count 和 ambiguity；
7. 在事务结束前执行 FK、端点类型和 orphan validation。

任何无法证明安全的 cascade 都使该 capability 退化为 staged full recompute，而不是继续近似删除。

### 7.3 Correction 生命周期

Correction 文件仍由 Git 管理。增量更新后必须重新执行 correction replay：

- target fact 仍存在且 `expected_content_hash` 和 revision 匹配：`applied`；
- target 消失或内容变化：`stale`；
- replacement 与新的确定事实冲突：`conflict`；
- correction 文件变化：至少使 correction/effective-view capability 全量重算。

增量执行不会直接修改 correction 源文件。

## 8. 变更检测与失效计划

### 8.1 变化类别

planner 输出：

```text
added
modified
deleted
unchanged
```

并独立记录 repository set、revision、scope、config、parser、schema、correction、platform 和 build-input 变化。计划包含每个决定的 reason code，`--explain-incremental` 可显示“为何复用”或“为何重算”。

### 8.2 Capability 失效矩阵

初始矩阵保守定义：

| Capability | v0.1 最小安全范围 | 主要触发条件 |
|---|---|---|
| Java/Kotlin symbols | 文件级提取，仓库级 relink | 源文件、Ctags/Tree-sitter、identity codec |
| AIDL/Binder | capability 全量 | 任一 AIDL、Java Binder implementation、AIDL parser |
| Java inheritance | 仓库级提取，全局 link | Java/Kotlin 类型或 inheritance parser |
| Service registration | 仓库级扫描，全局 type/key link | Java/Kotlin、常量、service parser |
| Permission semantics | capability 全量 | manifest/XML/Java/Kotlin、permission profile |
| CodeQL call/dataflow | CodeQL DB/query-pack identity级全量 | DB、query、scenario、source scope |
| Native symbols/types | 文件级提取，仓库级 relink | C/C++/Rust、grammar、header context |
| JNI/FFI | capability 全量 | managed/native declaration、registration、linker |
| Soong static graph | 仓库级或 capability 全量 | Android.bp、defaults/filegroup resolver |
| Generated build graph | build-input级全量 | Ninja/module-info/compile DB/rust-project hash |
| Corrections/effective views | capability 全量 replay | correction set 或 target fact changes |

schema migration、stable ID codec、fact URI codec 或 origin schema 改变时强制全量重建。Android 大版本名称本身不触发重算；实际仓库、配置、platform identity、parser/profile 或 build input 变化会触发。

## 9. 执行流程

### 9.1 命令

```bash
bash scripts/rebuild_all.sh
bash scripts/rebuild_all.sh --incremental
bash scripts/rebuild_all.sh --force-full
bash scripts/rebuild_all.sh --incremental --explain-incremental
bash scripts/rebuild_all.sh --incremental --verify-incremental
```

无参数和 `--force-full` 保持现有全量语义。没有已发布父快照、快照 schema 不兼容、live DB 缺少 origin coverage 或 planner 无法证明复用安全时，`--incremental` 自动升级为 staged full rebuild，并在报告中记录 reason code；不允许静默跳过。

### 9.2 状态机

```text
discover current inputs
  -> create current source snapshot
  -> compare published parent snapshot
  -> build invalidation plan
  -> begin existing staged build batch
  -> Connection.backup(live DB, staged DB) or initialize fresh DB
  -> revoke invalid origins in staged DB
  -> run scheduled collectors/materializers
  -> replay corrections
  -> validate source stability and graph integrity
  -> compute semantic fingerprints
  -> optionally compare with shadow full rebuild
  -> existing prepare/publish atomic switch
```

源码 inventory 在提取前后必须一致；不一致时终止发布。任何 task、migration、correction、fingerprint、scope、provenance 或 publish validation 失败都保留 live DB。

### 9.3 报告

`incremental-report.json` 至少包含：

```text
parent_snapshot_id / target_snapshot_id
execution_mode / fallback_reason
added / modified / deleted / unchanged file counts
scheduled / reused / recomputed / deleted task counts
origin rows removed / added
facts retained by shared origin
facts physically removed
corrections applied / stale / conflict
before / after semantic fingerprints
verification mode and drift result
wall-clock timings
```

报告不把“命令成功”解释为所有能力完整覆盖；coverage 和 degraded/unsupported 状态继续由现有 capability report 表达。

## 10. 原子性与并发

增量模式复用 `workspace.build_publish`：

- live DB 只读打开；
- 使用 SQLite `Connection.backup()` 创建包含已提交 WAL 页的一致 staging 基线；
- 所有删除、materialization 和 migration 只发生在 staging；
- staging 验证完成后 checkpoint、关闭连接，再由现有 journal/rename 发布；
- interrupted publish 继续由现有 `recover` 恢复；
- 同一 data root 同时只允许一个 rebuild，现有发布 journal 或新增的可验证 build lock 防止并发 writer；
- lock 只用于互斥，不作为构建存活或完成证据。

## 11. 正确性验证

### 11.1 Fixture 场景

原创多仓库 fixture 必须覆盖：

1. 首次增量请求自动全量；
2. 无变化重跑，零 scheduled collector，语义指纹不变；
3. 新增文件；
4. 修改文件且语义变化；
5. 仅注释/格式变化，输入快照变化但 normalized semantic fingerprint 不变；
6. 删除唯一来源文件，事实被删除；
7. 删除共享来源之一，事实保留；
8. 跨仓库引用导致 relink；
9. parser/profile 版本变化导致 capability invalidation；
10. correction 从 applied 变 stale；
11. collector 失败、validator 失败、源码中途变化和 publish 中断均保留旧 live DB；
12. Android/Soong 未知结构继续产生 degraded/candidate，而不是复用旧确定事实。

### 11.2 全量等价性 oracle

每个增量集成场景之后，使用同一 source snapshot 在独立目录运行 fresh full rebuild，比较：

- `semantic-fingerprints.json` 全部分组；
- normalized node、edge 和 typed semantic table 内容；
- effective views 和 correction status；
- coverage、source scope 和 capability 状态；
- FK、端点类型、collision、orphan 和 candidate isolation。

若增量与全量不一致，测试失败并输出 drift report。验收和 CI 中全量结果是 oracle；系统不得自动覆盖差异后仍声称增量通过。

### 11.3 真实环境门禁

在 WSL partial workspace 上验证：

- 连续两次无变化增量；
- 对一个受控 fixture 或临时副本执行新增、修改和删除；
- 失败注入后 live DB SHA-256 不变；
- 增量与相同输入全量重建 fingerprint 一致。

完整 AOSP real-source acceptance 在实际完整源码和足够运行时间可用前保持 `NOT RUN`。

## 12. 实施分解

实现按以下独立提交推进：

1. snapshot model、canonical codec、file inventory 和 fixture；
2. migration、`fact_origin` 契约和 GraphWriter/materializer origin 接口；
3. delta planner、失效矩阵和 explain report；
4. staging DB incremental executor、精确删除和 fallback-to-full；
5. collector adapters，从 symbols/native 开始，再接入全量 capability invalidation；
6. correction replay、fingerprint、source stability 和 atomic publish 集成；
7. full-rebuild oracle、failure injection、WSL 部署和验收文档。

每个提交按 TDD 实施，保持既有全量命令兼容。实现阶段不得一次性把所有 collector 改造成文件级增量；没有 origin coverage 的能力使用明确的 capability full recompute，直到其适配器单独通过门禁。

## 13. Git、部署与验收边界

本阶段在 `codex/snapshot-incremental-updater-v01` 隔离 worktree 中实施。设计、计划、Python 源码、migration、fixture、查询和文档进入 Git；数据库、raw reports、history、cache 和本机 local 配置不提交。

完成条件：

- 根目录与 `project/` 测试全部通过；
- `git diff --check` 通过；
- schema migration 前向升级和旧 DB 读取通过；
- fixture 增量/全量等价；
- atomic failure tests 证明 live DB 不变；
- WSL partial-source acceptance 有明确命令和证据；
- 未执行的完整 AOSP、真实生成 Soong/Ninja 或 CodeQL 场景逐项写为 `NOT RUN`；
- review 完成后合入 `main`，再清理无用 worktree。

## 14. 后续扩展

v0.1 稳定后可独立增加：

- content-addressed report cache；
- Git diff 辅助的快速 inventory，但仍以内容哈希复核；
- 精细的 dependency closure 和更多文件级 collector adapter；
- 多 product/variant 快照并存；
- 远程缓存和服务器定时更新；
- MCP/Web 查询和增量状态展示。

这些扩展必须继续服从快照身份、origin 拥有权、全量 oracle 和原子发布边界。
