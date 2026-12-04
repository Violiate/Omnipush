<div align="center">

<img src="omnipush/web/static/icon.svg" width="92" height="92" alt="OmniPush Logo" />

# OmniPush

**开源全渠道个人消息通知中心 · 免写代码自动盯梢 · 微信/飞书回消息控机 · 给编程 AI 装上「手机遥控器」与「安全锁」**

*Self-Hosted Universal Push Hub · No-Code Auto Monitor · NAT-Free Mobile Control · Human-in-the-Loop AI Assistant & Safety Lock*

<p>
  <a href="https://github.com/Violiate/Omnipush/stargazers"><img src="https://img.shields.io/github/stars/Violiate/Omnipush?style=flat-square&logo=github&color=F59E0B" alt="GitHub Stars" /></a>
  <a href="https://github.com/Violiate/Omnipush/actions/workflows/ci.yml"><img src="https://github.com/Violiate/Omnipush/actions/workflows/ci.yml/badge.svg" alt="CI" /></a>
  <img src="https://img.shields.io/badge/Python-3.10%2B-3776AB?style=flat-square&logo=python&logoColor=white" alt="Python 3.10+" />
  <img src="https://img.shields.io/badge/Channels-22%20Supported-0EA5E9?style=flat-square" alt="22 Channels" />
  <img src="https://img.shields.io/badge/NAT--Free-6%20Bridges%20%2B%20Inbox%20%2B%20Email-10B981?style=flat-square" alt="NAT-Free" />
  <img src="https://img.shields.io/badge/MCP-7%20Tools%20%2B%20Safety%20Lock-8B5CF6?style=flat-square" alt="MCP Ready" />
  <img src="https://img.shields.io/badge/Tests-164%20Offline%20Tests-22C55E?style=flat-square" alt="164 Tests" />
  <img src="https://img.shields.io/badge/Docker%20%26%20Desktop-Ready-2496ED?style=flat-square&logo=docker&logoColor=white" alt="Docker & Desktop" />
  <a href="./LICENSE"><img src="https://img.shields.io/badge/License-MIT-18181B?style=flat-square" alt="License MIT" /></a>
</p>

<p>
  <strong>简体中文</strong> &nbsp;·&nbsp;
  <a href="./README_EN.md">English</a> &nbsp;|&nbsp;
  <a href="#why-omnipush">为什么用它</a> &nbsp;·&nbsp;
  <a href="#no-public-ip">免公网收件与邮箱转微信</a> &nbsp;·&nbsp;
  <a href="#quick-start">60 秒上手</a> &nbsp;·&nbsp;
  <a href="#ui-tour">界面导览</a> &nbsp;·&nbsp;
  <a href="#chat-control">手机发中文控机</a> &nbsp;·&nbsp;
  <a href="#watchers">自动盯梢</a> &nbsp;·&nbsp;
  <a href="#ai-safety">AI 遥控与安全锁</a> &nbsp;·&nbsp;
  <a href="#integrations">22 种接收方式</a> &nbsp;·&nbsp;
  <a href="#faq">常见问题</a>
</p>

</div>

---

> **一句话看懂 OmniPush**：
> 你只需要在图形界面里把微信、钉钉、飞书、企业微信、Bark、Telegram、QQ、邮件等接收方式配好**一次**——从此你电脑里的软件、NAS、监控或收款平台，甚至正在后台干活的 **Claude Code / Cursor / Codex / DeepSeek Harness**，都能一键往你手机发消息、发图片、等你远程拍板；还能**不写一行代码**帮你 24 小时盯网页降价、盯显卡空闲、盯软件报错，并在出故障时让 AI 帮你看原因、等你手机点一下安全修复。

<div align="center">
  <img src="docs/assets/console-dashboard.png" alt="OmniPush 控制台总览（浅色模式）" width="100%" />
  <p><sub>▲ 极简零 CDN 控制台（支持浅色 / 深色双主题与 <code>Ctrl+K</code> 全局命令面板）：实时收发动态、防重复刷屏统计、自动盯梢与待审批一览</sub></p>
</div>

> [!TIP]
> **说人话、极简上手、按需开启**：
> - **打开即用不臃肿**：安装后就是一个干干净净的个人通知台。自动盯梢、手机聊天机器人、AI 看报错与自动修复、AI 安全锁、刷屏合并、超时电话再催等功能**默认关闭且自动收起**，需要哪项再点开哪项。
> - **零门槛傻瓜式交互**：给机器人发一句 **“你好”** 就能自动识别你本人一键绑定（不用去后台查 ID）；聊天框直接发 **纯中文口语指令**（`状态`、`待办`、`同意`、`验证码 123456`）；新建自动盯梢、修复命令和 AI 安全锁全部内置 **一键场景模板**、**网址点选字段**、**勾选框** 与 **可视化键值表格**，彻底告别手敲 JSON 和天书正则！
> - **100% 纯本地零外部 CDN**：连微信扫码二维码都是本机实时生成的，纯局域网和离线环境也能秒开。

---

<a id="why-omnipush"></a>
## 🔥 7 个一眼心动的日常场景

### 1. 💬 不用公网 IP，在微信 / 飞书 / 钉钉里直接发中文控电脑
家里电脑、实验室工作站、群晖/飞牛 NAS 没有公网 IP？完全不需要！
- **发一句“你好”自动识别我本人，免查后台 ID**：不知道去哪找飞书、钉钉、企业微信、QQ 或 Telegram 的账号编号？保存配置后，拿手机给机器人发一句 **“你好”**，网页立刻弹出提示条，点一下 **「一键绑定我本人」** 就搞定！个人微信更支持在电脑弹窗里直接扫一扫绑定。
- **直接发纯中文指令，不用背英文命令**：出门在外直接给机器人发 **`帮助`**、**`状态`**、**`待办`**、**`最近报错`**、**`开启免打扰`**、**`关闭免打扰`**、**`同意`**、**`验证码 123456`**、**`修复 重启服务`**，像跟助理聊天一样掌控电脑！

### 2. 👀 自动盯梢（免写代码）：点选模板，24 小时帮你盯紧一切
不想为了盯点小事专门写脚本？打开新建窗口，直接点选场景模板就能开盯：
- **6 个一键场景模板**：`🛒 盯商品降价 / 补货`、`📢 盯学校 / 官网新通知`、`🎮 实验室显卡空了叫我`、`🖼️ 文件夹有新图自动发手机`、`📄 软件出报错了通知我`、`📊 盯数据接口里的数字`——点一下自动填好名称、频率和示例。
- **读取网址看看内容，点一下选中字段**：监控数据接口或网页时，点一下 **「读取网址看看内容」**，网页正文当场预览；数据接口会把里面的字段变成一排可点击的小标签（例如 `data.price (当前: 199)`），点一下自动填入，再也不用盲猜路径！
- **软件报错日志勾选框**：盯着软件日志文件，一出现报错就发给你——直接勾选 **普通报错**、**崩溃堆栈**、**严重致命与内存不足** 即可，不用自己写复杂匹配规则。
- **更多贴心看守**：网页变化搭配 AI 语义把关（网页没变不消耗 AI 额度）、NVIDIA 显卡空闲/过热提醒、新图片原图直发手机、网站证书到期提醒，以及定时任务防失联看门狗。

