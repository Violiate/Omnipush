# ⚡ OmniPush 2.0 — 通用推送、远程审批与智能排障中枢

> **从轻量单文件 `push.py` 演进而来的新一代本地/远程双模全栈通知基础设施。**  
> 集 **20+ 全生态异步推送引擎**、**现代化桌面级 Web 控制台**、**双模桌面客户端（Chrome/Edge `--app` 零编译秒开壳 + 标准 Electron 壳）**、**五大第三方入站 Webhook 转换器**、**双向 MCP 人工审批服务** 与 **双引擎 AI Agent 自动排障专家** 于一体。

---

## ✨ 核心亮点

- **📡 20 大全生态渠道原生并发**：全面覆盖钉钉、飞书富文本卡片、企业微信（群机器人 + 自建应用缓存刷 Token）、PushPlus、Server酱 Turbo / Server酱³、WxPusher、PushDeer、OneBot v11 (QQ/NapCat)、Bark、Telegram、Discord、Slack、ntfy、Gotify、Pushover、SMTP 双格式邮件、桌面原生通知与自定义模板 Webhook。
- **🧭 企业级可靠性编排**：内置 **SHA-256 指纹时间窗防刷屏去重**、**跨午夜免打扰时段队列（`CRITICAL` 紧急告警自动穿透 + 一键汇总排空）**、**指数退避重试** 以及 **单渠道 + 路由策略组双重主备故障转移 (`Failover`)**。
- **🖥️ 双模桌面客户端 + 零外部 CDN 控制台**：
  - **模式 A（超轻量推荐）**：无需安装 Node.js，`python -m omnipush desktop` 或双击 `start_desktop.bat` 自动复用本机 Chrome/Edge 内核以无边框 `--app` 模式秒开桌面窗口，并挂载零第三方依赖的 `ctypes` Win32 系统托盘。
  - **模式 B（独立跨平台壳）**：`desktop/electron/` 提供完整 Electron 工程，支持自动拉起/重启 Python 后端子进程、托盘后台保活与 NSIS/Portable 打包。
  - **离线内网永不崩坏**：`omnipush/web/static/` 100% 自包含原生 HTML/CSS/JS/SVG，零外部字体或前端 CDN 依赖。
- **🔌 原生双向 MCP Server (`stdio` + `Streamable HTTP` + `SSE`)**：无需额外重型 SDK，原生支持 MCP `2024-11-05` / `2025-03-26` 协议。独创 `ask_human_decision` 工具：AI 智能体在执行删库、发版等高危操作前，自动向手机推送 `/approve/{token}` 响应式审批卡片并异步挂起协程，待人类点击「批准/拒绝」并填写备注后毫秒级唤醒继续执行！
- **🤖 双引擎 AI Agent 排障专家**：支持 **OpenAI 兼容大模型 API**（DeepSeek / OpenAI / Gemini / 本地免密 Ollama，内置防穿越日志读取、防 SSRF 公网健康探测等 4 大只读沙箱 ReAct 工具）与 **外部 CLI 智能体**（`claude -p` / `codex exec` 安全无 Shell 注入调用），支持 `async_followup` 零阻塞后台补推与 `inline_enrich` 前置润色双策略。
- **🧬 100% 向下兼容原 `push.py`**：原有 `from push import PUSH, send_push` 代码一行不改即可直接无缝升级至 20 种异步并发渠道；即使把单文件 `push.py` 单独拷贝到无 `omnipush/` 的裸项目目录，仍能优雅降级回退内置标准实现，绝不报错！

---

## 🏗️ 系统架构拓扑

