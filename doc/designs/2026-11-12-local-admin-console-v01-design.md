# WSL Local Admin Console v0.1

日期：2026-11-12。状态：待实施计划确认；尚未实现。

## 1. 已确认范围

在 WSL Ubuntu 中运行轻量管理服务，Windows 浏览器通过 localhost 访问。登记本地源码、APK/JAR、已反编译目录，配置并监控现有图谱构建，查看发布结果及浏览图谱。代码、APK、图谱、日志不上传外部站点；允许用户主动联网安装工具和依赖。前端资源全部本地提供，不依赖 Sites、CDN、遥测或云模型。

复用 `project/` 规范源码、`scripts/rebuild_all.sh`、Vendor/JADX 暂存管线及 `workspace.build_publish`。不重新实现解析器、不从管理 API 直接写 live graph、不把反编译信息称作原始源码或精确语义。

## 2. 方案与选择

- 仅静态页：不能可靠启动 WSL 任务或登记服务器路径，不能满足本次需求。
- **本地 Python 服务 + 本地静态前端 + SQLite 任务库：推荐，承接用户确认的轻量本地架构。** 单进程任务调度、一个构建子进程，不引入 Redis/PostgreSQL/Docker。
- 多用户服务平台：保留 `doc/architecture/internal-web-analysis-platform-extension.md` 路线图，不在首版实现。

推荐实现选择：Python 标准库 HTTP 服务，仅适用于本机可信用户，不作为公网生产服务器。采用短轮询而非 WebSocket，保持无运行时第三方依赖。前端使用本地原生 JS/CSS；现有 graph explorer 保留独立离线入口。

## 3. 页面与用户流程

导航包含项目/输入、环境检查、构建任务、构建结果、图谱浏览。项目配置与图谱是不同对象：任务队列中的配置必须冻结，之后编辑项目不会改变已排队任务。

1. 管理服务启动时，操作者通过 CLI 配置允许的源码/产物/安装根目录。
2. 页面登记已存在的 WSL 绝对路径，不上传文件，不提供任意磁盘浏览器。输入角色为 source_root、vendor_artifacts、decompiled_source、codeql_database。
3. 预检路径、项目安装、可执行工具和已注册语言能力；缺工具不自动下载。展示降级与不支持项，不冒充已覆盖。
4. 生成任务参数摘要，用户点击排队。队列持久化、FIFO、同一服务最多一个运行任务。
5. 查看真实状态、输出日志、已耗时间和当前阶段。没有计数的阶段不显示伪精确百分比。
6. 退出码为零仍需核对发布 build identity 和验证报告，才能显示成功；发现报告不足或身份不一致显示失败/需检查，不能把前次产物算本次成功。
7. 任务成功后可打开本地图谱搜索、按需有界关系查询，以及下载有界 JSON。完整分片包是独立后续任务，未实施时页面明确显示 unavailable，不虚构下载入口。

## 4. 存储和接口边界

管理状态默认存放安装根的 `data/admin/`，不纳入 payload/Git；与 graph DB 分离。

- `admin.sqlite`：项目、输入登记、不可变任务配置、状态迁移、时间戳、退出码、build_id、取消标志、审计事件。单任务日志按字节游标读取。
- `jobs/<uuid>/`：冻结的 source/local/build 配置和 `stdout.log`，0700 目录、0600 文件。
- 工具路径由启动配置控制；HTTP 不接受 Shell 命令、可执行路径或任意环境变量。
- 多项目必须绑定不同安装根和独立 graph DB，拒绝两个项目共用同一解析后的安装根；不改现有解析器中的项目语义。

API 前缀 `/api/v1`：session、projects、inputs、preflight、jobs、jobs/{id}/cancel、jobs/{id}/logs、builds、graph/search、graph/subgraph。请求仅 JSON，未知字段拒绝，正文上限 64 KiB；文件上传请求直接拒绝。分页日志每次最多 64 KiB；任务列表每页最多 100。

图谱查询复用只读 SQLite 和 `workspace.export_graph`；查询只作用已登记项目的 live 发布库。每次响应标明实际 GRAPH_BUILD；搜索最多 60 条/页，图深度最多 4、节点最多 1000、边最多 5000；保留前端 80 节点/400 边画布限制及遗漏提示。数据库切换时一次请求固定只读连接快照，前端拒绝跨 build_id 混合展开。

## 5. 任务执行和取消

状态：queued -> preflight -> running -> succeeded / failed；queued 可直接 cancelled；运行任务先 cancelling，再根据实际进程退出和发布状态确定 cancelled / succeeded / failed。状态更新通过 SQLite 条件更新保护，不允许重复领取。

执行固定 argv：`bash <registered_install>/scripts/rebuild_all.sh` 加服务端白名单参数。`shell=False`，清理 BASH_ENV、ENV、PYTHONPATH 等影响启动的变量，使用已验证安装根作为 cwd。CodeQL/JADX 输入可选；源码路径通过冻结 TOML 配置提供，不拼接 Shell。