### 3. 🤖 给编程 AI 装上「手机遥控器」与「安全锁」
让 **Claude Code / Cursor / Codex / Antigravity / DeepSeek Harness** 挂机跑长任务去吃顿饭，最怕两件事：**① 卡在登录二维码、验证码或关键决策原地干等**；**② AI 连上数据库、电脑文件或命令行工具后，一不小心误删数据**。
- **远程拍板 & 手机填验证码**：AI 需要你做决定或填验证码时，会自动把审批卡片或登录二维码发到你手机；你在微信/飞书/钉钉/QQ/Telegram 里直接回复 **`同意`**（或 `1`）、**`验证码 839201`**，AI 瞬间继续跑！
- **一键给编程 AI 加道安全锁（危险操作先发手机问我）**：新建安全锁内置 **3 个常用保护模板**（保护数据库删表前先问我、保护电脑文件删改前先问我、保护命令行危险操作前先问我），环境变量和请求头改成 **「+ 添加一行」可视化两列键值表格**，彻底免去手敲 JSON！你在手机点「拒绝」并附上一句话（例如 *"不要删全表，请加上筛选条件"*），安全锁会把你的中文意见原路转给 AI 让它当场改写。

### 4. 🚑 报错自动让 AI 看原因 + 手机一点安全修复
半夜程序崩了、人不在电脑旁？
- 报错 **0 秒先推送到手机**，同时后台让 AI（支持 OpenAI / DeepSeek / Gemini / Kimi / Ollama 或本机 `claude` / `codex` / `dsh`）查看你允许读取的日志并补发《AI 诊断报告》。
- **只允许执行你提前填好的固定命令，AI 绝不能自己乱敲命令！** 新建「出问题时允许执行的修复命令」内置 **4 个一键常用模板**（重启 Docker 容器、访问重启网址、清理临时缓存文件夹、运行指定重启脚本）；你在手机点「批准执行」后安全运行，还能自动检测网址确认是否已恢复正常。

### 5. 📲 22 种接收方式一次配好，防刷屏、防漏接、还能多人订阅
- **一次配置，全端送达**：覆盖个人微信（扫码）、企业微信、钉钉、飞书、QQ、Bark、Telegram、Discord、Slack、ntfy、Gotify、Pushover、邮箱、Windows 桌面弹窗、语音电话/短信通知等 **22 种接收方式**，**10+ 渠道支持原生直传/内嵌图片**。
- **聪明防打扰、重要不漏接**：相似内容不重复发（自动忽略时间、编号等变化）；短时间消息太多时自动合并成一条发给你；睡觉时间自动免打扰、早起统一汇总；重要通知没点「我已收到，不用再催」时，自动换备用方式（如语音电话/短信/Bark 强响铃）再催你！
- **多人订阅频道**：只需填一个频道中文名（频道英文代号自动生成，可改），把链接发给同事或家人，大家就能自己订阅和退订。

### 6. ☁️ 没公网 IP 也能永久收外网通知、邮箱秒转微信、手机 5G 看高清原图
没有云服务器、家里宽带没公网 IP？OmniPush 为此专门准备了一整套零成本“免公网全家桶”：
- **免费「云端永久收件网址」（关机不丢消息）**：点一下生成一个永不改变的外网收件网址，GitHub、爱发电、Stripe、云服务器都能往你家里电脑发通知；**电脑关机期间云端帮你暂存 12 小时，开机自动补收且绝不重复**！
- **闲置邮箱自动转微信 / 飞书 / Bark（自带 AI 总结长邮件）**：连上 QQ / 163 / 126 / 腾讯企业邮 / 阿里企业邮 / Gmail，银行消费提醒、学校教务、老旧 NAS 发的邮件秒转手机；首次开启绝不刷屏发旧邮件，支持关键词筛选、转发图片附件，**超过 200 字的长邮件还能让 AI 先提炼重点再推给你**！
- **手机 5G 看原图绝不裂图 & Tailscale 免费永久外网网址**：彻底根治本地图片变成 `127.0.0.1` 死链的问题——支持原生直传、选配免费自动销毁临时云图床（或对接兰空图床 / SM.MS），并内置 **Tailscale 免费永久外网 HTTPS 网址** 一键开关！

### 7. 📮 邮箱发信中继（一个邮箱，多套独立密码，出口可单可多）
QQ、163、企业邮等邮箱通常**只有 1 个客户端授权码**，GitLab、NAS、博客、监控、脚本全都共用这一个密码？一旦某个服务泄密，就得重置总授权码并把所有软件挨个改一遍！
- **真实授权码只存一处，每个软件发一套独立密码**：开启内置「邮箱发信中继」后，所有软件只需连向 OmniPush 并填各自专属的独立密码（`smr_...`）；万一某个服务泄密，**一键停用或点「换新密码」即可单点吊销**，其他软件零改动、纹丝不动！
- **单出口或多出口自由组合**：背后可只挂 1 个真实发件邮箱，也可挂多个邮箱（QQ / 163 / 企业邮 / Gmail / Resend）做**指定分流、主备自动切换或轮询分摊额度**；还支持按子账号设置每分钟/每日限速、收件人白名单、自动防拒收发件人改写、审计记录，甚至把只支持 SMTP 的老软件告警直接转推到微信/飞书！

---

## 🎬 真实体验长什么样？

```text
[电脑端] Claude Code 正准备调用数据库工具：
  ▶ 执行操作: DELETE FROM orders;

[OmniPush AI 安全锁] 🛡️ 命中高危保护规则，已暂停操作并通知你的微信 / 飞书 / 钉钉！

[你的手机聊天框]
  🤖 [危险操作待你拍板 #a8f3]
     受保护插件: prod-postgres
     操作内容: DELETE FROM orders;
     💡 回复「同意」或 1 放行，回复「拒绝」或 2 拦下，
        也可以直接回复「/reject a8f3 你的修改要求」让 AI 当场重写

  👤 你回复: /reject a8f3 禁止清空整张表，请先备份并加上 WHERE status = 'expired' 条件！

[OmniPush AI 安全锁] ↩️ 已拦下该操作，并将你的中文批示原路转告 Claude Code！
[电脑端 Claude Code] 收到你的要求，正在自动修改语句并补上筛选条件...
```

```mermaid
sequenceDiagram
    participant AI as 编程 AI (Claude Code / Cursor / Codex)
    participant Lock as OmniPush 消息中枢与安全锁
    participant Phone as 你的手机 (微信 / 企微 / 钉钉 / 飞书 / QQ / TG)

    AI->>Lock: 触发危险操作 / 请求做决定 / 让手机填验证码或信息
    Note over AI: 原地暂停等待，绝不擅自操作
    Lock->>Phone: 免公网推送审批卡片 / 二维码截图 / 中文回复提示
    Phone->>Lock: 点击按钮 或 回复「同意」/「验证码 839201」/ 修改意见
    Lock->>AI: 立即唤醒 AI，安全放行或按你的意见当场修正
```

---

<a id="quick-start"></a>
## ⚡ 60 秒极速上手

只需 **Python 3.10+** 或 **Docker**，选一种最顺手的方式启动即可：

### 方式 A：Windows / 本机轻量桌面端（个人最推荐，双击即用）
```bash
git clone https://github.com/Violiate/Omnipush.git
cd Omnipush
pip install -r requirements.txt

# 双击根目录 start_desktop.bat，或终端直接运行：
python -m omnipush desktop
```
> 自动启动本地 `8765` 服务，借用系统自带的 Chrome / Edge 打开纯净独立桌面窗口，并在 Windows 右下角常驻托盘。内置 **3 步新手引导**，没配手机也能先开本机桌面弹窗体验！