```mermaid
flowchart TB
    subgraph Inbound["📥 多维入站接入层"]
        SDK["Python SDK & Legacy push.py"]
        REST["REST API / 类 Bark 极简 GET"]
        WH["第三方入站 Webhooks (GitHub / GitLab / Grafana / Uptime Kuma / 青龙)"]
        MCP_IN["双向 MCP 客户端 (Claude / Cursor / Windsurf / Antigravity)"]
        UI["桌面客户端 & Web 控制台 (Chrome --app / Electron / PWA)"]
    end

    subgraph Core["⚙️ OmniPush 核心网关与智能编排层"]
        AUTH["本地免密 / 远程 Bearer & API-Key 鉴权"]
        ENG["OmniPushEngine 异步分发管线 (路由 / 去重 / DND / 重试与主备切换)"]
        APR["ApprovalManager 远程人工审批器 (协程挂起 & 手机端 /approve/token)"]
        AGENT["AgentOrchestrator 双引擎排障中枢 (OpenAI ReAct 沙箱工具 / CLI 子进程)"]
        DB[("SQLite WAL 持久化存储 (渠道 / 策略 / 历史 / 审批 / 审计)")]
        SSE["SSEEventHub 实时事件流广播"]
    end

    subgraph Outbound["📤 20+ 全生态出站渠道插件"]
        DOM["国内生态 10 种 (钉钉 / 飞书 / 企微 / PushPlus / Server酱 / WxPusher / QQ)"]
        INTL["国际与极客自建 7 种 (Bark / Telegram / Discord / Slack / ntfy / Gotify / Pushover)"]
        SYS["系统与自定义 3 种 (SMTP 双格式邮件 / 桌面 Toast / 自定义模板 Webhook)"]
    end

    SDK --> ENG
    REST --> AUTH --> ENG
    WH --> AUTH --> ENG
    MCP_IN <--> AUTH
    AUTH <--> APR
    UI <--> AUTH
    SSE --> UI

    ENG <--> DB
    APR --> ENG
    ENG <--> AGENT
    AGENT --> DB
    ENG --> SSE

    ENG --> DOM
    ENG --> INTL
    ENG --> SYS
```

---

## 📡 20 大支持渠道速查表

### 一、 国内生态渠道 (10 种)

| 渠道名称 | `channel_type` | 兼容别名 (`aliases`) | 富文本 / 签名特性 | 核心配置参数 (`config`) |
| :--- | :--- | :--- | :--- | :--- |
| **钉钉群机器人** | `dingtalk` | `dingding`, `ding` | 支持 URL `timestamp+sign` 加签、Markdown 与跳转卡片 | `token`, `secret`, `msg_type`, `at_mobiles`, `is_at_all` |
| **飞书群机器人** | `feishu` | `lark` | 官方 `timestamp+"\n"+secret` 签名、随告警等级变色交互卡片 | `token`, `secret`, `msg_type` (`interactive` / `text`) |
| **企业微信群机器人** | `wecom_webhook` | `wx`, `wecom_bot`, `qywx_webhook` | 支持 Markdown 与手机号 `@` 提醒 | `token`, `msg_type`, `mentioned_mobile_list` |
| **企业微信自建应用** | `wecom_app` | `qywx_app`, `wecom` | 内存自动缓存 `access_token` 并在过期错误码时自动刷新重发 | `corpid`, `corpsecret`, `agentid`, `touser`, `base_url` |
| **PushPlus (推送加)** | `pushplus` | `push_plus` | 支持微信一对一与群组 `topic` 广播，Markdown/HTML 模板 | `token`, `topic`, `template` |
| **Server酱 Turbo** | `serverchan_turbo` | `ftqq`, `serverchan`, `sct` | 标准 `SCT` SendKey 微信服务号/企业微信通道推送 | `token`, `channel` |
| **Server酱³ (SC3)** | `serverchan3` | `sc3`, `ftqq3` | 自动正则提取 `sctp{uid}t...` 路由至专属 `{uid}.push.ft07.com` | `sendkey`, `tags`, `short`, `api_url` |
| **WxPusher** | `wxpusher` | `wx_pusher` | 支持多 `UID` 与主题 `topicIds` 微信富文本/跳转链接推送 | `app_token`, `uids`, `topic_ids`, `content_type`, `url` |
| **PushDeer** | `pushdeer` | `push_deer` | 支持官方云端与自托管架设 PushDeer 端点 | `pushkey`, `server` |
| **OneBot v11 (QQ)** | `onebot` | `qq`, `napcat`, `lagrange`, `cqhttp` | 对接 NapCat / Lagrange / LLOneBot 私聊与群聊 Bearer 鉴权推送 | `base_url`, `access_token`, `user_id`, `group_id` |

