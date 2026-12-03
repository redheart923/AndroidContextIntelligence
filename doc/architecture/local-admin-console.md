# WSL 本地管理台

管理台复用已有构图/发布流程，使用独立 `data/admin/admin.sqlite` 保存项目和任务，不编辑图谱事实。页面、API 和任务均在本机；不使用 Sites、不上传源码/APK/图谱。联网仅用于操作者手动安装工具与依赖。

## 安装与启动

将包含本次代码的整个部署工程同步到 WSL（不要只复制 project/ 的一部分）。现有安装升级：

```bash
cd /home/ts/AndroidContextIntelligence
PROJECT_ROOT=/home/ts/android-context-intelligence bash ./setup.sh --upgrade
PROJECT_ROOT=/home/ts/android-context-intelligence bash ./setup.sh --verify-only

cd /home/ts/android-context-intelligence
source .venv/bin/activate
python -m admin_console.cli \
  --project-root /home/ts/android-context-intelligence \
  --allow-root /home/ts/aosp \
  --allow-root /home/ts/vendor-input
```

`--allow-root` 目录必须已存在，只列出允许登记的目录；安装根本身自动允许。没有 Vendor 输入时删除对应参数。不要为了方便允许整个 `/`。不需要 `--rebuild`：启动页面本身不会触发重建。

源码可读目录不等于可信可执行工程。默认仅 `--project-root` 可作为安装根；若管理多个已部署工程，操作者必须另加 `--trusted-install-root /home/ts/another-install`，页面不能自行扩大这个名单。预检同时核对受管安装清单中的重建脚本摘要。

Windows 浏览器打开终端打印的 `http://127.0.0.1:8766/#token=...`。这是一次性入口，不应截图分享、提交 Git 或发到外部。刷新通过本地会话继续，服务重启后需新入口。第二个浏览器会话需重启服务，不支持多人账号。

终端按 Ctrl+C 停止，运行任务将收到取消请求。默认仅监听 127.0.0.1；不通过端口转发对局域网开放。Windows localhost 转发失败时先检查 WSL 网络配置，不把监听地址改成 0.0.0.0。

## 操作

1. 登记项目：安装目录是已部署的 android-context-intelligence，不是 AOSP；源码目录单独填写。多个项目不可共用同一安装根。
2. 源码每行登记一个实际仓库目录，按 partial 范围构建；当前界面不自动启用整个 repo manifest。
3. APK/JAR 放在单独输入目录，页面填写目录；不要把文件上传到任何站点。
4. 环境检查通过后加入队列。缺少 CodeQL 数据库将明确降级，不声称拥有精确调用/数据流结果。
5. 任务页查看状态、日志和取消。构建失败不发布；取消已经完成的发布不等于回滚。
6. 成功后搜索符号前缀，展开有界子图、查看来源和下载当前子图 JSON。画布上限 80 节点/400 边，查询上限和截断信息可见。

## 命令与状态

```bash
python -m admin_console.cli --help
python -m admin_console.cli --project-root /home/ts/android-context-intelligence \
  --allow-root /home/ts/aosp --port 8766
```

服务异常退出后，旧运行任务记录为 interrupted，队列暂停。先检查原构建进程及 `data/.publish-journal.json`，确认不存在遗留任务后，可用相同启动命令增加 `--resume-queue`。不得只删除 lock 文件：flock 的实际占用由进程文件描述符决定。

`data/admin/jobs/<job-id>/` 保留冻结配置、阶段事件和 stdout/stderr 日志；日志持久化上限 50 MiB，页面最近 200000 字符。历史默认不自动清理。备份先停止服务/任务，再备份 data/admin；图谱和构建历史另外备份，任务库不是图谱备份。

工具从 `/usr/local/bin:/usr/bin:/bin` 查找。自定义 JADX/CodeQL 安装需操作者在这些目录提供可信命令入口；页面不接收任意 executable 或环境变量，不自动下载工具。

## 安全与范围

- Host、同源校验、会话和 CSRF 防止其他网站读取数据/触发任务；不是恶意本机用户或第三方解析器的 OS 沙箱。
- 输入目录使用前重新检查允许根；解析器运行权限仍等同当前 WSL 用户，敏感环境应使用专用用户与 OS 出站策略。
- 输入目录内指向登记目录外部的文件/目录软链接会被拒绝，包括 APK 文件链接；版本控制和固定生成目录不进入解析扫描。该检查不保证抵御恶意本机进程在检查后即时替换文件。
- 已反编译目录缺少原始 artifact 绑定时暂阻止执行，使用 APK/JAR 导入代替；不静默伪装成源码。
- 目前不提供完整分片包、历史回滚按钮、纠错写库、自动 APK 安装、Soong/Ninja 源码构建、云问答或多用户权限。
- CLI 构建和页面构建共用原有 `data/.rebuild.lock`。发布以实际任务事件、build-manifest 和 GRAPH_BUILD 的一致身份为准。

完整 Web 分片包另见 `doc/designs/2026-11-09-web-graph-bundle-v01-design.md`，不因本管理页存在就视为已实现。