### 方式 B：Docker 一键部署（群晖 / 飞牛 fnOS / 1Panel / Linux 服务器）
```bash
# 方式 1：直接拉取官方多架构镜像（支持 x86_64 与 ARM64，打 Tag 发版后即刻可用）
docker run -d --name omnipush --restart unless-stopped \
  -p 8765:8765 -v ./data:/app/data -e TZ=Asia/Shanghai \
  ghcr.io/violiate/omnipush:latest

# 方式 2：源码构建 Docker Compose
git clone https://github.com/Violiate/Omnipush.git
cd Omnipush
docker compose up -d --build
```
打开浏览器访问 `http://你的服务器或NAS局域网IP:8765`。
> [!IMPORTANT]
> 如果在局域网或公网（`0.0.0.0`）使用，请第一时间进入左侧 **「发送记录·密码·换机备份」→「2. 访问密码 · 独立通行密码 · 换机备份」** 设置访问密码（或在 `docker-compose.yml` 中配置环境变量 `OMNIPUSH_API_KEY`）。本机 `127.0.0.1` 默认免密使用。

### 方式 C：Electron 独立桌面客户端（可打包 `.exe`）
```bash
cd desktop/electron && npm install && npm start
# 打包 Windows 安装包与便携版 .exe：
npm run dist
```

---

<a id="ui-tour"></a>
## 🧭 界面导览：清爽分栏，一眼找到想用的功能

控制台采用 4 大生活化分组，**未开启的选配功能会自动收起不占屏幕**，随时按 **`Ctrl + K`** 可全局搜索跳转：

| 侧边栏分组 | 菜单页面 | 在这里做什么 |
| :--- | :--- | :--- |
| **日常收发** | `首页与快速上手` | 3 步新手引导，一眼查看 **正在帮我盯的任务**、**已连上的聊天机器人** 与今日发送统计 |
| **日常收发** | `接收方式（发到哪）` | 配置微信、钉钉、飞书、Bark、邮箱等 22 种接收方式，保存前就能点测试验证 |
| **日常收发** | `发消息与接入教程` | 直接 `Ctrl+V` 粘贴截图测试发送、复制一行网址/命令、常见平台回调，并内置 **免公网永久收件（云端收件网址 / 闲置邮箱转微信 / 手机 5G 云图床）** |
| **日常收发** | `免打扰·分组·多人订阅` | 顶部 3 个清爽标签页：<br>① **睡觉免打扰与防漏接**（含相似内容不重复发、刷屏合并、重要通知超时再催与等待点“收到”列表）<br>② **群发分组与废话屏蔽**（按用途分组、关键词静默或强提醒）<br>③ **多人订阅频道**（只填中文名，发个链接让别人自己订阅） |
| **日常收发** | `邮箱发信中继` | 选配默认关闭：把 1 个或多个真实发件邮箱统一托管，给不同软件单独发一套 SMTP 密码；支持一键换密/停用、主备切换/轮流分摊、限速与收件人白名单、发信审计记录，也支持把老软件邮件直接转推到微信/飞书 |
| **自动盯梢（免写代码）** | `自动盯网页 / 显卡 / 任务` | 6 个一键场景模板 + 网址预览点选字段 + 报错日志勾选框 + 定时任务防失联看门狗 |
| **手机互动与 AI 助手（选配）** | `在微信 / 飞书回消息控机` | 顶部 7 个平台单选卡片，每次只显示你正在配的那 1 个平台；内置 **3 步手把手找密钥** + 发“你好”自动识别本人绑定 |
| **手机互动与 AI 助手（选配）** | `AI 看报错与自动修复` | 开启报错 AI 诊断报告，用 4 个一键模板快速配置出问题时允许执行的修复命令 |
| **手机互动与 AI 助手（选配）** | `连接编程 AI 与安全锁` | 一键复制 AI 客户端接入配置；用 3 个安全锁模板 + 可视化键值表格管住 AI 的危险操作 |
| **记录与安全** | `发送记录·密码·换机备份` | 顶部 2 个清爽标签页：<br>① **历史发送记录**（纯中文状态徽章，支持搜索筛选）<br>② **访问密码 · 独立通行密码 · 换机备份**（给不同程序单独发密码、一键脱敏导入导出） |

---

<a id="chat-control"></a>
## 💬 在微信 / 飞书 / 钉钉里直接回消息控机

进入 **「在微信 / 飞书回消息控机」**，页面顶部横排展示 7 个平台切换卡，**点哪个就只显示哪个的清爽设置页**，再也不被满屏表单吓到。

### 3 步极速绑定，再也不用去后台翻查账号 ID
1. **点选你的常用聊天软件**：个人微信（最推荐）、飞书、钉钉、企业微信、QQ 或 Telegram，跟着面板内置的 **「3 步手把手指引」** 填好凭证并开启开关（个人微信只需点一下按钮扫电脑屏幕上的二维码即可）。
2. **用手机给机器人发一句“你好”**：出于安全考虑，未绑定本人前机器人会先拦下陌生消息。
3. **点击「一键绑定我本人」**：页面立刻弹出提示横幅 —— *“👋 刚刚收到来自「你的昵称」的消息：‘你好’ —— 这是你本人吗？”*，点一下按钮自动完成授权，全程免查任何后台 ID！

| 聊天平台 | 怎么连（均无需公网 IP） | 贴心亮点 |
| :--- | :--- | :--- |
| **个人微信扫一扫（最推荐）** | 电脑端本地生成二维码扫码登录 | 全程本地生成二维码不经第三方；长时间未对话休眠时，自动通过备用渠道提醒你回个字续活 |
| **飞书** | 电脑主动连上飞书 | 不用公网 IP 和域名，电脑主动连上飞书，在手机飞书里直接点按钮或回消息即可 |
| **钉钉** | 电脑主动连上钉钉 | 不用公网 IP，电脑主动连上钉钉，在手机钉钉里直接回复消息即可审批和控制 |
| **企业微信** | 电脑主动连上企业微信 | 自动保活不断线，私聊和群聊里都能秒批复 |
| **QQ** | 两种连法任选 | **方式一：本软件主动去连 QQ 框架（推荐）**；**方式二：让 QQ 框架来连下方地址**；支持私聊与群聊收发图片与指令 |
| **Telegram** | 电脑主动轮询连接 | 聊天框里直接点「同意 / 拒绝」按钮，支持单独配置代理 |
| **手机流量外网开关** | **Tailscale 永久固定 HTTPS 网址（推荐）** + Cloudflare 临时开关 | 新增一键开启 Tailscale 免费永久外网网址（支持微信/GitHub 登录，重启不变，关停自动还原原配置）；无账号也可随时切 Cloudflare 免费临时链接 |

---

<a id="no-public-ip"></a>
## ☁️ 没公网 IP 也能玩转全功能：云端永久收件 · 闲置邮箱转微信 · 5G 看原图

日常本机发通知、自动盯网页、微信扫码回消息本身就**不需要公网 IP**。如果你想让外部网站（GitHub / 爱发电 / 云服务器 / 银行账单邮件）往你家里电脑发通知，或者在外面用手机 5G 流量直接看电脑发来的高清截图，进入 **「发消息与接入教程 → 免公网收件与发图」** 任选其一即可：