### 二、 国际与极客自建渠道 (7 种)

| 渠道名称 | `channel_type` | 兼容别名 (`aliases`) | 富文本 / 协议特性 | 核心配置参数 (`config`) |
| :--- | :--- | :--- | :--- | :--- |
| **Bark (iOS)** | `bark` | `ios_bark` | 支持 `critical` 静音穿透响铃、分组、角标图标与点击跳转 | `token`, `server`, `group`, `icon`, `sound`, `level` |
| **Telegram Bot** | `telegram` | `tg`, `tg_bot` | 安全 HTML 富文本转义、独立 HTTP/SOCKS 代理与反代 Base URL | `bot_token`, `chat_id`, `proxy`, `api_base`, `parse_mode` |
| **Discord Webhook** | `discord` | `discord_webhook` | 按消息等级自动生成彩色侧边栏 `Embeds` 富媒体卡片 | `webhook_url`, `username`, `avatar_url` |
| **Slack Webhook** | `slack` | `slack_webhook` | Incoming Webhook 结构化通知与频道覆盖 | `webhook_url`, `channel`, `username` |
| **ntfy (开源推送)** | `ntfy` | `ntfy_sh` | JSON UTF-8 根路径投递（原生支持中文标题不乱码）、Token/Basic 鉴权 | `topic`, `server`, `token`, `username`, `password`, `priority` |
| **Gotify** | `gotify` | `gotify_server` | 原生开启 `client::display` Markdown 渲染扩展与优先级映射 | `server`, `token`, `priority` |
| **Pushover** | `pushover` | `push_over` | 支持 HTML 正文、设备定向与紧急通知声音定制 | `token`, `user`, `device`, `sound`, `priority` |

### 三、 系统与自定义通用渠道 (3 种)

| 渠道名称 | `channel_type` | 兼容别名 (`aliases`) | 富文本 / 协议特性 | 核心配置参数 (`config`) |
| :--- | :--- | :--- | :--- | :--- |
| **SMTP 电子邮件** | `smtp` | `email`, `mail` | `MIMEMultipart("alternative")` 纯文本+现代 HTML 卡片双格式、收件人去重、异步线程非阻塞发送（兼容 465 SSL / 587 STARTTLS） | `host`, `port`, `use_ssl`, `user`, `password`, `sender`, `receivers` |
| **桌面原生通知** | `desktop_toast` | `toast`, `system_notify`, `desktop` | 跨平台系统通知（Windows WinRT Toast / macOS `osascript` / Linux `notify-send`），内置防注入与 `dry_run` 演练开关 | `app_id`, `sound`, `timeout_seconds`, `dry_run` |
| **自定义 Webhook** | `custom_webhook` | `webhook`, `http` | 支持 `GET/POST/PUT/PATCH`、自定义请求头与 `{{title}}` / `{{content}}` / `{{level}}` JSON 安全转义模板渲染 | `url`, `method`, `headers`, `body_template` |

---

## 🚀 快速安装与双模桌面客户端启动指南

### 1. 安装依赖

要求 **Python 3.10+**（Windows / macOS / Linux 全平台支持）：

```bash
pip install -r requirements.txt
```

### 2. 模式 A：超轻量本机 Chrome/Edge `--app` 桌面端（零前端编译，秒开推荐！）

- **Windows 一键双击启动**：直接双击项目根目录的 [`start_desktop.bat`](start_desktop.bat)
- **命令行启动**：
  ```bash
  python -m omnipush desktop
  ```