跨任务和 CLI 构建复用现有 `rebuild_all.sh` 的 `data/.rebuild.lock` / `flock -n 9`，该锁已经覆盖恢复与构建。管理服务不在父进程重复持有同一把锁；脚本锁冲突时返回明确失败。锁文件存在不代表占用，重启恢复需检查实际 flock 占用及遗留进程状态。

构建子进程使用独立进程组。取消先向组发送 SIGTERM，10 秒后仍存活再 SIGKILL；服务等待并记录最终状态。若发布已经提交，以实际发布身份为准，不承诺撤销已提交结果。服务重启将旧运行任务标记 interrupted，禁止仅凭旧 PID 杀进程或自动重跑，要求检查遗留锁/发布 journal 后由用户重试；保留队列但恢复执行需确认无遗留构建进程。

任务阶段通过构建器输出结构化本地事件获得：discover、symbols、aidl_binder、inheritance、service、native、permission、codeql、validation、publish。事件必须包含当前 job_id 和脚本实际 staging build_id；仅比较任务前后 live 身份不能证明该任务成功。管理服务核对同一 job_id/build_id 的发布事件、数据库和报告，缺失/损坏事件不得成功。未接入事件的旧脚本仅显示 running/日志，不根据自然语言日志猜测完成比例。子进程日志有容量上限，超限停止持久化并显示截断，但持续排空管道避免死锁；默认每任务 50 MiB，不自动删除历史产物。

已反编译目录通过冻结 source roots 进入现有源码管线，单独标明 decompiled 输入及来源精度；允许没有原始 APK/JAR，但 artifact 哈希明确 unknown，不伪造经过 JADX 缓存链验证。原始 APK/JAR 与已反编译目录是不同输入模式。

## 6. 本地安全与联网

- 仅绑定 127.0.0.1，默认端口 8766；拒绝非 loopback 监听地址。
- 校验 Host 为本次监听端口对应 localhost/127.0.0.1，拒绝 DNS rebinding；不启用 CORS。
- 每次启动创建高熵 token，终端显示一次性浏览器入口，token 放 URL fragment，不进入请求日志；前端换取 SameSite=Strict、HttpOnly 会话 cookie 后移除 fragment。写请求还需 CSRF token 和精确 Origin 校验；未授权读取也必须拒绝。
- 静态资源固定 allowlist，CSP 仅本地资源、connect-src self、frame-ancestors none；不加载外部内容、不渲染源码/日志为 HTML。
- 所有输入先 realpath，再验证允许根目录，拒绝软链接逃逸、路径穿越、URL、NUL。文件在使用时重新验证，不把预检当长期授权。
- APK/JAR/反编译源码视为不可信内容：只解析，不安装、不执行 APK 或项目提供的脚本。Soong/Ninja/CodeQL 需要执行目标构建的模式首版不自动启动，只导入预先准备的构建信息/CodeQL DB。
- 联网安装只能用户在终端主动执行，不由后台任务隐式升级工具。不存在“开启联网即允许传出源码”的推论。
- 这是本机用户权限边界，不是恶意本机用户隔离或解析器沙箱；工具仍可访问其进程用户有权访问的资源。需要强制出站隔离时应另行配置 OS/容器策略，不能声称网页 CSP 约束 Python/JADX 的网络。

## 7. 版本、回滚、纠错

任务记录与 GRAPH_BUILD、build-manifest、coverage、validation、Vendor artifact hashes 关联。页面明确区分任务退出、校验、发布三层状态。既有发布器并非多路径物理原子提交，必须遵守现有 journal/recovery，不重新承诺不具备的跨路径原子性。

首版历史版本只读展示；回滚仅当完整保留 DB+报告且存在已验证恢复入口时开放。当前未具备安全入口则明确 disabled，不用复制旧 DB 代替受控回滚。纠错首版指向 Git-managed corrections 工作流，不提供修改 live edge 的接口。清理需后续独立保留策略，默认不删除备份或用户输入。

## 8. 交付与验收

按 Git 分阶段提交，测试通过及独立审查后本地合入 main。所有产品源码放 project/，静态管理页随 payload 安装；不得依赖 Windows 仓库目录运行。现有离线 graph explorer 仍兼容。

验收：路径逃逸/认证/CSRF/Host 拒绝测试；真实临时子进程 FIFO/取消/重启中断测试；CLI 与 UI 共用锁测试；失败不换 live 图谱测试；UI 输入到真实 fixture 构建到查询证据的本地端到端测试；安装升级契约及完整测试回归。最终 WSL 真实 AOSP 构建需用户明确启动，本次开发不自动启动耗时全量构图。

不做：云端上传、多人账号、SSO、远程 worker、任意命令终端、AI 问答、全程网络强制隔离、断点续跑、数据库实时手工编辑。完整分片包保持独立设计，不能因管理台完成而标记已完成。

## 9. 设计审查

2026-11-12 独立 builder check：无须再次询问用户的重要产品问题；已采纳现有 flock 复用、job/build 身份绑定、FD 9 继承/取消验证、已反编译目录 provenance 四项实施约束。设计审查不等于产品实现或运行验收通过。