| 方案 | 解决什么痛点 | 核心亮点 |
| :--- | :--- | :--- |
| **1. 免费「云端永久收件网址」** | 想给 GitHub、爱发电、Stripe、云服务器填一个永久不变的回调地址，但家里没公网 IP | 点一下一键生成永久外网收件地址；**电脑关机期间云端暂存 12 小时，开机自动补收且幂等去重**；内置防骚扰口令，并自动识别 GitHub / 爱发电 / Stripe / Grafana / Sentry / GitLab / Uptime Kuma / LemonSqueezy 格式 |
| **2. 闲置邮箱自动转微信 / 飞书 / Bark** | 银行消费提醒、学校教务、老旧 NAS 或只支持发邮件的软件，想秒变微信/Bark 实时推送 | 内置 **QQ / 163 / 126 / 腾讯企业邮 / 阿里企业邮 / Gmail** 一键预设（兼容 163/126 协议握手与中文编码）；**首次开启只记基线，绝不把旧邮件推出来刷屏**；支持关键词筛选、自动提取转发 2MB 内图片，**超 200 字长邮件可选让 AI 总结重点后再发** |
| **3. 手机 5G 无死链看原图** | 没配外网域名时，发图变成打不开的 `127.0.0.1` 死链 | 自动屏蔽无法访问的本地死链；优先走 **10+ 渠道原生直传/内嵌图片**（企微群/自建应用、飞书原图卡片、QQ、TG、Discord、ntfy、PushPlus/WxPusher、SMTP）；钉钉/Bark/Server酱可选开 **免费自动销毁临时云图床** 或对接自己的 **兰空图床 / SM.MS** |
| **4. Tailscale 免费永久外网网址** | 希望手机在外面随时打开完整网页审批页、附件预览或对外提供接口 | 在「在微信/飞书回消息控机 → 手机流量外网开关」一键开启，获得永久不变的 `https://xxx.ts.net` HTTPS 地址，关闭后自动还原原外网设置 |

### 📱 聊天框纯中文指令速查（直接打字就行，仅绑定后的本人可用）

```text
帮助 / 菜单 / ？        → 查看全部可用中文指令说明
状态 / 电脑状态         → 查看电脑磁盘空间、已连上的聊天机器人、看门狗和今日通知概况
待办 / 看审批           → 查看当前有哪些事情正在等你拍板或填验证码
最近报错 / 看报错       → 查看最近的故障告警和 AI 诊断摘要
开启免打扰 / 关闭免打扰  → 远程打开或关闭睡觉免打扰（发「汇总免打扰」立刻发出攒下的消息）
同意 / 1               → 快捷批准当前唯一待办事项（发「拒绝」或「2」快捷拒绝）
验证码 123456          → 自动把验证码或信息填入等待中的输入框（也可发「填 123456」）
修复 动作名             → 远程执行一条你提前填好的固定修复命令（支持直接写动作中文名）
```

> 习惯英文斜杠指令的用户也完全兼容：`/help`、`/status`、`/pending`、`/recent`、`/dnd on|off|flush`、`/approve <单号>`、`/reject <单号> <修改要求>`、`/code 123456`、`/input key=值`、`/run <动作ID>` 均可正常使用。

---

<a id="watchers"></a>
## 👀 自动盯梢（免写代码）：一键模板 + 点选字段 + 日志勾选

进入 **「自动盯网页 / 显卡 / 任务」**，点「新建自动盯梢任务」就能看到 3 个专门为非技术用户打磨的贴心设计：

1. **6 个一键场景模板**：
   - `🛒 盯商品降价 / 补货` · `📢 盯学校 / 官网新通知` · `🎮 实验室显卡空了叫我` · `🖼️ 文件夹有新图自动发手机` · `📄 软件出报错了通知我` · `📊 盯数据接口里的数字`
   - 点一下自动选好监控类型、填好合适频率与说明，改个网址或路径就能用，并且支持 **「立即试跑」** 现场看效果。
2. **「读取网址看看内容」一键预览与点选字段**：
   - 监控网页、订阅源或数据接口时，点一下网址旁的 **「读取网址看看内容」** 按钮：
     - 监控**网页**时，直接展示提取后的干净正文预览，当场确认能不能抓到内容；
     - 监控**订阅源**时，展示最新 3 篇文章标题；
     - 监控**数据接口**时，直接把里面的数据字段铺成一排可点击按钮（如 `data.price (当前: 199)`），**点一下自动填进监控字段框**，再也不用盲猜路径！
3. **软件报错日志勾选框（告别手写复杂规则）**：
   - 盯着软件日志文件，一出现报错就发给你——直接勾选 **`☑ 普通报错 (ERROR)`**、**`☑ 崩溃堆栈 (Traceback / Exception)`**、**`☑ 严重致命与内存不足 (CRITICAL / OOM)`** 即可自动生效；有特殊需求时再展开底部「高级：自己写匹配规则」。

### 支持的 8 种自动盯梢与看守能力

| 监控类型 | 一句话能帮你做什么 |
| :--- | :--- |
| **网页内容变化 + AI 语义把关** | 自动过滤广告脚本比对正文，**网页没变时不花一分钱 AI 额度**；变了再按你的中文条件（如“低于 2000 元且有货才叫我”）决定是否通知 |
| **NVIDIA 显卡空闲 / 过热看守** | 实验室或本机显卡连续空闲 N 分钟自动喊你上机跑任务，温度过高立刻提醒 |
| **文件夹新图 / 新文件直发手机** | 监控抓拍、AI 绘图、渲染出图只要存进文件夹，立刻**附带原图直接发到你手机** |
| **盯着软件日志文件，一出现报错就发给我** | 增量追踪日志新内容（日志切割也能自动跟上），勾选报错类型即可秒推并可联动 AI 看报错 |
| **数据接口里的数字变化** | 点选字段后设置大于、小于、等于、包含或任意变化条件，达标立刻发消息 |
| **文章 / 公告订阅源追更** | 追更博客、官网公告、软件新版本发布，有更新自动推送 |
| **网站 HTTPS 证书到期提醒** | 定期检查网站证书剩余天数，快到期前提前每日提醒，防止网站突然打不开 |
| **定时任务防失联看门狗** | 在备份或定时任务末尾加一行报平安请求，超时没来报到立刻拉响失联提醒 |

> **局域网设备也能盯**：如需监控家里或公司局域网里的设备（如路由器、群晖/飞牛 NAS），在页面顶部勾选 **「允许监控家里或公司局域网里的设备（如路由器、群晖/飞牛 NAS）」** 即可开启（云主机敏感内部元数据地址始终自动拦截保护）。

<div align="center">
  <img src="docs/assets/console-watchers.png" alt="OmniPush 零代码自动盯梢面板" width="100%" />
  <p><sub>▲ 自动盯梢实战面板：A100 显卡空闲看守、网页补货 AI 语义过滤（未变 0 Token 跳过）、日志异常旁路、SSL 证书预警、ComfyUI 新图直推与营收监控</sub></p>
</div>

---

<a id="ai-safety"></a>
## 🤖 给编程 AI 加安全锁 & AI 看报错自动修复

### 1. 给编程 AI 加道安全锁（危险操作先发手机问我）
进入 **「连接编程 AI 与安全锁」**，添加一个要管住的 AI 插件时：
- **3 个一键预设模板**：点选 `🗄️ 保护数据库（删表/清空前先问我）`、`📁 保护电脑文件（删改重要文件先问我）` 或 `💻 保护命令行（执行危险命令先问我）`，立刻自动填好拦截规则。
- **告别手敲 JSON**：插件所需的环境变量、请求头全部做成 **「+ 添加一行」可视化两列键值表格**（左边填名称，右边填内容），点点鼠标就能配好，再也不会因为漏写一个引号或括号报错。
- **支持本机或远程插件**：选择「在这台电脑本地运行」或远程网址，按规则决定放行、直接拦下、还是先发手机问你。