- **运行机制**：
  1. 启动前自动探测 `http://127.0.0.1:8765/api/v1/health`，若网关已在后台运行则**单实例直接唤起独立桌面窗口**，绝不发生端口冲突；
  2. 自动按优先级探测本机安装的 **Chrome -> Edge -> Brave -> Chromium**，以无地址栏、无标签页的 `--app` 独立应用窗口呈现控制台；
  3. 在 Windows 下通过标准库 `ctypes` 挂载原生系统托盘图标（双击打开控制台，右键支持查看 `/docs` 文档与干净退出服务）。

### 3. 模式 B：标准 Electron 跨平台独立桌面壳

若需要将客户端打包为独立 Windows 安装包（NSIS）或免安装单文件便携版（Portable）：

```bash
cd desktop/electron
npm install
npm start

# 打包 Windows 安装程序与便携版 (.exe)
npm run dist
```

### 4. 模式 C：纯网关服务端模式（Docker / NAS / 云服务器部署）

```bash
python -m omnipush serve --host 0.0.0.0 --port 8765
```

启动后访问 `http://<服务器IP>:8765` 即可进入现代化 Web 控制台（支持作为 PWA 安装至桌面或手机主屏幕）。建议在「历史审计 & 安全设置」页面生成高强度 `api_key` 以保护公网接口。

---

## 🧬 原 `push.py` 100% 零改动兼容用法

所有旧项目脚本无需修改任何导入路径或方法调用，即可透明享受到异步并发引擎与新增的 14 种渠道：

```python
from push import PUSH, send_push

# 1. 一行函数并发推送多个新老渠道（也可通过环境变量 PUSH_FEISHU_TOKEN / PUSH_BARK_TOKEN 自动注入）
send_push(
    message="### 备份任务完成\n- 耗时：`12.4s`\n- 文件大小：`1.8 GB`",
    title="数据库定时备份",
    feishu_token="your_feishu_hook_key",
    bark_token="your_bark_device_key",
    ntfy_topic="my-private-ops-topic",
    desktop_toast_enabled=True,
)

# 2. 原有 6 大传统方法（ding_push / wx_push / pushplus / ftqq / smtp / push）100% 原签名保留
pusher = PUSH({"wx_token": "xxx", "dingding_token": "yyy", "dingding_secret": "SEC..."})
pusher.push("服务已就绪", title="系统通知")
```

> 💡 **单文件独立移植能力**：即使将根目录下的 `push.py` 单独复制粘贴到没有 `omnipush/` 包的其他脚本目录中，它也会自动优雅回退到内置 `requests/smtplib` 实现，保障原有 6 大渠道零依赖照常工作。

---

## 🌐 本地/远程双模 REST API 与类 Bark 极简接口

### 1. 标准 JSON 推送 (`POST /api/v1/push`)

```bash
curl -X POST "http://127.0.0.1:8765/api/v1/push" \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer <YOUR_API_KEY_IF_REMOTE>" \
  -d '{
    "title": "[ERROR] 订单支付回调验签异常",
    "content": "上游流水号 `TX99281` 验签失败，请及时核查证书有效期。",
    "level": "error",
    "format": "markdown",
    "profile": "ops-critical",
    "analyze": true
  }'
```

### 2. 类 Bark 极简 GET 链接（浏览器 / Shell / 探针一行即推）

```bash
# 双段路径：/push/{标题}/{正文}
curl -G "http://127.0.0.1:8765/push/编译完成/前端静态产物已发布至CDN?level=success"

# 单段路径：/push/{正文}
curl -G "http://127.0.0.1:8765/push/磁盘空间剩余不足10%25?level=warning&analyze=true"
```

### 3. 双模鉴权规则 (`verify_api_auth`)
- **本机免密体验**：当 `allow_local_no_auth=true`（默认开启）时，来自 `127.0.0.1` / `::1` / `localhost` 的请求无需携带密钥即可零配置调用。
- **远程严格鉴权**：配置 `api_key`（或环境变量 `OMNIPUSH_API_KEY`）后，所有非回环远程请求必须通过以下任一方式提供凭据（常量时间 `hmac.compare_digest` 防时序攻击）：
  1. `Authorization: Bearer <api_key>`
  2. `X-API-Key: <api_key>`
  3. URL 查询参数 `?api_key=<api_key>`（适用于第三方 Webhook 平台或浏览器 `EventSource`）

