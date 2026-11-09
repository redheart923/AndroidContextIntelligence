# Android Context · 类关系浏览器（原型）

Sites 静态页面：图谱 JSON 由用户选择，在浏览器内存中读取，不上传、不保存到服务器或 localStorage。没有图谱时显示空态，不内置虚构图数据。页面不写数据库、不运行 SQL、不执行 AI 分析。

## 使用真实图谱

在含本模块的工程源码目录下执行（不需要重新构建图谱）：

```bash
cd /home/ts/AndroidContextIntelligence/project
python3 -m workspace.export_graph \
  --db /home/ts/android-context-intelligence/data/android_context.db \
  --root com.android.server.am.ActivityManagerService \
  --depth 2 --max-nodes 300 \
  --output /mnt/d/AndroidContextIntelligence/ams.local.json
```

如果部署源码实际在其他目录，调整第一行；导出模块必须来自此次更新后的仓库。数据库以 `mode=ro` 和只读事务打开，导出节点、关系及其字段，不复制完整源码文件；属性可能包含签名、Ctags pattern 等源码片段。JSON 仍可能包含私有符号、路径、属性，请按内部数据管理。

自定义关系范围：

```bash
python3 -m workspace.export_graph --db /home/ts/android-context-intelligence/data/android_context.db \
  --root com.android.server.pm.PackageManagerService.IPackageManagerImpl \
  --edge-types EXTENDS IMPLEMENTS_BINDER REGISTERED_AS \
  --depth 3 --output /mnt/d/AndroidContextIntelligence/pms.local.json
```

打开网页，点击“打开图谱 JSON”，选择导出文件。左侧搜索后切换起点；点击节点查看详情并“展开一层关系”；点击连线查看实际提取器、源码位置和属性；勾选关系类型过滤；拖动节点调整布局、背景平移、滚轮缩放；“清空数据”刷新并释放当前页面数据。

## 本地运行

```bash
cd /home/ts/AndroidContextIntelligence/web/graph-explorer
python3 -m http.server 8765 --bind 127.0.0.1 --directory dist
```

浏览器访问 http://localhost:8765。不要双击 `index.html`：浏览器的 ES module 安全规则需要 HTTP 服务。无 npm 依赖，无第三方 CDN。静态文件可单独复制部署。

## 验证命令

```bash
node --test web/graph-explorer/tests/graph.test.mjs
cd project
python3 -m pytest -q tests/unit/test_export_graph.py
```

## 边界与后续

- 这是已确认的交互原型，不是完整内网研发平台，不替代现有 Web 扩展架构设计。
- 文件最大 25 MB / 20,000 节点 / 50,000 关系；同时显示最多 80 节点、400 关系，未展开/未绘制数量持续显示在画布顶部。拖动仅更新当前节点及关联连线，不重建整张 SVG。导出默认 300 节点、最多 1,000 节点、5,000 关系、4 层。
- 展开仅覆盖文件中已导出的关系，不会访问数据库补齐其他节点。导出截断会明确提示。
- 所有箭头遵循 `from_node_id → to_node_id`；布局层级是无向邻接距离，不是 Java 继承深度。
- 无法从当前导出逻辑可靠确认 snapshot_id 时显示“未提供”，不伪造快照身份。
- 不把一般静态边当 CodeQL 精确调用结果；解析状态和提取器以导出字段为准。
- 源码仅显示路径/行号；尚未接源码阅读 API。没有 AI 问答、纠错写回、账户管理、后端查询服务。
- Sites 发布只包含页面和此目录内的源码，不包含真实导出文件、数据库、项目源码或凭证。
- 后续按既有扩展设计接只读 Query Service、快照选择和服务端有界查询，再考虑源码阅读/问答。