### 2. AI 看报错 + 出问题时允许执行的修复命令
进入 **「AI 看报错与自动修复」**：
- **自动查因出报告**：收到故障通知后，AI 只能读取你明确放行的日志文件与近期历史记录，结合本机状态生成《AI 诊断报告》发到你手机。
- **4 个一键修复模板**：新建修复命令时，直接点选 `🐳 重启某个 Docker 容器`、`🌐 访问某个重启网址`、`🧹 清理临时缓存文件夹` 或 `⚙️ 运行指定重启脚本`，改一下名称或路径就能保存。
- **安全铁律**：**只允许执行你提前填好的固定命令，AI 绝不能自己乱敲命令**；默认必须经你在手机点「批准执行」后才运行，运行完还能自动访问指定网址确认服务是否恢复正常。

<div align="center">
  <img src="docs/assets/console-mcp-guard.png" alt="OmniPush 深色模式：编程 AI 一键接入与安全锁" width="100%" />
  <p><sub>▲ 深色模式控制台：一键生成 Cursor / Claude Code / Codex / DeepSeek Harness 接入配置，实时查看高危拦截与表单回填审批</sub></p>
</div>

<div align="center">
  <img src="docs/assets/mobile-approvals.png" alt="OmniPush 手机端真实确认页：MCP 防删库拦截与 2FA 验证码回填（支持浅色与自动深色模式）" width="88%" />
  <p><sub>▲ 手机端真实确认卡片（自动跟随系统浅色 / 深色模式）：左侧拦截 AI 全表删除 <code>DELETE FROM orders;</code>（拒绝时批注会原路喂给 AI 纠偏）；右侧远程替 Claude Code 回填 2FA 验证码与环境选项</sub></p>
</div>

---

## 🛡️ 贴心防刷屏 · 重要通知防漏接 · 多人订阅与换机备份

- **相似内容不重复发（自动忽略时间、编号等变化）**：程序循环报错带着不停变化的时间戳或编号时，自动识别成同一条重复通知，稳稳帮你挡住刷屏。
- **短时间消息太多时，自动合并成一条发给你**：多个服务同时报警时不轰炸手机，窗口期结束后自动整理成一条摘要发送；等不及也可以随时点「立即发出攒下的合并消息」。
- **睡觉免打扰 & 重要通知超时再催我**：夜间普通消息悄悄暂存、早上一次汇总；紧急消息勾选「需要我点“收到”确认」，如果在规定时间内你没点「我已收到，不用再催」，自动换备用方式（比如拨打语音电话、发短信或 Bark 穿透静音强响铃）再催你！
- **多人订阅频道（发个链接让别人自己订阅）**：在「免打扰·分组·多人订阅」里新建频道时，只需填好中文名称（频道英文代号自动生成，可按需修改），把专属链接发给队友或家人，大家就能自助选择邮箱/Bark/推送地址订阅或退订。
- **软件独立通行密码 & 一键换机备份**：在「发送记录·密码·换机备份」中，可以给不同的脚本或程序分别生成一个新通行密码（`opk_...`），独立控制限流和随时作废；换电脑或搬去 NAS 时一键导出/导入全量配置（导出时自动隐藏敏感密钥，导入时保留原密钥不覆盖）。

---

## 🆚 与同类工具的直观对比

| 能力维度 | **OmniPush 2.0** | 传统云推送<br>*(Server酱 / PushPlus)* | 开源单向网关<br>*(Gotify / ntfy / Bark)* | 多渠道脚本库<br>*(Apprise)* |
| :--- | :---: | :---: | :---: | :---: |
| **开源免费自托管 / 数据完全留在本地** | ✅ | ❌ *(云端/额度限制)* | ✅ | ✅ |
| **国内+国际 22 种接收方式（含个人微信扫码）** | ✅ | ⚠️ *(偏微信单生态)* | ❌ *(需装专用 App)* | ⚠️ *(缺国内生态与微信)* |
| **老项目不改代码直接兼容平替（9 大协议）** | ✅ | ❌ | ❌ | ❌ |
| **相似内容去重 · 刷屏自动合并 · 重要通知超时打电话再催** | ✅ | ❌ | ❌ | ❌ |
| **免写代码自动盯梢（一键模板 / 点选字段 / 显卡 / 日志）** | ✅ | ❌ | ❌ | ❌ |
| **免公网 IP 聊天框发中文控机 & 发“你好”一键绑定** | ✅ *(6 大聊天平台)* | ❌ | ❌ | ❌ |
| **免公网永久收外网消息 · 闲置邮箱自动转微信（带 AI 总结）** | ✅ *(关机不丢消息)* | ❌ | ❌ | ❌ |
| **手机 5G 看原图无死链（原生直传 + 临时/自建云图床 + Tailscale）** | ✅ *(10+ 原生图渠道)* | ❌ | ⚠️ *(依赖自建公网)* | ❌ |
| **连接编程 AI（手机远程拍板 + 让手机填验证码或信息）** | ✅ *(7 个内置能力)* | ❌ | ❌ | ❌ |
| **给编程 AI 加安全锁（危险操作先发手机问你）** | ✅ *(模板+键值表)* | ❌ | ❌ | ❌ |
| **AI 看报错出诊断 + 预设安全修复命令一键执行** | ✅ | ❌ | ❌ | ❌ |
| **轻量桌面端（系统托盘）+ Docker NAS 部署** | ✅ *(零 CDN)* | ❌ | ⚠️ *(仅服务端/App)* | ❌ *(仅命令行/库)* |

---

<a id="integrations"></a>
## 🔌 22 种接收方式 · 12 类常见平台直连 · 9 大老接口免改代码兼容

> **开箱覆盖主流个人、团队、监控、收款、NAS 与智能家居生态** — 点击下方折叠栏查看详细参数与接入地址：

- **国内 11 种**：个人微信（扫码） · 钉钉 · 飞书 · 企业微信群机器人 · 企业微信自建应用 · PushPlus · Server酱 Turbo · Server酱³ · WxPusher · PushDeer · QQ 机器人（NapCat/Lagrange）
- **国际 & 开源 7 种**：Bark (iOS) · Telegram · Discord · Slack · ntfy · Gotify · Pushover
- **系统 & 强提醒 4 种**：语音电话/短信通知（Spug / PushPlus 语音 / Twilio / SmsForwarder / 自定义） · 电子邮件 (SMTP) · Windows 桌面原生弹窗 · 万能自定义 Webhook
- **12 类常见平台直连**：GitHub · GitLab · Grafana / Alertmanager · Uptime Kuma · Sentry · 青龙面板 · Stripe · 爱发电 Afdian · LemonSqueezy · 群晖 Synology · 飞牛 fnOS · Home Assistant

<details>
<summary><b>📋 点击展开：全部 22 种接收方式参数速查表</b></summary>