---

## 🪝 五大第三方入站 Webhook 零代码接入

将外部系统的 Webhook 地址指向 `http://<网关地址>:8765/api/v1/webhooks/{provider}`（可选追加 `?profile=ops&api_key=xxx`），OmniPush 会自动识别事件语义、映射严重级别并提炼为整洁的中文 Markdown 卡片：

| 平台生态 | 入站端点路径 | 自动解析能力亮点 |
| :--- | :--- | :--- |
| **GitHub** | `POST /api/v1/webhooks/github` | 自动识别 `ping`、`push`（提取分支与提交列表）、`workflow_run`（Actions 失败自动升级 `ERROR`）、`pull_request`、`issues`、`release` |
| **GitLab** | `POST /api/v1/webhooks/gitlab` | 自动识别 `Pipeline Hook`（流水线失败标红）、`Push Hook`、`Merge Request Hook` |
| **Grafana / Prometheus** | `POST /api/v1/webhooks/grafana`<br>`POST /api/v1/webhooks/alertmanager` | 自动区分 `firing` 与 `resolved` 恢复通知；当 `severity=critical` 时自动映射为 `CRITICAL` 穿透夜间免打扰！ |
| **Uptime Kuma** | `POST /api/v1/webhooks/uptime-kuma` | 站点 `status=0 (DOWN)` 自动触发 `CRITICAL` 紧急告警；`status=1 (UP)` 自动发送 `SUCCESS` 恢复战报并附带延迟 `ms` |
| **青龙面板 / 通用 JSON** | `POST /api/v1/webhooks/qinglong`<br>`POST /api/v1/webhooks/generic` | 智能提取 `title/subject/name` 与 `content/message/desp/body` 字段，完美承接各类签到与定时运维脚本 |

---

## 🔌 双向 MCP Server 与远程人工审批配置指南

OmniPush 内置符合官方规范的双向 MCP Server，支持 **Claude Desktop、Claude Code、Cursor、Windsurf、Google Antigravity** 等主流 AI 编程与桌面智能体客户端（也可直接在 Web 控制台「🔌 双向 MCP & 人工审批」页面一键复制对应本机绝对路径的 JSON 配置）。

### 方式一：本地 `stdio` 零延迟直连配置 (`.mcp.json` / `claude_desktop_config.json`)

```json
{
  "mcpServers": {
    "omnipush": {
      "command": "python",
      "args": ["-m", "omnipush", "mcp"],
      "cwd": "g:\\大学软件\\通用推送",
      "env": {
        "PYTHONPATH": "g:\\大学软件\\通用推送",
        "OMNIPUSH_DB_PATH": "g:\\大学软件\\通用推送\\data\\omnipush.db",
        "OMNIPUSH_SERVER_URL": "http://127.0.0.1:8765"
      }
    }
  }
}
```

### 方式二：远程网关 `Streamable HTTP` / `SSE` 配置

```json
{
  "mcpServers": {
    "omnipush": {
      "type": "http",
      "url": "http://127.0.0.1:8765/mcp",
      "headers": {
        "Authorization": "Bearer <YOUR_OMNIPUSH_API_KEY>"
      }
    }
  }
}
```
> 若客户端使用传统 SSE 传输（如部分版本的 Cursor / Windsurf），可将地址设为 `http://127.0.0.1:8765/mcp/sse`。