#### 1. 国内常用接收方式（11 种）
| 接收方式 | 类型标识 (`channel_type`) | 核心配置项 | 特色说明 |
| :--- | :--- | :--- | :--- |
| **个人微信 (WeChat ClawBot)** | `wechat_clawbot` (`clawbot`, `wechat_bot`) | `bot_token`、`to_user_id`、`context_token`、`base_url` | 推荐在「在微信 / 飞书回消息控机」里直接扫码一键绑定，支持休眠兜底唤醒 |
| **钉钉群机器人** | `dingtalk` (`dingding`) | `token`（必填），`secret`（加签，选填） | 支持 Markdown 卡片、跳转链接、按手机号 `@` 成员 |
| **飞书群机器人** | `feishu` (`lark`) | `token`（必填），`secret` / `app_id`+`app_secret`（选填） | 自动按重要程度变色的卡片，配应用凭证支持**原生原图卡片直传** |
| **企业微信群机器人** | `wecom_webhook` (`wx`) | `token`（Webhook key） | 支持 Markdown、纯文本与**原生附带图片直传** |
| **企业微信自建应用** | `wecom_app` | `corpid`、`corpsecret`、`agentid`、`touser` | 可直达微信/企微客户端，支持**原生图片上传直发**并自动刷新凭证 |
| **PushPlus (推送加)** | `pushplus` | `token`、`topic`（选填） | 微信公众号一对一及群发，支持 Markdown/HTML 与**小图自动内嵌** |
| **Server酱 Turbo** | `serverchan_turbo` (`ftqq`, `serverchan`) | `token`（`SCT` 开头 SendKey） | 老牌微信推送服务 |
| **Server酱³ (SC3)** | `serverchan3` (`sc3`) | `sendkey`（`sctp` 开头）、`tags` | 原生 App 推送，突破公众号模板字数限制 |
| **WxPusher** | `wxpusher` | `app_token`、`uids` 或 `topic_ids` | 微信扫码关注接收长图文，支持**小图自动内嵌** |
| **PushDeer** | `pushdeer` | `pushkey`、`server` | 开源轻量苹果/安卓推送 |
| **QQ 机器人 (OneBot)** | `onebot` (`qq`, `napcat`) | `base_url`、`user_id` / `group_id`、`access_token` | 对接 NapCat / LLOneBot / Lagrange，支持**原生图片直传** |

#### 2. 国际与开源自建接收方式（7 种）
| 接收方式 | 类型标识 (`channel_type`) | 核心配置项 | 特色说明 |
| :--- | :--- | :--- | :--- |
| **Bark (iOS 强提醒)** | `bark` | `token`（设备 Key）、`server` | 苹果极速推送，紧急消息可穿透静音强响铃 |
| **Telegram 机器人** | `telegram` (`tg`) | `bot_token`、`chat_id`、`proxy`（独立代理） | 支持**附带图片或文件原生发送**，配合 Telegram 机器人可在聊天框直接点按钮审批 |
| **Discord 频道** | `discord` | `webhook_url` | 彩色边框卡片，支持**原生图片/文件附件** |
| **Slack 频道** | `slack` | `webhook_url` | 精美排版消息卡片 |
| **ntfy (开源自建)** | `ntfy` | `topic`、`server`、`token` | 开源跨平台推送，中文标题绝不乱码，支持**原图与文件原生直传** |
| **Gotify (开源自建)** | `gotify` | `server`、`token` | 开源自托管安卓/网页推送，自动渲染排版 |
| **Pushover** | `pushover` | `token`、`user` | 稳定跨平台手机推送 |

#### 3. 系统兜底、强提醒与自定义方式（4 种）
| 接收方式 | 类型标识 (`channel_type`) | 核心配置项 | 特色说明 |
| :--- | :--- | :--- | :--- |
| **语音电话 / 短信通知** | `voice_sms_webhook` (`voice_sms`, `phone_call`, `sms_webhook`, `spug_voice`) | `preset`（`spug_voice`/`pushplus_voice`/`twilio_call`/`sms_forwarder`/`custom_template`）、`url`、`token`、`phone` | 配合 **重要通知超时自动再催我** 使用，没点“收到”时自动打电话或发短信把你叫醒 |
| **电子邮件 (SMTP)** | `smtp` (`email`) | `mail_host`、`mail_port`、`mail_user`、`mail_pass`、`receivers` | 自动生成精美排版邮件，支持**原生附带图片或文件** |
| **Windows 桌面原生弹窗** | `desktop_toast` (`toast`, `windows_toast`) | 无需填密码，开启即用 | Windows 系统右下角原生通知卡片 |
| **万能自定义 Webhook** | `custom_webhook` (`webhook`) | `url`、`method`、`headers`、`body_template` | 支持 `{{title}}`、`{{content}}`、`{{level}}` 等安全模板变量 |

</details>

<details>
<summary><b>🔗 点击展开：12 类常见平台直连回调地址（免写解析脚本）</b></summary>

把下面对应的地址填到第三方平台的通知回调框里即可（如果设置了访问密码，在末尾拼 `?token=你的密码`；想发给指定分组，再拼 `&profile=分组名`；控制台里内置**一键模拟测试**）：

| 场景分类 | 平台名称 | 回调路径 |
| :--- | :--- | :--- |
| **代码与开发** | GitHub（Push / PR / Actions / Release） | `/api/v1/webhooks/github` |
| **代码与开发** | GitLab（Pipeline / MR / Push） | `/api/v1/webhooks/gitlab` |
| **监控与运维** | Grafana / Prometheus Alertmanager | `/api/v1/webhooks/grafana` |
| **监控与运维** | Uptime Kuma 网站存活监控 | `/api/v1/webhooks/uptime_kuma` |
| **监控与运维** | Sentry 线上异常报错告警 | `/api/v1/webhooks/sentry` |
| **监控与运维** | 青龙面板 / 通用自定义 JSON | `/api/v1/webhooks/qinglong`（或 `/generic`） |
| **收款与赞助** | Stripe（支付成功 / 退款 / 订阅变更） | `/api/v1/webhooks/stripe` |
| **收款与赞助** | 爱发电 Afdian（赞助 / 订单到账通知） | `/api/v1/webhooks/afdian` |
| **收款与赞助** | LemonSqueezy（海外收款订单） | `/api/v1/webhooks/lemonsqueezy` |
| **NAS 与智能家居** | 群晖 Synology DSM 系统告警 | `/api/v1/webhooks/synology` |
| **NAS 与智能家居** | 飞牛 fnOS NAS 系统通知 | `/api/v1/webhooks/fnos` |
| **NAS 与智能家居** | Home Assistant 智能家居自动化 | `/api/v1/webhooks/home_assistant` |

</details>

<details>
<summary><b>🔄 点击展开：9 大老牌推送协议「不改代码」无缝平替表</b></summary>

老脚本、老软件不用改业务代码，直接把原推送地址里的域名换成你的 OmniPush 地址即可无缝接管并原样返回成功状态码；**小技巧**：原软件只有一个密钥框时，可以填 **`密码@分组名`**（本机免密直接填 `@ops`）精准分流到指定分组！