### 内置 6 大 MCP Tools
1. `send_notification`：主动向人类发送任务进度、编译结果或异常告警通知；
2. `ask_human_decision`：**杀手级远程人工审批工具**——向管理员手机推送带独立免密 Token 链接 `/approve/{token}` 的审批请求，AI 协程原地异步挂起等待；管理员在手机浏览器点击「✅ 批准」或「❌ 拒绝」并输入备注后，结果即刻返回给 AI 智能体继续后续动作（即使未启动常驻网关，`stdio` 模式也会按需拉起临时本地 HTTP 审批监听页并在批复后自动销毁！）；
3. `list_push_channels`：列出当前可用推送渠道（密钥脱敏）与路由策略组；
4. `get_recent_notifications`：检索近期告警通知与历史 AI 诊断报告；
5. `flush_dnd_digest`：立即合并排空免打扰队列中的暂存消息；
6. `trigger_agent_diagnosis`：对指定历史告警或报错堆栈按需拉起根因诊断。

---

## 🤖 双引擎 AI Agent 智能排障配置说明

在 Web 控制台 **「🤖 AI Agent 排障中心」** 或通过 `PUT /api/v1/agent/config` 即可启用告警自动排障：

### 1. 引擎一：内置 OpenAI 兼容大模型 API (`llm_api`)
- 一键支持 **DeepSeek** (`https://api.deepseek.com/v1`)、**OpenAI**、**Google Gemini OpenAI 端点** 与 **本地 Ollama** (`http://127.0.0.1:11434/v1`，免 API Key)。
- **内置 4 大只读安全沙箱诊断工具 (ReAct Tool-Calling)**：
  - `search_similar_alerts`：在 SQLite 历史库中检索相似报错上下文；
  - `read_log_tail`：仅允许读取 `agent_allowed_log_dirs` 白名单目录下的日志文件末尾（严格 `Path.resolve().is_relative_to()` 拦截一切 `../` 路径穿越与敏感凭据文件）；
  - `probe_http_endpoint`：探测公开业务健康端点（内置 DNS 解析与私有网段/云元数据 IP `169.254.169.254` SSRF 拦截）；
  - `get_system_snapshot`：采集安全的平台、Python 运行时与网关队列快照。

### 2. 引擎二：外部本地 CLI 智能体子进程 (`cli`)
- 支持复用本机已登录的命令行编程智能体，例如 `claude -p "{prompt}"` 或 `codex exec "{prompt}"`。
- 全程采用 `asyncio.create_subprocess_exec` 参数数组直接调用（**严禁 `shell=True`**，彻底杜绝告警内容引发的命令注入风险），并内置子进程超时强杀与死循环免疫保护（`source="agent_followup"` 永不递归重入触发）。

### 3. 两种自动触发策略
- **`async_followup`（默认推荐）**：原始告警通知 **0 毫秒阻塞立即发出**；后台异步完成根因分析后自动补推一条 `🤖 [AI 诊断] ...` 报告并回写历史库。
- **`inline_enrich`**：在通知发出前先调用 AI 生成简明诊断摘要并内联拼接至原通知末尾（若 AI 超时或异常则自动无感放行原通知，绝不丢消息）。

---

## ⌨️ 统一 CLI 命令行参考

```bash
# 1. 启动本地桌面客户端（网关 + Chrome/Edge 独立应用窗口 + 系统托盘）
python -m omnipush desktop [--host 127.0.0.1] [--port 8765] [--no-tray] [--no-browser]

# 2. 启动纯 HTTP/SSE/MCP 网关服务端（适合服务器 / Docker / NAS 部署）
python -m omnipush serve [--host 0.0.0.0] [--port 8765] [--db data/omnipush.db]

# 3. 启动标准 stdio 双向 MCP Server（供 Claude / Cursor 直接拉起）
python -m omnipush mcp [--db data/omnipush.db]

# 4. 命令行一键发送推送通知
python -m omnipush send --title "构建完成" --content "后端镜像已推送至私有仓库" --level success --server http://127.0.0.1:8765
```

---

## 🧪 自动化测试验收

项目配备覆盖全链路（渠道签名与转义、路由/去重/免打扰、REST/Webhook/SSE/远程审批、MCP 三种传输协议、AI 沙箱防穿越/防 SSRF、Web 控制台静态资源与双模桌面启动器）的标准库 `unittest` 测试套件：

```bash
python -W default -m unittest discover -s tests -v
```