| 原推送服务 | 换成 OmniPush 后的地址 | 兼容细节 |
| :--- | :--- | :--- |
| **方糖 Server酱 (Turbo/经典)** | `http://网关:8765/你的密钥.send` | 兼容 GET/POST/JSON，原样返回 `code: 0` |
| **Server酱³ (SC3)** | `http://网关:8765/send/你的密钥.send` | 路径结构一致，直接替换域名 |
| **PushPlus (推送加)** | `http://网关:8765/send` | 自动转换 `html`/`txt`/`markdown`，返回 `code: 200` |
| **Bark 自建服务器** | `http://网关:8765/bark`（或根路径） | 兼容 `/bark/push` 与 `/bark/Key/标题/内容`，`critical` 穿透免打扰 |
| **钉钉群机器人** | `http://网关:8765/robot/send?access_token=你的密钥` | 免算加签，提取文本和卡片内容，返回 `errcode: 0` |
| **企业微信群机器人** | `http://网关:8765/cgi-bin/webhook/send?key=你的密钥` | 提取文本、Markdown 与图文内容，返回 `errcode: 0` |
| **飞书群机器人** | `http://网关:8765/open-apis/bot/v2/hook/你的密钥` | 提取文本与交互卡片内容，返回 `code: 0` |
| **Telegram 机器人反代** | `http://网关:8765/bot你的密钥/sendMessage` | 把仅支持 TG 的海外工具无痛转到国内微信/钉钉，返回 `ok: true` |
| **Gotify 推送服务** | `http://网关:8765/message?token=你的密钥` | 兼容 `X-Gotify-Key`，`priority >= 8` 自动标记为紧急 |

</details>

---

<a id="faq"></a>
## ❓ 常见问题（FAQ）

**Q1：我家里的电脑 / 实验室机器 / NAS 没有公网 IP，能在微信、钉钉、飞书里远程批复和控机吗？**
> **完全可以。** 个人微信、企业微信、钉钉、飞书、QQ、Telegram 这 6 种聊天机器人全部由你的电脑**主动向外建立连接**，无需公网 IP、无需域名备案、无需开放路由器端口。如果还想在手机浏览器里点开图文审批页或查看附带图片/文件，打开页面里的「手机流量外网开关」即可一键生成免费临时链接。

**Q2：我根本不知道怎么去飞书 / 钉钉 / 企业微信后台找自己的用户 ID，怎么办？**
> **完全不用查！** 在「在微信 / 飞书回消息控机」里保存好机器人配置并打开开关后，拿手机给这个机器人随便发一句 **“你好”**，网页里立刻会跳出绿色提示条显示你的名字和刚才那句话，点一下 **「一键绑定我本人」** 就完成了，10 秒搞定。

**Q3：让 AI 看报错并帮忙修故障安全吗？会不会出现 AI 幻觉把电脑搞崩？**
> **非常安全。** OmniPush 坚持「只读查因 + 固定白名单审批执行」原则：AI 看报错时只能读取你允许的日志和历史记录；而修复操作**只允许执行你提前填好的固定命令，AI 绝不能自己乱敲命令**，并且默认必须经你在手机点「批准执行」后才会真正运行。

**Q4：个人微信扫码绑定安全吗？长时间没对话休眠了怎么办？**
> 二维码由本机控制台 **100% 纯本地生成**，不经过任何第三方中转服务器，登录凭证也只保存在你本地的数据库里。如果微信会话长时间没互动出现休眠，OmniPush 会自动通过你预先指定的备用方式（如 Bark / 邮箱 / 钉钉）发一条提醒，你给微信机器人随便回个字就能无缝续活。

**Q5：以前写了很多调用 Server酱 / PushPlus / Bark / 钉钉 的脚本，迁移麻烦吗？**
> **一行代码都不用改！** 只需要把原来请求地址里的域名换成你的 OmniPush 地址（如 `http://127.0.0.1:8765`），OmniPush 会自动听懂原格式、转发到你现在配好的渠道，并按原平台格式返回成功结果。

**Q6：纯内网或离线环境能打开控制台吗？**
> **100% 可以。** 所有图标、样式、脚本和二维码生成器全部打包在本地，不依赖任何外部 CDN 或网络字体，断网和政企纯内网环境照样秒开。

---

<a id="developer-reference"></a>
## 💻 开发者与接口速查

> 如果你是开发者、运维工程师，或者想把 OmniPush 集成到脚本、自动化流程和编程 AI 中，所有命令行、HTTP 接口、MCP 配置和项目结构都在这里：

### 1. 10 秒通过网址 / 命令行 / Python 发消息

```bash
# 1️⃣ 浏览器或 curl 一行网址直接发（支持中文标题与正文）
curl "http://127.0.0.1:8765/push/模型训练完成/Epoch50已结束，Loss降至0.023?level=success"

# 2️⃣ 不改代码包装任意耗时命令（跑完报耗时；报错自动截取最后 35 行堆栈发手机）
python -m omnipush run -- python train.py --epochs 50
python -m omnipush run --only-on-failure -- npm run build

# 3️⃣ 命令行直接发消息
python -m omnipush send --title "备份完成" --content "数据库已归档至 NAS" --level success
```

**Python 发送附带图片与「需要我点“收到”确认」的重要通知：**
```python
import requests

requests.post("http://127.0.0.1:8765/api/v1/push", json={
    "title": "线上支付异常告警",
    "content": "### 错误率飙升至 12%\n- 服务: `payment-api`\n- 请在 3 分钟内点击“我已收到”，超时将自动换语音电话再催你",
    "level": "critical",
    "require_ack": True,     # 需要点“收到”确认（附带 /ack/{token} 确认页，超时自动换备用方式再催）
    "analyze": True,         # 后台异步拉起 AI 读白名单日志并补发诊断报告
    "attachments": [{"kind": "image", "filename": "chart.png", "url": "https://example.com/chart.png"}],
})
```

### 2. 编程 AI 客户端 MCP 配置与安全锁命令行

在桌面端 **「连接编程 AI 与安全锁」** 页面选择客户端后点 **「一键复制」**，软件会自动填好你电脑真实的 Python 路径。

<details open>
<summary><b>Claude Desktop / Cursor / Claude Code / Antigravity（JSON · 在这台电脑本地运行）</b></summary>

```json
{
  "mcpServers": {
    "omnipush": {
      "command": "python",
      "args": ["-m", "omnipush", "mcp"],
      "cwd": "你的OmniPush路径",
      "env": {
        "PYTHONPATH": "你的OmniPush路径",
        "OMNIPUSH_SERVER_URL": "http://127.0.0.1:8765"
      }
    }
  }
}
```
</details>

<details>
<summary><b>OpenAI Codex CLI（TOML）· DeepSeek Harness（YAML）· 远程 HTTP / SSE · 安全锁代理命令</b></summary>

**OpenAI Codex CLI（`~/.codex/config.toml` 或执行 `codex mcp add omnipush -- python -m omnipush.mcp`）：**
```toml
[mcp_servers.omnipush]
command = "python"
args = ["-m", "omnipush.mcp"]
cwd = "你的OmniPush路径"

[mcp_servers.omnipush.env]
PYTHONPATH = "你的OmniPush路径"
OMNIPUSH_SERVER_URL = "http://127.0.0.1:8765"
```

**DeepSeek Harness（`dsh` YAML）：**
```yaml
- id: mcp-omnipush
  name: '@deepseek-ai/dsh-mcp-client'
  config:
    serverName: omnipush
    transport: streamable-http
    url: "http://127.0.0.1:8765/mcp"
```

**远程服务器 / NAS 直连（Streamable HTTP & 兼容老式 `/mcp/sse`）：**
```json
{
  "mcpServers": {
    "omnipush": {
      "type": "http",
      "url": "http://你的服务器IP:8765/mcp",
      "headers": {
        "Authorization": "Bearer 你的访问密码"
      }
    }
  }
}
```

**给任意第三方 AI 插件加上安全锁（命令行直接包裹或通过 HTTP 转发）：**
```bash
# 方式 1：一行命令直接包裹任意本机运行的第三方 MCP 插件（默认拦截删库/删文件等高危操作）
python -m omnipush mcp-proxy -- npx -y @modelcontextprotocol/server-postgres postgres://...

# 方式 2：加载控制台里已配好保护规则的安全锁配置 ID
python -m omnipush mcp-proxy --upstream my-postgres-mcp

# 方式 3：远程 HTTP 插件安全锁转发地址
# http://127.0.0.1:8765/mcp/proxy/<upstream_id>
```
</details>

<details>
<summary><b>🧰 点击展开：MCP 内置 7 个工具速查表</b></summary>

| MCP 工具名 | 作用说明 |
| :--- | :--- |
| `send_notification` | 跑完任务、构建完成或遇到异常时向手机/桌面发通知 |
| `ask_human_decision` | 遇到关键决策时推送审批卡片到手机，AI 原地等待你拍板 |
| `ask_human_input` | 让手机填验证码或信息（可附带登录二维码截图），填完后 AI 自动继续跑 |
| `list_push_channels` | 查询当前已启用的接收方式与群发分组 |
| `get_recent_notifications` | 检索近期历史通知记录，辅助排查上下文 |
| `flush_dnd_digest` | 立即发出睡觉免打扰期间攒下的汇总消息 |
| `trigger_agent_diagnosis` | 主动触发 AI 看报错引擎对某条异常通知做深度日志诊断 |

</details>

<details>
<summary><b>🛠️ 点击展开：CLI 六大子命令、常用接口、内部流水线、目录结构与测试</b></summary>

#### CLI 六大子命令速查
```bash
python -m omnipush desktop                             # 启动本机服务 + Chrome/Edge 独立桌面窗 + 系统托盘
python -m omnipush serve --host 0.0.0.0 --port 8765    # 启动纯后端服务（服务器 / Docker / NAS）
python -m omnipush mcp                                 # 以本机进程模式运行双向 MCP 服务
python -m omnipush send --title "标题" --content "正文" # 命令行直接推送消息
python -m omnipush run -- python train.py              # 不改代码包装耗时命令（支持 --only-on-failure）
python -m omnipush mcp-proxy -- <第三方MCP启动命令>      # 给第三方 MCP 插件加安全锁（或 --upstream <id>）
```
> 内置完整交互式接口文档位于 `/docs`。常用新增接口包括：`POST /api/v1/bridges/{bridge_name}/trust-last-sender`（一键绑定刚发消息的本人账号）、`POST /api/v1/watchers/preview-target`（网址内容预览与字段自动提取）、`POST /api/v1/runbooks`（管理预设修复命令）等。

#### 消息处理流水线
```mermaid
flowchart LR
    A["消息入口<br/>网址/命令行/外部平台<br/>老接口兼容/自动盯梢/AI"] --> B["身份验证与限流<br/>本机免密 / 访问密码<br/>独立通行密码"]
    B --> C["分流与过滤<br/>关键词屏蔽或提醒<br/>接收方式/分组/订阅频道"]
    C --> D["防刷屏与免打扰<br/>相似内容不重复发<br/>刷屏合并/睡觉免打扰"]
    D --> E["稳定送达与防漏接<br/>附带图片或文件<br/>失败重试/备用通道/超时再催"]
    E --> F["选配智能闭环<br/>AI 看报错出诊断<br/>手机批准执行修复命令"]
```

#### 项目目录结构（方便二次开发）
```text
OmniPush/
├── LICENSE & CONTRIBUTING.md        # MIT 开源协议与渠道/Webhook 贡献指南
├── .github/                         # CI 自动单测 (Py 3.10~3.12)、GHCR 多架构 Docker 发布与 Issue 模板
├── Dockerfile & docker-compose.yml  # 面向群晖 / 飞牛 fnOS / 1Panel / Linux 的一键容器部署
├── start_desktop.bat                # Windows 双击一键启动桌面端与系统托盘
├── docs/assets/                     # 控制台与手机端实景截图、GitHub Social Preview 封面图
├── desktop/electron/                # Electron 独立桌面壳工程（支持 npm run dist 打包 .exe）
├── omnipush/                        # 核心 Python 源码包
│   ├── __main__.py                  # CLI 总入口 (desktop / serve / mcp / send / run / mcp-proxy)
│   ├── engine.py / escalation.py    # 消息调度、防重复刷屏、刷屏合并、免打扰与超时再催
│   ├── watchers.py / watchdog.py    # 7 类免写代码自动盯梢、网址预览点选 & 防失联看门狗
│   ├── runbooks.py / rules.py       # 预设修复命令执行器（本地命令/网址请求）& 关键词过滤规则
│   ├── media.py / net_utils.py / topics.py / backup.py # 图片直传与临时云图床、免死链地址解析、多人订阅、脱敏备份
│   ├── inboxes.py                   # 免公网云端永久收件箱（关机暂存补收）& 闲置邮箱自动转微信/飞书（含 AI 总结）
│   ├── channels/                    # 22 种接收方式插件（国内 / 国际 / 系统与自定义，10+ 渠道原生发图）
│   ├── bridges/                     # 6 大免公网聊天机器人（微信/企微/钉钉/飞书/QQ）与中文口语指令
│   ├── server/                      # FastAPI 后端、权限校验、12 类平台回调、9 大兼容层、Tailscale/Cloudflare、手机审批页
│   ├── agent/                       # AI 看报错引擎（OpenAI 兼容接口 + claude/codex/dsh 命令行）
│   ├── mcp/                         # 编程 AI MCP 服务 & AI 安全锁代理
│   ├── web/static/                  # 100% 本地零 CDN 控制台（深浅主题、Ctrl+K、本地二维码）
│   └── desktop/                     # Chrome/Edge 独立窗口寻址与 Windows 系统托盘
└── tests/                           # Stage 1 ~ Stage 12 全量自动化单元测试（154 项，0 外部网络依赖）
```

#### 运行全量自动化测试（无需外网）
```bash
python -m unittest discover -s tests -v
```

</details>

---

## 🤝 参与贡献 & 支持项目

OmniPush 是一个面向个人、团队、NAS 玩家、科研与编程 AI 用户的开源项目。如果它帮你省下了一个通宵盯任务的夜晚，或拦下了一次危险的误操作：

- ⭐ 点个 **Star**，让更多人发现它！
- 💡 有好点子或想接入的新通知方式/新平台？欢迎直接提 **[Issue](https://github.com/Violiate/Omnipush/issues)**。
- 🔧 想一起共建？请查看 [贡献指南 (CONTRIBUTING.md)](./CONTRIBUTING.md)，Fork 后运行 `python -m unittest discover -s tests -v` 确认全部测试绿灯通过即可提交 **Pull Request**。

<details>
<summary><b>📈 Star History</b></summary>
<br/>

[![Star History Chart](https://api.star-history.com/svg?repos=Violiate/Omnipush&type=Date)](https://star-history.com/#Violiate/Omnipush&Date)

</details>

---

## 🙏 社区认可与友链

- **[LINUX DO](https://linux.do)** — 真诚、友善、团结、专业，共建你我引以为荣之社区。感谢 LINUX DO 社区与各位佬友对开源项目的交流与支持。

---

<div align="center">

**OmniPush — 让你不再漏接重要消息，也不再被垃圾告警和黑话表单折磨。**

Licensed under the **MIT License** · Made with ❤️ for Everyday Users, Homelabbers & AI Builders

</div>
