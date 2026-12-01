/* OmniPush Studio Desktop Console — Beginner-Friendly UX & Progressive Disclosure */
(function () {
  "use strict";

  const STORAGE_KEY_API = "omnipush_api_key";
  const STORAGE_KEY_THEME = "omnipush_theme_v2";
  const STORAGE_KEY_HIDE_GUIDE = "omnipush_hide_onboarding";
  const SECRET_MASK = "********";

  const ICONS = window.OmniIcons || null;
  const SVGS = {
    moon: ICONS ? ICONS.renderUi("moon") : '<svg class="ico" viewBox="0 0 24 24"><path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79Z"/></svg>',
    sun: ICONS ? ICONS.renderUi("sun") : '<svg class="ico" viewBox="0 0 24 24"><circle cx="12" cy="12" r="4"/></svg>',
    close: ICONS ? ICONS.renderUi("close") : '<svg class="ico" viewBox="0 0 24 24"><path d="M18 6 6 18M6 6l12 12"/></svg>',
    plus: ICONS ? ICONS.renderUi("plus") : '<svg class="ico" viewBox="0 0 24 24"><path d="M12 5v14M5 12h14"/></svg>',
    trash: ICONS ? ICONS.renderUi("trash") : '<svg class="ico" viewBox="0 0 24 24"><path d="M3 6h18"/></svg>',
    external: ICONS ? ICONS.renderUi("external") : '<svg class="ico" style="width:12px;height:12px;" viewBox="0 0 24 24"><path d="M7 17 17 7M8 7h9v9"/></svg>',
    arrowRight: ICONS ? ICONS.renderUi("arrowRight") : '<svg class="ico" style="width:13px;height:13px;" viewBox="0 0 24 24"><path d="M5 12h14m-6-6 6 6-6 6"/></svg>',
    chevronDown: ICONS ? ICONS.renderUi("chevronDown", "fold-chevron") : '<svg class="ico fold-chevron" viewBox="0 0 24 24"><path d="m6 9 6 6 6-6"/></svg>',
    eye: ICONS ? ICONS.renderUi("eye") : '<svg class="ico" viewBox="0 0 24 24"><circle cx="12" cy="12" r="3"/></svg>',
    eyeOff: ICONS ? ICONS.renderUi("eyeOff") : '<svg class="ico" viewBox="0 0 24 24"><line x1="2" y1="2" x2="22" y2="22"/></svg>',
    alertTriangle: ICONS ? ICONS.renderUi("alertTriangle") : '<svg class="ico" viewBox="0 0 24 24"><circle cx="12" cy="12" r="10"/></svg>',
    bellRing: ICONS ? ICONS.renderUi("bellRing") : '<svg class="ico" viewBox="0 0 24 24"><circle cx="12" cy="12" r="10"/></svg>',
  };

  function cleanTitle(raw) {
    if (ICONS && typeof ICONS.cleanDisplayTitle === "function") {
      return ICONS.cleanDisplayTitle(raw);
    }
    return String(raw || "").trim();
  }

  function renderChannelBadge(channelType, size) {
    if (ICONS && typeof ICONS.renderChannelBadge === "function") {
      return ICONS.renderChannelBadge(channelType, size);
    }
    return "";
  }

  function renderWatcherBadge(watcherType, size) {
    if (ICONS && typeof ICONS.renderWatcherBadge === "function") {
      return ICONS.renderWatcherBadge(watcherType, size);
    }
    return "";
  }

  function renderTemplateBadge(iconKey, tone) {
    if (ICONS && typeof ICONS.renderTemplateBadge === "function") {
      return ICONS.renderTemplateBadge(iconKey, tone);
    }
    return "";
  }

  function renderEmptyStateHtml(opts) {
    if (ICONS && typeof ICONS.renderEmptyState === "function") {
      return ICONS.renderEmptyState(opts);
    }
    const o = opts || {};
    return '<div class="empty-state' + (o.compact ? " compact" : "") + '">' + escapeHtml(o.desc || o.title || "暂无数据") + "</div>";
  }

  // Recommended channels shown first to beginners so they don't face 20 overwhelming cards
  const RECOMMENDED_TYPES = [
    "desktop_toast",
    "bark",
    "pushplus",
    "feishu",
    "dingtalk",
    "wecom_webhook",
    "smtp",
  ];

  // Plain-language descriptions & step-by-step setup guides for every channel
  const CHANNEL_GUIDES = {
    desktop_toast: {
      short: "直接在当前电脑屏幕右下角弹出系统通知，免注册、免填任何密码，适合新手第一时间测试。",
      steps: "无需填写任何密钥！直接点右下角「保存并添加」，你的电脑就能立刻弹出系统通知卡片。",
    },
    bark: {
      short: "苹果 iPhone 用户首选，免费开源、推送秒到，还支持静音模式下强制响铃。",
      steps: "1. 在苹果 App Store 搜索下载「Bark」打开；2. 首页会显示一串示例网址（形如 api.day.app/你的设备码/），把中间那串设备码复制粘贴到下方必填框即可。",
    },
    pushplus: {
      short: "国内最省事的微信接收通知工具，微信扫一下码就能在公众号里收消息。",
      steps: "1. 浏览器打开 pushplus.plus 并用微信扫码登录；2. 点「一对一推送」复制你的 Token 字符串，粘贴到下方必填框即可。",
    },
    feishu: {
      short: "往飞书群里发漂亮的彩色卡片通知，团队协作和个人建单人群都很适合。",
      steps: "1. 打开飞书群（可以自己建个一个人的群）→ 右上角设置 → 群机器人 → 添加「自定义机器人」；2. 直接把生成的 Webhook 网址复制粘贴到下方必填框即可（不勾选签名校验就不用填密钥）。",
    },
    dingtalk: {
      short: "往钉钉群里发通知，支持文字与排版卡片。",
      steps: "1. 打开钉钉群设置 → 智能群助手 → 添加「自定义机器人」；2. 安全设置推荐勾选「加签」，然后把 Webhook 地址和 SEC 开头的加签密钥填在下方即可。",
      promoteKeys: ["secret"],
    },
    wecom_webhook: {
      short: "往企业微信内部群发通知，配置极其简单。",
      steps: "在企业微信群聊右上角选择「添加群机器人」，创建后把完整的 Webhook 地址直接粘贴到下方必填框即可。",
    },
    smtp: {
      short: "往 QQ 邮箱、163 邮箱或公司邮箱发送排版精美的通知邮件。",
      steps: "注意：「密码」框要填邮箱设置里生成的「客户端授权码」，不能填平时的邮箱登录密码！QQ 邮箱服务器填 smtp.qq.com（端口 465），163 邮箱填 smtp.163.com。",
    },
    serverchan_turbo: {
      short: "老牌方糖微信推送服务，适合以前买过或配置过方糖账号的用户。",
      steps: "登录 sct.ftqq.com，复制页面上 SCT 开头的 SendKey 粘贴到下方必填框即可。",
    },
    serverchan3: {
      short: "新一代方糖手机 App 推送，不受微信公众号字数折叠限制。",
      steps: "安装 Server酱³ 手机 App 并登录官网 sc3.ft07.com，复制 sctp 开头的 SendKey 填入下方即可。",
    },
    wxpusher: {
      short: "支持多个人微信扫码订阅接收长图文通知。",
      steps: "登录 wxpusher.zjiecode.com 创建应用拿到 AT_ 开头的 app_token，微信扫码关注后复制 UID_ 开头的用户编号填入下方。",
      promoteKeys: ["uids"],
    },
    pushdeer: {
      short: "轻量化开源手机推送方案，支持苹果轻应用与自建服务。",
      steps: "打开 PushDeer 客户端生成一个 PDU 开头的 PushKey，粘贴到下方必填框即可。",
    },
    wecom_app: {
      short: "企业微信自建应用推送，适合需要直接推到员工个人微信列表的场景。",
      steps: "登录企业微信管理后台创建自建应用，依次复制企业 ID (corpid)、应用 Secret 和 AgentId 填入下方。",
    },
    onebot: {
      short: "通过 NapCat / LLOneBot 等机器人框架往 QQ 好友私聊或 QQ 群发通知。",
      steps: "开启 OneBot v11 的 HTTP 服务（例如 http://127.0.0.1:3000），填入服务地址以及你要接收消息的 QQ 号或群号即可。",
      promoteKeys: ["user_id", "group_id"],
    },
    telegram: {
      short: "发消息到电报机器人，支持单独填写本地代理端口解决国内连接问题。",
      steps: "1. 在 Telegram 找 @BotFather 发送 /newbot 拿到 Bot Token；2. 找 @userinfobot 获取你的数字 Chat ID；国内网络可在下方选填项里填代理地址（如 http://127.0.0.1:7890）。",
    },
    discord: {
      short: "往 Discord 服务器频道发送彩色侧边栏卡片通知。",
      steps: "打开 Discord 频道设置 → 整合 (Integrations) → 创建 Webhook，复制 Webhook URL 粘贴到下方即可。",
    },
    slack: {
      short: "往 Slack 工作区频道发送通知消息。",
      steps: "在 Slack App 管理页启用 Incoming Webhooks，复制生成的 Webhook URL 粘贴到下方即可。",
    },
    ntfy: {
      short: "极客最爱的极简开源推送，连注册都不用，随便起个暗号名字就能在手机订阅。",
      steps: "在手机下载 ntfy App，随便起一个别人猜不到的专属主题名（比如 my-secret-alert-8899）订阅，然后把同一个名字填进下方必填框即可！",
    },
    gotify: {
      short: "适合自己在服务器或 NAS 上用 Docker 搭建的私有安卓/网页推送服务。",
      steps: "登录你自建的 Gotify 网页端，新建一个 Application 复制生成的 Token，与服务器网址一起填入下方。",
    },
    pushover: {
      short: "国外老牌稳定的付费多端手机推送服务。",
      steps: "登录 pushover.net 首页复制你的 User Key，并创建一个 Application 复制 API Token 填入下方。",
    },
    custom_webhook: {
      short: "万能自定义接口：哪怕遇到上面没有的小众软件，填个网址也能把通知转过去。",
      steps: "填入对方接收请求的 HTTP 网址即可；默认发送标准 JSON，如对方要求特殊字段格式可展开下方选填设置编写模板。",
    },
    voice_sms_webhook: {
      short: "可选语音电话 / 短信通知：适合重要通知长时间没点“收到”时，自动换电话或短信提醒你。",
      steps: "1. 在「供应商预设」选择 Spug 语音助手、PushPlus 语音、Twilio、开源 Android SmsForwarder 或自定义模板；2. 填入对应接口地址 / Token / 手机号；3. 可在「免打扰·分组·多人订阅」里把它设为没点“收到”时的备用提醒方式。",
      promoteKeys: ["url", "token", "phone"],
    },
    wechat_clawbot: {
      short: "直连个人微信官方插件「微信 ClawBot」，在聊天活跃期内免公网直接推到个人微信。",
      steps: "推荐先到左侧「在微信 / 飞书回消息控机」点「一键微信扫码绑定」，扫完码就能自动连通（长时间没聊天休眠时可在机器人设置里选一个备用提醒方式）。",
    },
  };

  const MCP_PASTE_GUIDES = {
    cursor: "打开 Cursor 设置 (Settings) → 左侧点击 MCP → 点击 Add new global MCP server，把下方复制的内容粘贴进去保存即可。",
    claude_code: "在你的项目根目录新建一个名为 .mcp.json 的文件，把下方复制的内容粘贴进去保存，重启 Claude Code 即可生效。",
    codex: "Codex 使用 TOML 格式（不是 JSON）：打开用户目录下的 ~/.codex/config.toml（Windows 在 C:\\Users\\你的用户名\\.codex\\config.toml），把下方 TOML 段落粘贴到末尾保存，或者直接运行代码块第一行的 codex mcp add 命令自动写入。",
    deepseek_harness: "DeepSeek Harness (dsh) 使用 YAML 插件格式：在你的 Harness Profile 配置文件插件列表中粘贴下方 @deepseek-ai/dsh-mcp-client 配置块保存即可（配好后就能自动给手机发通知并请你拍板确认）。",
    claude_desktop: "打开 Claude 桌面端菜单 Settings → Developer → 点击 Edit Config 打开配置文件，把下方内容合并进去重启即可。",
    windsurf: "打开 Windsurf 设置 → Cascade → 点击 Configure MCP，把下方复制的 JSON 内容粘贴进配置文件保存即可。",
    antigravity: "打开左侧边栏 Skills & Customizations → MCP Servers，将下方复制的配置添加进去保存即可。",
  };

  const LEVEL_HUMAN_LABELS = {
    info: "普通通知",
    success: "成功提醒",
    warning: "警告提醒",
    error: "程序报错",
    critical: "紧急呼叫",
    debug: "调试记录",
  };

  const AGENT_EVENT_LABELS = {
    "agent.started": "开始分析",
    "agent.completed": "分析完成",
    "agent.failed": "分析出错",
    "agent.tool_call": "查阅信息",
    "runbook.executed": "已执行自动修复",
    "runbook.suggested": "推荐修复方案",
    "runbook.approved": "手机已批准修复",
    "runbook.rejected": "手机已拒绝修复",
    "mcp_guard.blocked": "安全锁已拦截",
    "mcp_guard.approved": "安全锁已放行",
    "mcp_guard.denied": "安全锁已拒绝",
  };

  function formatAgentEventLabel(rawType) {
    const key = String(rawType || "").trim();
    if (AGENT_EVENT_LABELS[key]) return AGENT_EVENT_LABELS[key];
    if (key.indexOf("agent.") === 0) return "AI 分析动态";
    if (key.indexOf("runbook.") === 0) return "自动修复动态";
    if (key.indexOf("mcp_guard.") === 0) return "安全锁动态";
    return "系统记录";
  }

  const VIEW_META = {
    dashboard: {
      title: "首页概览",
      subtitle: "快速配置通知渠道，实时查看收发动态",
    },
    channels: {
      title: "接收方式",
      subtitle: "支持 22 种通知渠道，先试发验证再保存",
    },
    routing: {
      title: "免打扰与分组",
      subtitle: "管理免打扰时段、去重防漏接、群发分组、过滤规则与订阅频道",
    },
    "smtp-relay": {
      title: "邮箱发信中继",
      subtitle: "真实授权码集中托管，给各软件分配独立密码，单点泄露随时停用",
    },
    watchdog: {
      title: "自动盯梢",
      subtitle: "定时任务防失联监控，以及免写代码自动盯网页、显卡、文件夹与日志",
    },
    bridges: {
      title: "聊天控机",
      subtitle: "免公网 IP 在微信、飞书、钉钉、企微、QQ 或 Telegram 远程批复与查状态",
    },
    playground: {
      title: "发消息与接入",
      subtitle: "手动发消息与附图、脚本代码片段、老项目兼容与免公网收发",
    },
    agent: {
      title: "AI 排障修复",
      subtitle: "收到报错自动调用 AI 归因分析，按需推荐预设修复命令供手机批准",
    },
    mcp: {
      title: "编程 AI 安全",
      subtitle: "将编程 AI 接入手机远程审批与验证码回填，并给 AI 插件加上高危安全锁",
    },
    history: {
      title: "记录与安全",
      subtitle: "查看历史发送记录、管理远程密码与独立通行密码、导出换机备份",
    },
  };

  const MCP_BUILTIN_TOOLS = [
    {
      title: "发通知给你",
      badge: "主动汇报",
      desc: "AI 跑完耗时任务或遇到报错时，主动往你的手机或电脑发消息汇报结果（支持附带图片或文件，以及发给多人订阅频道）。",
    },
    {
      title: "发链接请你拍板",
      badge: "远程确认",
      desc: "AI 遇到删文件、上线等大事不敢擅自做主时，发带按钮的链接到你手机并原地暂停，等你点同意后再继续。",
    },
    {
      title: "让手机填验证码或信息",
      badge: "远程填表",
      desc: "AI 需要你填短信验证码、扫码或补充参数时，发带高清图和输入框的页面到你手机，填完自动回传给 AI 继续执行。",
    },
    {
      title: "查看可用接收方式",
      badge: "查渠道",
      desc: "让 AI 知道你当前配了哪些接收方式（密码会自动隐藏保护）。",
    },
    {
      title: "翻看近期收到的通知",
      badge: "查记录",
      desc: "你可以让 AI 帮你回顾今天收到了哪些报错通知并总结规律。",
    },
    {
      title: "汇总发出免打扰暂存消息",
      badge: "发汇总",
      desc: "让 AI 帮你把睡觉免打扰期间攒下的通知立即合并发出来。",
    },
    {
      title: "排查指定报错原因",
      badge: "看报错",
      desc: "让 AI 针对某条报错记录调用分析引擎查找故障原因。",
    },
  ];

  const WATCHER_TYPE_META = {
    webpage: {
      label: "网页变化提醒（支持 AI 读懂内容）",
      badge: "网页",
      desc: "自动去掉网页广告和脚本噪音，支持用大白话写提醒条件（比如“降价到 500 以下或显示有货时通知我”）。",
    },
    json_api: {
      label: "数据接口里的数字 / 状态变化",
      badge: "数据接口",
      desc: "点一下就能读取网址里的所有数据字段，选好要盯的数字或状态，支持变化、大于、小于、包含等判断。",
    },
    rss: {
      label: "网站订阅源 (RSS) 更新提醒",
      badge: "RSS",
      desc: "追踪博客、官网公告或软件发布动态，发现新文章立刻把标题和链接发到你手机。",
    },
    gpu_idle: {
      label: "显卡空闲 / 温度过高提醒",
      badge: "显卡",
      desc: "帮你盯着电脑或实验室 NVIDIA 显卡，显存空出来可以上机时立刻叫你，或者温度过高时预警。",
    },
    file_dir: {
      label: "文件夹新文件 / 新图片自动发手机",
      badge: "文件夹",
      desc: "盯着指定文件夹，一旦有新截图、监控抓拍或渲染图生成，自动把原图发到你手机。",
    },
    log_stream: {
      label: "盯着软件日志文件，一出现报错就发给我",
      badge: "软件日志",
      desc: "持续盯着日志文件最新写入的内容，一出现报错或崩溃堆栈就立刻把前后几行发给你。",
    },
    ssl_cert: {
      label: "网站 HTTPS 证书到期提醒",
      badge: "证书",
      desc: "定时检查网站安全证书还剩几天到期，快过期时提前每天提醒你续期。",
    },
  };

  const LLM_PRESETS = {
    deepseek: {
      base_url: "https://api.deepseek.com/v1",
      model: "deepseek-chat",
      label: "DeepSeek",
    },
    openai: {
      base_url: "https://api.openai.com/v1",
      model: "gpt-4o-mini",
      label: "OpenAI",
    },
    gemini: {
      base_url: "https://generativelanguage.googleapis.com/v1beta/openai",
      model: "gemini-2.5-flash",
      label: "Google Gemini",
    },
    ollama: {
      base_url: "http://127.0.0.1:11434/v1",
      model: "qwen2.5:7b",
      label: "本地 Ollama",
    },
  };

  const IMAP_PRESETS = {
    qq: { host: "imap.qq.com", port: 993, label: "QQ 邮箱" },
    163: { host: "imap.163.com", port: 993, label: "163 邮箱" },
    126: { host: "imap.126.com", port: 993, label: "126 邮箱" },
    exmail: { host: "imap.exmail.qq.com", port: 993, label: "腾讯企业邮" },
    aliyun: { host: "imap.qiye.aliyun.com", port: 993, label: "阿里企业邮" },
    gmail: { host: "imap.gmail.com", port: 993, label: "Gmail" },
  };

  const SMTP_RELAY_PRESETS = {
    qq: { label: "QQ 邮箱", host: "smtp.qq.com", port: 465, security: "ssl" },
    163: { label: "163 邮箱", host: "smtp.163.com", port: 465, security: "ssl" },
    126: { label: "126 邮箱", host: "smtp.126.com", port: 465, security: "ssl" },
    exmail: { label: "腾讯企业邮", host: "smtp.exmail.qq.com", port: 465, security: "ssl" },
    aliyun: { label: "阿里企业邮", host: "smtp.qiye.aliyun.com", port: 465, security: "ssl" },
    gmail: { label: "Gmail", host: "smtp.gmail.com", port: 587, security: "starttls" },
    resend: { label: "Resend", host: "smtp.resend.com", port: 465, security: "ssl" },
  };

  const SAMPLE_WEBHOOK_PAYLOADS = {
    github: {
      headers: { "X-GitHub-Event": "workflow_run" },
      body: {
        repository: {
          full_name: "my-team/web-app",
          html_url: "https://github.com/my-team/web-app",
        },
        workflow_run: {
          name: "自动打包测试",
          conclusion: "failure",
          head_branch: "main",
          html_url: "https://github.com/my-team/web-app/actions/runs/1024",
          actor: { login: "developer" },
        },
      },
    },
    gitlab: {
      headers: { "X-Gitlab-Event": "Pipeline Hook" },
      body: {
        object_kind: "pipeline",
        project: {
          path_with_namespace: "team/backend",
          web_url: "https://gitlab.example.com/team/backend",
        },
        object_attributes: { id: 8842, ref: "main", status: "failed", duration: 94 },
        user: { name: "Runner" },
      },
    },
    grafana: {
      headers: {},
      body: {
        status: "firing",
        title: "服务器 CPU 占用过高",
        alerts: [
          {
            status: "firing",
            labels: { alertname: "HighCPUUsage", severity: "critical", instance: "10.0.2.15" },
            annotations: { summary: "CPU 持续 5 分钟超过 95%", description: "当前占用 98.4%" },
          },
        ],
      },
    },
    "uptime-kuma": {
      headers: {},
      body: {
        msg: "网站连接超时 (10000ms)",
        monitor: { name: "个人博客主页", url: "https://blog.example.com" },
        heartbeat: { status: 0, ping: null, time: new Date().toISOString() },
      },
    },
    qinglong: {
      headers: {},
      body: {
        title: "每日自动签到脚本",
        content: "今日全部定时任务执行完毕：成功 12 项，耗时 4.2 秒。",
        level: "success",
      },
    },
    stripe: {
      headers: {},
      body: {
        id: "evt_demo_1024",
        type: "payment_intent.succeeded",
        data: {
          object: {
            id: "pi_demo_9988",
            amount_received: 4900,
            currency: "usd",
            status: "succeeded",
            receipt_email: "buyer@example.com",
            description: "OmniPush Pro 年度订阅",
          },
        },
      },
    },
    afdian: {
      headers: {},
      body: {
        ec: 200,
        em: "ok",
        data: {
          type: "order",
          order: {
            out_trade_no: "20261127000198",
            user_id: "afd_user_01",
            plan_title: "请作者喝杯咖啡",
            month: 1,
            total_amount: "19.90",
            status: 2,
            remark: "OmniPush 太好用了，继续加油！",
          },
        },
      },
    },
    lemonsqueezy: {
      headers: {},
      body: {
        meta: { event_name: "order_created" },
        data: {
          id: "ord_7788",
          attributes: {
            user_name: "Alex",
            user_email: "alex@example.com",
            currency: "USD",
            total_formatted: "$29.00",
            status: "paid",
            first_order_item: { product_name: "Indie Starter License" },
          },
        },
      },
    },
    sentry: {
      headers: {},
      body: {
        action: "triggered",
        data: {
          issue: {
            title: "ZeroDivisionError: division by zero",
            culprit: "billing/calculator.py in compute_discount",
            level: "error",
            project: { slug: "order-api" },
          },
          event: {
            exception: {
              values: [
                {
                  type: "ZeroDivisionError",
                  value: "division by zero",
                  stacktrace: {
                    frames: [
                      { filename: "billing/calculator.py", lineno: 42, function: "compute_discount" },
                    ],
                  },
                },
              ],
            },
          },
        },
      },
    },
    synology: {
      headers: {},
      body: {
        hostname: "DS920Plus",
        event: "StoragePoolWarning",
        title: "存储池 1 可用空间低于 10%",
        text: "请尽快清理备份快照或扩容硬盘。",
        severity: "warning",
      },
    },
    fnos: {
      headers: {},
      body: {
        device: "飞牛 NAS-客厅主机",
        event: "disk_smart_alert",
        title: "硬盘 S.M.A.R.T. 健康异常预警",
        content: "磁盘 /dev/sdb 温度升至 56°C 且重映射扇区计数增加。",
        level: "warning",
      },
    },
    home_assistant: {
      headers: {},
      body: {
        entity_id: "binary_sensor.front_door_water_leak",
        domain: "binary_sensor",
        state: "on",
        title: "厨房浸水传感器触发报警",
        message: "检测到厨房水槽下方有积水，请及时检查！",
        severity: "critical",
      },
    },
  };

  const state = {
    activeView: "dashboard",
    channelSpecs: [],
    channels: [],
    profiles: [],
    rules: [],
    watchdogs: [],
    watchers: [],
    topics: [],
    escalations: [],
    runbooks: [],
    mcpUpstreams: [],
    appTokens: [],
    remoteBridge: null,
    bridgesStatus: null,
    inboxesStatus: null,
    settings: {},
    agentConfig: {},
    mcpSnippets: null,
    selectedCategory: "recommended",
    channelSearch: "",
    routingSubTab: "dnd",
    smtpRelaySubTab: "accounts",
    smtpRelayStatus: null,
    smtpRelayUpstreams: [],
    smtpRelayAccounts: [],
    smtpRelayLogs: [],
    smtpRelayLogsTotal: 0,
    smtpRelayLogsLimit: 50,
    smtpRelayLogsOffset: 0,
    historySubTab: "records",
    activeBridgeTab: "wechat_clawbot",
    wdSubTab: "passive",
    pgSubView: "compose",
    pgCodeTab: "bark",
    pgAttachments: [],
    webhookProvider: "github",
    compatProtocol: "serverchan",
    mcpClient: "cursor",
    mcpTransport: "stdio",
    approvalStatusFilter: "",
    historyLimit: 15,
    historyOffset: 0,
    historyTotal: 0,
    sseSource: null,
    ssePaused: false,
    sseReconnectTimer: null,
    wechatQrPollTimer: null,
    wechatQrActive: false,
    authModalPrompted: false,
    cmdkIndex: 0,
    cmdkFiltered: [],
  };

  // -------------------------------------------------------------------------
  // Utilities
  // -------------------------------------------------------------------------
  function $(id) {
    return document.getElementById(id);
  }

  function escapeHtml(raw) {
    if (raw === null || raw === undefined) return "";
    return String(raw)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function renderSafeMarkdown(mdText) {
    if (!mdText) return '<p style="color:var(--text-tertiary)">暂无内容</p>';
    const codeBlocks = [];
    let escaped = escapeHtml(String(mdText));

    escaped = escaped.replace(/```([\w-]*)\n([\s\S]*?)```/g, function (_, _lang, code) {
      const idx = codeBlocks.length;
      codeBlocks.push("<pre><code>" + code + "</code></pre>");
      return "@@CODEBLOCK_" + idx + "@@";
    });

    const lines = escaped.split(/\r?\n/);
    const htmlParts = [];
    let inList = false;

    for (let i = 0; i < lines.length; i++) {
      const line = lines[i];
      if (/^@@CODEBLOCK_\d+@@$/.test(line.trim())) {
        if (inList) { htmlParts.push("</ul>"); inList = false; }
        htmlParts.push(line.trim());
        continue;
      }
      if (/^###\s+(.+)/.test(line)) {
        if (inList) { htmlParts.push("</ul>"); inList = false; }
        htmlParts.push("<h4>" + formatInlineMd(line.replace(/^###\s+/, "")) + "</h4>");
      } else if (/^##\s+(.+)/.test(line)) {
        if (inList) { htmlParts.push("</ul>"); inList = false; }
        htmlParts.push("<h3>" + formatInlineMd(line.replace(/^##\s+/, "")) + "</h3>");
      } else if (/^#\s+(.+)/.test(line)) {
        if (inList) { htmlParts.push("</ul>"); inList = false; }
        htmlParts.push("<h2>" + formatInlineMd(line.replace(/^#\s+/, "")) + "</h2>");
      } else if (/^\s*[-*]\s+(.+)/.test(line)) {
        if (!inList) { htmlParts.push("<ul>"); inList = true; }
        htmlParts.push("<li>" + formatInlineMd(line.replace(/^\s*[-*]\s+/, "")) + "</li>");
      } else if (line.trim() === "") {
        if (inList) { htmlParts.push("</ul>"); inList = false; }
      } else {
        if (inList) { htmlParts.push("</ul>"); inList = false; }
        htmlParts.push("<p>" + formatInlineMd(line) + "</p>");
      }
    }
    if (inList) htmlParts.push("</ul>");

    let finalHtml = htmlParts.join("\n");
    for (let j = 0; j < codeBlocks.length; j++) {
      finalHtml = finalHtml.replace("@@CODEBLOCK_" + j + "@@", codeBlocks[j]);
    }
    return '<div class="md-render">' + finalHtml + "</div>";
  }

  function formatInlineMd(str) {
    return str
      .replace(/`([^`]+)`/g, "<code>$1</code>")
      .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
      .replace(/\*([^*]+)\*/g, "<em>$1</em>")
      .replace(
        /\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g,
        '<a href="$2" target="_blank" rel="noopener" style="color:var(--info);text-decoration:underline;">$1</a>'
      );
  }

  function formatTime(isoStr) {
    if (!isoStr) return "-";
    const d = new Date(isoStr);
    if (Number.isNaN(d.getTime())) return String(isoStr);
    return d.toLocaleString("zh-CN", { hour12: false });
  }

  function levelBadge(level) {
    const lvl = String(level || "info").toLowerCase();
    const text = LEVEL_HUMAN_LABELS[lvl] || lvl.toUpperCase();
    return '<span class="badge level-' + escapeHtml(lvl) + '">' + escapeHtml(text) + "</span>";
  }

  function showToast(message, type) {
    const kind = type || "info";
    const container = $("toast-container");
    if (!container) return;
    while (container.children.length >= 4) {
      container.removeChild(container.firstChild);
    }
    const iconHtml =
      ICONS && typeof ICONS.renderToastIcon === "function"
        ? ICONS.renderToastIcon(kind)
        : "";
    const el = document.createElement("div");
    el.className = "toast " + kind;
    el.innerHTML =
      '<div class="toast-body">' +
      iconHtml +
      "<span>" +
      escapeHtml(message) +
      "</span></div>" +
      '<button type="button" class="btn btn-sm btn-icon btn-ghost" aria-label="关闭提示" style="width:22px;height:22px;">' +
      SVGS.close +
      "</button>";
    el.querySelector("button").addEventListener("click", function () {
      el.remove();
    });
    container.appendChild(el);
    setTimeout(function () {
      if (el.parentNode) el.remove();
    }, 3800);
  }

  async function copyText(text, label) {
    try {
      if (navigator.clipboard && window.isSecureContext) {
        await navigator.clipboard.writeText(text);
      } else {
        const ta = document.createElement("textarea");
        ta.value = text;
        ta.style.position = "fixed";
        ta.style.opacity = "0";
        document.body.appendChild(ta);
        ta.select();
        document.execCommand("copy");
        document.body.removeChild(ta);
      }
      showToast((label || "内容") + " 已复制", "success");
    } catch (_) {
      showToast("复制失败，请手动选中复制", "error");
    }
  }

  function syncPasswordEyeButton(btn, inp) {
    if (!btn || !inp) return;
    const isHidden = inp.type === "password";
    btn.innerHTML = isHidden ? SVGS.eye : SVGS.eyeOff;
    btn.setAttribute("aria-label", isHidden ? "显示密钥" : "隐藏密钥");
    btn.title = isHidden ? "显示密钥" : "隐藏密钥";
  }

  function initPasswordEyeToggles(root) {
    const scope = root || document;
    scope.querySelectorAll(".pwd-eye-btn").forEach(function (btn) {
      if (btn.getAttribute("data-eye-bound") === "1") return;
      const targetId = btn.getAttribute("data-toggle-pwd");
      const inp =
        (targetId && $(targetId)) ||
        (btn.parentElement && btn.parentElement.querySelector("input"));
      if (!inp) return;
      btn.setAttribute("data-eye-bound", "1");
      syncPasswordEyeButton(btn, inp);
      btn.addEventListener("click", function () {
        inp.type = inp.type === "password" ? "text" : "password";
        syncPasswordEyeButton(btn, inp);
      });
    });
  }

  // -------------------------------------------------------------------------
  // Theme, Desktop Shell & Session Key
  // -------------------------------------------------------------------------
  function initTheme() {
    let saved = localStorage.getItem(STORAGE_KEY_THEME);
    if (!saved && window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches) {
      saved = "dark";
    }
    applyTheme(saved || "light");
    $("btn-theme-toggle").addEventListener("click", function () {
      const curr = document.documentElement.getAttribute("data-theme") || "light";
      applyTheme(curr === "dark" ? "light" : "dark");
    });
  }

  function applyTheme(theme) {
    const normalized = theme === "dark" ? "dark" : "light";
    document.documentElement.setAttribute("data-theme", normalized);
    localStorage.setItem(STORAGE_KEY_THEME, normalized);
    const btn = $("btn-theme-toggle");
    if (btn) btn.innerHTML = normalized === "dark" ? SVGS.sun : SVGS.moon;
    const metaTheme = $("meta-theme-color");
    if (metaTheme) {
      metaTheme.setAttribute("content", normalized === "dark" ? "#09090b" : "#f7f7f8");
    }
  }

  function initDesktopBridge() {
    if (window.omnipushDesktop) {
      const badge = $("electron-shell-badge");
      if (badge) {
        badge.style.display = "inline-flex";
      }
      document.addEventListener("click", function (ev) {
        const anchor = ev.target.closest("a[target='_blank']");
        if (anchor && anchor.href && /^https?:\/\//i.test(anchor.href)) {
          if (typeof window.omnipushDesktop.openExternal === "function") {
            ev.preventDefault();
            window.omnipushDesktop.openExternal(anchor.href);
          }
        }
      });
    }
  }

  function getSessionApiKey() {
    return (localStorage.getItem(STORAGE_KEY_API) || "").trim();
  }

  function setSessionApiKey(key) {
    const cleaned = (key || "").trim();
    if (cleaned) {
      localStorage.setItem(STORAGE_KEY_API, cleaned);
    } else {
      localStorage.removeItem(STORAGE_KEY_API);
    }
    updateAuthButtonUI();
    refreshQuickSampleUrl();
  }

  function updateAuthButtonUI() {
    const hasKey = Boolean(getSessionApiKey());
    const lbl = $("auth-session-label");
    const btn = $("btn-auth-session");
    if (lbl) lbl.textContent = hasKey ? "已填访问密码" : "本机免密码";
    if (btn) {
      btn.style.borderColor = hasKey ? "var(--brand-border)" : "";
    }
  }

  function openAuthSessionModal(reasonText) {
    const currentKey = getSessionApiKey();
    openModal(
      "输入访问密码",
      (reasonText
        ? '<div class="inline-banner warning" style="margin-bottom:14px;">' +
          escapeHtml(reasonText) +
          "</div>"
        : "") +
        '<div class="form-group">' +
        '<label class="form-label" for="modal-session-key">远程访问密码</label>' +
        '<div class="password-wrap">' +
        '<input type="password" class="input mono" id="modal-session-key" value="' +
        escapeHtml(currentKey) +
        '" placeholder="输入你在密码设置里设定的访问密码..." />' +
        '<button type="button" class="pwd-eye-btn" data-toggle-pwd="modal-session-key" aria-label="显示或隐藏密码"></button>' +
        "</div>" +
        '<span class="form-hint">如果你只是在自己电脑上用，一般不需要设密码；只有从外网访问设置了密码的服务时才需要填。</span>' +
        "</div>",
      '<button type="button" class="btn btn-danger" id="btn-clear-session-key">清空已存密码</button>' +
        '<div style="display:flex;gap:8px;">' +
        '<button type="button" class="btn" id="btn-cancel-session-key">取消</button>' +
        '<button type="button" class="btn btn-primary" id="btn-save-session-key">确定</button>' +
        "</div>"
    );

    $("btn-cancel-session-key").addEventListener("click", closeModal);
    $("btn-clear-session-key").addEventListener("click", function () {
      setSessionApiKey("");
      closeModal();
      connectSSE();
      refreshAllBootstrapData();
      showToast("已清空保存的密码", "info");
    });
    $("btn-save-session-key").addEventListener("click", function () {
      setSessionApiKey($("modal-session-key").value);
      state.authModalPrompted = false;
      closeModal();
      connectSSE();
      refreshAllBootstrapData();
      showToast("密码已保存，正在重新连接", "success");
    });
  }

  // -------------------------------------------------------------------------
  // API Fetch Client
  // -------------------------------------------------------------------------
  async function apiFetch(path, options) {
    const opts = Object.assign({ method: "GET" }, options || {});
    const headers = Object.assign({ Accept: "application/json" }, opts.headers || {});
    const apiKey = getSessionApiKey();
    if (apiKey) {
      headers["Authorization"] = "Bearer " + apiKey;
      headers["X-API-Key"] = apiKey;
    }
    if (opts.body !== undefined && typeof opts.body !== "string") {
      headers["Content-Type"] = "application/json";
      opts.body = JSON.stringify(opts.body);
    }
    opts.headers = headers;

    const resp = await fetch(path, opts);
    if (resp.status === 401) {
      if (!state.authModalPrompted) {
        state.authModalPrompted = true;
        openAuthSessionModal("当前服务开启了访问密码保护，请输入密码后再操作。");
      }
      throw new Error("需要访问密码 (401)");
    }

    const text = await resp.text();
    let data = null;
    if (text) {
      try {
        data = JSON.parse(text);
      } catch (_) {
        data = text;
      }
    }
    if (!resp.ok) {
      const detail =
        data && typeof data === "object" && data.detail
          ? typeof data.detail === "string"
            ? data.detail
            : JSON.stringify(data.detail)
          : "请求失败 (" + resp.status + ")";
      throw new Error(detail);
    }
    return data;
  }

  function stopWeChatQrPolling() {
    state.wechatQrActive = false;
    if (state.wechatQrPollTimer) {
      clearTimeout(state.wechatQrPollTimer);
      state.wechatQrPollTimer = null;
    }
  }

  function splitArgsSafe(raw) {
    const text = String(raw || "").trim();
    if (!text) return [];
    const tokens = [];
    let cur = "";
    let quote = null;
    for (let i = 0; i < text.length; i++) {
      const ch = text[i];
      if (quote) {
        if (ch === "\\" && i + 1 < text.length && text[i + 1] === quote) {
          cur += quote;
          i++;
        } else if (ch === quote) {
          quote = null;
        } else {
          cur += ch;
        }
      } else if (ch === '"' || ch === "'") {
        quote = ch;
      } else if (/\s/.test(ch)) {
        if (cur) {
          tokens.push(cur);
          cur = "";
        }
      } else {
        cur += ch;
      }
    }
    if (cur) tokens.push(cur);
    return tokens;
  }

  function parseIdList(raw) {
    return String(raw || "")
      .split(/[,，;\s]+/)
      .map(function (s) { return s.trim(); })
      .filter(Boolean);
  }

  function syncOptinBoxVisibility(checkboxId, bodyId) {
    const chk = $(checkboxId);
    const body = $(bodyId);
    if (chk && body) {
      body.style.display = chk.checked ? "" : "none";
    }
  }

  function generateAutoTopicSlug(title, fallbackSuffix) {
    const ascii = String(title || "")
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, "-")
      .replace(/^-+|-+$/g, "")
      .slice(0, 28);
    if (ascii.length >= 3) {
      return ascii;
    }
    return "topic-" + (fallbackSuffix || Math.random().toString(36).slice(2, 8));
  }

  function renderKvEditor(container, entriesObj, keyPlaceholder, valPlaceholder) {
    if (!container) return;
    const kPh = keyPlaceholder || "名称";
    const vPh = valPlaceholder || "内容";
    container.innerHTML =
      '<div class="kv-editor-list"></div>' +
      '<button type="button" class="btn btn-sm kv-add-btn" style="margin-top:6px;">+ 添加一行</button>';
    const listEl = container.querySelector(".kv-editor-list");
    const addBtn = container.querySelector(".kv-add-btn");

    function appendRow(k, v) {
      const row = document.createElement("div");
      row.className = "kv-editor-row";
      row.innerHTML =
        '<input type="text" class="input mono kv-key" placeholder="' +
        escapeHtml(kPh) +
        '" value="' +
        escapeHtml(k || "") +
        '" />' +
        '<input type="text" class="input mono kv-val" placeholder="' +
        escapeHtml(vPh) +
        '" value="' +
        escapeHtml(v !== undefined && v !== null ? String(v) : "") +
        '" />' +
        '<button type="button" class="btn btn-sm btn-icon btn-ghost kv-del" title="删除这一行" aria-label="删除这一行">' +
        SVGS.close +
        "</button>";
      row.querySelector(".kv-del").addEventListener("click", function () {
        row.remove();
      });
      listEl.appendChild(row);
    }

    const keys = entriesObj && typeof entriesObj === "object" ? Object.keys(entriesObj) : [];
    keys.forEach(function (k) {
      appendRow(k, entriesObj[k]);
    });

    addBtn.addEventListener("click", function () {
      appendRow("", "");
      const rows = listEl.querySelectorAll(".kv-editor-row");
      const last = rows[rows.length - 1];
      if (last) {
        const inp = last.querySelector(".kv-key");
        if (inp) inp.focus();
      }
    });
  }

  function collectKvEditor(container) {
    const out = {};
    if (!container) return out;
    container.querySelectorAll(".kv-editor-row").forEach(function (row) {
      const k = (row.querySelector(".kv-key").value || "").trim();
      const v = row.querySelector(".kv-val").value || "";
      if (k) {
        out[k] = v;
      }
    });
    return out;
  }

  // -------------------------------------------------------------------------
  // Pure-JS Local SVG QR Code Generator (ISO/IEC 18004, Versions 1-10, Byte Mode, EC-L)
  // Zero External CDN Dependencies!
  // -------------------------------------------------------------------------
  const QR_GF_EXP = new Uint8Array(512);
  const QR_GF_LOG = new Uint8Array(256);
  (function initQrGalois() {
    let x = 1;
    for (let i = 0; i < 255; i++) {
      QR_GF_EXP[i] = x;
      QR_GF_LOG[x] = i;
      x <<= 1;
      if (x & 0x100) x ^= 0x11d;
    }
    for (let i = 255; i < 512; i++) QR_GF_EXP[i] = QR_GF_EXP[i - 255];
  })();

  function qrGfMul(a, b) {
    return a === 0 || b === 0 ? 0 : QR_GF_EXP[QR_GF_LOG[a] + QR_GF_LOG[b]];
  }

  function qrRsCompute(dataBytes, ecLen) {
    let gen = [1];
    for (let i = 0; i < ecLen; i++) {
      const next = new Array(gen.length + 1).fill(0);
      const factor = QR_GF_EXP[i];
      for (let j = 0; j < gen.length; j++) {
        next[j] ^= gen[j];
        next[j + 1] ^= qrGfMul(gen[j], factor);
      }
      gen = next;
    }
    const rem = new Uint8Array(ecLen);
    for (let i = 0; i < dataBytes.length; i++) {
      const coef = dataBytes[i] ^ rem[0];
      for (let j = 0; j < ecLen - 1; j++) rem[j] = rem[j + 1];
      rem[ecLen - 1] = 0;
      if (coef !== 0) {
        for (let j = 0; j < ecLen; j++) rem[j] ^= qrGfMul(gen[j + 1], coef);
      }
    }
    return rem;
  }

  const QR_SPECS_L = [
    null,
    { ec: 7, blocks: [[1, 19]], align: [] },
    { ec: 10, blocks: [[1, 34]], align: [6, 18] },
    { ec: 15, blocks: [[1, 55]], align: [6, 22] },
    { ec: 20, blocks: [[1, 80]], align: [6, 26] },
    { ec: 26, blocks: [[1, 108]], align: [6, 30] },
    { ec: 18, blocks: [[2, 68]], align: [6, 34] },
    { ec: 20, blocks: [[2, 78]], align: [6, 22, 38] },
    { ec: 24, blocks: [[2, 97]], align: [6, 24, 42] },
    { ec: 30, blocks: [[2, 116]], align: [6, 26, 46] },
    { ec: 18, blocks: [[2, 68], [2, 69]], align: [6, 28, 50] },
  ];

  function generateQrSvg(text) {
    const str = String(text || "");
    const bytes =
      typeof TextEncoder !== "undefined"
        ? Array.from(new TextEncoder().encode(str))
        : Array.from(unescape(encodeURIComponent(str))).map(function (c) { return c.charCodeAt(0); });

    let ver = 0;
    let totalDataCw = 0;
    for (let v = 1; v <= 10; v++) {
      const sp = QR_SPECS_L[v];
      let cw = 0;
      for (let b = 0; b < sp.blocks.length; b++) cw += sp.blocks[b][0] * sp.blocks[b][1];
      const countBits = v < 10 ? 8 : 16;
      const cap = Math.floor((cw * 8 - 4 - countBits) / 8);
      if (bytes.length <= cap) {
        ver = v;
        totalDataCw = cw;
        break;
      }
    }
    if (!ver) return null;

    const spec = QR_SPECS_L[ver];
    const bits = [];
    function pushBits(val, len) {
      for (let i = len - 1; i >= 0; i--) bits.push((val >> i) & 1);
    }
    pushBits(0x4, 4); // Byte mode
    pushBits(bytes.length, ver < 10 ? 8 : 16);
    for (let i = 0; i < bytes.length; i++) pushBits(bytes[i], 8);
    const totalBits = totalDataCw * 8;
    const termLen = Math.min(4, totalBits - bits.length);
    for (let i = 0; i < termLen; i++) bits.push(0);
    while (bits.length % 8 !== 0) bits.push(0);
    const dataCw = [];
    for (let i = 0; i < bits.length; i += 8) {
      let b = 0;
      for (let k = 0; k < 8; k++) b = (b << 1) | bits[i + k];
      dataCw.push(b);
    }
    let padToggle = 0;
    while (dataCw.length < totalDataCw) {
      dataCw.push(padToggle++ % 2 === 0 ? 0xec : 0x11);
    }

    // Split into blocks & compute RS EC codewords
    const dataBlocks = [];
    const ecBlocks = [];
    let offset = 0;
    for (let g = 0; g < spec.blocks.length; g++) {
      const count = spec.blocks[g][0];
      const dLen = spec.blocks[g][1];
      for (let c = 0; c < count; c++) {
        const blk = dataCw.slice(offset, offset + dLen);
        offset += dLen;
        dataBlocks.push(blk);
        ecBlocks.push(qrRsCompute(blk, spec.ec));
      }
    }

    const interleaved = [];
    const maxDataLen = Math.max.apply(null, dataBlocks.map(function (b) { return b.length; }));
    for (let i = 0; i < maxDataLen; i++) {
      for (let b = 0; b < dataBlocks.length; b++) {
        if (i < dataBlocks[b].length) interleaved.push(dataBlocks[b][i]);
      }
    }
    for (let i = 0; i < spec.ec; i++) {
      for (let b = 0; b < ecBlocks.length; b++) interleaved.push(ecBlocks[b][i]);
    }

    const streamBits = [];
    for (let i = 0; i < interleaved.length; i++) {
      for (let k = 7; k >= 0; k--) streamBits.push((interleaved[i] >> k) & 1);
    }

    const size = 17 + 4 * ver;
    const mod = Array.from({ length: size }, function () { return new Uint8Array(size); });
    const isFunc = Array.from({ length: size }, function () { return new Uint8Array(size); });

    function setFunc(r, c, v) {
      if (r >= 0 && r < size && c >= 0 && c < size) {
        mod[r][c] = v ? 1 : 0;
        isFunc[r][c] = 1;
      }
    }

    function drawFinder(r0, c0) {
      for (let dr = -1; dr <= 7; dr++) {
        for (let dc = -1; dc <= 7; dc++) {
          const r = r0 + dr;
          const c = c0 + dc;
          if (r < 0 || r >= size || c < 0 || c >= size) continue;
          const inOuter = dr >= 0 && dr <= 6 && dc >= 0 && dc <= 6;
          const isDark =
            inOuter &&
            (dr === 0 || dr === 6 || dc === 0 || dc === 6 || (dr >= 2 && dr <= 4 && dc >= 2 && dc <= 4));
          setFunc(r, c, isDark ? 1 : 0);
        }
      }
    }

    drawFinder(0, 0);
    drawFinder(0, size - 7);
    drawFinder(size - 7, 0);

    // Alignment patterns
    for (let i = 0; i < spec.align.length; i++) {
      for (let j = 0; j < spec.align.length; j++) {
        const ar = spec.align[i];
        const ac = spec.align[j];
        if (isFunc[ar][ac]) continue;
        for (let dr = -2; dr <= 2; dr++) {
          for (let dc = -2; dc <= 2; dc++) {
            const dark = Math.max(Math.abs(dr), Math.abs(dc)) !== 1;
            setFunc(ar + dr, ac + dc, dark ? 1 : 0);
          }
        }
      }
    }

    // Timing patterns
    for (let i = 8; i < size - 8; i++) {
      if (!isFunc[6][i]) setFunc(6, i, i % 2 === 0 ? 1 : 0);
      if (!isFunc[i][6]) setFunc(i, 6, i % 2 === 0 ? 1 : 0);
    }

    // Dark module
    setFunc(4 * ver + 9, 8, 1);

    // Reserve format & version areas
    for (let i = 0; i <= 8; i++) {
      if (i !== 6) {
        isFunc[8][i] = 1;
        isFunc[i][8] = 1;
      }
    }
    for (let i = 0; i < 8; i++) {
      isFunc[8][size - 1 - i] = 1;
      if (i < 7) isFunc[size - 1 - i][8] = 1;
    }
    if (ver >= 7) {
      for (let i = 0; i < 6; i++) {
        for (let j = 0; j < 3; j++) {
          isFunc[i][size - 11 + j] = 1;
          isFunc[size - 11 + j][i] = 1;
        }
      }
    }

    // Write data bits in zig-zag order
    let bitIdx = 0;
    let upward = true;
    for (let col = size - 1; col >= 1; col -= 2) {
      if (col === 6) col = 5;
      for (let step = 0; step < size; step++) {
        const r = upward ? size - 1 - step : step;
        for (let dx = 0; dx < 2; dx++) {
          const c = col - dx;
          if (!isFunc[r][c]) {
            mod[r][c] = bitIdx < streamBits.length ? streamBits[bitIdx++] : 0;
          }
        }
      }
      upward = !upward;
    }

    function computeFormatBits(mask) {
      const data = (1 << 3) | mask; // EC Level L = 01
      let rem = data << 10;
      for (let i = 14; i >= 10; i--) {
        if ((rem >> i) & 1) rem ^= 0x537 << (i - 10);
      }
      return ((data << 10) | rem) ^ 0x5412;
    }

    function computeVersionBits(v) {
      let rem = v << 12;
      for (let i = 17; i >= 12; i--) {
        if ((rem >> i) & 1) rem ^= 0x1f25 << (i - 12);
      }
      return (v << 12) | rem;
    }

    function maskBit(mask, r, c) {
      switch (mask) {
        case 0: return (r + c) % 2 === 0;
        case 1: return r % 2 === 0;
        case 2: return c % 3 === 0;
        case 3: return (r + c) % 3 === 0;
        case 4: return (Math.floor(r / 2) + Math.floor(c / 3)) % 2 === 0;
        case 5: return ((r * c) % 2) + ((r * c) % 3) === 0;
        case 6: return (((r * c) % 2) + ((r * c) % 3)) % 2 === 0;
        default: return (((r + c) % 2) + ((r * c) % 3)) % 2 === 0;
      }
    }

    function applyFormatAndVersion(grid, mask) {
      const fmt = computeFormatBits(mask);
      const c1 = [
        [8, 0], [8, 1], [8, 2], [8, 3], [8, 4], [8, 5], [8, 7], [8, 8],
        [7, 8], [5, 8], [4, 8], [3, 8], [2, 8], [1, 8], [0, 8],
      ];
      for (let i = 0; i < 15; i++) {
        const bit = (fmt >> (14 - i)) & 1;
        grid[c1[i][0]][c1[i][1]] = bit;
        if (i < 7) grid[size - 1 - i][8] = bit;
        else grid[8][size - 15 + i] = bit;
      }
      if (ver >= 7) {
        const vb = computeVersionBits(ver);
        for (let i = 0; i < 18; i++) {
          const bit = (vb >> i) & 1;
          const a = Math.floor(i / 3);
          const b = size - 11 + (i % 3);
          grid[a][b] = bit;
          grid[b][a] = bit;
        }
      }
    }

    function calcPenalty(grid) {
      let score = 0;
      for (let r = 0; r < size; r++) {
        let run = 1;
        for (let c = 1; c < size; c++) {
          if (grid[r][c] === grid[r][c - 1]) run++;
          else { if (run >= 5) score += 3 + (run - 5); run = 1; }
        }
        if (run >= 5) score += 3 + (run - 5);
      }
      for (let c = 0; c < size; c++) {
        let run = 1;
        for (let r = 1; r < size; r++) {
          if (grid[r][c] === grid[r - 1][c]) run++;
          else { if (run >= 5) score += 3 + (run - 5); run = 1; }
        }
        if (run >= 5) score += 3 + (run - 5);
      }
      let dark = 0;
      for (let r = 0; r < size; r++) {
        for (let c = 0; c < size; c++) {
          if (grid[r][c]) dark++;
          if (
            r + 1 < size &&
            c + 1 < size &&
            grid[r][c] === grid[r][c + 1] &&
            grid[r][c] === grid[r + 1][c] &&
            grid[r][c] === grid[r + 1][c + 1]
          ) {
            score += 3;
          }
        }
      }
      const pct = Math.abs((dark * 100) / (size * size) - 50);
      score += Math.floor(pct / 5) * 10;
      return score;
    }

    let bestGrid = null;
    let bestScore = Infinity;
    for (let m = 0; m < 8; m++) {
      const candidate = mod.map(function (row, r) {
        const out = new Uint8Array(size);
        for (let c = 0; c < size; c++) {
          out[c] = !isFunc[r][c] && maskBit(m, r, c) ? row[c] ^ 1 : row[c];
        }
        return out;
      });
      applyFormatAndVersion(candidate, m);
      const sc = calcPenalty(candidate);
      if (sc < bestScore) {
        bestScore = sc;
        bestGrid = candidate;
      }
    }

    const qz = 4;
    const full = size + qz * 2;
    const parts = [];
    for (let r = 0; r < size; r++) {
      for (let c = 0; c < size; c++) {
        if (bestGrid[r][c]) {
          parts.push("M" + (c + qz) + "," + (r + qz) + "h1v1h-1z");
        }
      }
    }
    return (
      '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ' +
      full +
      " " +
      full +
      '" shape-rendering="crispEdges">' +
      '<rect width="100%" height="100%" fill="#ffffff"/>' +
      '<path fill="#000000" d="' +
      parts.join("") +
      '"/></svg>'
    );
  }

  // -------------------------------------------------------------------------
  // Modal, Drawer & Command Palette
  // -------------------------------------------------------------------------
  function openModal(title, bodyHtml, footerHtml) {
    $("modal-title").textContent = title;
    $("modal-body").innerHTML = bodyHtml;
    $("modal-footer").innerHTML = footerHtml || "";
    $("modal-backdrop").classList.add("open");
    initPasswordEyeToggles($("modal-body"));
  }

  function closeModal() {
    stopWeChatQrPolling();
    $("modal-backdrop").classList.remove("open");
  }

  let _confirmResolver = null;

  function confirmAction(opts) {
    const o = typeof opts === "string" ? { message: opts } : opts || {};
    const bd = $("confirm-backdrop");
    if (!bd) return Promise.resolve(false);
    if (_confirmResolver) {
      const prev = _confirmResolver;
      _confirmResolver = null;
      prev(false);
    }
    const isDanger = o.danger !== false;
    const titleEl = $("confirm-title");
    const msgEl = $("confirm-message");
    const iconEl = $("confirm-icon");
    const okBtn = $("btn-confirm-ok");
    const cancelBtn = $("btn-confirm-cancel");
    if (titleEl) titleEl.textContent = o.title || (isDanger ? "确认删除" : "确认操作");
    if (msgEl) msgEl.textContent = o.message || "确定要执行此操作吗？";
    if (iconEl) {
      iconEl.className = "confirm-icon " + (isDanger ? "tone-danger" : "tone-warning");
      iconEl.innerHTML = SVGS.alertTriangle;
    }
    if (okBtn) {
      okBtn.textContent = o.confirmText || (isDanger ? "确认删除" : "确定");
      okBtn.className = isDanger ? "btn btn-danger-solid" : "btn btn-primary";
    }
    if (cancelBtn) {
      cancelBtn.textContent = o.cancelText || "取消";
    }
    bd.classList.add("open");
    setTimeout(function () {
      if (okBtn) okBtn.focus();
    }, 20);
    return new Promise(function (resolve) {
      _confirmResolver = resolve;
    });
  }

  function closeConfirmModal(accepted) {
    const bd = $("confirm-backdrop");
    if (bd) bd.classList.remove("open");
    if (_confirmResolver) {
      const fn = _confirmResolver;
      _confirmResolver = null;
      fn(Boolean(accepted));
    }
  }

  function openMobileSidebar() {
    const sidebar = document.querySelector(".sidebar");
    const bd = $("sidebar-backdrop");
    if (sidebar) sidebar.classList.add("mobile-open");
    if (bd) bd.classList.add("open");
  }

  function closeMobileSidebar() {
    const sidebar = document.querySelector(".sidebar");
    const bd = $("sidebar-backdrop");
    if (sidebar) sidebar.classList.remove("mobile-open");
    if (bd) bd.classList.remove("open");
  }

  function openDrawer(title, bodyHtml) {
    $("drawer-title").textContent = title;
    $("drawer-body").innerHTML = bodyHtml;
    $("drawer-backdrop").classList.add("open");
  }

  function closeDrawer() {
    $("drawer-backdrop").classList.remove("open");
  }

  function getCommandPaletteItems() {
    return [
      { label: "去首页与快速上手", hint: "日常收发", run: function () { switchView("dashboard"); } },
      { label: "管理接收方式（22 种渠道：飞书 / Bark / 个人微信 / 语音短信等）", hint: "日常收发", run: function () { switchView("channels"); } },
      { label: "发消息（支持附带图片或文件）、接入代码与老项目兼容", hint: "日常收发", run: function () { switchView("playground"); } },
      { label: "没公网 IP？云端永久收件网址、闲置邮箱转微信与手机流量看图", hint: "免公网", run: function () { switchView("playground"); switchPlaygroundSubView("noip"); } },
      { label: "睡觉免打扰、防重复刷屏、群发分组与多人订阅频道", hint: "日常收发", run: function () { switchView("routing"); } },
      { label: "邮箱发信中继（一个邮箱分成多套独立密码给不同软件用）", hint: "日常收发", run: function () { switchView("smtp-relay"); } },
      { label: "添加发件邮箱（邮箱发信中继出口）", hint: "发信中继", run: function () {
        switchView("smtp-relay");
        switchSmtpRelayTab("upstreams");
        openSmtpUpstreamModal(null);
      } },
      { label: "生成软件发信密码（给 NAS / 博客 / 脚本分配独立密码）", hint: "发信中继", run: function () {
        switchView("smtp-relay");
        switchSmtpRelayTab("accounts");
        Promise.all([loadRoutingAndSettings(), loadSmtpRelayUpstreams()])
          .catch(function () {})
          .finally(function () { openSmtpAccountModal(null); });
      } },
      { label: "自动盯梢任务（网页变化 / 数据接口 / 显卡空闲 / 文件夹新图 / 软件报错）", hint: "自动盯梢", run: function () { switchView("watchdog"); switchWatchdogTab("active"); } },
      { label: "防失联看门狗（定时任务超时没报到自动报警）", hint: "自动盯梢", run: function () { switchView("watchdog"); switchWatchdogTab("passive"); } },
      { label: "在微信 / 飞书 / 钉钉 / 企业微信 / QQ / Telegram 回消息控机", hint: "手机互动", run: function () { switchView("bridges"); } },
      { label: "AI 看报错与出问题时允许执行的修复命令", hint: "AI 助手", run: function () { switchView("agent"); } },
      { label: "连接编程 AI、手机审批与 AI 安全锁", hint: "AI 助手", run: function () { switchView("mcp"); } },
      { label: "历史发送记录、软件独立通行密码与换机备份", hint: "记录与安全", run: function () { switchView("history"); } },
      { label: "快捷操作：一键打开个人微信扫码绑定", hint: "免公网", run: function () { switchView("bridges"); switchBridgeTab("wechat_clawbot"); openWeChatQrBindModal(); } },
      { label: "快捷操作：一键开启本机右下角弹窗", hint: "免填账号", run: function () { quickEnableDesktopToast(); } },
      { label: "快捷操作：添加新的接收方式", hint: "常用动作", run: function () { switchView("channels"); openChannelModal(null, null); } },
      { label: "快捷操作：切换深色 / 浅色界面", hint: "外观", run: function () {
        const curr = document.documentElement.getAttribute("data-theme") || "light";
        applyTheme(curr === "dark" ? "light" : "dark");
      } },
    ];
  }

  function openCmdk() {
    const bd = $("cmdk-backdrop");
    const inp = $("cmdk-input");
    if (!bd || !inp) return;
    bd.classList.add("open");
    inp.value = "";
    state.cmdkIndex = 0;
    renderCmdkList("");
    setTimeout(function () { inp.focus(); }, 20);
  }

  function closeCmdk() {
    const bd = $("cmdk-backdrop");
    if (bd) bd.classList.remove("open");
  }

  function renderCmdkList(query) {
    const listEl = $("cmdk-list");
    if (!listEl) return;
    const kw = String(query || "").trim().toLowerCase();
    const all = getCommandPaletteItems();
    state.cmdkFiltered = kw
      ? all.filter(function (it) { return (it.label + " " + it.hint).toLowerCase().includes(kw); })
      : all;
    if (state.cmdkIndex >= state.cmdkFiltered.length) state.cmdkIndex = 0;

    if (!state.cmdkFiltered.length) {
      listEl.innerHTML = '<div class="empty-state" style="padding:18px;">没有找到匹配的功能</div>';
      return;
    }

    listEl.innerHTML = state.cmdkFiltered
      .map(function (it, idx) {
        return (
          '<button type="button" class="cmdk-item ' +
          (idx === state.cmdkIndex ? "selected" : "") +
          '" data-cmdidx="' +
          idx +
          '">' +
          '<span class="cmdk-item-left">' +
          SVGS.arrowRight +
          "<span>" +
          escapeHtml(it.label) +
          "</span></span>" +
          '<span class="kbd-hint">' +
          escapeHtml(it.hint) +
          "</span></button>"
        );
      })
      .join("");

    listEl.querySelectorAll(".cmdk-item").forEach(function (btn) {
      btn.addEventListener("click", function () {
        const idx = Number(btn.getAttribute("data-cmdidx"));
        const item = state.cmdkFiltered[idx];
        closeCmdk();
        if (item) item.run();
      });
    });
  }

  // -------------------------------------------------------------------------
  // Navigation & Health
  // -------------------------------------------------------------------------
  function switchView(viewName) {
    if (!VIEW_META[viewName]) return;
    state.activeView = viewName;

    document.querySelectorAll("#sidebar-nav .nav-item").forEach(function (btn) {
      btn.classList.toggle("active", btn.getAttribute("data-view") === viewName);
    });
    document.querySelectorAll(".view-pane").forEach(function (pane) {
      pane.classList.toggle("active", pane.id === "view-" + viewName);
    });

    $("topbar-title").textContent = VIEW_META[viewName].title;
    $("topbar-subtitle").textContent = VIEW_META[viewName].subtitle;

    closeMobileSidebar();
    refreshActiveViewData(viewName);
  }

  function switchPlaygroundSubView(subName) {
    state.pgSubView = subName;
    document.querySelectorAll("#playground-subtabs .subview-btn").forEach(function (b) {
      b.classList.toggle("active", b.getAttribute("data-pgview") === subName);
    });
    $("pg-pane-compose").style.display = subName === "compose" ? "block" : "none";
    $("pg-pane-code").style.display = subName === "code" ? "block" : "none";
    $("pg-pane-compat").style.display = subName === "compat" ? "flex" : "none";
    if ($("pg-pane-noip")) {
      $("pg-pane-noip").style.display = subName === "noip" ? "flex" : "none";
    }
    if (subName === "noip") {
      loadInboxesWorkspace(false);
    } else if (subName === "compose") {
      renderPlaygroundMediaRelayHint();
    }
  }

  function switchRoutingTab(tabName) {
    const valid = ["dnd", "groups", "topics"];
    const target = valid.indexOf(tabName) !== -1 ? tabName : "dnd";
    state.routingSubTab = target;
    document.querySelectorAll("#routing-subtabs [data-rtab]").forEach(function (btn) {
      btn.classList.toggle("active", btn.getAttribute("data-rtab") === target);
    });
    valid.forEach(function (k) {
      const pane = $("rt-pane-" + k);
      if (pane) pane.style.display = k === target ? "" : "none";
    });
  }

  function switchSmtpRelayTab(tabName) {
    const valid = ["accounts", "upstreams", "logs"];
    const target = valid.indexOf(tabName) !== -1 ? tabName : "accounts";
    state.smtpRelaySubTab = target;
    document.querySelectorAll("#smtp-relay-subtabs [data-srtab]").forEach(function (btn) {
      btn.classList.toggle("active", btn.getAttribute("data-srtab") === target);
    });
    valid.forEach(function (k) {
      const pane = $("sr-pane-" + k);
      if (pane) pane.style.display = k === target ? "" : "none";
    });
    if (target === "logs") {
      loadSmtpRelayLogs();
    }
  }

  function switchHistoryTab(tabName) {
    const valid = ["records", "security"];
    const target = valid.indexOf(tabName) !== -1 ? tabName : "records";
    state.historySubTab = target;
    document.querySelectorAll("#history-subtabs [data-htab]").forEach(function (btn) {
      btn.classList.toggle("active", btn.getAttribute("data-htab") === target);
    });
    valid.forEach(function (k) {
      const pane = $("hist-pane-" + k);
      if (pane) pane.style.display = k === target ? "" : "none";
    });
  }

  function switchBridgeTab(bridgeKey) {
    const valid = [
      "wechat_clawbot",
      "feishu_ws",
      "dingtalk_stream",
      "wecom_aibot",
      "onebot_ws",
      "telegram",
      "tunnel",
    ];
    const target = valid.indexOf(bridgeKey) !== -1 ? bridgeKey : "wechat_clawbot";
    state.activeBridgeTab = target;
    document.querySelectorAll("#bridge-picker-tabs [data-brtab]").forEach(function (btn) {
      btn.classList.toggle("active", btn.getAttribute("data-brtab") === target);
    });
    document.querySelectorAll("#bridge-panels-wrap [data-brpanel]").forEach(function (panel) {
      panel.style.display = panel.getAttribute("data-brpanel") === target ? "" : "none";
    });
  }

  async function checkGatewayHealth() {
    try {
      const res = await fetch("/api/v1/health");
      if (!res.ok) throw new Error("HTTP " + res.status);
      const data = await res.json();
      $("gateway-status-dot").className = "status-dot online";
      $("gateway-status-text").textContent = "服务运行中";
      $("sidebar-version").textContent = "v" + (data.version || "2.0");
    } catch (_) {
      $("gateway-status-dot").className = "status-dot offline";
      $("gateway-status-text").textContent = "服务未连接";
    }
  }

  // -------------------------------------------------------------------------
  // Real-time SSE Stream
  // -------------------------------------------------------------------------
  function connectSSE() {
    if (state.sseSource) {
      state.sseSource.close();
      state.sseSource = null;
    }
    if (state.sseReconnectTimer) {
      clearTimeout(state.sseReconnectTimer);
      state.sseReconnectTimer = null;
    }

    const apiKey = getSessionApiKey();
    let sseUrl = "/api/v1/events?heartbeat_seconds=20";
    if (apiKey) sseUrl += "&api_key=" + encodeURIComponent(apiKey);

    const es = new EventSource(sseUrl);
    state.sseSource = es;

    es.onopen = function () {
      setSSEIndicator("online", "实时同步中");
    };
    es.onerror = function () {
      setSSEIndicator("reconnecting", "重连中");
      es.close();
      state.sseSource = null;
      state.sseReconnectTimer = setTimeout(connectSSE, 3500);
    };

    [
      "message.dispatched",
      "message.deduplicated",
      "message.dnd_queued",
      "message.filtered",
      "message.storm_buffered",
      "watchdog.overdue",
      "watchdog.recovered",
      "watcher.triggered",
      "escalation.created",
      "escalation.acked",
      "escalation.escalated",
      "runbook.executed",
      "approval.created",
      "approval.decided",
      "agent.completed",
      "agent.failed",
      "smtp_relay.sent",
      "smtp_relay.failed",
      "smtp_relay.rejected",
    ].forEach(function (evName) {
      es.addEventListener(evName, function (ev) {
        try {
          handleLiveSSEEvent(evName, JSON.parse(ev.data));
        } catch (_) {}
      });
    });
  }

  function setSSEIndicator(mode, text) {
    const dot = $("sse-status-dot");
    const lbl = $("sse-status-text");
    if (dot) dot.className = "status-dot " + mode;
    if (lbl) lbl.textContent = text;
  }

  function handleLiveSSEEvent(evName, payload) {
    appendSSECard(evName, payload, true);
    loadDashboardStats();
    if (evName.startsWith("approval.") && state.activeView === "mcp") loadApprovals();
    if (evName.startsWith("watchdog.") && state.activeView === "watchdog") loadWatchdogs();
    if (evName.startsWith("watcher.") && state.activeView === "watchdog") loadWatchers();
    if (evName.startsWith("escalation.") && state.activeView === "routing") loadEscalations();
    if ((evName.startsWith("agent.") || evName.startsWith("runbook.")) && state.activeView === "agent") {
      loadAgentLogs();
    }
    if (evName.startsWith("message.") && state.activeView === "history") loadHistory();
    if (evName.startsWith("smtp_relay.")) {
      loadSmtpRelayStatus().catch(function () {});
      if (state.activeView === "smtp-relay") {
        loadSmtpRelayAccounts().catch(function () {});
        loadSmtpRelayUpstreams().catch(function () {});
        if (state.smtpRelaySubTab === "logs") loadSmtpRelayLogs().catch(function () {});
      }
    }
  }

  function appendSSECard(evName, payload, prepend) {
    if (state.ssePaused && prepend) return;
    const box = $("sse-event-list");
    if (!box) return;
    const empty = box.querySelector(".empty-state");
    if (empty) empty.remove();

    let badgeHtml = '<span class="badge">系统通知</span>';
    let title = "";
    let summaryHtml = "";
    let msgId = null;
    const ts = payload.timestamp || payload.created_at || new Date().toISOString();

    if (evName === "message.dispatched") {
      const msg = payload.message || {};
      const rep = payload.report || {};
      msgId = rep.message_id || msg.id;
      badgeHtml = levelBadge(msg.level || "info");
      title = msg.title || rep.title || "新消息";
      const okCount = Object.values(rep.results || {}).filter(function (r) { return r.success; }).length;
      const totalCh = Object.keys(rep.results || {}).length;
      const statusText = rep.overall_success
        ? "已成功发出"
        : totalCh === 0
        ? "还没添加接收方式（请先做上方第 1 步）"
        : "发送失败，点此查看原因";
      summaryHtml = "成功发往 " + okCount + "/" + totalCh + " 个接收方式 · " + escapeHtml(statusText);
    } else if (evName === "message.deduplicated") {
      const msg2 = payload.message || {};
      const rep2 = payload.report || {};
      msgId = rep2.message_id || msg2.id;
      badgeHtml = '<span class="badge level-warning">防重复拦下</span>';
      title = msg2.title || "重复消息";
      summaryHtml = "短时间内重复发了第 " + Number(rep2.dedup_count || 2) + " 次，已帮你自动静音";
    } else if (evName === "message.storm_buffered") {
      const msgS = payload.message || {};
      msgId = (payload.report || {}).message_id || msgS.id;
      badgeHtml = '<span class="badge level-warning">合并消息暂存</span>';
      title = msgS.title || "多条消息已合并暂存";
      summaryHtml = "短时间内消息较多，已先收起来准备合并成一条发给你";
    } else if (evName === "message.dnd_queued") {
      const msg3 = payload.message || {};
      msgId = (payload.report || {}).message_id || msg3.id;
      badgeHtml = '<span class="badge level-info">免打扰暂存</span>';
      title = msg3.title || "暂存消息";
      summaryHtml = "当前处于免打扰时段，已帮你先存起来";
    } else if (evName === "message.filtered") {
      const msgF = payload.message || {};
      msgId = (payload.report || {}).message_id || msgF.id;
      badgeHtml = '<span class="badge">规则静默拦截</span>';
      title = msgF.title || "已屏蔽消息";
      summaryHtml = "命中你的关键词屏蔽规则，已静默丢弃不打扰你";
    } else if (evName === "watchdog.overdue") {
      const wd = payload.watchdog || {};
      badgeHtml = '<span class="badge level-critical">看门狗报警</span>';
      title = "任务超时失联：" + (wd.name || "");
      summaryHtml = "超过设定时间没收到报到信号，已主动发出紧急提醒";
    } else if (evName === "watchdog.recovered") {
      const wd2 = payload.watchdog || {};
      badgeHtml = '<span class="badge level-success">看门狗恢复</span>';
      title = "重新恢复正常：" + (wd2.name || "");
      summaryHtml = "已重新收到心跳报到信号";
    } else if (evName === "watcher.triggered") {
      const wt = payload.watcher || {};
      badgeHtml = '<span class="badge level-info">自动盯梢触发</span>';
      title = "盯梢任务命中：" + (wt.name || payload.name || "");
      summaryHtml = escapeHtml(String(payload.excerpt || wt.last_excerpt || "已发送自动盯梢提醒").slice(0, 110));
    } else if (evName === "escalation.created") {
      badgeHtml = '<span class="badge level-warning">等待点“收到”</span>';
      title = payload.title || "重要通知等待确认";
      summaryHtml = "超时未点“收到”将自动换备用方式再催你";
    } else if (evName === "escalation.acked") {
      badgeHtml = '<span class="badge level-success">已点“收到”</span>';
      title = payload.title || "重要通知已确认";
      summaryHtml = "倒计时已停止，不再继续催促提醒";
    } else if (evName === "escalation.escalated") {
      badgeHtml = '<span class="badge level-critical">超时换备用方式再催</span>';
      title = payload.title || "超时未点“收到”再次提醒";
      summaryHtml = "已自动改用备用方式再次通知你";
    } else if (evName === "runbook.executed") {
      badgeHtml = '<span class="badge ' + (payload.success ? "level-success" : "level-error") + '">已执行自动修复</span>';
      title = payload.runbook_name || payload.runbook_id || "预设修复命令";
      summaryHtml = payload.success ? "预设修复命令执行成功" : "执行失败：" + escapeHtml(payload.error || "");
    } else if (evName === "approval.created") {
      const apr = payload.approval || {};
      badgeHtml = '<span class="badge status-pending">等你点确认</span>';
      title = apr.title || "远程审批请求";
      summaryHtml = "来自 " + escapeHtml(apr.requester || "AI") + "，请在手机推送链接或审批页点同意/拒绝";
    } else if (evName === "approval.decided") {
      const apr2 = payload.approval || {};
      badgeHtml = '<span class="badge status-' + escapeHtml(apr2.status || "approved") + '">已拍板确认</span>';
      title = apr2.title || "审批完成";
      summaryHtml = "你的决定：" + escapeHtml(apr2.decision || apr2.status) + (apr2.comment ? "（备注：" + escapeHtml(apr2.comment) + "）" : "");
    } else if (evName === "agent.completed") {
      msgId = payload.message_id;
      badgeHtml = '<span class="badge level-success">AI 看完报错了</span>';
      title = "报错原因分析已完成";
      summaryHtml = escapeHtml(String(payload.diagnosis || "").slice(0, 100));
    } else if (evName === "agent.failed") {
      msgId = payload.message_id;
      badgeHtml = '<span class="badge level-error">AI 分析没跑通</span>';
      title = "AI 报错分析出错";
      summaryHtml = escapeHtml(payload.error || "请检查密钥设置");
    } else if (evName === "smtp_relay.sent") {
      badgeHtml = '<span class="badge level-success">中继发信成功</span>';
      title = payload.subject || "发信中继已发出邮件";
      summaryHtml =
        "来源：" +
        escapeHtml(payload.account_name || payload.username || "独立密码") +
        (payload.upstream_name ? " · 出口：" + escapeHtml(payload.upstream_name) : "");
    } else if (evName === "smtp_relay.rejected") {
      badgeHtml = '<span class="badge level-warning">中继发信已拦截</span>';
      title = payload.subject || "发信中继拦截了一封邮件";
      summaryHtml = escapeHtml(payload.error_message || payload.reason || "触发了防滥用或权限规则");
    } else if (evName === "smtp_relay.failed") {
      badgeHtml = '<span class="badge level-error">中继发信失败</span>';
      title = payload.subject || "发信中继发送失败";
      summaryHtml = escapeHtml(payload.error_message || payload.error || "请检查发件邮箱出口设置");
    }

    const row = document.createElement("div");
    row.className = "event-item";
    if (msgId) {
      row.style.cursor = "pointer";
      row.title = "点击查看详情";
      row.addEventListener("click", function () {
        openHistoryDetailDrawer(msgId);
      });
    }
    row.innerHTML =
      '<div class="event-main">' +
      '<div class="event-title-row">' +
      badgeHtml +
      '<span class="event-title">' +
      escapeHtml(cleanTitle(title)) +
      "</span></div>" +
      '<div class="event-summary">' +
      summaryHtml +
      "</div></div>" +
      '<div class="event-time">' +
      escapeHtml(formatTime(ts)) +
      "</div>";

    if (prepend && box.firstChild) {
      box.insertBefore(row, box.firstChild);
    } else {
      box.appendChild(row);
    }
    while (box.children.length > 60) {
      box.removeChild(box.lastChild);
    }
  }

  // -------------------------------------------------------------------------
  // 1. Home & 3-Step Onboarding
  // -------------------------------------------------------------------------
  function refreshQuickSampleUrl() {
    const inp = $("quick-sample-url");
    if (!inp) return;
    const key = getSessionApiKey();
    inp.value =
      window.location.origin +
      "/push/任务完成/数据已经保存好了" +
      (key ? "?token=" + encodeURIComponent(key) : "");
  }

  function syncOnboardingState(stats) {
    const card = $("onboarding-card");
    if (!card) return;
    const hiddenByUser = localStorage.getItem(STORAGE_KEY_HIDE_GUIDE) === "1";
    card.style.display = hiddenByUser ? "none" : "block";

    const hasChannel = Number(stats.channels_enabled || 0) > 0;
    const hasPush = Number(stats.total_pushes || 0) > 0;

    const s1 = $("onboard-step-1");
    const b1 = $("step1-badge");
    if (s1 && b1) {
      s1.classList.toggle("done", hasChannel);
      b1.textContent = hasChannel
        ? "第 1 步 · 已开启 " + stats.channels_enabled + " 个"
        : "第 1 步 · 待完成";
    }

    const s2 = $("onboard-step-2");
    const b2 = $("step2-badge");
    if (s2 && b2) {
      s2.classList.toggle("done", hasPush);
      b2.textContent = hasPush ? "第 2 步 · 已跑通" : "第 2 步";
    }
  }

  async function quickEnableDesktopToast() {
    try {
      const existing = state.channels.find(function (c) {
        return c.channel_type === "desktop_toast";
      });
      if (existing) {
        if (!existing.enabled) {
          await apiFetch("/api/v1/channels/" + encodeURIComponent(existing.id), {
            method: "PUT",
            body: { enabled: true },
          });
        }
        showToast("电脑右下角弹窗已开启！现在直接点右边「发给我试试」吧", "success");
      } else {
        await apiFetch("/api/v1/channels", {
          method: "POST",
          body: {
            channel_type: "desktop_toast",
            name: "本机右下角弹窗",
            enabled: true,
            max_retries: 0,
            config: {},
          },
        });
        showToast("已为你开启本机右下角弹窗！现在点第 2 步「发给我试试」即可看到效果", "success");
      }
      await loadChannelsAndSpecs();
      await loadDashboardStats();
    } catch (err) {
      showToast("开启失败: " + err.message, "error");
    }
  }

  async function loadDashboardStats() {
    try {
      const stats = await apiFetch("/api/v1/stats");
      $("stat-total-pushes").textContent = stats.total_pushes;
      $("stat-success-pushes").textContent = stats.success_pushes;
      $("stat-failed-pushes").textContent = stats.failed_pushes;
      $("stat-success-rate").textContent = stats.success_rate + "%";
      $("stat-channels-enabled").textContent =
        stats.channels_enabled + " / " + stats.channels_total;
      $("stat-profiles-count").textContent = stats.profiles_count;
      $("stat-pending-approvals").textContent = stats.pending_approvals_count;
      $("stat-dnd-queued").textContent = stats.dnd_queued_count;

      $("nav-badge-channels").textContent = stats.channels_enabled;

      const dndBadge = $("nav-badge-dnd");
      if (stats.dnd_queued_count > 0) {
        dndBadge.textContent = stats.dnd_queued_count;
        dndBadge.style.display = "inline-block";
      } else {
        dndBadge.style.display = "none";
      }

      const aprBadge = $("nav-badge-approvals");
      if (stats.pending_approvals_count > 0) {
        aprBadge.textContent = stats.pending_approvals_count;
        aprBadge.style.display = "inline-block";
      } else {
        aprBadge.style.display = "none";
      }

      const wdBadge = $("nav-badge-watchdog");
      if (wdBadge) {
        const overdueCnt = Number(stats.watchdogs_overdue_count || 0);
        const activeWatchers = Number(stats.watchers_active_count || 0);
        if (overdueCnt > 0) {
          wdBadge.textContent = overdueCnt;
          wdBadge.className = "nav-badge warn";
          wdBadge.style.display = "inline-block";
        } else if (activeWatchers > 0) {
          wdBadge.textContent = activeWatchers;
          wdBadge.className = "nav-badge";
          wdBadge.style.display = "inline-block";
        } else {
          wdBadge.style.display = "none";
        }
      }

      const brBadge = $("nav-badge-bridges");
      if (brBadge) {
        const onlineBridges = Number(stats.bridges_online_count || 0);
        if (onlineBridges > 0) {
          brBadge.textContent = onlineBridges;
          brBadge.style.display = "inline-block";
        } else {
          brBadge.style.display = "none";
        }
      }

      if (stats.smtp_relay_running !== undefined) {
        const srBadge = $("nav-badge-smtp-relay");
        if (srBadge) {
          if (stats.smtp_relay_running) {
            const knownPort =
              state.smtpRelayStatus &&
              (state.smtpRelayStatus.bound_port ||
                (state.smtpRelayStatus.config && state.smtpRelayStatus.config.listen_port));
            srBadge.textContent = knownPort ? ":" + knownPort : "运行中";
            srBadge.style.display = "inline-block";
          } else {
            srBadge.style.display = "none";
          }
        }
      }

      if ($("stat-watchers-active")) {
        $("stat-watchers-active").textContent = Number(stats.watchers_active_count || 0);
      }
      if ($("stat-bridges-online")) {
        $("stat-bridges-online").textContent = Number(stats.bridges_online_count || 0);
      }
      if ($("stat-dedup-today")) {
        $("stat-dedup-today").textContent = Number(stats.dedup_suppressed_today || 0);
      }

      syncOnboardingState(stats);
      renderLevelBars(stats.by_level || {}, stats.total_pushes || 0);
    } catch (_) {}
  }

  function renderLevelBars(byLevel, total) {
    const container = $("dashboard-level-bars");
    if (!container) return;
    const levels = [
      { key: "info", color: "var(--info)", label: "普通通知" },
      { key: "success", color: "var(--success)", label: "成功提醒" },
      { key: "warning", color: "var(--warning)", label: "警告提醒" },
      { key: "error", color: "var(--danger)", label: "程序报错" },
      { key: "critical", color: "var(--critical)", label: "紧急呼叫" },
      { key: "debug", color: "var(--text-tertiary)", label: "调试记录" },
    ];
    container.innerHTML = levels
      .map(function (lv) {
        const cnt = Number(byLevel[lv.key] || 0);
        const pct = total > 0 ? Math.min(100, Math.round((cnt / total) * 100)) : 0;
        return (
          '<div class="level-meter-row">' +
          '<span style="color:var(--text-secondary);font-weight:540;">' +
          lv.label +
          "</span>" +
          '<div class="level-meter-track">' +
          '<div class="level-meter-fill" style="width:' +
          pct +
          "%;background:" +
          lv.color +
          ';"></div></div>' +
          '<span class="mono" style="text-align:right;color:var(--text-tertiary);">' +
          cnt +
          "</span></div>"
        );
      })
      .join("");
  }

  async function hydrateRecentEventsToStream() {
    const box = $("sse-event-list");
    if (!box || !box.querySelector(".empty-state")) return;
    try {
      const hist = await apiFetch("/api/v1/history?limit=8");
      const items = hist.items || [];
      if (!items.length) return;
      items.forEach(function (item) {
        const evType = item.suppressed_by_dedup
          ? "message.deduplicated"
          : item.queued_by_dnd
          ? "message.dnd_queued"
          : "message.dispatched";
        appendSSECard(
          evType,
          {
            timestamp: item.created_at,
            message: { id: item.message_id, title: item.title, level: item.level, source: item.source },
            report: {
              message_id: item.message_id,
              title: item.title,
              overall_success: item.overall_success,
              dedup_count: item.dedup_count,
              results: item.results,
            },
          },
          false
        );
      });
    } catch (_) {}
  }

  async function flushDndQueueNow() {
    try {
      const res = await apiFetch("/api/v1/dnd/flush", { method: "POST", body: {} });
      if (res && (res.flushed || res.message_id)) {
        showToast("暂存的消息已合并发出", "success");
      } else {
        showToast("目前没有暂存的消息", "info");
      }
      await loadDashboardStats();
    } catch (err) {
      showToast("操作失败: " + err.message, "error");
    }
  }

  // -------------------------------------------------------------------------
  // 2. Channels Center (Beginner-Friendly Progressive Disclosure!)
  // -------------------------------------------------------------------------
  async function loadChannelsAndSpecs() {
    try {
      const results = await Promise.all([
        state.channelSpecs.length
          ? Promise.resolve(state.channelSpecs)
          : apiFetch("/api/v1/channel-specs"),
        apiFetch("/api/v1/channels"),
      ]);
      state.channelSpecs = results[0] || [];
      state.channels = results[1] || [];
      renderConfiguredChannels();
      renderChannelSpecsCatalog();
      syncChannelDependentSelectors();
    } catch (err) {
      showToast("加载接收方式失败: " + err.message, "error");
    }
  }

  function findSpec(channelType) {
    return (
      state.channelSpecs.find(function (s) {
        return s.channel_type === channelType;
      }) || null
    );
  }

  function renderConfiguredChannels() {
    const grid = $("configured-channels-grid");
    $("configured-channels-count").textContent = state.channels.length;
    if (!state.channels.length) {
      grid.innerHTML =
        '<div style="grid-column:1/-1;">' +
        renderEmptyStateHtml({
          icon: "radio",
          title: "还没有添加接收方式",
          desc: "从下方「新手推荐」里选一个平台点「去配置」，几秒钟就能发通第一条通知。",
        }) +
        "</div>";
      return;
    }

    grid.innerHTML = state.channels
      .map(function (ch) {
        const spec = findSpec(ch.channel_type);
        const typeTitle = spec ? spec.display_name : ch.channel_type;
        const fbChannel = ch.fallback_channel_id
          ? state.channels.find(function (c) {
              return c.id === ch.fallback_channel_id;
            })
          : null;

        return (
          '<div class="channel-card ' +
          (ch.enabled ? "" : "disabled") +
          '" data-chid="' +
          escapeHtml(ch.id) +
          '">' +
          '<div><div class="channel-card-top">' +
          '<div class="entity-title-row">' +
          renderChannelBadge(ch.channel_type) +
          '<div style="min-width:0;">' +
          '<h3 class="channel-name">' +
          '<span class="status-dot ' +
          (ch.enabled ? "online" : "") +
          '"></span>' +
          "<span>" +
          escapeHtml(ch.name) +
          "</span></h3>" +
          '<div class="channel-meta">' +
          '<span class="badge">' +
          escapeHtml(typeTitle) +
          "</span>" +
          (ch.fallback_channel_id
            ? '<span class="badge level-warning">失败自动换 → ' +
              escapeHtml(fbChannel ? fbChannel.name : ch.fallback_channel_id) +
              "</span>"
            : "") +
          "</div></div></div>" +
          '<label class="switch" title="开启或暂停接收">' +
          '<input type="checkbox" class="ch-toggle-enable" data-id="' +
          escapeHtml(ch.id) +
          '" ' +
          (ch.enabled ? "checked" : "") +
          " />" +
          '<span class="switch-slider"></span></label>' +
          "</div></div>" +
          '<div class="channel-actions">' +
          '<button type="button" class="btn btn-sm btn-subtle ch-btn-test" data-id="' +
          escapeHtml(ch.id) +
          '">发条测试</button>' +
          '<div style="display:flex;gap:6px;">' +
          '<button type="button" class="btn btn-sm ch-btn-edit" data-id="' +
          escapeHtml(ch.id) +
          '">编辑</button>' +
          '<button type="button" class="btn btn-sm btn-icon btn-danger ch-btn-del" title="删除" aria-label="删除" data-id="' +
          escapeHtml(ch.id) +
          '">' +
          SVGS.trash +
          "</button></div></div></div>"
        );
      })
      .join("");

    grid.querySelectorAll(".ch-toggle-enable").forEach(function (chk) {
      chk.addEventListener("change", async function () {
        const id = chk.getAttribute("data-id");
        try {
          await apiFetch("/api/v1/channels/" + encodeURIComponent(id), {
            method: "PUT",
            body: { enabled: chk.checked },
          });
          showToast(chk.checked ? "已开启该接收方式" : "已暂停该接收方式", "success");
          await loadChannelsAndSpecs();
          await loadDashboardStats();
        } catch (err) {
          chk.checked = !chk.checked;
          showToast("操作失败: " + err.message, "error");
        }
      });
    });

    grid.querySelectorAll(".ch-btn-test").forEach(function (btn) {
      btn.addEventListener("click", async function () {
        const id = btn.getAttribute("data-id");
        btn.disabled = true;
        const orig = btn.textContent;
        btn.textContent = "发送中...";
        try {
          const res = await apiFetch(
            "/api/v1/channels/" + encodeURIComponent(id) + "/test",
            { method: "POST", body: {} }
          );
          if (res.success) {
            showToast("测试消息已发出，请看你的手机或电脑弹窗！", "success");
          } else {
            showToast("没发通，请检查参数: " + (res.error || "未知原因"), "error");
          }
        } catch (err) {
          showToast("测试失败: " + err.message, "error");
        } finally {
          btn.disabled = false;
          btn.textContent = orig;
        }
      });
    });

    grid.querySelectorAll(".ch-btn-edit").forEach(function (btn) {
      btn.addEventListener("click", function () {
        const ch = state.channels.find(function (c) {
          return c.id === btn.getAttribute("data-id");
        });
        if (ch) openChannelModal(ch.channel_type, ch);
      });
    });

    grid.querySelectorAll(".ch-btn-del").forEach(function (btn) {
      btn.addEventListener("click", async function () {
        const id = btn.getAttribute("data-id");
        const ch = state.channels.find(function (c) { return c.id === id; });
        const ok = await confirmAction({
          title: "删除接收方式",
          message: "确定要删除「" + (ch ? ch.name : id) + "」吗？删除后无法恢复。",
        });
        if (!ok) return;
        try {
          await apiFetch("/api/v1/channels/" + encodeURIComponent(id), { method: "DELETE" });
          showToast("已删除", "success");
          await loadChannelsAndSpecs();
          await loadDashboardStats();
        } catch (err) {
          showToast("删除失败: " + err.message, "error");
        }
      });
    });
  }

  function updateChannelCategoryCounts() {
    const specs = state.channelSpecs || [];
    const recCnt = specs.filter(function (s) {
      return RECOMMENDED_TYPES.indexOf(s.channel_type) !== -1;
    }).length;
    const domCnt = specs.filter(function (s) { return s.category === "domestic"; }).length;
    const intlCnt = specs.filter(function (s) { return s.category === "international"; }).length;
    const sysCnt = specs.filter(function (s) { return s.category === "system"; }).length;
    if ($("tab-count-recommended")) $("tab-count-recommended").textContent = recCnt;
    if ($("tab-count-domestic")) $("tab-count-domestic").textContent = domCnt;
    if ($("tab-count-international")) $("tab-count-international").textContent = intlCnt;
    if ($("tab-count-system")) $("tab-count-system").textContent = sysCnt;
    if ($("tab-count-all")) $("tab-count-all").textContent = specs.length;
  }

  function renderChannelSpecsCatalog() {
    updateChannelCategoryCounts();
    const grid = $("channel-specs-grid");
    const cat = state.selectedCategory;
    const kw = state.channelSearch.trim().toLowerCase();

    let filtered = state.channelSpecs.filter(function (sp) {
      if (kw) {
        const guideInfo = CHANNEL_GUIDES[sp.channel_type] || {};
        const hay = [
          sp.channel_type,
          sp.display_name,
          guideInfo.short || sp.description,
          (sp.aliases || []).join(" "),
        ]
          .join(" ")
          .toLowerCase();
        return hay.includes(kw);
      }
      if (cat === "recommended") {
        return RECOMMENDED_TYPES.indexOf(sp.channel_type) !== -1;
      }
      if (cat !== "all" && sp.category !== cat) return false;
      return true;
    });

    if (cat === "recommended" && !kw) {
      filtered.sort(function (a, b) {
        return RECOMMENDED_TYPES.indexOf(a.channel_type) - RECOMMENDED_TYPES.indexOf(b.channel_type);
      });
    }

    if (!filtered.length) {
      grid.innerHTML =
        '<div style="grid-column:1/-1;">' +
        renderEmptyStateHtml({
          icon: "search",
          title: "没找到匹配的接收方式",
          desc: "可以切换到「全部 (" + state.channelSpecs.length + ")」查看支持的全部平台。",
        }) +
        "</div>";
      return;
    }

    grid.innerHTML = filtered
      .map(function (sp) {
        const guide = CHANNEL_GUIDES[sp.channel_type] || {};
        const isRec = RECOMMENDED_TYPES.indexOf(sp.channel_type) !== -1;
        const reqCount = (sp.config_fields || []).filter(function (f) { return f.required; }).length;
        const reqHint =
          reqCount === 0
            ? "免填密钥，点一下就能用"
            : "只需填 " + reqCount + " 项必填内容";

        return (
          '<div class="channel-card">' +
          "<div>" +
          '<div class="channel-card-top">' +
          '<div class="entity-title-row" style="align-items:center;">' +
          renderChannelBadge(sp.channel_type) +
          '<h3 class="channel-name">' +
          escapeHtml(sp.display_name) +
          "</h3></div>" +
          (isRec ? '<span class="tag-recommend">推荐</span>' : "") +
          "</div>" +
          '<div style="font-size:12.5px;color:var(--text-secondary);line-height:1.55;margin-top:8px;">' +
          escapeHtml(guide.short || sp.description || "") +
          "</div></div>" +
          '<div class="channel-actions">' +
          '<span style="font-size:11.5px;color:var(--text-tertiary);">' +
          escapeHtml(reqHint) +
          "</span>" +
          '<button type="button" class="btn btn-sm btn-subtle spec-btn-add" data-type="' +
          escapeHtml(sp.channel_type) +
          '">去配置</button>' +
          "</div></div>"
        );
      })
      .join("");

    grid.querySelectorAll(".spec-btn-add").forEach(function (btn) {
      btn.addEventListener("click", function () {
        openChannelModal(btn.getAttribute("data-type"), null);
      });
    });
  }

  // Render a single config field cleanly without intimidating variable names
  function renderSingleConfigField(field, configValues, forceBadgeText) {
    const key = field.key;
    const hasExisting = configValues && configValues[key] !== undefined && configValues[key] !== null;
    const val = hasExisting
      ? configValues[key]
      : field.default !== null && field.default !== undefined
      ? field.default
      : "";

    const badgeHtml = forceBadgeText
      ? '<span class="tag-optional">' + escapeHtml(forceBadgeText) + "</span>"
      : field.required
      ? '<span class="tag-required">必填</span>'
      : '<span class="tag-optional">可略过</span>';

    const hint = field.description
      ? '<span class="form-hint">' + escapeHtml(field.description) + "</span>"
      : "";

    if (field.field_type === "boolean") {
      const checked = Boolean(val);
      return (
        '<div class="form-group full">' +
        '<div class="switch-row">' +
        "<div><strong>" +
        escapeHtml(field.label) +
        "</strong> " +
        badgeHtml +
        (field.description ? '<div class="form-hint">' + escapeHtml(field.description) + "</div>" : "") +
        "</div>" +
        '<label class="switch"><input type="checkbox" data-cfg-key="' +
        escapeHtml(key) +
        '" data-cfg-type="boolean" ' +
        (checked ? "checked" : "") +
        ' /><span class="switch-slider"></span></label>' +
        "</div></div>"
      );
    }

    if (field.field_type === "select") {
      const optsHtml = (field.options || [])
        .map(function (o) {
          const ov = String(o.value);
          const selected = String(val) === ov ? "selected" : "";
          return '<option value="' + escapeHtml(ov) + '" ' + selected + ">" + escapeHtml(o.label || ov) + "</option>";
        })
        .join("");
      return (
        '<div class="form-group">' +
        '<label class="form-label"><span>' +
        escapeHtml(field.label) +
        badgeHtml +
        "</span></label>" +
        '<select class="select" data-cfg-key="' +
        escapeHtml(key) +
        '" data-cfg-type="select">' +
        optsHtml +
        "</select>" +
        hint +
        "</div>"
      );
    }

    if (field.field_type === "textarea") {
      const strVal = typeof val === "object" && val !== null ? JSON.stringify(val, null, 2) : String(val);
      return (
        '<div class="form-group full">' +
        '<label class="form-label"><span>' +
        escapeHtml(field.label) +
        badgeHtml +
        "</span></label>" +
        '<textarea class="textarea mono" rows="3" data-cfg-key="' +
        escapeHtml(key) +
        '" data-cfg-type="textarea" placeholder="' +
        escapeHtml(field.placeholder || "") +
        '">' +
        escapeHtml(strVal) +
        "</textarea>" +
        hint +
        "</div>"
      );
    }

    if (field.field_type === "password") {
      return (
        '<div class="form-group full">' +
        '<label class="form-label"><span>' +
        escapeHtml(field.label) +
        badgeHtml +
        "</span></label>" +
        '<div class="password-wrap">' +
        '<input type="password" class="input mono" data-cfg-key="' +
        escapeHtml(key) +
        '" data-cfg-type="password" value="' +
        escapeHtml(String(val)) +
        '" placeholder="' +
        escapeHtml(field.placeholder || "") +
        '" autocomplete="off" />' +
        '<button type="button" class="pwd-eye-btn" aria-label="显示或隐藏密钥"></button>' +
        "</div>" +
        (String(val) === SECRET_MASK
          ? '<span class="form-hint" style="color:var(--success-text);">已安全保存过密钥；如果不修改直接点保存或点测试，会自动沿用原来的密钥。</span>'
          : hint) +
        "</div>"
      );
    }

    if (field.field_type === "number") {
      return (
        '<div class="form-group">' +
        '<label class="form-label"><span>' +
        escapeHtml(field.label) +
        badgeHtml +
        "</span></label>" +
        '<input type="number" class="input mono" data-cfg-key="' +
        escapeHtml(key) +
        '" data-cfg-type="number" value="' +
        escapeHtml(val === "" || val === null ? "" : String(val)) +
        '" placeholder="' +
        escapeHtml(field.placeholder || "") +
        '" />' +
        hint +
        "</div>"
      );
    }

    return (
      '<div class="form-group full">' +
      '<label class="form-label"><span>' +
      escapeHtml(field.label) +
      badgeHtml +
      "</span></label>" +
      '<input type="text" class="input" data-cfg-key="' +
      escapeHtml(key) +
      '" data-cfg-type="text" value="' +
      escapeHtml(String(val)) +
      '" placeholder="' +
      escapeHtml(field.placeholder || "") +
      '" />' +
      hint +
      "</div>"
    );
  }

  // Build channel modal body with Required fields upfront & Optional fields neatly folded!
  function buildChannelModalSectionsHtml(spec, existingCh) {
    const isEdit = Boolean(existingCh);
    const configValues = isEdit ? existingCh.config : null;
    const guide = CHANNEL_GUIDES[spec.channel_type] || {};
    const promoteSet = new Set(guide.promoteKeys || []);

    const allFields = spec.config_fields || [];
    const primaryFields = [];
    const optionalFields = [];

    allFields.forEach(function (f) {
      if (f.required || promoteSet.has(f.key)) {
        primaryFields.push(f);
      } else {
        optionalFields.push(f);
      }
    });

    const guideHtml =
      '<div class="guide-callout">' +
      '<div class="guide-callout-title">怎么获取配置参数？</div>' +
      '<div class="guide-callout-steps">' +
      escapeHtml(guide.steps || spec.description || "按下方提示填写参数即可。") +
      "</div></div>";

    const primaryHtml = primaryFields.length
      ? '<div class="form-grid">' +
        primaryFields
          .map(function (f) {
            const customTag = !f.required && promoteSet.has(f.key) ? "按需选填" : null;
            return renderSingleConfigField(f, configValues, customTag);
          })
          .join("") +
        "</div>"
      : '<div class="switch-row" style="margin-bottom:12px;border-color:var(--success-border);color:var(--success-text);">这个方式不需要填任何密钥或账号，直接点下方「保存」就能马上用！</div>';

    const fallbackOptions =
      '<option value="">不设置备用方式</option>' +
      state.channels
        .filter(function (c) { return !isEdit || c.id !== existingCh.id; })
        .map(function (c) {
          const sel = isEdit && existingCh.fallback_channel_id === c.id ? "selected" : "";
          return '<option value="' + escapeHtml(c.id) + '" ' + sel + ">" + escapeHtml(c.name) + "</option>";
        })
        .join("");

    const optionalFieldsHtml = optionalFields
      .map(function (f) {
        return renderSingleConfigField(f, configValues, null);
      })
      .join("");

    const totalOptionalCount = optionalFields.length + 3;

    const foldHtml =
      '<details class="advanced-fold">' +
      "<summary><span>展开更多选填设置（共 " +
      totalOptionalCount +
      " 项，保持默认即可，可略过不填）</span>" +
      SVGS.chevronDown +
      "</summary>" +
      '<div class="advanced-fold-body">' +
      '<div class="form-grid">' +
      optionalFieldsHtml +
      '<div class="form-group">' +
      '<label class="form-label"><span>给它起个好记的名字 <span class="tag-optional">选填</span></span></label>' +
      '<input type="text" class="input" id="modal-ch-name" value="' +
      escapeHtml(isEdit ? existingCh.name : spec.display_name) +
      '" required /></div>' +
      '<div class="form-group">' +
      '<label class="form-label"><span>万一没发通，自动改用哪个备用方式？ <span class="tag-optional">选填</span></span></label>' +
      '<select class="select" id="modal-ch-fallback">' +
      fallbackOptions +
      "</select></div>" +
      '<div class="form-group">' +
      '<label class="form-label"><span>网络抖动时自动重试几次 <span class="tag-optional">默认 2 次</span></span></label>' +
      '<input type="number" min="0" max="10" class="input mono" id="modal-ch-retries" value="' +
      escapeHtml(isEdit ? existingCh.max_retries : 2) +
      '" /></div>' +
      '<div class="form-group">' +
      '<label class="form-label"><span>保存后立即开启接收</span></label>' +
      '<div class="switch-row" style="height:35px;padding:0 12px;">' +
      "<span>启用状态</span>" +
      '<label class="switch"><input type="checkbox" id="modal-ch-enabled" ' +
      (!isEdit || existingCh.enabled ? "checked" : "") +
      ' /><span class="switch-slider"></span></label></div></div>' +
      "</div></div></details>";

    return guideHtml + primaryHtml + foldHtml;
  }

  function collectModalChannelConfig(container) {
    const cfg = {};
    container.querySelectorAll("[data-cfg-key]").forEach(function (el) {
      const k = el.getAttribute("data-cfg-key");
      const t = el.getAttribute("data-cfg-type");
      if (t === "boolean") {
        cfg[k] = el.checked;
      } else if (t === "number") {
        const raw = el.value.trim();
        if (raw !== "") cfg[k] = Number(raw);
      } else {
        cfg[k] = el.value;
      }
    });
    return cfg;
  }

  function openChannelModal(initialType, existingCh) {
    if (!state.channelSpecs.length) {
      showToast("正在加载列表，请稍等一秒再点", "warning");
      return;
    }
    const isEdit = Boolean(existingCh);
    const activeType = initialType || "bark";
    const spec = findSpec(activeType) || state.channelSpecs[0];

    const sortedSpecs = state.channelSpecs.slice().sort(function (a, b) {
      const ia = RECOMMENDED_TYPES.indexOf(a.channel_type);
      const ib = RECOMMENDED_TYPES.indexOf(b.channel_type);
      if (ia !== -1 && ib !== -1) return ia - ib;
      if (ia !== -1) return -1;
      if (ib !== -1) return 1;
      return 0;
    });

    const typeOptions = sortedSpecs
      .map(function (s) {
        const recMark = RECOMMENDED_TYPES.indexOf(s.channel_type) !== -1 ? "（常用推荐）" : "";
        return (
          '<option value="' +
          escapeHtml(s.channel_type) +
          '" ' +
          (s.channel_type === spec.channel_type ? "selected" : "") +
          ">" +
          escapeHtml(s.display_name + recMark) +
          "</option>"
        );
      })
      .join("");

    const bodyHtml =
      '<div class="form-group" ' +
      (isEdit ? 'style="display:none;"' : "") +
      ">" +
      '<label class="form-label" for="modal-ch-type">选择你要添加的平台</label>' +
      '<select class="select" id="modal-ch-type" ' +
      (isEdit ? "disabled" : "") +
      ">" +
      typeOptions +
      "</select></div>" +
      '<div id="modal-ch-dynamic-fields">' +
      buildChannelModalSectionsHtml(spec, existingCh) +
      "</div>" +
      '<div id="modal-draft-test-banner" style="display:none;margin-top:12px;"></div>';

    const footerHtml =
      '<button type="button" class="btn" id="btn-modal-test-draft">先发一条测试看看</button>' +
      '<div style="display:flex;gap:8px;">' +
      '<button type="button" class="btn" id="btn-modal-cancel-ch">取消</button>' +
      '<button type="button" class="btn btn-primary" id="btn-modal-save-ch">' +
      (isEdit ? "保存修改" : "保存并启用") +
      "</button></div>";

    openModal(
      isEdit ? "修改接收方式 · " + existingCh.name : "添加接收方式 · " + spec.display_name,
      bodyHtml,
      footerHtml
    );

    const dynBox = $("modal-ch-dynamic-fields");
    function bindPasswordToggles() {
      initPasswordEyeToggles(dynBox);
    }
    bindPasswordToggles();

    $("modal-ch-type").addEventListener("change", function (ev) {
      const nextSpec = findSpec(ev.target.value);
      if (nextSpec) {
        $("modal-title").textContent = "添加接收方式 · " + nextSpec.display_name;
        dynBox.innerHTML = buildChannelModalSectionsHtml(nextSpec, null);
        bindPasswordToggles();
        $("modal-draft-test-banner").style.display = "none";
      }
    });

    $("btn-modal-cancel-ch").addEventListener("click", closeModal);

    $("btn-modal-test-draft").addEventListener("click", async function () {
      const btn = $("btn-modal-test-draft");
      const banner = $("modal-draft-test-banner");
      btn.disabled = true;
      btn.textContent = "正在试发...";
      banner.style.display = "none";
      try {
        const res = await apiFetch("/api/v1/channels/test-draft", {
          method: "POST",
          body: {
            channel_type: $("modal-ch-type").value,
            channel_id: isEdit ? existingCh.id : null,
            config: collectModalChannelConfig(dynBox),
          },
        });
        banner.style.display = "block";
        if (res.success) {
          banner.innerHTML =
            '<div class="switch-row" style="border-color:var(--success-border);color:var(--success-text);font-size:12.5px;">' +
            "测试消息发送成功！请看一眼你的手机或电脑屏幕，确认收到后点右下角「保存并启用」即可。</div>";
        } else {
          banner.innerHTML =
            '<div class="switch-row" style="border-color:var(--danger-border);color:var(--danger-text);font-size:12.5px;">' +
            "没发通，请核对上方必填项是否填对：" +
            escapeHtml(res.error || "连接失败") +
            "</div>";
        }
      } catch (err) {
        banner.style.display = "block";
        banner.innerHTML =
          '<div class="switch-row" style="border-color:var(--danger-border);color:var(--danger-text);font-size:12.5px;">测试出错：' +
          escapeHtml(err.message) +
          "</div>";
      } finally {
        btn.disabled = false;
        btn.textContent = "先发一条测试看看";
      }
    });

    $("btn-modal-save-ch").addEventListener("click", async function () {
      const currSpec = findSpec($("modal-ch-type").value);
      const nameEl = $("modal-ch-name");
      const enabledEl = $("modal-ch-enabled");
      const retriesEl = $("modal-ch-retries");
      const fallbackEl = $("modal-ch-fallback");

      const payload = {
        channel_type: $("modal-ch-type").value,
        name: (nameEl ? nameEl.value.trim() : "") || (currSpec ? currSpec.display_name : "新接收方式"),
        enabled: enabledEl ? enabledEl.checked : true,
        max_retries: retriesEl ? Number(retriesEl.value || 0) : 2,
        fallback_channel_id: fallbackEl && fallbackEl.value ? fallbackEl.value : null,
        config: collectModalChannelConfig(dynBox),
      };
      try {
        if (isEdit) {
          await apiFetch("/api/v1/channels/" + encodeURIComponent(existingCh.id), {
            method: "PUT",
            body: payload,
          });
          showToast("修改已保存", "success");
        } else {
          await apiFetch("/api/v1/channels", {
            method: "POST",
            body: payload,
          });
          showToast("添加成功！现在可以发消息试试了", "success");
        }
        closeModal();
        await loadChannelsAndSpecs();
        await loadDashboardStats();
      } catch (err) {
        showToast("保存失败: " + err.message, "error");
      }
    });
  }

  // -------------------------------------------------------------------------
  // 3. Groups, Dedup, Message Merge, Reminder Follow-ups & Subscription Channels
  // -------------------------------------------------------------------------
  function renderEscalationChannelPills(containerId, cls, selectedIds) {
    const box = $(containerId);
    if (!box) return;
    const selSet = new Set(selectedIds || []);
    if (!state.channels.length) {
      box.innerHTML =
        '<span style="color:var(--text-tertiary);font-size:12px;">请先去「接收方式」添加至少一种备用通知方式</span>';
      return;
    }
    box.innerHTML = state.channels
      .map(function (c) {
        return (
          '<label class="pill-check"><input type="checkbox" class="' +
          cls +
          '" value="' +
          escapeHtml(c.id) +
          '" ' +
          (selSet.has(c.id) ? "checked" : "") +
          " /><span>" +
          escapeHtml(c.name) +
          "</span></label>"
        );
      })
      .join("");
  }

  async function loadEscalations() {
    try {
      state.escalations = (await apiFetch("/api/v1/escalations")) || [];
      renderEscalationsList();
    } catch (_) {
      state.escalations = [];
      renderEscalationsList();
    }
  }

  function renderEscalationsList() {
    const box = $("escalations-list-container");
    const cntEl = $("escalations-count");
    if (!box) return;
    const items = state.escalations || [];
    const pendingCount = items.filter(function (e) { return e.status === "pending"; }).length;
    if (cntEl) cntEl.textContent = String(pendingCount);

    if (!items.length) {
      box.innerHTML = renderEmptyStateHtml({
        icon: "bellRing",
        compact: true,
        title: "暂无待确认的重要通知",
        desc: "开启左侧「超时换备用方式再催」后，紧急消息会在这里倒计时等待你点击“收到”。",
      });
      return;
    }

    const stMap = {
      pending: '<span class="badge status-pending">等待你点“收到”</span>',
      acked: '<span class="badge level-success">已点“收到”</span>',
      escalated: '<span class="badge level-critical">超时已换备用方式再催</span>',
      cancelled: '<span class="badge">已取消</span>',
    };

    box.innerHTML = items
      .slice(0, 10)
      .map(function (esc) {
        const isPending = esc.status === "pending";
        return (
          '<div class="event-item">' +
          '<div class="event-main">' +
          '<div class="event-title-row">' +
          (stMap[esc.status] || '<span class="badge">' + escapeHtml(esc.status) + "</span>") +
          '<span class="event-title">' +
          escapeHtml(cleanTitle(esc.title || esc.message_id)) +
          "</span></div>" +
          '<div class="event-summary">' +
          (isPending
            ? "确认截止：" + escapeHtml(formatTime(esc.ack_deadline_at))
            : esc.acked_at
            ? "点“收到”时间：" + escapeHtml(formatTime(esc.acked_at))
            : esc.escalated_at
            ? "再次提醒时间：" + escapeHtml(formatTime(esc.escalated_at))
            : "") +
          "</div></div>" +
          (isPending
            ? '<button type="button" class="btn btn-sm btn-success esc-btn-ack" data-id="' +
              escapeHtml(esc.id) +
              '">我已收到，不用再催</button>'
            : '<div class="event-time">' + escapeHtml(formatTime(esc.created_at)) + "</div>") +
          "</div>"
        );
      })
      .join("");

    box.querySelectorAll(".esc-btn-ack").forEach(function (btn) {
      btn.addEventListener("click", async function () {
        const id = btn.getAttribute("data-id");
        btn.disabled = true;
        try {
          await apiFetch("/api/v1/escalations/" + encodeURIComponent(id) + "/ack", {
            method: "POST",
            body: {},
          });
          showToast("已标记为“我已收到”，不再继续催促！", "success");
          await loadEscalations();
          await loadDashboardStats();
        } catch (err) {
          showToast("操作失败: " + err.message, "error");
          btn.disabled = false;
        }
      });
    });
  }

  async function loadTopics() {
    try {
      state.topics = (await apiFetch("/api/v1/topics")) || [];
    } catch (_) {
      state.topics = [];
    }
    renderTopicsList();
    syncTopicSelectors();
  }

  function syncTopicSelectors() {
    const sel = $("pg-topic");
    if (!sel) return;
    const prev = sel.value;
    sel.innerHTML =
      '<option value="">不发给多人订阅频道</option>' +
      (state.topics || [])
        .map(function (t) {
          return (
            '<option value="' +
            escapeHtml(t.slug) +
            '">' +
            escapeHtml(t.title + " (" + t.slug + ")") +
            (t.enabled ? "" : " [已停用]") +
            "</option>"
          );
        })
        .join("");
    sel.value = prev;
  }

  function renderTopicsList() {
    const box = $("topics-list-container");
    if (!box) return;
    if (!state.topics.length) {
      box.innerHTML =
        '<div style="grid-column:1/-1;">' +
        renderEmptyStateHtml({
          icon: "users",
          title: "还没有多人订阅频道",
          desc: "点右上角「新建订阅频道」，把链接发给同事或朋友就能自助订阅通知。",
        }) +
        "</div>";
      return;
    }

    const baseUrl =
      (state.settings && state.settings.public_base_url
        ? String(state.settings.public_base_url).replace(/\/+$/, "")
        : "") || window.location.origin;

    box.innerHTML = state.topics
      .map(function (t) {
        const subUrl = t.subscribe_url || baseUrl + "/subscribe/" + encodeURIComponent(t.slug);
        const subCount = t.subscribers_count !== undefined ? Number(t.subscribers_count) : null;
        return (
          '<div class="channel-card ' +
          (t.enabled ? "" : "disabled") +
          '">' +
          "<div>" +
          '<div class="channel-card-top">' +
          '<div class="entity-title-row">' +
          '<span class="entity-icon tone-info">' +
          (ICONS ? ICONS.renderUi("users") : "") +
          "</span>" +
          '<div style="min-width:0;">' +
          '<h3 class="channel-name"><span>' +
          escapeHtml(t.title) +
          "</span> <code>" +
          escapeHtml(t.slug) +
          "</code></h3>" +
          '<div class="channel-meta">' +
          (t.allow_public_subscribe
            ? '<span class="badge level-success">公开自助订阅</span>'
            : '<span class="badge">仅管理员添加</span>') +
          (t.invite_code ? '<span class="badge level-warning">需邀请码</span>' : "") +
          (subCount !== null ? '<span class="badge">订阅者 ' + subCount + " 人</span>" : "") +
          "</div></div></div>" +
          '<button type="button" class="btn btn-sm btn-icon btn-danger topic-btn-del" data-slug="' +
          escapeHtml(t.slug) +
          '" title="删除频道" aria-label="删除频道">' +
          SVGS.trash +
          "</button></div>" +
          (t.description
            ? '<div style="font-size:12px;color:var(--text-secondary);margin-top:6px;">' +
              escapeHtml(t.description) +
              "</div>"
            : "") +
          '<div class="input-with-btn" style="margin-top:8px;">' +
          '<input type="text" class="input mono" value="' +
          escapeHtml(subUrl) +
          '" readonly style="font-size:11.5px;height:30px;" />' +
          '<button type="button" class="btn btn-sm topic-btn-copy" data-url="' +
          escapeHtml(subUrl) +
          '">复制订阅链接</button></div></div>' +
          '<div class="channel-actions">' +
          '<button type="button" class="btn btn-sm btn-subtle topic-btn-subs" data-slug="' +
          escapeHtml(t.slug) +
          '">管理订阅者</button>' +
          '<button type="button" class="btn btn-sm topic-btn-edit" data-slug="' +
          escapeHtml(t.slug) +
          '">编辑</button></div></div>'
        );
      })
      .join("");

    box.querySelectorAll(".topic-btn-copy").forEach(function (b) {
      b.addEventListener("click", function () {
        copyText(b.getAttribute("data-url"), "频道订阅链接");
      });
    });

    box.querySelectorAll(".topic-btn-subs").forEach(function (b) {
      b.addEventListener("click", function () {
        openTopicSubscribersModal(b.getAttribute("data-slug"));
      });
    });

    box.querySelectorAll(".topic-btn-edit").forEach(function (b) {
      b.addEventListener("click", function () {
        const t = state.topics.find(function (x) { return x.slug === b.getAttribute("data-slug"); });
        if (t) openTopicModal(t);
      });
    });

    box.querySelectorAll(".topic-btn-del").forEach(function (b) {
      b.addEventListener("click", async function () {
        const slug = b.getAttribute("data-slug");
        const ok = await confirmAction({
          title: "删除订阅频道",
          message: "确定删除订阅频道「" + slug + "」及其所有订阅者吗？删除后无法恢复。",
        });
        if (!ok) return;
        try {
          await apiFetch("/api/v1/topics/" + encodeURIComponent(slug), { method: "DELETE" });
          showToast("订阅频道已删除", "success");
          await loadTopics();
          await loadDashboardStats();
        } catch (err) {
          showToast("删除失败: " + err.message, "error");
        }
      });
    });
  }

  function openTopicModal(existingTopic) {
    const isEdit = Boolean(existingTopic);
    const fallbackSuffix = Math.random().toString(36).slice(2, 8).padEnd(6, "0");
    const initSlug = isEdit ? existingTopic.slug : "topic-" + fallbackSuffix;

    openModal(
      isEdit ? "修改多人订阅频道 · " + existingTopic.title : "新建多人订阅频道",
      '<div class="form-group">' +
        '<label class="form-label">频道中文名称 <span class="tag-required">必填</span></label>' +
        '<input type="text" class="input" id="modal-topic-title" value="' +
        escapeHtml(isEdit ? existingTopic.title : "") +
        '" placeholder="例如：实验室显卡空闲提醒" /></div>' +
        '<div class="form-group">' +
        '<label class="form-label">频道简介 <span class="tag-optional">选填</span></label>' +
        '<input type="text" class="input" id="modal-topic-desc" value="' +
        escapeHtml(isEdit ? existingTopic.description : "") +
        '" placeholder="告诉订阅者这里会发什么通知" /></div>' +
        '<div class="form-group">' +
        '<label class="form-label">订阅邀请码 <span class="tag-optional">留空表示免邀请码直接订阅</span></label>' +
        '<input type="text" class="input mono" id="modal-topic-invite" value="' +
        escapeHtml(isEdit && existingTopic.invite_code ? existingTopic.invite_code : "") +
        '" placeholder="例如 lab2026" /></div>' +
        '<div class="form-group"><div class="switch-row"><span>允许别人打开链接自己订阅</span>' +
        '<label class="switch"><input type="checkbox" id="modal-topic-public" ' +
        (!isEdit || existingTopic.allow_public_subscribe ? "checked" : "") +
        ' /><span class="switch-slider"></span></label></div></div>' +
        '<div class="form-group"><div class="switch-row"><span>启用这个订阅频道</span>' +
        '<label class="switch"><input type="checkbox" id="modal-topic-enabled" ' +
        (!isEdit || existingTopic.enabled ? "checked" : "") +
        ' /><span class="switch-slider"></span></label></div></div>' +
        '<details class="advanced-fold">' +
        "<summary><span>自定义英文代号（自动生成，可不改）</span>" +
        SVGS.chevronDown +
        "</summary>" +
        '<div class="advanced-fold-body">' +
        '<div class="form-group" style="margin-bottom:0;">' +
        '<label class="form-label">频道英文代号（自动生成，可改）</label>' +
        '<input type="text" class="input mono" id="modal-topic-slug" value="' +
        escapeHtml(initSlug) +
        '" placeholder="例如 gpu-free 或 topic-a1b2c3" ' +
        (isEdit ? "disabled" : "") +
        " />" +
        '<span class="form-hint">会出现在公开订阅链接末尾，只填上面的中文名称即可，这里一般不用改</span>' +
        "</div></div></details>",
      '<button type="button" class="btn" id="btn-topic-cancel">取消</button>' +
        '<button type="button" class="btn btn-primary" id="btn-topic-save">保存频道</button>'
    );

    let slugManuallyEdited = isEdit;
    const slugInp = $("modal-topic-slug");
    const titleInp = $("modal-topic-title");
    if (!isEdit && slugInp && titleInp) {
      slugInp.addEventListener("input", function () {
        slugManuallyEdited = true;
      });
      titleInp.addEventListener("input", function () {
        if (!slugManuallyEdited) {
          slugInp.value = generateAutoTopicSlug(titleInp.value, fallbackSuffix);
        }
      });
    }

    $("btn-topic-cancel").addEventListener("click", closeModal);
    $("btn-topic-save").addEventListener("click", async function () {
      const title = $("modal-topic-title").value.trim();
      let slug = $("modal-topic-slug").value.trim();
      if (!title) {
        showToast("请先填好频道中文名称", "warning");
        return;
      }
      if (!slug) {
        slug = generateAutoTopicSlug(title, fallbackSuffix);
      }
      const payload = {
        slug: slug,
        title: title,
        description: $("modal-topic-desc").value.trim(),
        invite_code: $("modal-topic-invite").value.trim() || null,
        allow_public_subscribe: $("modal-topic-public").checked,
        enabled: $("modal-topic-enabled").checked,
      };
      try {
        if (isEdit) {
          await apiFetch("/api/v1/topics/" + encodeURIComponent(existingTopic.slug), {
            method: "PUT",
            body: payload,
          });
        } else {
          await apiFetch("/api/v1/topics", { method: "POST", body: payload });
        }
        closeModal();
        showToast("订阅频道已保存", "success");
        await loadTopics();
        await loadDashboardStats();
      } catch (err) {
        showToast("保存失败: " + err.message, "error");
      }
    });
  }

  async function openTopicSubscribersModal(slug) {
    openModal(
      "订阅者管理 · " + slug,
      '<div id="topic-subs-list" style="display:flex;flex-direction:column;gap:8px;margin-bottom:14px;"><div class="empty-state">正在加载订阅者...</div></div>' +
        '<details class="advanced-fold">' +
        "<summary><span>手动添加一个订阅者</span>" +
        SVGS.chevronDown +
        "</summary>" +
        '<div class="advanced-fold-body">' +
        '<div class="form-grid">' +
        '<div class="form-group"><label class="form-label">订阅者昵称</label>' +
        '<input type="text" class="input" id="sub-add-name" placeholder="例如 小明" /></div>' +
        '<div class="form-group"><label class="form-label">接收方式</label>' +
        '<select class="select" id="sub-add-type">' +
        '<option value="bark">Bark (iOS)</option>' +
        '<option value="feishu">飞书群机器人</option>' +
        '<option value="dingtalk">钉钉群机器人</option>' +
        '<option value="wecom_webhook">企业微信群机器人</option>' +
        '<option value="pushplus">PushPlus</option>' +
        '<option value="custom_webhook">自定义 Webhook</option>' +
        "</select></div></div>" +
        '<div class="form-group"><label class="form-label" id="sub-add-val-label">Token / Webhook URL <span class="tag-required">必填</span></label>' +
        '<input type="text" class="input mono" id="sub-add-val" placeholder="填入对方接收 Token 或完整 Webhook 地址" /></div>' +
        '<button type="button" class="btn btn-primary btn-sm" id="btn-sub-add-submit">添加到订阅列表</button>' +
        "</div></details>",
      '<button type="button" class="btn" id="btn-subs-close">关闭</button>'
    );

    $("btn-subs-close").addEventListener("click", closeModal);

    async function refreshSubs() {
      const box = $("topic-subs-list");
      if (!box) return;
      try {
        const subs = (await apiFetch("/api/v1/topics/" + encodeURIComponent(slug) + "/subscribers")) || [];
        if (!subs.length) {
          box.innerHTML = '<div class="empty-state" style="padding:16px;">目前还没有订阅者。把卡片上的公开订阅链接发给同事即可自助订阅，或展开下方手动添加。</div>';
          return;
        }
        box.innerHTML = subs
          .map(function (s) {
            return (
              '<div class="event-item">' +
              '<div class="event-main">' +
              '<div class="event-title-row"><strong>' +
              escapeHtml(s.subscriber_name || "匿名订阅者") +
              '</strong><span class="badge">' +
              escapeHtml(s.channel_type) +
              "</span></div>" +
              '<div class="event-summary">订阅时间：' +
              escapeHtml(formatTime(s.created_at)) +
              "</div></div>" +
              '<button type="button" class="btn btn-sm btn-danger sub-del-btn" data-subid="' +
              escapeHtml(s.id) +
              '">移除</button></div>'
            );
          })
          .join("");
        box.querySelectorAll(".sub-del-btn").forEach(function (btn) {
          btn.addEventListener("click", async function () {
            try {
              await apiFetch(
                "/api/v1/topics/" +
                  encodeURIComponent(slug) +
                  "/subscribers/" +
                  encodeURIComponent(btn.getAttribute("data-subid")),
                { method: "DELETE" }
              );
              showToast("已移除订阅者", "success");
              await refreshSubs();
              await loadTopics();
            } catch (err) {
              showToast("移除失败: " + err.message, "error");
            }
          });
        });
      } catch (err) {
        box.innerHTML = '<div class="empty-state">加载失败: ' + escapeHtml(err.message) + "</div>";
      }
    }

    $("btn-sub-add-submit").addEventListener("click", async function () {
      const chType = $("sub-add-type").value;
      const val = $("sub-add-val").value.trim();
      if (!val) {
        showToast("请填入 Token 或 Webhook URL", "warning");
        return;
      }
      const cfg = chType === "custom_webhook" ? { url: val } : { token: val };
      try {
        await apiFetch("/api/v1/topics/" + encodeURIComponent(slug) + "/subscribers", {
          method: "POST",
          body: {
            subscriber_name: $("sub-add-name").value.trim() || "手动添加",
            channel_type: chType,
            config: cfg,
          },
        });
        $("sub-add-name").value = "";
        $("sub-add-val").value = "";
        showToast("订阅者已添加", "success");
        await refreshSubs();
        await loadTopics();
      } catch (err) {
        showToast("添加失败: " + err.message, "error");
      }
    });

    await refreshSubs();
  }

  async function loadRoutingAndSettings() {
    try {
      const results = await Promise.all([
        apiFetch("/api/v1/settings"),
        apiFetch("/api/v1/profiles"),
        state.channels.length ? Promise.resolve(state.channels) : apiFetch("/api/v1/channels"),
        apiFetch("/api/v1/rules"),
      ]);
      state.settings = results[0] || {};
      state.profiles = results[1] || [];
      state.channels = results[2] || [];
      state.rules = results[3] || [];

      $("dnd-enabled-input").checked = Boolean(state.settings.dnd_enabled);
      $("dnd-start-input").value = state.settings.dnd_start || "23:00";
      $("dnd-end-input").value = state.settings.dnd_end || "08:00";
      $("global-dedup-input").value = Number(state.settings.dedup_window_seconds || 0);
      if ($("global-dedup-mode")) {
        $("global-dedup-mode").value = state.settings.dedup_mode === "exact" ? "exact" : "smart";
      }
      if ($("storm-guard-enabled")) {
        $("storm-guard-enabled").checked = Boolean(state.settings.storm_guard_enabled);
      }
      syncOptinBoxVisibility("storm-guard-enabled", "storm-guard-body");
      if ($("storm-window-seconds")) {
        $("storm-window-seconds").value = Number(state.settings.storm_window_seconds || 60);
      }
      if ($("storm-threshold")) {
        $("storm-threshold").value = Number(state.settings.storm_threshold || 10);
      }
      if ($("escalation-enabled")) {
        $("escalation-enabled").checked = Boolean(state.settings.escalation_enabled);
      }
      syncOptinBoxVisibility("escalation-enabled", "escalation-body");
      if ($("escalation-timeout-seconds")) {
        $("escalation-timeout-seconds").value = Number(state.settings.escalation_ack_timeout_seconds || 180);
      }
      renderEscalationChannelPills(
        "escalation-channels-pills",
        "global-esc-ch-chk",
        state.settings.escalation_channel_ids || []
      );
      if ($("watcher-allow-lan-input")) {
        $("watcher-allow-lan-input").checked = Boolean(state.settings.watcher_allow_lan_urls);
      }

      populateSecurityFormFromSettings();
      syncMediaRelayFormFromSettings();
      renderPlaygroundMediaRelayHint();
      renderProfilesList();
      renderRulesList();
      syncChannelDependentSelectors();
      refreshQuickSampleUrl();
      await Promise.all([loadTopics(), loadEscalations()]);
    } catch (err) {
      showToast("加载设置失败: " + err.message, "error");
    }
  }

  function renderProfilesList() {
    const box = $("profiles-list-container");
    if (!state.profiles.length) {
      box.innerHTML = renderEmptyStateHtml({
        icon: "layers",
        compact: true,
        title: "还没有群发分组",
        desc: "不建分组也完全不影响正常使用，默认会发给你开启的所有接收方式。",
      });
      return;
    }

    const chMap = {};
    state.channels.forEach(function (c) { chMap[c.id] = c.name; });

    box.innerHTML = state.profiles
      .map(function (prof) {
        const primaries = (prof.channel_ids || [])
          .map(function (id) { return '<span class="badge level-info">' + escapeHtml(chMap[id] || id) + "</span>"; })
          .join(" ");
        const failovers = (prof.failover_channel_ids || [])
          .map(function (id) { return '<span class="badge level-warning">' + escapeHtml(chMap[id] || id) + "</span>"; })
          .join(" ");
        const escBadge = prof.escalation_enabled
          ? '<span class="badge level-critical">超时再催 ' +
            Number(prof.escalation_ack_timeout_seconds || 180) +
            "秒</span>"
          : "";
        const dedupBadge =
          prof.dedup_mode === "exact"
            ? '<span class="badge">完全相同才去重</span>'
            : '<span class="badge">相似内容自动去重</span>';

        return (
          '<div class="list-row-card">' +
          '<div class="list-row-main">' +
          '<span class="entity-icon tone-brand">' +
          (ICONS ? ICONS.renderUi("layers") : "") +
          "</span>" +
          '<div class="list-row-body">' +
          '<div class="list-row-title"><code>' +
          escapeHtml(prof.name) +
          "</code> " +
          dedupBadge +
          " " +
          escBadge +
          "</div>" +
          '<div class="list-row-meta">' +
          "<span>" +
          escapeHtml(prof.description || "无备注") +
          "</span>" +
          "</div>" +
          '<div style="display:flex;flex-wrap:wrap;gap:6px 12px;font-size:12px;margin-top:6px;align-items:center;">' +
          "<span><span style='color:var(--text-tertiary);'>同时发给：</span> " +
          (primaries || '<span style="color:var(--text-tertiary)">未选择</span>') +
          "</span>" +
          (failovers
            ? "<span><span style='color:var(--text-tertiary);'>失败改发：</span> " + failovers + "</span>"
            : "") +
          "</div></div></div>" +
          '<div class="list-row-actions">' +
          '<button type="button" class="btn btn-sm prof-btn-edit" data-name="' +
          escapeHtml(prof.name) +
          '">编辑</button>' +
          '<button type="button" class="btn btn-sm btn-icon btn-danger prof-btn-del" title="删除分组" aria-label="删除分组" data-name="' +
          escapeHtml(prof.name) +
          '">' +
          SVGS.trash +
          "</button></div></div>"
        );
      })
      .join("");

    box.querySelectorAll(".prof-btn-edit").forEach(function (b) {
      b.addEventListener("click", function () {
        const prof = state.profiles.find(function (p) { return p.name === b.getAttribute("data-name"); });
        if (prof) openProfileModal(prof);
      });
    });

    box.querySelectorAll(".prof-btn-del").forEach(function (b) {
      b.addEventListener("click", async function () {
        const name = b.getAttribute("data-name");
        const ok = await confirmAction({
          title: "删除群发分组",
          message: "确定要删除分组「" + name + "」吗？",
        });
        if (!ok) return;
        try {
          await apiFetch("/api/v1/profiles/" + encodeURIComponent(name), { method: "DELETE" });
          showToast("已删除分组 " + name, "success");
          await loadRoutingAndSettings();
          await loadDashboardStats();
        } catch (err) {
          showToast("删除失败: " + err.message, "error");
        }
      });
    });
  }

  function openProfileModal(existingProf) {
    const isEdit = Boolean(existingProf);
    const primSet = new Set(isEdit ? existingProf.channel_ids || [] : []);
    const failSet = new Set(isEdit ? existingProf.failover_channel_ids || [] : []);
    const escSet = new Set(isEdit ? existingProf.escalation_channel_ids || [] : []);
    const lvlSet = new Set(isEdit ? existingProf.trigger_agent_on_levels || [] : ["error", "critical"]);
    const curDedupMode = isEdit && existingProf.dedup_mode === "exact" ? "exact" : "smart";

    function renderChPills(cls, selectedSet) {
      if (!state.channels.length) {
        return '<span style="color:var(--text-tertiary);font-size:12px;">请先去「接收方式」页面添加至少一种方式</span>';
      }
      return state.channels
        .map(function (c) {
          return (
            '<label class="pill-check"><input type="checkbox" class="' +
            cls +
            '" value="' +
            escapeHtml(c.id) +
            '" ' +
            (selectedSet.has(c.id) ? "checked" : "") +
            " /><span>" +
            escapeHtml(c.name) +
            "</span></label>"
          );
        })
        .join("");
    }

    const allLevels = [
      { k: "error", l: "程序报错" },
      { k: "critical", l: "紧急呼叫" },
      { k: "warning", l: "警告提醒" },
    ];
    const lvlPills = allLevels
      .map(function (lv) {
        return (
          '<label class="pill-check"><input type="checkbox" class="prof-lvl-chk" value="' +
          lv.k +
          '" ' +
          (lvlSet.has(lv.k) ? "checked" : "") +
          " /><span>" +
          lv.l +
          "</span></label>"
        );
      })
      .join("");

    openModal(
      isEdit ? "修改群发分组 · " + existingProf.name : "新建群发分组",
      '<div class="form-group">' +
        '<label class="form-label"><span>分组代号 <span class="tag-required">必填</span></span></label>' +
        '<input type="text" class="input mono" id="modal-prof-name" value="' +
        escapeHtml(isEdit ? existingProf.name : "") +
        '" placeholder="例如：work 或 urgent（发消息时指定这个名字即可）" ' +
        (isEdit ? "disabled" : "") +
        " required /></div>" +
        '<div class="form-group">' +
        '<label class="form-label"><span>勾选这个分组要发往哪些地方 <span class="tag-required">至少勾 1 个</span></span></label>' +
        '<div class="pill-selector">' +
        renderChPills("prof-prim-chk", primSet) +
        "</div></div>" +
        '<details class="advanced-fold">' +
        "<summary><span>展开更多选填项（备注、失败备用、防重复方式、超时换备用方式再催）</span>" +
        SVGS.chevronDown +
        "</summary>" +
        '<div class="advanced-fold-body">' +
        '<div class="form-group">' +
        '<label class="form-label">一句话备注说明 <span class="tag-optional">选填</span></label>' +
        '<input type="text" class="input" id="modal-prof-desc" value="' +
        escapeHtml(isEdit ? existingProf.description : "") +
        '" placeholder="例如：重要报警同时发手机和邮箱" /></div>' +
        '<div class="form-group">' +
        '<label class="form-label">万一上面没发通，自动改发给谁？ <span class="tag-optional">选填</span></label>' +
        '<div class="pill-selector">' +
        renderChPills("prof-fail-chk", failSet) +
        "</div></div>" +
        '<div class="form-grid">' +
        '<div class="form-group">' +
        '<label class="form-label">防重复刷屏间隔（秒）</label>' +
        '<input type="number" min="0" class="input mono" id="modal-prof-dedup" value="' +
        escapeHtml(isEdit ? existingProf.dedup_window_seconds : 60) +
        '" /></div>' +
        '<div class="form-group">' +
        '<label class="form-label">防重复判断方式</label>' +
        '<select class="select" id="modal-prof-dedup-mode">' +
        '<option value="smart" ' + (curDedupMode === "smart" ? "selected" : "") + ">相似内容不重复发（自动忽略时间、编号等变化）</option>" +
        '<option value="exact" ' + (curDedupMode === "exact" ? "selected" : "") + ">文字完全一模一样才拦截</option>" +
        "</select></div></div>" +
        '<div class="optin-box" style="margin-top:8px;">' +
        '<div class="optin-box-head"><div><strong>重要通知没点“收到”时，自动换备用方式再催我</strong>' +
        '<div class="form-hint">超过设定时间还没点“我已收到”，自动改用下方备用方式再次提醒</div></div>' +
        '<label class="switch"><input type="checkbox" id="modal-prof-esc-enabled" ' +
        (isEdit && existingProf.escalation_enabled ? "checked" : "") +
        ' /><span class="switch-slider"></span></label></div>' +
        '<div id="modal-prof-esc-body" style="display:' +
        (isEdit && existingProf.escalation_enabled ? "" : "none") +
        ';">' +
        '<div class="form-group" style="margin-bottom:6px;"><label class="form-label">多久没点“收到”就开始催我？（秒）</label>' +
        '<input type="number" min="10" class="input mono" id="modal-prof-esc-timeout" value="' +
        escapeHtml(isEdit ? existingProf.escalation_ack_timeout_seconds || 180 : 180) +
        '" /></div>' +
        '<div class="form-group" style="margin-bottom:0;"><label class="form-label">超时没点“收到”时，换哪种备用方式再催我？</label>' +
        '<div class="pill-selector">' +
        renderChPills("prof-esc-chk", escSet) +
        "</div></div></div></div>" +
        '<div class="form-group">' +
        '<label class="form-label">收到哪种消息自动让 AI 看报错？</label>' +
        '<div class="pill-selector">' +
        lvlPills +
        "</div></div>" +
        '<div class="switch-row"><span>夜间睡觉免打扰时段自动静音暂存</span>' +
        '<label class="switch"><input type="checkbox" id="modal-prof-dnd" ' +
        (!isEdit || existingProf.respect_dnd ? "checked" : "") +
        ' /><span class="switch-slider"></span></label></div>' +
        "</div></details>",
      '<button type="button" class="btn" id="btn-prof-cancel">取消</button>' +
        '<button type="button" class="btn btn-primary" id="btn-prof-save">保存分组</button>'
    );

    syncOptinBoxVisibility("modal-prof-esc-enabled", "modal-prof-esc-body");
    if ($("modal-prof-esc-enabled")) {
      $("modal-prof-esc-enabled").addEventListener("change", function () {
        syncOptinBoxVisibility("modal-prof-esc-enabled", "modal-prof-esc-body");
      });
    }

    $("btn-prof-cancel").addEventListener("click", closeModal);
    $("btn-prof-save").addEventListener("click", async function () {
      const name = $("modal-prof-name").value.trim();
      if (!name) {
        showToast("请先填一个分组代号", "warning");
        return;
      }
      const payload = {
        name: name,
        description: $("modal-prof-desc").value.trim(),
        channel_ids: Array.from(document.querySelectorAll(".prof-prim-chk:checked")).map(function (el) { return el.value; }),
        failover_channel_ids: Array.from(document.querySelectorAll(".prof-fail-chk:checked")).map(function (el) { return el.value; }),
        dedup_window_seconds: Number($("modal-prof-dedup").value || 0),
        dedup_mode: $("modal-prof-dedup-mode").value || "smart",
        escalation_enabled: $("modal-prof-esc-enabled").checked,
        escalation_ack_timeout_seconds: Math.max(10, Number($("modal-prof-esc-timeout").value || 180)),
        escalation_channel_ids: Array.from(document.querySelectorAll(".prof-esc-chk:checked")).map(function (el) { return el.value; }),
        respect_dnd: $("modal-prof-dnd").checked,
        trigger_agent_on_levels: Array.from(document.querySelectorAll(".prof-lvl-chk:checked")).map(function (el) { return el.value; }),
      };

      try {
        if (isEdit) {
          await apiFetch("/api/v1/profiles/" + encodeURIComponent(name), { method: "PUT", body: payload });
          showToast("分组已更新", "success");
        } else {
          await apiFetch("/api/v1/profiles", { method: "POST", body: payload });
          showToast("新分组已创建", "success");
        }
        closeModal();
        await loadRoutingAndSettings();
        await loadDashboardStats();
      } catch (err) {
        showToast("保存失败: " + err.message, "error");
      }
    });
  }

  // --- Smart Keyword Filter & Escalation Rules ---
  function renderRulesList() {
    const box = $("rules-list-container");
    if (!box) return;
    if (!state.rules.length) {
      box.innerHTML = renderEmptyStateHtml({
        icon: "filter",
        compact: true,
        title: "还没有过滤或升级规则",
        desc: "点右上角两个「快捷模板」可一键生成常用规则，屏蔽噪音或把紧急词升级为强提醒。",
      });
      return;
    }

    const actionLabels = {
      drop: '<span class="badge">静默屏蔽</span>',
      upgrade_critical: '<span class="badge level-critical">升级为紧急呼叫（穿透免打扰）</span>',
      set_level: '<span class="badge level-warning">调整重要程度</span>',
      route: '<span class="badge level-info">转发到指定地方</span>',
    };

    box.innerHTML = state.rules
      .map(function (r) {
        const kwPills = (r.keywords || [])
          .map(function (k) { return "<code>" + escapeHtml(k) + "</code>"; })
          .join(" ");
        const tone = r.action === "upgrade_critical" ? "danger" : r.action === "route" ? "info" : "neutral";
        return (
          '<div class="list-row-card ' +
          (r.enabled ? "" : "disabled") +
          '">' +
          '<div class="list-row-main">' +
          '<span class="entity-icon tone-' +
          tone +
          '">' +
          (ICONS ? ICONS.renderUi("filter") : "") +
          "</span>" +
          '<div class="list-row-body">' +
          '<div class="list-row-title">' +
          '<span class="status-dot ' +
          (r.enabled ? "online" : "") +
          '"></span><span>' +
          escapeHtml(r.name) +
          "</span></div>" +
          '<div class="list-row-meta">' +
          "<span>包含关键词：</span>" +
          kwPills +
          "<span>→</span>" +
          (actionLabels[r.action] || escapeHtml(r.action)) +
          "</div></div></div>" +
          '<div class="list-row-actions">' +
          '<label class="switch" title="启用或暂停"><input type="checkbox" class="rule-toggle-chk" data-id="' +
          escapeHtml(r.id) +
          '" ' +
          (r.enabled ? "checked" : "") +
          ' /><span class="switch-slider"></span></label>' +
          '<button type="button" class="btn btn-sm rule-btn-edit" data-id="' +
          escapeHtml(r.id) +
          '">编辑</button>' +
          '<button type="button" class="btn btn-sm btn-icon btn-danger rule-btn-del" title="删除规则" aria-label="删除规则" data-id="' +
          escapeHtml(r.id) +
          '">' +
          SVGS.trash +
          "</button></div></div>"
        );
      })
      .join("");

    box.querySelectorAll(".rule-toggle-chk").forEach(function (chk) {
      chk.addEventListener("change", async function () {
        try {
          await apiFetch("/api/v1/rules/" + encodeURIComponent(chk.getAttribute("data-id")), {
            method: "PUT",
            body: { enabled: chk.checked },
          });
          await loadRoutingAndSettings();
        } catch (err) {
          chk.checked = !chk.checked;
          showToast("更新失败: " + err.message, "error");
        }
      });
    });

    box.querySelectorAll(".rule-btn-edit").forEach(function (btn) {
      btn.addEventListener("click", function () {
        const r = state.rules.find(function (x) { return x.id === btn.getAttribute("data-id"); });
        if (r) openRuleModal(r);
      });
    });

    box.querySelectorAll(".rule-btn-del").forEach(function (btn) {
      btn.addEventListener("click", async function () {
        const id = btn.getAttribute("data-id");
        const ok = await confirmAction({
          title: "删除过滤规则",
          message: "确定删除这条关键词过滤或升级规则吗？",
        });
        if (!ok) return;
        try {
          await apiFetch("/api/v1/rules/" + encodeURIComponent(id), { method: "DELETE" });
          showToast("规则已删除", "success");
          await loadRoutingAndSettings();
        } catch (err) {
          showToast("删除失败: " + err.message, "error");
        }
      });
    });
  }

  function openRuleModal(existingRule) {
    const isEdit = Boolean(existingRule);
    const currAction = isEdit ? existingRule.action : "drop";
    const currField = isEdit ? existingRule.match_field : "any";
    const kwStr = isEdit ? (existingRule.keywords || []).join(", ") : "";

    openModal(
      isEdit ? "修改规则 · " + existingRule.name : "添加关键词屏蔽或紧急升级规则",
      '<div class="form-group">' +
        '<label class="form-label">给规则起个名字 <span class="tag-required">必填</span></label>' +
        '<input type="text" class="input" id="modal-rule-name" value="' +
        escapeHtml(isEdit ? existingRule.name : "") +
        '" placeholder="例如：半夜磁盘满强制叫醒 / 屏蔽测试消息" /></div>' +
        '<div class="form-group">' +
        '<label class="form-label">包含哪些关键词时触发？（多个词用逗号隔开，命中任意一个即生效） <span class="tag-required">必填</span></label>' +
        '<input type="text" class="input" id="modal-rule-keywords" value="' +
        escapeHtml(kwStr) +
        '" placeholder="例如：磁盘已满, No space left, Out of memory, 欠费" /></div>' +
        '<div class="form-grid">' +
        '<div class="form-group">' +
        '<label class="form-label">执行动作</label>' +
        '<select class="select" id="modal-rule-action">' +
        '<option value="drop" ' + (currAction === "drop" ? "selected" : "") + ">直接拦截屏蔽，不发通知</option>" +
        '<option value="upgrade_critical" ' + (currAction === "upgrade_critical" ? "selected" : "") + ">自动升级为「紧急呼叫」（无视夜间免打扰响铃）</option>" +
        "</select></div>" +
        '<div class="form-group">' +
        '<label class="form-label">检查范围</label>' +
        '<select class="select" id="modal-rule-field">' +
        '<option value="any" ' + (currField === "any" ? "selected" : "") + ">标题或正文任意位置</option>" +
        '<option value="title" ' + (currField === "title" ? "selected" : "") + ">只看标题</option>" +
        '<option value="content" ' + (currField === "content" ? "selected" : "") + ">只看正文</option>" +
        "</select></div></div>",
      '<button type="button" class="btn" id="btn-rule-cancel">取消</button>' +
        '<button type="button" class="btn btn-primary" id="btn-rule-save">保存规则</button>'
    );

    $("btn-rule-cancel").addEventListener("click", closeModal);
    $("btn-rule-save").addEventListener("click", async function () {
      const name = $("modal-rule-name").value.trim();
      const kws = $("modal-rule-keywords")
        .value.split(/[,，]/)
        .map(function (s) { return s.trim(); })
        .filter(Boolean);
      if (!name || !kws.length) {
        showToast("请填好规则名字和至少一个关键词", "warning");
        return;
      }
      const action = $("modal-rule-action").value;
      const payload = {
        name: name,
        enabled: isEdit ? existingRule.enabled : true,
        keywords: kws,
        match_field: $("modal-rule-field").value,
        action: action,
        force_analyze: action === "upgrade_critical",
      };
      try {
        if (isEdit) {
          await apiFetch("/api/v1/rules/" + encodeURIComponent(existingRule.id), {
            method: "PUT",
            body: payload,
          });
        } else {
          await apiFetch("/api/v1/rules", { method: "POST", body: payload });
        }
        closeModal();
        showToast("规则已保存生效", "success");
        await loadRoutingAndSettings();
      } catch (err) {
        showToast("保存失败: " + err.message, "error");
      }
    });
  }

  async function addQuickPresetRule(kind) {
    const payload =
      kind === "drop"
        ? {
            name: "屏蔽日常测试与心跳废话",
            enabled: true,
            keywords: ["测试消息", "healthcheck", "广告推广"],
            match_field: "any",
            action: "drop",
          }
        : {
            name: "危险故障词自动穿透免打扰强制响铃",
            enabled: true,
            keywords: ["磁盘已满", "No space left", "Out of memory", "欠费停机", "宕机"],
            match_field: "any",
            action: "upgrade_critical",
            force_analyze: true,
          };
    try {
      await apiFetch("/api/v1/rules", { method: "POST", body: payload });
      showToast("已一键添加规则，可随时点「修改」调整关键词", "success");
      await loadRoutingAndSettings();
    } catch (err) {
      showToast("添加失败: " + err.message, "error");
    }
  }

  // -------------------------------------------------------------------------
  // 3B. Dead Man's Switch / Heartbeat Watchdogs
  // -------------------------------------------------------------------------
  function formatIntervalFriendly(sec) {
    const s = Number(sec || 3600);
    if (s % 86400 === 0) return "每 " + s / 86400 + " 天";
    if (s % 3600 === 0) return "每 " + s / 3600 + " 小时";
    if (s % 60 === 0) return "每 " + s / 60 + " 分钟";
    return "每 " + s + " 秒";
  }

  async function loadWatchdogs() {
    try {
      state.watchdogs = (await apiFetch("/api/v1/watchdogs")) || [];
      renderWatchdogsList();
      await loadDashboardStats();
    } catch (err) {
      showToast("加载看门狗失败: " + err.message, "error");
    }
  }

  function renderWatchdogsList() {
    const box = $("watchdogs-list-container");
    if (!box) return;
    if (!state.watchdogs.length) {
      box.innerHTML =
        '<div style="grid-column:1/-1;">' +
        renderEmptyStateHtml({
          icon: "clock",
          title: "还没有防失联看门狗任务",
          desc: "点右上角「快捷创建：每日备份检查」立刻体验，定时脚本超时未报到时自动报警。",
        }) +
        "</div>";
      return;
    }

    const statusMap = {
      waiting_first_ping: '<span class="badge level-info">等待首次报到</span>',
      healthy: '<span class="badge level-success">按时报到正常</span>',
      overdue: '<span class="badge level-critical">已超时失联</span>',
      paused: '<span class="badge">已暂停</span>',
    };

    box.innerHTML = state.watchdogs
      .map(function (wd) {
        const pingUrl = wd.ping_url || window.location.origin + "/ping/" + wd.slug;
        const tone = wd.status === "overdue" ? "danger" : wd.status === "healthy" ? "success" : "info";
        return (
          '<div class="channel-card ' +
          (wd.enabled ? "" : "disabled") +
          '">' +
          "<div>" +
          '<div class="channel-card-top">' +
          '<div class="entity-title-row">' +
          '<span class="entity-icon tone-' +
          tone +
          '">' +
          (ICONS ? ICONS.renderUi("clock") : "") +
          "</span>" +
          '<div style="min-width:0;">' +
          '<h3 class="channel-name">' +
          escapeHtml(wd.name) +
          "</h3>" +
          '<div style="margin-top:6px;display:flex;gap:6px;align-items:center;flex-wrap:wrap;">' +
          (statusMap[wd.status] || escapeHtml(wd.status)) +
          '<span class="badge">' +
          escapeHtml(formatIntervalFriendly(wd.interval_seconds)) +
          "检查一次</span></div></div></div>" +
          '<button type="button" class="btn btn-sm btn-icon btn-danger wd-btn-del" data-id="' +
          escapeHtml(wd.id) +
          '" title="删除" aria-label="删除">' +
          SVGS.trash +
          "</button></div>" +
          '<div style="margin-top:10px;font-size:12px;color:var(--text-tertiary);">' +
          "上次报到：" +
          (wd.last_ping_at ? escapeHtml(formatTime(wd.last_ping_at)) : "尚未收到报到（访问下方网址即激活）") +
          "</div>" +
          '<div class="input-with-btn" style="margin-top:8px;">' +
          '<input type="text" class="input mono" value="' +
          escapeHtml(pingUrl) +
          '" readonly style="font-size:11.5px;height:30px;" />' +
          '<button type="button" class="btn btn-sm wd-btn-copy" data-url="' +
          escapeHtml(pingUrl) +
          '">复制网址</button></div></div>' +
          '<div class="channel-actions">' +
          '<button type="button" class="btn btn-sm btn-subtle wd-btn-ping" data-id="' +
          escapeHtml(wd.id) +
          '">模拟报到一次</button>' +
          '<button type="button" class="btn btn-sm wd-btn-edit" data-id="' +
          escapeHtml(wd.id) +
          '">编辑</button></div></div>'
        );
      })
      .join("");

    box.querySelectorAll(".wd-btn-copy").forEach(function (b) {
      b.addEventListener("click", function () {
        copyText(b.getAttribute("data-url"), "报到网址");
      });
    });

    box.querySelectorAll(".wd-btn-ping").forEach(function (b) {
      b.addEventListener("click", async function () {
        try {
          await apiFetch("/api/v1/watchdogs/" + encodeURIComponent(b.getAttribute("data-id")) + "/ping", {
            method: "POST",
            body: { note: "网页手动测试报到" },
          });
          showToast("报到成功！状态已更新为正常，从现在开始倒计时监控", "success");
          await loadWatchdogs();
        } catch (err) {
          showToast("报到失败: " + err.message, "error");
        }
      });
    });

    box.querySelectorAll(".wd-btn-edit").forEach(function (b) {
      b.addEventListener("click", function () {
        const wd = state.watchdogs.find(function (x) { return x.id === b.getAttribute("data-id"); });
        if (wd) openWatchdogModal(wd);
      });
    });

    box.querySelectorAll(".wd-btn-del").forEach(function (b) {
      b.addEventListener("click", async function () {
        const ok = await confirmAction({
          title: "删除看门狗任务",
          message: "确定删除这个防失联看门狗任务吗？",
        });
        if (!ok) return;
        try {
          await apiFetch("/api/v1/watchdogs/" + encodeURIComponent(b.getAttribute("data-id")), {
            method: "DELETE",
          });
          showToast("已删除", "success");
          await loadWatchdogs();
        } catch (err) {
          showToast("删除失败: " + err.message, "error");
        }
      });
    });
  }

  function openWatchdogModal(existingWd) {
    const isEdit = Boolean(existingWd);
    const curSec = isEdit ? existingWd.interval_seconds : 86400;

    openModal(
      isEdit ? "修改看门狗 · " + existingWd.name : "添加防失联看门狗任务",
      '<div class="guide-callout">' +
        "创建后会生成一个专属「报到网址」。只要在你的定时任务脚本末尾加一行 <code>curl 报到网址</code>，以后一旦脚本没按时跑完或电脑断电，软件就会主动给你发紧急警报！" +
        "</div>" +
        '<div class="form-group">' +
        '<label class="form-label">你要监控什么任务？ <span class="tag-required">必填</span></label>' +
        '<input type="text" class="input" id="modal-wd-name" value="' +
        escapeHtml(isEdit ? existingWd.name : "") +
        '" placeholder="例如：每日凌晨数据库备份 / 家里 NAS 在线心跳" /></div>' +
        '<div class="form-grid">' +
        '<div class="form-group">' +
        '<label class="form-label">要求多久至少报到一次？（秒）</label>' +
        '<select class="select" id="modal-wd-preset">' +
        '<option value="300" ' + (curSec === 300 ? "selected" : "") + ">每 5 分钟（适合高频服务心跳）</option>" +
        '<option value="3600" ' + (curSec === 3600 ? "selected" : "") + ">每 1 小时（适合整点定时任务）</option>" +
        '<option value="86400" ' + (curSec === 86400 ? "selected" : "") + ">每 24 小时（适合每日定时备份）</option>" +
        '<option value="custom" ' + ([300, 3600, 86400].indexOf(curSec) === -1 ? "selected" : "") + ">自定义秒数</option>" +
        "</select></div>" +
        '<div class="form-group">' +
        '<label class="form-label">具体间隔秒数</label>' +
        '<input type="number" min="10" class="input mono" id="modal-wd-sec" value="' +
        escapeHtml(String(curSec)) +
        '" /></div></div>' +
        '<details class="advanced-fold">' +
        "<summary><span>更多选填设置（宽限时间、自定义网址后缀）</span>" +
        SVGS.chevronDown +
        "</summary>" +
        '<div class="advanced-fold-body"><div class="form-grid">' +
        '<div class="form-group"><label class="form-label">允许晚到几秒再报警（宽限期）</label>' +
        '<input type="number" min="0" class="input mono" id="modal-wd-grace" value="' +
        escapeHtml(String(isEdit ? existingWd.grace_seconds : 300)) +
        '" /></div>' +
        '<div class="form-group"><label class="form-label">自定义网址后缀 <span class="tag-optional">留空自动随机生成</span></label>' +
        '<input type="text" class="input mono" id="modal-wd-slug" value="' +
        escapeHtml(isEdit ? existingWd.slug : "") +
        '" placeholder="例如 daily-backup" /></div>' +
        "</div></div></details>",
      '<button type="button" class="btn" id="btn-wd-cancel">取消</button>' +
        '<button type="button" class="btn btn-primary" id="btn-wd-save">保存任务</button>'
    );

    $("modal-wd-preset").addEventListener("change", function (ev) {
      if (ev.target.value !== "custom") {
        $("modal-wd-sec").value = ev.target.value;
      }
    });
    $("btn-wd-cancel").addEventListener("click", closeModal);
    $("btn-wd-save").addEventListener("click", async function () {
      const name = $("modal-wd-name").value.trim();
      if (!name) {
        showToast("请先填写任务名称", "warning");
        return;
      }
      const payload = {
        name: name,
        slug: $("modal-wd-slug").value.trim(),
        interval_seconds: Math.max(10, Number($("modal-wd-sec").value || 3600)),
        grace_seconds: Math.max(0, Number($("modal-wd-grace").value || 300)),
        enabled: true,
      };
      try {
        if (isEdit) {
          await apiFetch("/api/v1/watchdogs/" + encodeURIComponent(existingWd.id), {
            method: "PUT",
            body: payload,
          });
        } else {
          await apiFetch("/api/v1/watchdogs", { method: "POST", body: payload });
        }
        closeModal();
        showToast("看门狗已保存！复制卡片上的报到网址放进脚本末尾即可", "success");
        await loadWatchdogs();
      } catch (err) {
        showToast("保存失败: " + err.message, "error");
      }
    });
  }

  // --- Dual-Tab Switcher & Zero-Code Auto-Monitor Engine ---
  const WATCHER_SCENARIO_TEMPLATES = [
    {
      id: "price",
      iconKey: "shoppingBag",
      tone: "warning",
      title: "盯商品降价 / 补货",
      sub: "降价或有货时自动发手机",
      watcher_type: "webpage",
      name: "盯商品降价 / 补货",
      interval_seconds: 300,
      level: "info",
      config: {
        _semantic: "判断页面商品是否降价或已恢复有货，如果有货或低于目标价就通知我",
      },
    },
    {
      id: "notice",
      iconKey: "megaphone",
      tone: "info",
      title: "盯学校 / 官网新通知",
      sub: "出了新公告或录取名单就报",
      watcher_type: "webpage",
      name: "盯官网最新通知",
      interval_seconds: 600,
      level: "info",
      config: {
        _semantic: "对比上次页面内容，判断是否发布了新的公告、录取或重要通知",
      },
    },
    {
      id: "gpu",
      iconKey: "cpu",
      tone: "success",
      title: "实验室显卡空了叫我",
      sub: "显存空出后第一时间抢卡",
      watcher_type: "gpu_idle",
      name: "实验室显卡空闲提醒",
      interval_seconds: 60,
      level: "success",
      config: {
        mode: "idle",
        threshold_pct: 15,
        idle_minutes: 3,
      },
    },
    {
      id: "images",
      iconKey: "image",
      tone: "brand",
      title: "文件夹有新图自动发手机",
      sub: "新截图或渲染图带原图推送",
      watcher_type: "file_dir",
      name: "文件夹新图自动发手机",
      interval_seconds: 30,
      level: "info",
      config: {
        glob_pattern: "*",
        attach_image: true,
      },
    },
    {
      id: "logs",
      iconKey: "fileText",
      tone: "danger",
      title: "软件出报错了通知我",
      sub: "盯日志文件，崩溃立刻告警",
      watcher_type: "log_stream",
      name: "软件报错实时提醒",
      interval_seconds: 15,
      level: "error",
      config: {
        pattern: "(?i)(ERROR|ERR\\b|Traceback|Exception|Panic|Fatal|CRITICAL|OutOfMemory|OOM|Killed)",
        context_lines: 2,
        trigger_agent: false,
      },
    },
    {
      id: "api",
      iconKey: "barChart",
      tone: "info",
      title: "盯数据接口里的数字",
      sub: "一键读取字段，点一下就能盯",
      watcher_type: "json_api",
      name: "盯接口数值变化",
      interval_seconds: 120,
      level: "info",
      config: {
        operator: "changed",
      },
    },
  ];

  const LOG_STREAM_PRESETS = [
    { id: "err", label: "普通报错 (ERROR)", pattern: "ERROR|ERR\\b", testRe: /error|err\\b/i },
    { id: "trace", label: "崩溃堆栈 (Traceback / Exception)", pattern: "Traceback|Exception|Panic|Fatal", testRe: /traceback|exception|panic|fatal/i },
    { id: "crit", label: "严重致命与内存不足 (CRITICAL / OOM)", pattern: "CRITICAL|OutOfMemory|OOM|Killed", testRe: /critical|outofmemory|oom|killed/i },
  ];

  function switchWatchdogTab(tabName) {
    state.wdSubTab = tabName === "active" ? "active" : "passive";
    document.querySelectorAll("#watchdog-subtabs .subview-btn").forEach(function (b) {
      b.classList.toggle("active", b.getAttribute("data-wdtab") === state.wdSubTab);
    });
    if ($("wd-pane-passive")) {
      $("wd-pane-passive").style.display = state.wdSubTab === "passive" ? "block" : "none";
    }
    if ($("wd-pane-active")) {
      $("wd-pane-active").style.display = state.wdSubTab === "active" ? "block" : "none";
    }
    if (state.wdSubTab === "active") {
      loadWatchers();
    } else {
      loadWatchdogs();
    }
  }

  async function loadWatchers() {
    try {
      state.watchers = (await apiFetch("/api/v1/watchers")) || [];
      renderWatchersList();
      await loadDashboardStats();
    } catch (err) {
      showToast("加载自动盯梢任务失败: " + err.message, "error");
    }
  }

  function renderWatchersList() {
    const box = $("watchers-list-container");
    if (!box) return;
    if (!state.watchers.length) {
      box.innerHTML =
        '<div style="grid-column:1/-1;">' +
        renderEmptyStateHtml({
          icon: "activity",
          title: "还没有自动盯梢任务",
          desc: "点右上角「新建盯梢任务」，套用模板即可盯网页降价、官网通知、显卡空闲、文件夹新图或软件报错。",
        }) +
        "</div>";
      return;
    }

    const stMap = {
      idle: '<span class="badge">待检测</span>',
      healthy: '<span class="badge level-success">正常无异常</span>',
      triggered: '<span class="badge level-warning">已触发提醒</span>',
      error: '<span class="badge level-error">检测出错</span>',
      paused: '<span class="badge">已暂停</span>',
    };

    box.innerHTML = state.watchers
      .map(function (w) {
        const meta = WATCHER_TYPE_META[w.watcher_type] || { label: w.watcher_type, badge: w.watcher_type };
        const cfg = w.config || {};
        const targetPreview =
          cfg.url ||
          cfg.dir_path ||
          cfg.file_path ||
          cfg.hostname ||
          (w.watcher_type === "gpu_idle"
            ? "本机 NVIDIA 显卡（" + (cfg.mode === "overheat" ? "高温预警" : "空闲上机提醒") + "）"
            : "");
        return (
          '<div class="channel-card ' +
          (w.enabled ? "" : "disabled") +
          '" data-wid="' +
          escapeHtml(w.id) +
          '">' +
          "<div>" +
          '<div class="channel-card-top">' +
          '<div class="entity-title-row">' +
          renderWatcherBadge(w.watcher_type) +
          '<div style="min-width:0;">' +
          '<h3 class="channel-name">' +
          '<span class="status-dot ' +
          (w.enabled ? "online" : "") +
          '"></span><span>' +
          escapeHtml(w.name) +
          "</span></h3>" +
          '<div class="channel-meta">' +
          '<span class="badge level-info">' +
          escapeHtml(meta.badge) +
          "</span>" +
          (stMap[w.status] || '<span class="badge">' + escapeHtml(w.status) + "</span>") +
          '<span class="badge">' +
          escapeHtml(formatIntervalFriendly(w.interval_seconds)) +
          "</span></div></div></div>" +
          '<label class="switch" title="启用或暂停自动盯梢任务">' +
          '<input type="checkbox" class="wat-toggle-chk" data-id="' +
          escapeHtml(w.id) +
          '" ' +
          (w.enabled ? "checked" : "") +
          ' /><span class="switch-slider"></span></label></div>' +
          (targetPreview
            ? '<div class="mono" style="margin-top:8px;font-size:11.5px;color:var(--text-secondary);overflow:hidden;text-overflow:ellipsis;white-space:nowrap;" title="' +
              escapeHtml(targetPreview) +
              '">' +
              escapeHtml(targetPreview) +
              "</div>"
            : "") +
          (w.semantic_prompt
            ? '<div style="margin-top:5px;font-size:11.5px;color:var(--brand);">AI 提醒条件：' +
              escapeHtml(w.semantic_prompt) +
              "</div>"
            : "") +
          (w.last_error
            ? '<div class="inline-result-box" style="border-color:var(--danger-border);color:var(--danger-text);">错误：' +
              escapeHtml(w.last_error) +
              "</div>"
            : w.last_excerpt
            ? '<div class="inline-result-box">上次摘录：' +
              escapeHtml(String(w.last_excerpt).slice(0, 140)) +
              "</div>"
            : "") +
          '<div class="wat-check-out" data-id="' +
          escapeHtml(w.id) +
          '" style="display:none;"></div>' +
          "</div>" +
          '<div class="channel-actions">' +
          '<button type="button" class="btn btn-sm btn-subtle wat-btn-check" data-id="' +
          escapeHtml(w.id) +
          '">立即试跑</button>' +
          '<div style="display:flex;gap:6px;">' +
          '<button type="button" class="btn btn-sm wat-btn-edit" data-id="' +
          escapeHtml(w.id) +
          '">编辑</button>' +
          '<button type="button" class="btn btn-sm btn-icon btn-danger wat-btn-del" data-id="' +
          escapeHtml(w.id) +
          '" title="删除" aria-label="删除">' +
          SVGS.trash +
          "</button></div></div></div>"
        );
      })
      .join("");

    box.querySelectorAll(".wat-toggle-chk").forEach(function (chk) {
      chk.addEventListener("change", async function () {
        const id = chk.getAttribute("data-id");
        try {
          await apiFetch("/api/v1/watchers/" + encodeURIComponent(id), {
            method: "PUT",
            body: { enabled: chk.checked },
          });
          showToast(chk.checked ? "自动盯梢任务已开启" : "自动盯梢任务已暂停", "success");
          await loadWatchers();
        } catch (err) {
          chk.checked = !chk.checked;
          showToast("更新失败: " + err.message, "error");
        }
      });
    });

    box.querySelectorAll(".wat-btn-check").forEach(function (btn) {
      btn.addEventListener("click", async function () {
        const id = btn.getAttribute("data-id");
        const outEl = box.querySelector('.wat-check-out[data-id="' + id + '"]');
        btn.disabled = true;
        btn.textContent = "试跑中...";
        try {
          const res = await apiFetch("/api/v1/watchers/" + encodeURIComponent(id) + "/check", {
            method: "POST",
            body: {},
          });
          if (outEl) {
            outEl.style.display = "block";
            if (res.error) {
              outEl.innerHTML =
                '<div class="inline-result-box" style="border-color:var(--danger-border);color:var(--danger-text);">试跑出错：' +
                escapeHtml(res.error) +
                "</div>";
            } else {
              const badge = res.triggered
                ? '<span class="badge level-success">已触发并通知</span>'
                : res.changed
                ? '<span class="badge level-warning">有变化（未命中条件）</span>'
                : '<span class="badge">检测完成（无新变化 / 已记录初始内容）</span>';
              outEl.innerHTML =
                '<div class="inline-result-box">' +
                '<div style="display:flex;align-items:center;gap:6px;margin-bottom:4px;">' +
                badge +
                "</div>" +
                "<div>" +
                escapeHtml(String(res.excerpt || "无摘录内容").slice(0, 260)) +
                "</div></div>";
            }
          }
          showToast(res.error ? "试跑出现错误" : "试跑完成！已显示提取结果", res.error ? "warning" : "success");
          await loadDashboardStats();
        } catch (err) {
          showToast("试跑失败: " + err.message, "error");
        } finally {
          btn.disabled = false;
          btn.textContent = "立即试跑";
        }
      });
    });

    box.querySelectorAll(".wat-btn-edit").forEach(function (btn) {
      btn.addEventListener("click", function () {
        const w = state.watchers.find(function (x) { return x.id === btn.getAttribute("data-id"); });
        if (w) openWatcherModal(w);
      });
    });

    box.querySelectorAll(".wat-btn-del").forEach(function (btn) {
      btn.addEventListener("click", async function () {
        const ok = await confirmAction({
          title: "删除自动盯梢任务",
          message: "确定删除这个自动盯梢任务吗？",
        });
        if (!ok) return;
        try {
          await apiFetch("/api/v1/watchers/" + encodeURIComponent(btn.getAttribute("data-id")), {
            method: "DELETE",
          });
          showToast("已删除自动盯梢任务", "success");
          await loadWatchers();
        } catch (err) {
          showToast("删除失败: " + err.message, "error");
        }
      });
    });
  }

  function buildWatcherConfigFieldsHtml(wType, cfg) {
    const c = cfg || {};
    if (wType === "webpage") {
      return (
        '<div class="form-group">' +
        '<label class="form-label">要盯哪个网页？（填网址） <span class="tag-required">必填</span></label>' +
        '<div class="input-with-btn">' +
        '<input type="url" class="input mono" id="wat-cfg-url" value="' + escapeHtml(c.url || "") + '" placeholder="https://example.com/notice" />' +
        '<button type="button" class="btn btn-sm" id="btn-wat-preview-target">读取网址看看内容</button>' +
        "</div>" +
        '<div id="wat-preview-result" class="preview-result-box" style="display:none;"></div></div>' +
        '<div class="form-group">' +
        '<label class="form-label">用大白话写什么时候提醒你（选填，留空则网页一变就通知）</label>' +
        '<input type="text" class="input" id="wat-semantic-prompt" value="' + escapeHtml(c._semantic || "") + '" placeholder="例如：仅当价格低于 500 元或出现“有货”字样时才通知我" />' +
        '<span class="form-hint">网页没变化时不消耗任何额度；内容变了才请 AI 帮你判断，省钱防误报</span></div>'
      );
    }
    if (wType === "json_api") {
      const op = c.operator || "changed";
      const opLabels = {
        changed: "只要有变化就通知",
        "<": "小于 (<)",
        "<=": "小于等于 (<=)",
        ">": "大于 (>)",
        ">=": "大于等于 (>=)",
        "==": "等于 (==)",
        "!=": "不等于 (!=)",
        contains: "包含指定文字",
      };
      return (
        '<div class="form-group">' +
        '<label class="form-label">数据接口网址 <span class="tag-required">必填</span></label>' +
        '<div class="input-with-btn">' +
        '<input type="url" class="input mono" id="wat-cfg-url" value="' + escapeHtml(c.url || "") + '" placeholder="https://api.example.com/v1/price" />' +
        '<button type="button" class="btn btn-sm" id="btn-wat-preview-target">读取网址看看内容</button>' +
        "</div>" +
        '<div id="wat-preview-result" class="preview-result-box" style="display:none;"></div></div>' +
        '<div class="form-grid">' +
        '<div class="form-group"><label class="form-label">要盯的数据字段（点上方“读取网址”后可直接点选） <span class="tag-required">必填</span></label>' +
        '<input type="text" class="input mono" id="wat-cfg-field-path" value="' + escapeHtml(c.field_path || "") + '" placeholder="例如 data.price" /></div>' +
        '<div class="form-group"><label class="form-label">满足什么条件时提醒</label>' +
        '<select class="select" id="wat-cfg-operator">' +
        ["changed", "<", "<=", ">", ">=", "==", "!=", "contains"]
          .map(function (o) {
            return '<option value="' + escapeHtml(o) + '" ' + (op === o ? "selected" : "") + ">" + escapeHtml(opLabels[o] || o) + "</option>";
          })
          .join("") +
        "</select></div></div>" +
        '<div class="form-group"><label class="form-label">对比目标值（选“只要有变化就通知”可留空）</label>' +
        '<input type="text" class="input mono" id="wat-cfg-threshold" value="' + escapeHtml(c.threshold !== undefined && c.threshold !== null ? String(c.threshold) : "") + '" placeholder="例如 100 或 有货" /></div>'
      );
    }
    if (wType === "rss") {
      return (
        '<div class="form-group">' +
        '<label class="form-label">RSS / 订阅源网址 <span class="tag-required">必填</span></label>' +
        '<div class="input-with-btn">' +
        '<input type="url" class="input mono" id="wat-cfg-url" value="' + escapeHtml(c.url || "") + '" placeholder="https://example.com/feed.xml" />' +
        '<button type="button" class="btn btn-sm" id="btn-wat-preview-target">读取网址看看内容</button>' +
        "</div>" +
        '<div id="wat-preview-result" class="preview-result-box" style="display:none;"></div></div>' +
        '<div class="form-group">' +
        '<label class="form-label">每次最多推送几条新文章</label>' +
        '<input type="number" min="1" max="20" class="input mono" id="wat-cfg-max-items" value="' + escapeHtml(String(c.max_items_per_push || 5)) + '" /></div>'
      );
    }
    if (wType === "gpu_idle") {
      const mode = c.mode || "idle";
      return (
        '<div class="form-grid">' +
        '<div class="form-group"><label class="form-label">提醒模式</label>' +
        '<select class="select" id="wat-cfg-gpu-mode">' +
        '<option value="idle" ' + (mode === "idle" ? "selected" : "") + ">显卡空闲可上机时提醒</option>" +
        '<option value="overheat" ' + (mode === "overheat" ? "selected" : "") + ">显卡温度过高时预警</option>" +
        "</select></div>" +
        '<div class="form-group"><label class="form-label">指定哪张显卡 <span class="tag-optional">留空盯全部显卡</span></label>' +
        '<input type="number" min="0" class="input mono" id="wat-cfg-gpu-idx" value="' + escapeHtml(c.gpu_index !== undefined && c.gpu_index !== null ? String(c.gpu_index) : "") + '" placeholder="0" /></div>' +
        '<div class="form-group"><label class="form-label">显存低于多少 % 算空闲</label>' +
        '<input type="number" min="1" max="100" class="input mono" id="wat-cfg-gpu-thresh" value="' + escapeHtml(String(c.threshold_pct !== undefined ? c.threshold_pct : 15)) + '" /></div>' +
        '<div class="form-group"><label class="form-label">持续空闲几分钟 / 报警温度 (°C)</label>' +
        '<input type="number" min="0" class="input mono" id="wat-cfg-gpu-val2" value="' + escapeHtml(String(mode === "overheat" ? (c.temp_threshold !== undefined ? c.temp_threshold : 85) : (c.idle_minutes !== undefined ? c.idle_minutes : 3))) + '" /></div></div>'
      );
    }
    if (wType === "file_dir") {
      return (
        '<div class="form-group">' +
        '<label class="form-label">本机文件夹路径 <span class="tag-required">必填</span></label>' +
        '<input type="text" class="input mono" id="wat-cfg-dir-path" value="' + escapeHtml(c.dir_path || "") + '" placeholder="例如 G:\\captures 或 /data/renders" /></div>' +
        '<div class="form-grid">' +
        '<div class="form-group"><label class="form-label">只盯哪类文件（* 表示全部，如 *.png）</label>' +
        '<input type="text" class="input mono" id="wat-cfg-glob" value="' + escapeHtml(c.glob_pattern || "*") + '" placeholder="* 或 *.png" /></div>' +
        '<div class="form-group"><label class="form-label">发现新图片直接带图发手机</label>' +
        '<div class="switch-row" style="height:35px;padding:0 12px;"><span>自动附带原图</span>' +
        '<label class="switch"><input type="checkbox" id="wat-cfg-attach-img" ' + (c.attach_image !== false ? "checked" : "") + ' /><span class="switch-slider"></span></label></div></div></div>'
      );
    }
    if (wType === "log_stream") {
      const defaultPat = "(?i)(ERROR|ERR\\b|Traceback|Exception|Panic|Fatal|CRITICAL|OutOfMemory|OOM|Killed)";
      const curPat = c.pattern || defaultPat;
      const presetChecksHtml = LOG_STREAM_PRESETS.map(function (p) {
        const checked = !c.pattern || p.testRe.test(curPat);
        return (
          '<label class="pill-check">' +
          '<input type="checkbox" class="wat-log-preset" data-pat="' + escapeHtml(p.pattern) + '" ' + (checked ? "checked" : "") + " />" +
          "<span>" + escapeHtml(p.label) + "</span></label>"
        );
      }).join("");
      return (
        '<div class="form-group">' +
        '<label class="form-label">本机日志文件路径 <span class="tag-required">必填</span></label>' +
        '<input type="text" class="input mono" id="wat-cfg-file-path" value="' + escapeHtml(c.file_path || "") + '" placeholder="例如 G:\\project\\logs\\app.log" /></div>' +
        '<div class="form-group">' +
        '<label class="form-label">日志里出现哪些报错时发通知给你？</label>' +
        '<div class="log-preset-checks">' + presetChecksHtml + "</div></div>" +
        '<details class="advanced-fold" style="margin-bottom:12px;">' +
        "<summary><span>高级：自己写匹配规则（一般不用改）</span>" + SVGS.chevronDown + "</summary>" +
        '<div class="advanced-fold-body">' +
        '<div class="form-group" style="margin-bottom:0;">' +
        '<label class="form-label">自定义匹配规则</label>' +
        '<input type="text" class="input mono" id="wat-cfg-pattern" value="' + escapeHtml(curPat) + '" />' +
        "</div></div></details>" +
        '<div class="form-grid">' +
        '<div class="form-group"><label class="form-label">同时附上报错前后几行内容</label>' +
        '<input type="number" min="0" max="20" class="input mono" id="wat-cfg-ctx-lines" value="' + escapeHtml(String(c.context_lines !== undefined ? c.context_lines : 2)) + '" /></div>' +
        '<div class="form-group"><label class="form-label">发现报错后顺便请 AI 看原因</label>' +
        '<div class="switch-row" style="height:35px;padding:0 12px;"><span>自动交给 AI 分析</span>' +
        '<label class="switch"><input type="checkbox" id="wat-cfg-trig-agent" ' + (c.trigger_agent ? "checked" : "") + ' /><span class="switch-slider"></span></label></div></div></div>'
      );
    }
    // ssl_cert
    return (
      '<div class="form-grid">' +
      '<div class="form-group"><label class="form-label">网站域名 <span class="tag-required">必填</span></label>' +
      '<input type="text" class="input mono" id="wat-cfg-hostname" value="' + escapeHtml(c.hostname || "") + '" placeholder="例如 example.com" /></div>' +
      '<div class="form-group"><label class="form-label">端口 / 提前几天提醒续期</label>' +
      '<div style="display:flex;gap:6px;">' +
      '<input type="number" min="1" max="65535" class="input mono" id="wat-cfg-port" value="' + escapeHtml(String(c.port || 443)) + '" title="端口" />' +
      '<input type="number" min="1" max="180" class="input mono" id="wat-cfg-warn-days" value="' + escapeHtml(String(c.warn_days !== undefined ? c.warn_days : 14)) + '" title="提前提醒天数" />' +
      "</div></div></div>"
    );
  }

  function formatPreviewVal(v) {
    if (v === null || v === undefined) return "空";
    const s = typeof v === "object" ? JSON.stringify(v) : String(v);
    return s.length > 28 ? s.slice(0, 28) + "…" : s;
  }

  function bindWatcherDynamicEvents(wType) {
    const previewBtn = $("btn-wat-preview-target");
    const previewBox = $("wat-preview-result");
    if (previewBtn && previewBox) {
      previewBtn.addEventListener("click", async function () {
        const urlInp = $("wat-cfg-url");
        const urlVal = urlInp ? urlInp.value.trim() : "";
        if (!urlVal) {
          showToast("请先填好要读取的网址", "warning");
          return;
        }
        previewBtn.disabled = true;
        const origText = previewBtn.textContent;
        previewBtn.textContent = "读取中...";
        previewBox.style.display = "";
        previewBox.innerHTML = '<div style="font-size:12px;color:var(--text-tertiary);">正在连接网址读取内容...</div>';
        try {
          const res = await apiFetch("/api/v1/watchers/preview-target", {
            method: "POST",
            body: { watcher_type: wType, url: urlVal },
          });
          if (res && res.ok === false) {
            throw new Error(res.error || "无法读取该网址内容");
          }
          if (wType === "json_api") {
            const fields = Array.isArray(res && res.fields) ? res.fields : [];
            if (!fields.length) {
              previewBox.innerHTML =
                '<div style="font-size:12px;color:var(--warning-text);">已连通接口，但没有找到可点选的字段。</div>';
            } else {
              previewBox.innerHTML =
                '<div style="font-size:12px;font-weight:600;margin-bottom:6px;">已读取到 ' +
                fields.length +
                ' 个字段，点下面任意一个自动填入：</div>' +
                '<div class="preview-field-pills">' +
                fields
                  .map(function (f) {
                    return (
                      '<button type="button" class="preview-field-pill" data-fpath="' +
                      escapeHtml(f.path) +
                      '"><strong>' +
                      escapeHtml(f.path) +
                      "</strong> <span>(当前: " +
                      escapeHtml(formatPreviewVal(f.value)) +
                      ")</span></button>"
                    );
                  })
                  .join("") +
                "</div>";
              previewBox.querySelectorAll(".preview-field-pill").forEach(function (pill) {
                pill.addEventListener("click", function () {
                  const fp = pill.getAttribute("data-fpath");
                  if ($("wat-cfg-field-path")) {
                    $("wat-cfg-field-path").value = fp;
                  }
                  showToast("已为你填好要盯的字段：" + fp, "success");
                });
              });
            }
          } else if (wType === "rss") {
            const entries = Array.isArray(res && res.entries)
              ? res.entries
              : Array.isArray(res && res.items)
              ? res.items
              : [];
            if (!entries.length) {
              previewBox.innerHTML =
                '<div style="font-size:12px;color:var(--warning-text);">已连通订阅源，但暂时没解析出文章列表。</div>';
            } else {
              const itemsHtml = entries
                .slice(0, 3)
                .map(function (item, idx) {
                  const titleText = typeof item === "string" ? item : item.title || item.link || "(无标题)";
                  return "<div>" + (idx + 1) + ". " + escapeHtml(titleText) + "</div>";
                })
                .join("");
              previewBox.innerHTML =
                '<div style="font-size:12px;font-weight:600;margin-bottom:4px;">最新文章预览（前 3 篇）：</div>' +
                '<div class="preview-excerpt">' + itemsHtml + "</div>";
            }
          } else {
            const excerpt = (res && (res.excerpt || res.text)) || "（网页正文为空或需要登录才能查看）";
            previewBox.innerHTML =
              '<div style="font-size:12px;font-weight:600;margin-bottom:4px;">已成功抓到网页正文（前 300 字）：</div>' +
              '<div class="preview-excerpt">' +
              escapeHtml(excerpt) +
              "</div>";
          }
        } catch (err) {
          previewBox.innerHTML =
            '<div style="font-size:12px;color:var(--danger-text);">读取失败：' +
            escapeHtml(err.message) +
            "</div>";
        } finally {
          previewBtn.disabled = false;
          previewBtn.textContent = origText;
        }
      });
    }

    if (wType === "log_stream") {
      const patInp = $("wat-cfg-pattern");
      const presetChks = document.querySelectorAll("#modal-wat-dyn-cfg .wat-log-preset");
      if (patInp && presetChks.length) {
        presetChks.forEach(function (chk) {
          chk.addEventListener("change", function () {
            const parts = [];
            presetChks.forEach(function (c) {
              if (c.checked) parts.push(c.getAttribute("data-pat"));
            });
            if (parts.length) {
              patInp.value = "(?i)(" + parts.join("|") + ")";
            }
          });
        });
      }
    }
  }

  function collectWatcherConfigFields(wType) {
    let semanticPrompt = "";
    const cfg = {};
    if (wType === "webpage") {
      cfg.url = ($("wat-cfg-url").value || "").trim();
      semanticPrompt = ($("wat-semantic-prompt").value || "").trim();
    } else if (wType === "json_api") {
      cfg.url = ($("wat-cfg-url").value || "").trim();
      cfg.field_path = ($("wat-cfg-field-path").value || "").trim();
      cfg.operator = $("wat-cfg-operator").value;
      const thRaw = ($("wat-cfg-threshold").value || "").trim();
      if (thRaw !== "") {
        cfg.threshold = !Number.isNaN(Number(thRaw)) && thRaw !== "" ? Number(thRaw) : thRaw;
      }
    } else if (wType === "rss") {
      cfg.url = ($("wat-cfg-url").value || "").trim();
      cfg.max_items_per_push = Math.max(1, Number($("wat-cfg-max-items").value || 5));
    } else if (wType === "gpu_idle") {
      const mode = $("wat-cfg-gpu-mode").value;
      cfg.mode = mode;
      const idxRaw = ($("wat-cfg-gpu-idx").value || "").trim();
      if (idxRaw !== "") cfg.gpu_index = Number(idxRaw);
      cfg.threshold_pct = Number($("wat-cfg-gpu-thresh").value || 15);
      if (mode === "overheat") {
        cfg.temp_threshold = Number($("wat-cfg-gpu-val2").value || 85);
      } else {
        cfg.idle_minutes = Number($("wat-cfg-gpu-val2").value || 3);
      }
    } else if (wType === "file_dir") {
      cfg.dir_path = ($("wat-cfg-dir-path").value || "").trim();
      cfg.glob_pattern = ($("wat-cfg-glob").value || "*").trim() || "*";
      cfg.attach_image = $("wat-cfg-attach-img").checked;
    } else if (wType === "log_stream") {
      cfg.file_path = ($("wat-cfg-file-path").value || "").trim();
      cfg.pattern = ($("wat-cfg-pattern").value || "").trim();
      cfg.context_lines = Math.max(0, Number($("wat-cfg-ctx-lines").value || 2));
      cfg.trigger_agent = $("wat-cfg-trig-agent").checked;
    } else if (wType === "ssl_cert") {
      cfg.hostname = ($("wat-cfg-hostname").value || "").trim();
      cfg.port = Math.max(1, Number($("wat-cfg-port").value || 443));
      cfg.warn_days = Math.max(1, Number($("wat-cfg-warn-days").value || 14));
    }
    return { config: cfg, semantic_prompt: semanticPrompt };
  }

  function openWatcherModal(existingWat) {
    const isEdit = Boolean(existingWat);
    const activeType = isEdit ? existingWat.watcher_type : "webpage";
    const initCfg = isEdit
      ? Object.assign({}, existingWat.config || {}, { _semantic: existingWat.semantic_prompt || "" })
      : {};

    const typeOpts = Object.keys(WATCHER_TYPE_META)
      .map(function (k) {
        return (
          '<option value="' +
          escapeHtml(k) +
          '" ' +
          (k === activeType ? "selected" : "") +
          ">" +
          escapeHtml(WATCHER_TYPE_META[k].label) +
          "</option>"
        );
      })
      .join("");

    const profOpts =
      '<option value="">默认（发给所有开启的接收方式）</option>' +
      (state.profiles || [])
        .map(function (p) {
          const sel = isEdit && existingWat.profile === p.name ? "selected" : "";
          return '<option value="' + escapeHtml(p.name) + '" ' + sel + ">" + escapeHtml(p.name) + "</option>";
        })
        .join("");

    const topicOpts =
      '<option value="">不发给多人订阅频道</option>' +
      (state.topics || [])
        .map(function (t) {
          const sel = isEdit && existingWat.topic === t.slug ? "selected" : "";
          return '<option value="' + escapeHtml(t.slug) + '" ' + sel + ">" + escapeHtml(t.title + " (" + t.slug + ")") + "</option>";
        })
        .join("");

    const templatesHtml = !isEdit
      ? '<div class="form-group">' +
        '<label class="form-label">点一个常用场景，一键填好配置模板：</label>' +
        '<div class="scenario-templates-grid" id="wat-scenario-templates">' +
        WATCHER_SCENARIO_TEMPLATES.map(function (tpl) {
          return (
            '<button type="button" class="scenario-tpl-btn" data-wattpl="' + escapeHtml(tpl.id) + '">' +
            renderTemplateBadge(tpl.iconKey, tpl.tone) +
            '<span class="scenario-tpl-title">' + escapeHtml(tpl.title) + "</span>" +
            '<span class="scenario-tpl-sub">' + escapeHtml(tpl.sub) + "</span>" +
            "</button>"
          );
        }).join("") +
        "</div></div>"
      : "";

    openModal(
      isEdit ? "修改自动盯梢任务 · " + existingWat.name : "新建自动盯梢任务",
      templatesHtml +
        '<div class="guide-callout" id="wat-type-guide">' +
        escapeHtml((WATCHER_TYPE_META[activeType] || {}).desc || "") +
        "</div>" +
        '<div class="form-grid">' +
        '<div class="form-group"><label class="form-label">要盯哪种内容？</label>' +
        '<select class="select" id="modal-wat-type" ' + (isEdit ? "disabled" : "") + ">" +
        typeOpts +
        "</select></div>" +
        '<div class="form-group"><label class="form-label">给这个任务起个名字 <span class="tag-required">必填</span></label>' +
        '<input type="text" class="input" id="modal-wat-name" value="' +
        escapeHtml(isEdit ? existingWat.name : "") +
        '" placeholder="例如：官网降价提醒 / 实验室显卡空闲提醒" /></div></div>' +
        '<div id="modal-wat-dyn-cfg">' +
        buildWatcherConfigFieldsHtml(activeType, initCfg) +
        "</div>" +
        '<div class="form-grid">' +
        '<div class="form-group"><label class="form-label">隔多少秒检查一次（最低 15 秒）</label>' +
        '<input type="number" min="15" class="input mono" id="modal-wat-interval" value="' +
        escapeHtml(String(isEdit ? existingWat.interval_seconds : 300)) +
        '" /></div>' +
        '<div class="form-group"><label class="form-label">提醒重要程度</label>' +
        '<select class="select" id="modal-wat-level">' +
        ["info", "success", "warning", "error", "critical"]
          .map(function (lv) {
            const sel = (isEdit ? existingWat.level : "info") === lv ? "selected" : "";
            return '<option value="' + lv + '" ' + sel + ">" + escapeHtml(LEVEL_HUMAN_LABELS[lv] || lv) + "</option>";
          })
          .join("") +
        "</select></div></div>" +
        '<details class="advanced-fold"><summary><span>选填发给谁（群发分组 / 多人订阅频道）</span>' +
        SVGS.chevronDown +
        "</summary><div class='advanced-fold-body'><div class='form-grid'>" +
        '<div class="form-group"><label class="form-label">发给哪个群发分组</label>' +
        '<select class="select" id="modal-wat-profile">' + profOpts + "</select></div>" +
        '<div class="form-group"><label class="form-label">同时广播到多人订阅频道</label>' +
        '<select class="select" id="modal-wat-topic">' + topicOpts + "</select></div>" +
        "</div></div></details>" +
        '<div class="switch-row" style="margin-top:12px;">' +
        '<div><strong>保存后立即开始定时自动检查</strong><div class="form-hint">默认先关着，方便你保存后点卡片上的「立即试跑」先看看效果</div></div>' +
        '<label class="switch"><input type="checkbox" id="modal-wat-enabled" ' +
        (isEdit && existingWat.enabled ? "checked" : "") +
        ' /><span class="switch-slider"></span></label></div>',
      '<button type="button" class="btn" id="btn-wat-cancel">取消</button>' +
        '<button type="button" class="btn btn-primary" id="btn-wat-save">保存任务</button>'
    );

    bindWatcherDynamicEvents(activeType);

    if (!isEdit && $("wat-scenario-templates")) {
      $("wat-scenario-templates").querySelectorAll(".scenario-tpl-btn").forEach(function (btn) {
        btn.addEventListener("click", function () {
          const tplId = btn.getAttribute("data-wattpl");
          const tpl = WATCHER_SCENARIO_TEMPLATES.find(function (t) { return t.id === tplId; });
          if (!tpl) return;
          $("wat-scenario-templates").querySelectorAll(".scenario-tpl-btn").forEach(function (b) {
            b.classList.toggle("active", b === btn);
          });
          $("modal-wat-type").value = tpl.watcher_type;
          $("modal-wat-name").value = tpl.name;
          $("modal-wat-interval").value = String(tpl.interval_seconds);
          $("modal-wat-level").value = tpl.level || "info";
          $("wat-type-guide").textContent = (WATCHER_TYPE_META[tpl.watcher_type] || {}).desc || "";
          $("modal-wat-dyn-cfg").innerHTML = buildWatcherConfigFieldsHtml(tpl.watcher_type, tpl.config || {});
          bindWatcherDynamicEvents(tpl.watcher_type);
          showToast("已套用「" + tpl.title + "」模板，填好网址或路径即可保存", "info");
        });
      });
    }

    $("modal-wat-type").addEventListener("change", function (ev) {
      const nextType = ev.target.value;
      $("wat-type-guide").textContent = (WATCHER_TYPE_META[nextType] || {}).desc || "";
      $("modal-wat-dyn-cfg").innerHTML = buildWatcherConfigFieldsHtml(nextType, {});
      bindWatcherDynamicEvents(nextType);
    });

    $("btn-wat-cancel").addEventListener("click", closeModal);
    $("btn-wat-save").addEventListener("click", async function () {
      const name = $("modal-wat-name").value.trim();
      const wType = $("modal-wat-type").value;
      if (!name) {
        showToast("请先给这个盯梢任务起个名字", "warning");
        return;
      }
      const extracted = collectWatcherConfigFields(wType);
      const payload = {
        name: name,
        watcher_type: wType,
        enabled: $("modal-wat-enabled").checked,
        interval_seconds: Math.max(15, Number($("modal-wat-interval").value || 300)),
        config: extracted.config,
        semantic_prompt: extracted.semantic_prompt,
        level: $("modal-wat-level").value || "info",
        profile: $("modal-wat-profile").value || null,
        topic: $("modal-wat-topic").value || null,
      };
      try {
        if (isEdit) {
          await apiFetch("/api/v1/watchers/" + encodeURIComponent(existingWat.id), {
            method: "PUT",
            body: payload,
          });
          showToast("自动盯梢任务已更新", "success");
        } else {
          await apiFetch("/api/v1/watchers", { method: "POST", body: payload });
          showToast("自动盯梢任务已创建！可以先点「立即试跑」看看效果", "success");
        }
        closeModal();
        await loadWatchers();
      } catch (err) {
        showToast("保存失败: " + err.message, "error");
      }
    });
  }

  // -------------------------------------------------------------------------
  // 3C. Chat Bots Workbench & WeChat ClawBot QR Modal
  // -------------------------------------------------------------------------
  function updateWeChatFallbackChannelSelect(selectedId) {
    const sel = $("br-wechat-fallback");
    if (!sel) return;
    const prev = selectedId !== undefined ? selectedId : sel.value;
    sel.innerHTML =
      '<option value="">不设置备用提醒方式</option>' +
      (state.channels || [])
        .map(function (c) {
          return '<option value="' + escapeHtml(c.id) + '">' + escapeHtml(c.name) + "</option>";
        })
        .join("");
    sel.value = prev || "";
  }

  function updateOneBotReverseUrlDisplay() {
    const inp = $("br-onebot-reverse-url");
    if (!inp) return;
    const wsProto = window.location.protocol === "https:" ? "wss://" : "ws://";
    inp.value = wsProto + window.location.host + "/api/v1/bridges/onebot/ws";
  }

  function setBridgeBadge(elId, info) {
    const el = $(elId);
    if (!el) return;
    if (!info || !info.enabled) {
      el.className = "badge";
      el.textContent = "未启用";
      return;
    }
    if (info.running || info.connected) {
      el.className = "badge level-success";
      el.textContent = info.connected ? "在线已连接" : "运行中";
      return;
    }
    if (info.last_error || info.security_warning) {
      el.className = "badge level-warning";
      el.textContent = "待完善配置";
      return;
    }
    el.className = "badge level-info";
    el.textContent = "已启用";
  }

  function setBridgePickerDot(bridgeKey, info) {
    const dot = $("bridge-dot-" + bridgeKey);
    if (!dot) return;
    dot.classList.remove("online", "warn");
    if (!info) return;
    if (bridgeKey === "tunnel") {
      if (info.running && info.public_url) {
        dot.classList.add("online");
      } else if (info.error) {
        dot.classList.add("warn");
      }
      return;
    }
    const sender = info.last_unverified_sender;
    const hasUnverified = Boolean(sender && (sender.user_id || sender.chat_id));
    const hasWarn = Boolean(
      info.enabled && (hasUnverified || info.security_warning || info.last_error)
    );
    if (hasWarn) {
      dot.classList.add("warn");
    } else if (info.connected || info.running || info.active) {
      dot.classList.add("online");
    }
  }

  function renderUnverifiedSenderBanner(bridgeKey, bridgeData) {
    const slot = $("br-unverified-" + bridgeKey);
    if (!slot) return;
    const sender = bridgeData && bridgeData.last_unverified_sender;
    const uid = sender && (sender.user_id || sender.chat_id);
    if (!uid) {
      slot.style.display = "none";
      slot.innerHTML = "";
      return;
    }
    const displayName = sender.sender_name || uid;
    const sampleText = sender.sample_text || "你好";
    slot.style.display = "";
    slot.innerHTML =
      '<div class="unverified-sender-banner">' +
      '<div class="unverified-sender-text" style="display:flex;align-items:center;gap:8px;">' +
      '<span class="entity-icon sm tone-warning">' +
      SVGS.bellRing +
      "</span>" +
      "<span>刚刚收到来自「" +
      escapeHtml(displayName) +
      "」的消息：“" +
      escapeHtml(sampleText) +
      "” —— 这是你本人吗？</span>" +
      "</div>" +
      '<button type="button" class="btn btn-primary btn-sm" data-trust-bridge="' +
      escapeHtml(bridgeKey) +
      '">点此一键绑定为我本人</button>' +
      "</div>";
    const btn = slot.querySelector("[data-trust-bridge]");
    if (btn) {
      btn.addEventListener("click", async function () {
        btn.disabled = true;
        const origText = btn.textContent;
        btn.textContent = "绑定中...";
        try {
          await apiFetch(
            "/api/v1/bridges/" + encodeURIComponent(bridgeKey) + "/trust-last-sender",
            { method: "POST", body: {} }
          );
          showToast("已成功绑定你的账号！现在可以直接发消息控机了", "success");
          await loadBridgesWorkspace();
          await loadDashboardStats();
        } catch (err) {
          showToast("绑定失败: " + err.message, "error");
          btn.disabled = false;
          btn.textContent = origText;
        }
      });
    }
  }

  async function loadBridgesWorkspace() {
    updateOneBotReverseUrlDisplay();
    try {
      let data = null;
      try {
        data = await apiFetch("/api/v1/bridges/status");
      } catch (_) {
        data = await apiFetch("/api/v1/remote-bridge/status");
      }
      state.bridgesStatus = data || {};
      state.remoteBridge = data || {};
      renderAllBridgesUI();
      renderRemoteBridgeStatus();
    } catch (err) {
      showToast("加载聊天机器人状态失败: " + err.message, "error");
    }
  }

  function renderAllBridgesUI() {
    const data = state.bridgesStatus || {};
    const bridges = data.bridges || {};
    const tg = data.telegram || bridges.telegram || {};
    const tun = data.tunnel || {};

    if ($("chatops-enabled-input")) {
      $("chatops-enabled-input").checked = data.chatops_enabled !== false;
    }

    // 1. WeChat ClawBot
    const wc = bridges.wechat_clawbot || {};
    setBridgeBadge("bridge-status-wechat_clawbot", wc);
    setBridgePickerDot("wechat_clawbot", wc);
    renderUnverifiedSenderBanner("wechat_clawbot", wc);
    if ($("br-wechat-enabled")) $("br-wechat-enabled").checked = Boolean(wc.enabled);
    if ($("br-wechat-users")) $("br-wechat-users").value = (wc.allowed_user_ids || []).join(", ");
    updateWeChatFallbackChannelSelect(wc.wake_fallback_channel_id || "");
    if ($("br-wechat-bind-info")) {
      if (wc.has_bot_token || wc.ilink_user_id) {
        $("br-wechat-bind-info").innerHTML =
          '<span style="color:var(--success-text);font-weight:580;">已扫码绑定</span> · 用户 <code>' +
          escapeHtml(wc.ilink_user_id || wc.ilink_bot_id || "已授权") +
          "</code>" +
          (wc.active_sessions ? " · 活跃会话 " + wc.active_sessions : "");
      } else {
        $("br-wechat-bind-info").textContent = "尚未扫码绑定个人微信，点右侧按钮用手机微信扫一扫即可完成绑定";
      }
    }
    if ($("br-wechat-err")) {
      $("br-wechat-err").textContent = wc.last_error || wc.security_warning || (wc.running ? "正在后台监听微信消息" : "默认关闭");
      $("br-wechat-err").style.color = wc.last_error || wc.security_warning ? "var(--warning-text)" : "var(--text-tertiary)";
    }

    // 2. WeCom AI Bot
    const wecom = bridges.wecom_aibot || {};
    setBridgeBadge("bridge-status-wecom_aibot", wecom);
    setBridgePickerDot("wecom_aibot", wecom);
    renderUnverifiedSenderBanner("wecom_aibot", wecom);
    if ($("br-wecom-enabled")) $("br-wecom-enabled").checked = Boolean(wecom.enabled);
    if ($("br-wecom-bot-id")) $("br-wecom-bot-id").value = wecom.bot_id || "";
    if ($("br-wecom-secret")) $("br-wecom-secret").value = wecom.secret || "";
    if ($("br-wecom-users")) $("br-wecom-users").value = (wecom.allowed_user_ids || []).join(", ");
    if ($("br-wecom-err")) {
      $("br-wecom-err").textContent = wecom.last_error || wecom.security_warning || (wecom.running ? "企业微信长连接运行中" : "默认关闭");
      $("br-wecom-err").style.color = wecom.last_error || wecom.security_warning ? "var(--warning-text)" : "var(--text-tertiary)";
    }

    // 3. DingTalk Stream
    const dt = bridges.dingtalk_stream || {};
    setBridgeBadge("bridge-status-dingtalk_stream", dt);
    setBridgePickerDot("dingtalk_stream", dt);
    renderUnverifiedSenderBanner("dingtalk_stream", dt);
    if ($("br-dingtalk-enabled")) $("br-dingtalk-enabled").checked = Boolean(dt.enabled);
    if ($("br-dingtalk-client-id")) $("br-dingtalk-client-id").value = dt.client_id || "";
    if ($("br-dingtalk-client-secret")) $("br-dingtalk-client-secret").value = dt.client_secret || "";
    if ($("br-dingtalk-users")) $("br-dingtalk-users").value = (dt.allowed_user_ids || []).join(", ");
    if ($("br-dingtalk-err")) {
      $("br-dingtalk-err").textContent = dt.last_error || dt.security_warning || (dt.running ? "钉钉长连接运行中" : "默认关闭");
      $("br-dingtalk-err").style.color = dt.last_error || dt.security_warning ? "var(--warning-text)" : "var(--text-tertiary)";
    }

    // 4. Feishu WS
    const fs = bridges.feishu_ws || {};
    setBridgeBadge("bridge-status-feishu_ws", fs);
    setBridgePickerDot("feishu_ws", fs);
    renderUnverifiedSenderBanner("feishu_ws", fs);
    if ($("br-feishu-enabled")) $("br-feishu-enabled").checked = Boolean(fs.enabled);
    if ($("br-feishu-app-id")) $("br-feishu-app-id").value = fs.app_id || "";
    if ($("br-feishu-app-secret")) $("br-feishu-app-secret").value = fs.app_secret || "";
    if ($("br-feishu-users")) $("br-feishu-users").value = (fs.allowed_user_ids || []).join(", ");
    if ($("br-feishu-err")) {
      $("br-feishu-err").textContent = fs.last_error || fs.security_warning || (fs.running ? "飞书长连接运行中" : "默认关闭");
      $("br-feishu-err").style.color = fs.last_error || fs.security_warning ? "var(--warning-text)" : "var(--text-tertiary)";
    }

    // 5. QQ OneBot v11 WS
    const ob = bridges.onebot_ws || {};
    setBridgeBadge("bridge-status-onebot_ws", ob);
    setBridgePickerDot("onebot_ws", ob);
    renderUnverifiedSenderBanner("onebot_ws", ob);
    if ($("br-onebot-enabled")) $("br-onebot-enabled").checked = Boolean(ob.enabled);
    if ($("br-onebot-mode")) {
      $("br-onebot-mode").value = ob.mode === "reverse_ws" ? "reverse_ws" : "forward_ws";
      if ($("br-onebot-forward-row")) {
        $("br-onebot-forward-row").style.display = $("br-onebot-mode").value === "forward_ws" ? "flex" : "none";
      }
    }
    if ($("br-onebot-ws-url")) $("br-onebot-ws-url").value = ob.ws_url || "ws://127.0.0.1:3001";
    if ($("br-onebot-token")) $("br-onebot-token").value = ob.access_token || "";
    if ($("br-onebot-users")) $("br-onebot-users").value = (ob.allowed_user_ids || []).join(", ");
    if ($("br-onebot-groups")) $("br-onebot-groups").value = (ob.allowed_group_ids || []).join(", ");
    if ($("br-onebot-err")) {
      $("br-onebot-err").textContent = ob.last_error || ob.security_warning || (ob.running ? "QQ 机器人长连接运行中" : "默认关闭");
      $("br-onebot-err").style.color = ob.last_error || ob.security_warning ? "var(--warning-text)" : "var(--text-tertiary)";
    }

    // 6. Telegram & 7. Tunnel / Tailscale
    const ts = data.tailscale || (state.remoteBridge && state.remoteBridge.tailscale) || {};
    const tunnelAnyOnline = Boolean(ts.running || tun.running);
    setBridgeBadge("bridge-status-telegram", tg);
    setBridgePickerDot("telegram", tg);
    renderUnverifiedSenderBanner("telegram", tg);
    setBridgePickerDot("tunnel", {
      running: tunnelAnyOnline,
      public_url:
        (ts.running && ts.public_url) ||
        (tun.running && tun.public_url) ||
        (tunnelAnyOnline ? "online" : ""),
      error: !tunnelAnyOnline ? tun.error || ts.error || "" : "",
    });

    // Update MCP view shortcut summary
    const summaryEl = $("mcp-bridges-summary");
    if (summaryEl) {
      const onlineNames = [];
      if (wc.running || wc.connected) onlineNames.push("个人微信");
      if (wecom.running || wecom.connected) onlineNames.push("企业微信");
      if (dt.running || dt.connected) onlineNames.push("钉钉");
      if (fs.running || fs.connected) onlineNames.push("飞书");
      if (ob.running || ob.connected) onlineNames.push("QQ");
      if (tg.running) onlineNames.push("Telegram");
      if (ts.running && ts.public_url) onlineNames.push("Tailscale 永久外网网址");
      if (tun.running && tun.public_url) onlineNames.push("手机流量外网开关");
      summaryEl.innerHTML = onlineNames.length
        ? '<span style="color:var(--success-text);font-weight:580;">当前在线：' + escapeHtml(onlineNames.join("、")) + "</span>"
        : "当前尚未开启任何聊天机器人或外网开关（同一个局域网内仍可直接点开审批链接）";
    }
  }

  async function saveNamedBridge(bridgeName, payload, label) {
    try {
      await apiFetch("/api/v1/bridges/" + encodeURIComponent(bridgeName), {
        method: "PUT",
        body: payload,
      });
      showToast(label + "设置已保存", "success");
      await loadBridgesWorkspace();
      await loadDashboardStats();
    } catch (err) {
      showToast("保存失败: " + err.message, "error");
    }
  }

  async function openWeChatQrBindModal() {
    stopWeChatQrPolling();
    openModal(
      "个人微信官方 ClawBot 扫码绑定",
      '<div class="qr-modal-box">' +
        '<div style="font-size:12.5px;color:var(--text-secondary);max-width:420px;">请用手机打开 <strong>微信 → 扫一扫</strong> 扫描下方本地生成的二维码并点确认授权（需先在微信「设置 → 插件」中开启微信 ClawBot）。</div>' +
        '<div class="qr-svg-frame" id="wechat-qr-frame"><span class="qr-frame-msg">正在向微信服务器申请登录码...</span></div>' +
        '<div class="qr-status-pill" id="wechat-qr-status-pill">准备中...</div>' +
        '<div id="wechat-qr-fallback-url" style="display:none;width:100%;max-width:440px;">' +
        '<div class="input-with-btn"><input type="text" class="input mono" id="wechat-qr-raw-input" readonly style="font-size:11px;height:30px;" />' +
        '<button type="button" class="btn btn-sm" id="btn-copy-wechat-qr-raw">复制链接</button></div></div>' +
        "</div>",
      '<button type="button" class="btn" id="btn-wechat-qr-refresh">刷新二维码</button>' +
        '<button type="button" class="btn btn-primary" id="btn-wechat-qr-close">关闭</button>'
    );

    $("btn-wechat-qr-close").addEventListener("click", closeModal);
    $("btn-wechat-qr-refresh").addEventListener("click", function () {
      fetchAndPollWeChatQr();
    });
    await fetchAndPollWeChatQr();
  }

  async function fetchAndPollWeChatQr() {
    stopWeChatQrPolling();
    const frame = $("wechat-qr-frame");
    const pill = $("wechat-qr-status-pill");
    const fbRow = $("wechat-qr-fallback-url");
    if (!frame || !pill) return;

    frame.innerHTML = '<span class="qr-frame-msg">正在获取微信登录二维码...</span>';
    pill.className = "qr-status-pill";
    pill.textContent = "申请登录码中...";

    try {
      const res = await apiFetch("/api/v1/bridges/wechat-clawbot/qrcode", {
        method: "POST",
        body: {},
      });
      if (res && res.ok === false) {
        throw new Error(res.error || "获取微信二维码失败");
      }
      const qrcode = (res && res.qrcode) || "";
      const content = (res && (res.qrcode_img_content || res.qrcode)) || "";
      if (!content) {
        throw new Error("服务端未返回有效二维码内容");
      }

      if (/^data:image\//i.test(content)) {
        frame.innerHTML =
          '<img src="' +
          escapeHtml(content) +
          '" alt="WeChat ClawBot QR" style="width:204px;height:204px;display:block;" />';
      } else {
        const svgStr = generateQrSvg(content);
        if (svgStr) {
          frame.innerHTML = svgStr;
        } else {
          frame.innerHTML = '<span class="qr-frame-err">二维码内容过长，请复制下方链接在微信打开</span>';
        }
      }

      if (fbRow && $("wechat-qr-raw-input")) {
        fbRow.style.display = "block";
        $("wechat-qr-raw-input").value = content;
        if ($("btn-copy-wechat-qr-raw")) {
          $("btn-copy-wechat-qr-raw").onclick = function () {
            copyText(content, "微信扫码链接");
          };
        }
      }

      pill.className = "qr-status-pill";
      pill.textContent = "等待手机微信扫码...";

      if (!qrcode) return;
      state.wechatQrActive = true;

      async function pollOnce() {
        if (!state.wechatQrActive) return;
        try {
          const st = await apiFetch(
            "/api/v1/bridges/wechat-clawbot/qrcode-status?qrcode=" + encodeURIComponent(qrcode)
          );
          if (!state.wechatQrActive) return;
          const status = String((st && st.status) || "wait").toLowerCase();
          if (status === "confirmed" || (st && st.confirmed)) {
            stopWeChatQrPolling();
            pill.className = "qr-status-pill confirmed";
            pill.textContent = "扫码绑定成功！已自动将你的微信加入白名单";
            showToast("个人微信 ClawBot 扫码绑定成功！", "success");
            await loadBridgesWorkspace();
            await loadDashboardStats();
            return;
          }
          if (status === "scaned" || status === "scanned") {
            pill.className = "qr-status-pill";
            pill.textContent = "已扫描！请在手机微信上点击「确认登录」...";
          } else if (status === "expired") {
            stopWeChatQrPolling();
            pill.className = "qr-status-pill error";
            pill.textContent = "二维码已过期，请点击左下角「刷新二维码」重试";
            return;
          } else if (st && st.ok === false) {
            stopWeChatQrPolling();
            pill.className = "qr-status-pill error";
            pill.textContent = "状态查询失败：" + (st.error || "请重试");
            return;
          }
        } catch (err) {
          if (!state.wechatQrActive) return;
          pill.className = "qr-status-pill error";
          pill.textContent = "轮询暂遇异常，正在重试...";
        }
        if (state.wechatQrActive) {
          state.wechatQrPollTimer = setTimeout(pollOnce, 2000);
        }
      }

      state.wechatQrPollTimer = setTimeout(pollOnce, 2000);
    } catch (err) {
      frame.innerHTML =
        '<span class="qr-frame-err">' +
        escapeHtml(err.message) +
        "</span>";
      pill.className = "qr-status-pill error";
      pill.textContent = "获取二维码失败，请检查网络或重试";
    }
  }

  // -------------------------------------------------------------------------
  // 4. Send Message, Code Generator & Legacy Compatibility
  // -------------------------------------------------------------------------
  function syncChannelDependentSelectors() {
    const profSelect = $("pg-profile");
    if (profSelect) {
      const prev = profSelect.value;
      profSelect.innerHTML =
        '<option value="">不选分组（直接按上方所选方式发送）</option>' +
        state.profiles
          .map(function (p) {
            return (
              '<option value="' +
              escapeHtml(p.name) +
              '">' +
              escapeHtml(p.name + (p.description ? " — " + p.description : "")) +
              "</option>"
            );
          })
          .join("");
      profSelect.value = prev;
    }

    const pillsBox = $("pg-channels-pills");
    if (pillsBox) {
      const checkedPrev = new Set(
        Array.from(pillsBox.querySelectorAll("input:checked")).map(function (i) { return i.value; })
      );
      if (!state.channels.length) {
        pillsBox.innerHTML =
          '<span style="font-size:12px;color:var(--text-tertiary);">你还没添加接收方式，请先去左侧「接收方式」开启本机弹窗或添加手机通知</span>';
      } else {
        pillsBox.innerHTML = state.channels
          .map(function (c) {
            return (
              '<label class="pill-check"><input type="checkbox" class="pg-ch-chk" value="' +
              escapeHtml(c.id) +
              '" ' +
              (checkedPrev.has(c.id) ? "checked" : "") +
              " /><span>" +
              escapeHtml(c.name) +
              (c.enabled ? "" : " (已暂停)") +
              "</span></label>"
            );
          })
          .join("");
        pillsBox.querySelectorAll("input").forEach(function (inp) {
          inp.addEventListener("change", updatePlaygroundSnippets);
        });
      }
    }

    updatePlaygroundSnippets();
    updateWebhookGuide();
    updateCompatGuide();
    updateWeChatFallbackChannelSelect();
    syncNoipProfileSelectors();
    renderEscalationChannelPills(
      "escalation-channels-pills",
      "global-esc-ch-chk",
      (state.settings && state.settings.escalation_channel_ids) || []
    );
  }

  // --- Multimodal Image / File Attachments for Playground ---
  function formatBytesFriendly(bytes) {
    const n = Number(bytes || 0);
    if (n < 1024) return n + " B";
    if (n < 1024 * 1024) return (n / 1024).toFixed(1) + " KB";
    return (n / (1024 * 1024)).toFixed(2) + " MB";
  }

  function renderPgMediaPreviews() {
    const box = $("pg-media-preview-list");
    const clearBtn = $("btn-pg-clear-media");
    const hintEl = $("pg-media-count-hint");
    if (!box) return;
    if (clearBtn) {
      clearBtn.style.display = state.pgAttachments.length ? "inline-flex" : "none";
    }
    if (hintEl) {
      hintEl.textContent = state.pgAttachments.length
        ? "已附带 " + state.pgAttachments.length + " 个附件（发送时自动转为 Base64 上传）"
        : "支持 PNG/JPG/GIF/WebP 或任意小文件（单文件 ≤ 10MB）";
    }
    if (!state.pgAttachments.length) {
      box.innerHTML = "";
      return;
    }
    box.innerHTML = state.pgAttachments
      .map(function (att, idx) {
        const thumbHtml =
          att.kind === "image" && att.dataUrl
            ? '<img class="media-thumb-img" src="' + escapeHtml(att.dataUrl) + '" alt="' + escapeHtml(att.filename) + '" />'
            : '<div class="media-thumb-img" style="display:flex;align-items:center;justify-content:center;font-size:11px;color:var(--text-tertiary);">FILE</div>';
        return (
          '<div class="media-thumb-card">' +
          thumbHtml +
          '<div class="media-thumb-meta">' +
          '<span class="media-thumb-name" title="' + escapeHtml(att.filename) + '">' + escapeHtml(att.filename) + "</span>" +
          '<span class="media-thumb-size">' + escapeHtml(formatBytesFriendly(att.size)) + "</span>" +
          "</div>" +
          '<button type="button" class="btn btn-sm btn-icon btn-ghost pg-media-rm" data-idx="' + idx + '" title="移除附件" style="width:22px;height:22px;">' +
          SVGS.close +
          "</button></div>"
        );
      })
      .join("");

    box.querySelectorAll(".pg-media-rm").forEach(function (btn) {
      btn.addEventListener("click", function () {
        const i = Number(btn.getAttribute("data-idx"));
        state.pgAttachments.splice(i, 1);
        renderPgMediaPreviews();
        updatePlaygroundSnippets();
      });
    });
  }

  function addPlaygroundFiles(fileList) {
    if (!fileList || !fileList.length) return;
    const maxBytes = 10 * 1024 * 1024;
    Array.from(fileList).forEach(function (file) {
      if (!file) return;
      if (file.size > maxBytes) {
        showToast("文件「" + file.name + "」超过 10MB 限制，已跳过", "warning");
        return;
      }
      const reader = new FileReader();
      reader.onload = function () {
        const dataUrl = String(reader.result || "");
        const commaIdx = dataUrl.indexOf(",");
        const base64Data = commaIdx !== -1 ? dataUrl.slice(commaIdx + 1) : dataUrl;
        const mime = file.type || "application/octet-stream";
        const isImg = mime.indexOf("image/") === 0;
        const fname =
          file.name ||
          (isImg ? "pasted-" + Date.now() + "." + (mime.split("/")[1] || "png") : "attachment-" + Date.now());
        state.pgAttachments.push({
          kind: isImg ? "image" : "file",
          filename: fname,
          mime_type: mime,
          base64_data: base64Data,
          size: file.size,
          dataUrl: isImg ? dataUrl : null,
        });
        renderPgMediaPreviews();
        updatePlaygroundSnippets();
        showToast("已添加附件：" + fname, "info");
      };
      reader.readAsDataURL(file);
    });
  }

  function collectPlaygroundPayload() {
    const selectedChannels = Array.from(
      document.querySelectorAll("#pg-channels-pills input:checked")
    ).map(function (el) { return el.value; });
    const tagsRaw = $("pg-tags").value.trim();
    const tags = tagsRaw
      ? tagsRaw.split(",").map(function (s) { return s.trim(); }).filter(Boolean)
      : [];

    const payload = {
      title: $("pg-title").value.trim() || "测试通知",
      content: $("pg-content").value,
      level: $("pg-level").value,
      format: $("pg-format").value,
      analyze: $("pg-analyze").checked,
    };
    const urlVal = $("pg-url").value.trim();
    if (urlVal) payload.url = urlVal;
    const profVal = $("pg-profile").value;
    if (profVal) payload.profile = profVal;
    const topicVal = $("pg-topic") ? $("pg-topic").value : "";
    if (topicVal) payload.topic = topicVal;
    if ($("pg-require-ack") && $("pg-require-ack").checked) {
      payload.require_ack = true;
    }
    if (selectedChannels.length) payload.channels = selectedChannels;
    if (tags.length) payload.tags = tags;
    if (state.pgAttachments.length) {
      payload.attachments = state.pgAttachments.map(function (a) {
        return {
          kind: a.kind,
          filename: a.filename,
          mime_type: a.mime_type,
          base64_data: a.base64_data,
        };
      });
    }
    return payload;
  }

  function encodeReadableUrlSegment(raw, maxLen) {
    let clean = String(raw || "").replace(/\r?\n+/g, " ").trim();
    if (maxLen && clean.length > maxLen) {
      clean = clean.slice(0, maxLen) + "...";
    }
    return clean
      .replace(/%/g, "%25")
      .replace(/\//g, "%2F")
      .replace(/\?/g, "%3F")
      .replace(/#/g, "%23")
      .replace(/&/g, "%26")
      .replace(/"/g, "%22")
      .replace(/ /g, "%20");
  }

  function updatePlaygroundSnippets() {
    const codeEl = $("pg-generated-code");
    if (!codeEl) return;
    const rawP = collectPlaygroundPayload();
    const p = Object.assign({}, rawP);
    if (p.attachments && p.attachments.length) {
      p.attachments = p.attachments.map(function (a) {
        return {
          kind: a.kind,
          filename: a.filename,
          mime_type: a.mime_type,
          base64_data: "<BASE64_DATA_OMITTED>",
        };
      });
    }
    const origin = window.location.origin;
    const apiKey = getSessionApiKey();
    const hasConfiguredKey = Boolean(state.settings && state.settings.api_key);
    const bodyToken = apiKey || (hasConfiguredKey ? "你的访问密码" : "");
    const payloadWithToken = bodyToken ? Object.assign({ token: bodyToken }, p) : p;

    if (state.pgCodeTab === "run") {
      const onlyFailPart = "";
      codeEl.textContent =
        "# 不用去改任何现成脚本的源码！直接在平时敲的命令前面加上 python -m omnipush run --\n" +
        "# 效果：命令正常跑完会自动通知你花了多久；中途崩溃报错会自动截取最后 35 行报错发到你手机！\n\n" +
        "python -m omnipush run -- python train.py --epochs 50" +
        onlyFailPart +
        "\n\n" +
        "# 如果平时不想被打扰，只想在命令崩溃报错时才发通知，加上 --only-on-failure：\n" +
        "python -m omnipush run --only-on-failure -- npm run build";
      return;
    }

    if (state.pgCodeTab === "docker") {
      codeEl.textContent =
        "# 如果你想在群晖、飞牛 fnOS、1Panel、Unraid 或 Linux 云服务器上 24 小时挂机运行：\n" +
        "# 项目根目录已经自带 Dockerfile 和 docker-compose.yml，直接执行下面一行即可启动：\n\n" +
        "docker compose up -d --build\n\n" +
        "# 启动后用浏览器打开 http://你的服务器或NAS局域网IP:8765 即可配置，所有数据自动保存在 ./data 目录。";
      return;
    }

    if (state.pgCodeTab === "python") {
      codeEl.textContent =
        "# 方法 1：用 requests 发送（支持长图文、Markdown 排版与多选渠道）\n" +
        "import requests\n\n" +
        'requests.post(\n    "' + origin + '/api/v1/push",\n' +
        "    json=" + JSON.stringify(payloadWithToken, null, 4) + "\n)\n\n" +
        "# 方法 2：连 requests 库都不想装？Python 自带标准库一行搞定（适合简短通知）\n" +
        "import urllib.request, urllib.parse\n" +
        'urllib.request.urlopen("' + origin + '/push/" + urllib.parse.quote(' + JSON.stringify(p.title) + ') + "/" + urllib.parse.quote(' + JSON.stringify(p.content.replace(/\r?\n+/g, " ").slice(0, 60)) + "))";
      return;
    }

    if (state.pgCodeTab === "curl") {
      const bodyStr = JSON.stringify(payloadWithToken, null, 2).replace(/'/g, "'\\''");
      const hintLine = bodyToken
        ? ""
        : '# 如果以后设了外网访问密码，直接在下面 JSON 里加一行 "token": "你的密码" 即可，不用改请求头\n';
      codeEl.textContent =
        hintLine +
        'curl -X POST "' +
        origin +
        '/api/v1/push" \\\n' +
        '  -H "Content-Type: application/json" \\\n' +
        "  -d '" +
        bodyStr +
        "'";
      return;
    }

    const qs = new URLSearchParams();
    if (p.level !== "info") qs.set("level", p.level);
    if (p.profile) qs.set("profile", p.profile);
    if (bodyToken) qs.set("token", bodyToken);
    const queryStr = qs.toString() ? "?" + qs.toString() : "";
    const isLongOrMultiline = p.content.length > 36 || /\r|\n/.test(p.content);
    const barkUrl =
      origin +
      "/push/" +
      encodeReadableUrlSegment(p.title || "任务完成", 24) +
      "/" +
      encodeReadableUrlSegment(p.content || "数据已顺利保存", 36) +
      queryStr;

    const longHint = isLongOrMultiline
      ? "\n# （提示：你刚才写的正文比较长或包含换行，一行网址适合发简短提醒；发长文请点上方「Python 脚本」或「通用 POST 请求」）"
      : "";

    codeEl.textContent =
      "# 最省事的方法：直接用浏览器打开、或者任何语言请求下面这行网址就能发通知！\n" +
      "# 格式就是：软件地址/push/你的标题/你的内容" +
      longHint +
      "\n\n" +
      barkUrl +
      "\n\n# 如果在终端或 Shell 脚本里调用：\n" +
      'curl "' + barkUrl + '"';
  }

  function updateWebhookGuide() {
    const provider = state.webhookProvider;
    const origin = window.location.origin;
    const prof = $("pg-profile") ? $("pg-profile").value : "";
    const apiKey = getSessionApiKey();

    const qs = new URLSearchParams();
    if (prof) qs.set("profile", prof);
    if (apiKey) qs.set("token", apiKey);
    const fullUrl =
      origin + "/api/v1/webhooks/" + provider + (qs.toString() ? "?" + qs.toString() : "");

    if ($("webhook-url-display")) {
      $("webhook-url-display").value = fullUrl;
    }

    const guides = {
      github: "步骤：打开你的 GitHub 仓库 → Settings → Webhooks → Add webhook，把上方地址填进 Payload URL，Content type 选 application/json 保存即可。",
      gitlab: "步骤：打开 GitLab 项目 → Settings → Webhooks，把上方地址粘贴进去保存即可。",
      grafana: "步骤：打开 Grafana 告警设置 → Contact points → 新增 Webhook，把上方地址粘贴进去即可。",
      "uptime-kuma": "步骤：打开 Uptime Kuma 设置 → 通知 → 通知类型选 Webhook，把上方地址粘贴进 Post URL 保存即可。",
      qinglong: "步骤：打开青龙面板 → 系统设置 → 通知设置 → 自定义 Webhook，请求方式选 POST，填入上方地址即可。",
      stripe: "步骤：打开 Stripe Dashboard → Developers → Webhooks → Add endpoint，填入上方地址并勾选 payment_intent / invoice / charge 等事件，收到款或扣款失败立即推手机。",
      afdian: "步骤：打开爱发电开发者后台 → Webhook 回调地址，填入上方地址保存，有粉丝赞助下单或留言时自动推金额与备注给你。",
      lemonsqueezy: "步骤：打开 LemonSqueezy → Settings → Webhooks → 新增 Webhook，填入上方地址并勾选 order_created / subscription_* 等事件即可。",
      sentry: "步骤：打开 Sentry 项目 → Settings → Integrations → Webhooks，把上方地址填进 Callback URLs，触发报错会自动提炼异常类型和调用栈发到手机。",
      synology: "步骤：打开群晖 DSM 控制面板 → 通知设置 → 推送服务 / Webhook → 新增自定义 Webhook，请求方式 POST + JSON，填入上方地址即可接收磁盘/快照/登录告警。",
      fnos: "步骤：打开飞牛 fnOS 系统设置 → 通知设置 → 添加 Webhook，将上方地址粘贴为回调 URL，系统故障或硬盘 S.M.A.R.T. 预警将自动推送。",
      home_assistant: "步骤：在 Home Assistant 的 configuration.yaml 中配置 rest_command 或自动化 Webhook 动作，向 POST 上方地址发送 entity_id / state / message JSON 即可。",
    };

    $("webhook-guide-code").textContent = guides[provider] || guides.qinglong;
  }

  function getCompatSpec(proto) {
    const baseUrl =
      (state.settings && state.settings.public_base_url
        ? String(state.settings.public_base_url).replace(/\/+$/, "")
        : "") || window.location.origin;
    const rawKey =
      getSessionApiKey() ||
      (state.settings && state.settings.api_key ? "你的访问密码" : "local");
    const prof = $("pg-profile") ? $("pg-profile").value : "";
    const tokenExpr = prof ? rawKey + "@" + prof : rawKey;
    const tipSuffix =
      "\n\n小技巧：如果老软件没地方选分组，你可以在填密码的位置写成「密码@分组名」（本机免密码可直接写 local@feishu），就能指定发给谁！";

    const specs = {
      serverchan: {
        copyUrl: baseUrl + "/" + tokenExpr + ".send",
        simPath: "/" + encodeURIComponent(tokenExpr) + ".send",
        simBody: { title: "方糖兼容测试", desp: "老项目不用改代码，换个网址直接发通了！" },
        guide:
          "怎么换：把老软件里原本的 https://sctapi.ftqq.com/SCTxxx.send 直接换成上方这行网址即可（如果是 Server酱³ 则换成 " +
          baseUrl + "/send/" + tokenExpr + ".send）。" + tipSuffix,
      },
      pushplus: {
        copyUrl: baseUrl + "/send",
        simPath: "/send",
        simBody: { token: tokenExpr, title: "PushPlus 兼容测试", content: "换个网址直接接管成功！", template: "markdown" },
        guide:
          "怎么换：把老软件里原本的 http://www.pushplus.plus/send 换成上方地址，Token 框填 " + tokenExpr + "（本机免密时保留原值也能通）。" + tipSuffix,
      },
      bark: {
        copyUrl: baseUrl + "/bark/" + tokenExpr,
        simPath: "/bark/push",
        simBody: { device_key: tokenExpr, title: "Bark 兼容测试", body: "自建 Bark 服务器地址接管成功！" },
        guide:
          "怎么换：\n1) 如果老软件让你分开填「Bark 服务器」和「Key」：服务器填 " + baseUrl + "/bark ，Key 填 " + tokenExpr + "\n2) 如果让你填完整前缀网址：直接复制上方输入框里的地址粘贴过去即可。" + tipSuffix,
      },
      dingtalk: {
        copyUrl: baseUrl + "/robot/send?access_token=" + tokenExpr,
        simPath: "/robot/send?access_token=" + encodeURIComponent(tokenExpr),
        simBody: { msgtype: "markdown", markdown: { title: "钉钉兼容测试", text: "无需算加签直接转发成功！" } },
        guide: "怎么换：把老软件里的钉钉机器人 Webhook 网址直接换成上方地址即可（不用开加签）。" + tipSuffix,
      },
      wecom: {
        copyUrl: baseUrl + "/cgi-bin/webhook/send?key=" + tokenExpr,
        simPath: "/cgi-bin/webhook/send?key=" + encodeURIComponent(tokenExpr),
        simBody: { msgtype: "text", text: { content: "企业微信机器人兼容转发成功！" } },
        guide: "怎么换：把老软件里的企业微信群机器人 Webhook 地址直接换成上方地址即可。" + tipSuffix,
      },
      feishu: {
        copyUrl: baseUrl + "/open-apis/bot/v2/hook/" + tokenExpr,
        simPath: "/open-apis/bot/v2/hook/" + encodeURIComponent(tokenExpr),
        simBody: { msg_type: "text", content: { text: "飞书机器人兼容转发成功！" } },
        guide: "怎么换：把老软件里的飞书机器人 Webhook 地址直接换成上方地址即可。" + tipSuffix,
      },
      telegram: {
        copyUrl: baseUrl + "/bot" + tokenExpr + "/sendMessage",
        simPath: "/bot" + encodeURIComponent(tokenExpr) + "/sendMessage",
        simBody: { chat_id: 10001, text: "Telegram 反代接管成功，国外软件通知已转回国内手机！" },
        guide: "怎么换：很多国外软件只支持发 Telegram 且国内连不上，把它的 Telegram API 地址改成 " + baseUrl + " ，Bot Token 填 " + tokenExpr + " 即可转回你的国内微信/飞书/Bark！" + tipSuffix,
      },
      gotify: {
        copyUrl: baseUrl + "/message?token=" + tokenExpr,
        simPath: "/message?token=" + encodeURIComponent(tokenExpr),
        simBody: { title: "Gotify 兼容测试", message: "Gotify 通知接管成功！", priority: 6 },
        guide: "怎么换：把 Gotify 服务器地址填成 " + baseUrl + " ，Token 填 " + tokenExpr + " 即可。" + tipSuffix,
      },
    };
    return specs[proto] || specs.serverchan;
  }

  function updateCompatGuide() {
    if (!$("compat-url-display") || !$("compat-guide-code")) return;
    const spec = getCompatSpec(state.compatProtocol);
    $("compat-url-display").value = spec.copyUrl;
    $("compat-guide-code").textContent = spec.guide;
  }

  function renderDispatchReportCard(rep) {
    const box = $("pg-dispatch-result");
    box.style.display = "block";
    const entries = Object.values(rep.results || {});

    const statusLine = rep.suppressed_by_rule
      ? '<span class="badge">命中过滤规则静默拦截</span>'
      : rep.suppressed_by_dedup
      ? '<span class="badge level-warning">防重复拦下 (重复第 ' + rep.dedup_count + " 次)</span>"
      : rep.storm_buffered
      ? '<span class="badge level-warning">短时间消息较多，已暂存等待合并</span>'
      : rep.queued_by_dnd
      ? '<span class="badge level-info">免打扰时段，已帮你暂存</span>'
      : rep.overall_success
      ? '<span class="badge level-success">发送成功</span>'
      : '<span class="badge level-error">没有发出去</span>';

    const ackBlock = rep.ack_url
      ? '<div style="margin-top:8px;font-size:12px;">点“我已收到”确认链接：<a href="' +
        escapeHtml(rep.ack_url) +
        '" target="_blank" rel="noopener" style="color:var(--warning-text);text-decoration:underline;">' +
        escapeHtml(rep.ack_url) +
        "</a></div>"
      : "";

    const rowsHtml = entries.length
      ? entries
          .map(function (r) {
            return (
              '<div class="event-item" style="margin-top:8px;">' +
              '<div class="event-main">' +
              '<div class="event-title-row">' +
              '<span class="badge ' +
              (r.success ? "level-success" : "level-error") +
              '">' +
              (r.success ? "成功" : "失败") +
              "</span>" +
              "<strong>" +
              escapeHtml(r.channel_id) +
              "</strong>" +
              (r.used_fallback ? '<span class="badge level-warning">已自动走备用通道</span>' : "") +
              "</div>" +
              (r.error
                ? '<div class="event-summary" style="color:var(--danger-text);">原因：' + escapeHtml(r.error) + "</div>"
                : "") +
              "</div>" +
              '<div class="event-time">' +
              Math.round(r.latency_ms || 0) +
              " ms</div></div>"
            );
          })
          .join("")
      : '<div class="form-hint" style="margin-top:8px;">你还没有开启任何接收方式，请先去左侧「接收方式」添加并开启至少一个！</div>';

    const aiBlock = rep.agent_analysis
      ? '<div style="margin-top:10px;padding:12px;border-radius:8px;background:var(--bg-surface);border:1px solid var(--brand-border);">' +
        '<div style="font-size:12px;font-weight:600;color:var(--brand);margin-bottom:6px;">AI 报错分析报告</div>' +
        renderSafeMarkdown(rep.agent_analysis) +
        "</div>"
      : "";

    box.innerHTML =
      '<div style="padding:13px 14px;border-radius:9px;border:1px solid var(--border-default);background:var(--bg-surface-2);">' +
      '<div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;">' +
      '<div style="font-size:12.5px;font-weight:560;">发送结果</div>' +
      statusLine +
      "</div>" +
      ackBlock +
      rowsHtml +
      aiBlock +
      "</div>";
  }

  // -------------------------------------------------------------------------
  // 4B. No-Public-IP Permanent Inboxes & Mobile 5G Image Relay
  // -------------------------------------------------------------------------
  function isLocalOnlyUrl(rawUrl) {
    const s = String(rawUrl || "").trim();
    if (!s) return true;
    try {
      const parsed = new URL(s);
      const host = String(parsed.hostname || "").toLowerCase().replace(/^\[|\]$/g, "");
      if (
        !host ||
        host === "localhost" ||
        host === "127.0.0.1" ||
        host === "::1" ||
        host === "0.0.0.0" ||
        host.indexOf("127.") === 0
      ) {
        return true;
      }
      return parsed.protocol !== "http:" && parsed.protocol !== "https:";
    } catch (_) {
      return true;
    }
  }

  function parseKeywordList(raw) {
    return String(raw || "")
      .split(/[,，;\r\n]+/)
      .map(function (s) { return s.trim(); })
      .filter(Boolean);
  }

  function inferImapHostFromEmail(emailAddr) {
    const em = String(emailAddr || "").trim().toLowerCase();
    const atIdx = em.lastIndexOf("@");
    if (atIdx === -1) return "";
    const dom = em.slice(atIdx + 1);
    if (dom === "qq.com" || dom === "foxmail.com") return "imap.qq.com";
    if (dom === "163.com") return "imap.163.com";
    if (dom === "126.com") return "imap.126.com";
    if (dom === "gmail.com" || dom === "googlemail.com") return "imap.gmail.com";
    return "";
  }

  function populateNoipProfileSelect(selId, defaultLabel, selectedVal) {
    const sel = $(selId);
    if (!sel) return;
    const prev = selectedVal !== undefined ? selectedVal || "" : sel.value;
    sel.innerHTML =
      '<option value="">' +
      escapeHtml(defaultLabel) +
      "</option>" +
      (state.profiles || [])
        .map(function (p) {
          return (
            '<option value="' +
            escapeHtml(p.name) +
            '">' +
            escapeHtml(p.name + (p.description ? " — " + p.description : "")) +
            "</option>"
          );
        })
        .join("");
    sel.value = prev || "";
  }

  function syncNoipProfileSelectors(cmProfile, imapProfile) {
    const data = state.inboxesStatus || {};
    const cm = data.cloud_mailbox || {};
    const imap = data.imap || data.imap_email || data.imap_inbox || {};
    const cmTarget =
      cmProfile !== undefined
        ? cmProfile
        : ($("noip-cm-profile") && $("noip-cm-profile").value) || cm.default_profile || "";
    const imapTarget =
      imapProfile !== undefined
        ? imapProfile
        : ($("noip-imap-profile") && $("noip-imap-profile").value) || imap.default_profile || "";
    populateNoipProfileSelect("noip-cm-profile", "不选分组（默认全发）", cmTarget);
    populateNoipProfileSelect("noip-imap-profile", "不选分组（默认转发到所有已开启的方式）", imapTarget);
  }

  function syncNoipRelayProviderBoxes() {
    const provSel = $("noip-relay-provider");
    const prov = provSel ? provSel.value : "ntfy_temp";
    const isCustom = prov === "custom_http";
    if ($("noip-relay-ntfy-box")) {
      $("noip-relay-ntfy-box").style.display = isCustom ? "none" : "";
    }
    if ($("noip-relay-custom-box")) {
      $("noip-relay-custom-box").style.display = isCustom ? "" : "none";
    }
  }

  function syncMediaRelayFormFromSettings(relayOverride) {
    const s = state.settings || {};
    const r = relayOverride || {};
    const reach =
      (state.inboxesStatus && state.inboxesStatus.external_reachability) || {};
    const hasSettings = Object.keys(s).length > 0;
    const enabled =
      r.enabled !== undefined
        ? Boolean(r.enabled)
        : hasSettings
        ? Boolean(s.media_cloud_relay_enabled)
        : Boolean(reach.media_cloud_relay_enabled);
    const provider =
      r.provider ||
      s.media_cloud_relay_provider ||
      reach.media_cloud_relay_provider ||
      "ntfy_temp";
    const server =
      r.server ||
      r.server_url ||
      s.media_cloud_relay_server ||
      reach.media_cloud_relay_server ||
      "https://ntfy.sh";
    const customUrl =
      r.custom_url !== undefined
        ? r.custom_url
        : s.media_cloud_relay_custom_url || "";
    const token =
      r.token !== undefined ? r.token : s.media_cloud_relay_token || "";
    const jsonPath =
      r.json_path || s.media_cloud_relay_json_path || "data.url";

    if ($("noip-relay-enabled")) {
      $("noip-relay-enabled").checked = enabled;
    }
    syncOptinBoxVisibility("noip-relay-enabled", "noip-relay-body");
    if ($("noip-relay-provider")) {
      $("noip-relay-provider").value =
        provider === "custom_http" ? "custom_http" : "ntfy_temp";
    }
    if ($("noip-relay-server")) {
      $("noip-relay-server").value = server || "https://ntfy.sh";
    }
    if ($("noip-relay-custom-url")) {
      $("noip-relay-custom-url").value = customUrl || "";
    }
    if ($("noip-relay-token")) {
      $("noip-relay-token").value = token || "";
    }
    if ($("noip-relay-json-path")) {
      $("noip-relay-json-path").value = jsonPath || "data.url";
    }
    syncNoipRelayProviderBoxes();
  }

  function renderPlaygroundMediaRelayHint() {
    const hintBar = $("pg-media-relay-hint");
    if (!hintBar) return;
    const s = state.settings || {};
    const reach =
      (state.inboxesStatus && state.inboxesStatus.external_reachability) || {};
    const hasSettings = Object.keys(s).length > 0;
    const pubUrl = String(
      (hasSettings ? s.public_base_url : "") ||
        reach.effective_external_base_url ||
        reach.public_base_url ||
        reach.effective_public_base_url ||
        ""
    ).trim();
    const hasPublicUrl = Boolean(pubUrl && !isLocalOnlyUrl(pubUrl));
    const relayEnabled = Boolean(
      hasSettings
        ? s.media_cloud_relay_enabled
        : reach.media_cloud_relay_enabled
    );
    hintBar.style.display = hasPublicUrl || relayEnabled ? "none" : "";
  }

  async function loadInboxesWorkspace(silent) {
    try {
      const data = await apiFetch("/api/v1/inboxes/status");
      state.inboxesStatus = data || {};
      renderInboxesUI();
      renderPlaygroundMediaRelayHint();
    } catch (err) {
      if (!silent) {
        showToast("加载免公网收发状态失败: " + err.message, "error");
      }
    }
  }

  function renderInboxesUI() {
    const data = state.inboxesStatus || {};

    // 1. Cloud Mailbox (Permanent Receiving URL)
    const cm = data.cloud_mailbox || {};
    const cmServer = cm.server_url || "https://ntfy.sh";
    const cmCode = cm.inbox_code || "";
    const cmUrl =
      cm.inbox_url ||
      cm.public_url ||
      cm.url ||
      (cmCode ? String(cmServer).replace(/\/+$/, "") + "/" + cmCode : "");

    if ($("noip-cm-enabled")) {
      $("noip-cm-enabled").checked = Boolean(cm.enabled);
    }
    syncOptinBoxVisibility("noip-cm-enabled", "noip-cm-body");
    if ($("noip-cm-url")) $("noip-cm-url").value = cmUrl;
    if ($("noip-cm-pin")) $("noip-cm-pin").value = cm.secret_pin || "";
    if ($("noip-cm-server")) $("noip-cm-server").value = cmServer;

    const cmBadge = $("noip-cm-status");
    if (cmBadge) {
      const cmErr = cm.last_error || cm.error || "";
      if (cm.running || cm.connected) {
        cmBadge.className = "badge level-success";
        cmBadge.textContent = "运行中";
        cmBadge.title = "";
      } else if (cm.enabled && cmErr) {
        cmBadge.className = "badge level-warning";
        cmBadge.textContent = "连接提示";
        cmBadge.title = cmErr;
      } else if (cm.enabled) {
        cmBadge.className = "badge level-info";
        cmBadge.textContent = "已开启";
        cmBadge.title = "";
      } else {
        cmBadge.className = "badge";
        cmBadge.textContent = "未开启";
        cmBadge.title = "";
      }
    }

    const cmUsage = $("noip-cm-usage");
    if (cmUsage) {
      const cmErr = cm.last_error || cm.error || "";
      if (cmUrl) {
        cmUsage.innerHTML =
          '用法：直接把上方网址填进外部软件的回调地址，或者用 <code>curl -d "测试消息" "' +
          escapeHtml(cmUrl) +
          '"</code> 就能往家里电脑发通知（关机期间的消息会在云端暂存 12 小时，开机自动补收）。' +
          (cmErr
            ? '<div style="margin-top:6px;color:var(--warning-text);">最近提示：' +
              escapeHtml(cmErr) +
              "</div>"
            : "");
      } else {
        cmUsage.innerHTML =
          '生成后把网址填进外部软件或定时任务，或用 <code>curl -d "消息内容" 你的收件网址</code> 就能随时往家里电脑发通知。';
      }
    }

    // 2. Spare Email Forwarding (IMAP)
    const imap = data.imap || data.imap_email || data.imap_inbox || {};
    if ($("noip-imap-enabled")) {
      $("noip-imap-enabled").checked = Boolean(imap.enabled);
    }
    if ($("noip-imap-email")) $("noip-imap-email").value = imap.email_address || "";
    if ($("noip-imap-password")) $("noip-imap-password").value = imap.email_password || "";
    if ($("noip-imap-host")) $("noip-imap-host").value = imap.imap_host || "";
    if ($("noip-imap-port")) $("noip-imap-port").value = Number(imap.imap_port || 993);
    if ($("noip-imap-folder")) $("noip-imap-folder").value = imap.folder || "INBOX";
    if ($("noip-imap-interval")) {
      $("noip-imap-interval").value = Number(imap.poll_interval_seconds || 45);
    }
    if ($("noip-imap-keywords")) {
      $("noip-imap-keywords").value = Array.isArray(imap.keyword_filters)
        ? imap.keyword_filters.join(", ")
        : imap.keyword_filters || "";
    }
    if ($("noip-imap-extract-images")) {
      $("noip-imap-extract-images").checked = imap.extract_images !== false;
    }
    if ($("noip-imap-ai-summary")) {
      $("noip-imap-ai-summary").checked = Boolean(imap.ai_summarize);
    }

    // Highlight active IMAP preset chip if host matches
    if ($("noip-imap-presets")) {
      const curHost = String(imap.imap_host || "").trim().toLowerCase();
      $("noip-imap-presets")
        .querySelectorAll("[data-imap-preset]")
        .forEach(function (btn) {
          const p = IMAP_PRESETS[btn.getAttribute("data-imap-preset")];
          const matched = Boolean(p && curHost && p.host.toLowerCase() === curHost);
          btn.classList.toggle("active", matched);
          btn.classList.toggle("btn-primary", matched);
        });
    }

    const imapBadge = $("noip-imap-status");
    if (imapBadge) {
      const imapErr = imap.last_error || imap.error || "";
      if (imap.enabled && imapErr) {
        imapBadge.className = "badge level-warning";
        imapBadge.textContent = "连接提示：" + String(imapErr).slice(0, 24);
        imapBadge.title = imapErr;
      } else if (imap.running) {
        imapBadge.className = "badge level-success";
        imapBadge.textContent = "运行中";
        imapBadge.title = "";
      } else if (imap.enabled) {
        imapBadge.className = "badge level-info";
        imapBadge.textContent = "已开启";
        imapBadge.title = "";
      } else {
        imapBadge.className = "badge";
        imapBadge.textContent = "未开启";
        imapBadge.title = "";
      }
    }

    // Sync profile selectors for both Cloud Mailbox and IMAP
    syncNoipProfileSelectors(cm.default_profile || "", imap.default_profile || "");

    // 3. Media Cloud Relay
    syncMediaRelayFormFromSettings(data.media_cloud_relay || null);
  }

  function collectImapFormPayload(overrideEnabled) {
    const emailAddr = $("noip-imap-email") ? $("noip-imap-email").value.trim() : "";
    let host = $("noip-imap-host") ? $("noip-imap-host").value.trim() : "";
    if (!host && emailAddr) {
      const inferred = inferImapHostFromEmail(emailAddr);
      if (inferred) {
        host = inferred;
        if ($("noip-imap-host")) $("noip-imap-host").value = inferred;
      }
    }
    return {
      enabled:
        overrideEnabled !== undefined
          ? Boolean(overrideEnabled)
          : Boolean($("noip-imap-enabled") && $("noip-imap-enabled").checked),
      imap_host: host,
      imap_port: Math.max(1, Number(($("noip-imap-port") && $("noip-imap-port").value) || 993)),
      use_ssl: true,
      email_address: emailAddr,
      email_password: $("noip-imap-password") ? $("noip-imap-password").value.trim() : "",
      folder: ($("noip-imap-folder") && $("noip-imap-folder").value.trim()) || "INBOX",
      poll_interval_seconds: Math.max(
        10,
        Number(($("noip-imap-interval") && $("noip-imap-interval").value) || 45)
      ),
      keyword_filters: parseKeywordList(
        $("noip-imap-keywords") ? $("noip-imap-keywords").value : ""
      ),
      default_profile: ($("noip-imap-profile") && $("noip-imap-profile").value) || null,
      extract_images: $("noip-imap-extract-images")
        ? $("noip-imap-extract-images").checked
        : true,
      ai_summarize: $("noip-imap-ai-summary")
        ? $("noip-imap-ai-summary").checked
        : false,
    };
  }

  // -------------------------------------------------------------------------
  // 5. AI Error Helper (Visual Mode Cards hiding irrelevant inputs!)
  // -------------------------------------------------------------------------
  function applyAgentModeVisual(modeValue) {
    const effectiveCard = modeValue === "cli" ? "cli" : "llm_api";
    $("ag-mode").value = modeValue;
    document.querySelectorAll("#ag-mode-cards .mode-card").forEach(function (card) {
      card.classList.toggle("active", card.getAttribute("data-agcard") === effectiveCard);
    });
    $("ag-panel-llm").style.display = effectiveCard === "llm_api" ? "block" : "none";
    $("ag-panel-cli").style.display = effectiveCard === "cli" ? "block" : "none";
  }

  async function loadAgentWorkspace() {
    try {
      const results = await Promise.all([
        apiFetch("/api/v1/agent/config"),
        apiFetch("/api/v1/agent-logs?limit=30"),
        apiFetch("/api/v1/history?limit=15"),
      ]);
      const cfg = results[0] || {};
      state.agentConfig = cfg;

      $("ag-enabled").checked = Boolean(cfg.agent_enabled);
      if ($("ag-suggest-runbooks")) {
        $("ag-suggest-runbooks").checked = Boolean(cfg.agent_suggest_runbooks);
      }
      applyAgentModeVisual(cfg.agent_mode || "auto");
      $("ag-strategy").value = cfg.agent_dispatch_strategy || "async_followup";
      $("ag-base-url").value = cfg.agent_base_url || "";
      $("ag-model").value = cfg.agent_model || "";
      $("ag-api-key").value = cfg.agent_api_key || "";
      $("ag-enable-tools").checked = cfg.agent_enable_tools !== false;
      $("ag-push-followup").checked = cfg.agent_push_followup !== false;
      $("ag-log-dirs").value = Array.isArray(cfg.agent_allowed_log_dirs)
        ? cfg.agent_allowed_log_dirs.join("\n")
        : "";
      $("ag-cli-cmd").value = Array.isArray(cfg.agent_cli_command)
        ? cfg.agent_cli_command.join(" ")
        : cfg.agent_cli_command || "";
      $("ag-cli-workdir").value = cfg.agent_cli_workdir || "";
      $("ag-cli-timeout").value = Number(cfg.agent_cli_timeout || 60);
      $("ag-sys-prompt").value = cfg.agent_system_prompt || "";

      renderAgentLogsList(results[1] || []);
      populateAgentHistoryPicker((results[2] || {}).items || []);
      await loadRunbooks();
    } catch (err) {
      showToast("加载 AI 设置失败: " + err.message, "error");
    }
  }

  // --- Whitelisted Auto-Remediation Commands ---
  const RUNBOOK_SCENARIO_TEMPLATES = [
    {
      id: "docker",
      iconKey: "box",
      tone: "info",
      title: "重启某个 Docker 容器",
      sub: "服务卡死时一键重启容器",
      action_type: "exec_argv",
      name: "重启指定 Docker 容器",
      desc: "当容器无响应或连接异常时重启该 Docker 容器",
      argvLines: "docker\nrestart\n你的容器名",
      timeout: 30,
    },
    {
      id: "http",
      iconKey: "globe",
      tone: "brand",
      title: "访问某个重启网址",
      sub: "调用内部 HTTP 接口重启服务",
      action_type: "http_request",
      name: "调用服务重启接口",
      desc: "通过调用内部重启接口恢复服务正常运行",
      method: "POST",
      url: "http://127.0.0.1:8080/restart",
      timeout: 30,
    },
    {
      id: "cache",
      iconKey: "broom",
      tone: "warning",
      title: "清理临时缓存文件夹",
      sub: "磁盘爆满时清理临时目录",
      action_type: "exec_argv",
      name: "清理临时缓存",
      desc: "清理临时缓存目录释放磁盘空间",
      argvLines: "python\n-c\nimport shutil; shutil.rmtree('./tmp_cache', ignore_errors=True)",
      timeout: 60,
    },
    {
      id: "script",
      iconKey: "wrench",
      tone: "neutral",
      title: "运行指定重启脚本",
      sub: "执行你提前写好的恢复脚本",
      action_type: "exec_argv",
      name: "运行重启脚本",
      desc: "运行提前准备好的本地维护或重启脚本",
      argvLines: "python\nrestart_service.py",
      timeout: 60,
    },
  ];

  async function loadRunbooks() {
    try {
      state.runbooks = (await apiFetch("/api/v1/runbooks")) || [];
    } catch (_) {
      state.runbooks = [];
    }
    renderRunbooksList();
  }

  function renderRunbooksList() {
    const box = $("runbooks-list-container");
    if (!box) return;
    if (!state.runbooks.length) {
      box.innerHTML =
        '<div style="grid-column:1/-1;">' +
        renderEmptyStateHtml({
          icon: "wrench",
          title: "还没有预设修复命令",
          desc: "点右上角「添加修复命令」，提前录入如重启 Docker 容器或调用内部重启接口后，即可配合 AI 推荐执行。",
        }) +
        "</div>";
      return;
    }

    box.innerHTML = state.runbooks
      .map(function (rb) {
        const isHttp = rb.action_type === "http_request";
        const cmdPreview = isHttp
          ? ((rb.http_config && rb.http_config.method) || "POST") + " " + ((rb.http_config && rb.http_config.url) || "")
          : (rb.exec_argv || []).join(" ");
        return (
          '<div class="channel-card ' +
          (rb.enabled ? "" : "disabled") +
          '" data-rbid="' +
          escapeHtml(rb.id) +
          '">' +
          "<div>" +
          '<div class="channel-card-top">' +
          '<div class="entity-title-row">' +
          '<span class="entity-icon tone-' +
          (isHttp ? "brand" : "neutral") +
          '">' +
          (ICONS ? ICONS.renderUi(isHttp ? "globe" : "terminal") : "") +
          "</span>" +
          '<div style="min-width:0;">' +
          '<h3 class="channel-name">' +
          '<span class="status-dot ' +
          (rb.enabled ? "online" : "") +
          '"></span><span>' +
          escapeHtml(rb.name) +
          "</span></h3>" +
          '<div class="channel-meta">' +
          "<code>" + escapeHtml(rb.id) + "</code>" +
          '<span class="badge level-info">' + (isHttp ? "访问网页接口 (HTTP)" : "本机固定命令") + "</span>" +
          (rb.require_approval ? '<span class="badge level-warning">需手机批准</span>' : '<span class="badge">免审批</span>') +
          (rb.verify_url ? '<span class="badge level-success">执行后自动检查恢复</span>' : "") +
          "</div></div></div>" +
          '<label class="switch" title="启用或暂停这条修复命令">' +
          '<input type="checkbox" class="rb-toggle-chk" data-id="' +
          escapeHtml(rb.id) +
          '" ' +
          (rb.enabled ? "checked" : "") +
          ' /><span class="switch-slider"></span></label></div>' +
          (rb.description
            ? '<div style="font-size:12px;color:var(--text-secondary);margin-top:6px;">' + escapeHtml(rb.description) + "</div>"
            : "") +
          '<div class="mono" style="margin-top:6px;font-size:11.5px;color:var(--text-tertiary);overflow:hidden;text-overflow:ellipsis;white-space:nowrap;" title="' +
          escapeHtml(cmdPreview) +
          '">' +
          escapeHtml(cmdPreview || "(未填写命令)") +
          "</div>" +
          '<div class="rb-exec-out" data-id="' + escapeHtml(rb.id) + '" style="display:none;"></div>' +
          "</div>" +
          '<div class="channel-actions">' +
          '<button type="button" class="btn btn-sm btn-subtle rb-btn-exec" data-id="' +
          escapeHtml(rb.id) +
          '">手动试运行</button>' +
          '<div style="display:flex;gap:6px;">' +
          '<button type="button" class="btn btn-sm rb-btn-edit" data-id="' +
          escapeHtml(rb.id) +
          '">编辑</button>' +
          '<button type="button" class="btn btn-sm btn-icon btn-danger rb-btn-del" data-id="' +
          escapeHtml(rb.id) +
          '" title="删除" aria-label="删除">' +
          SVGS.trash +
          "</button></div></div></div>"
        );
      })
      .join("");

    box.querySelectorAll(".rb-toggle-chk").forEach(function (chk) {
      chk.addEventListener("change", async function () {
        const id = chk.getAttribute("data-id");
        try {
          await apiFetch("/api/v1/runbooks/" + encodeURIComponent(id), {
            method: "PUT",
            body: { enabled: chk.checked },
          });
          showToast(chk.checked ? "修复命令已启用" : "修复命令已暂停", "success");
          await loadRunbooks();
          await loadDashboardStats();
        } catch (err) {
          chk.checked = !chk.checked;
          showToast("更新失败: " + err.message, "error");
        }
      });
    });

    box.querySelectorAll(".rb-btn-exec").forEach(function (btn) {
      btn.addEventListener("click", async function () {
        const id = btn.getAttribute("data-id");
        const rb = state.runbooks.find(function (x) { return x.id === id; });
        const ok = await confirmAction({
          title: "确认运行修复命令",
          message: "确定要立即手动运行修复命令「" + (rb ? rb.name : id) + "」吗？",
          confirmText: "立即运行",
          danger: false,
        });
        if (!ok) return;
        const outEl = box.querySelector('.rb-exec-out[data-id="' + id + '"]');
        btn.disabled = true;
        btn.textContent = "运行中...";
        try {
          const res = await apiFetch("/api/v1/runbooks/" + encodeURIComponent(id) + "/execute", {
            method: "POST",
            body: {},
          });
          if (outEl) {
            outEl.style.display = "block";
            const statusText = res.success ? "运行成功" : "运行失败";
            const metaBits = [];
            if (res.exit_code !== null && res.exit_code !== undefined) metaBits.push("退出码 " + res.exit_code);
            if (res.http_status !== null && res.http_status !== undefined) metaBits.push("HTTP " + res.http_status);
            if (res.verify_status_code !== null && res.verify_status_code !== undefined) {
              metaBits.push("恢复检查 " + res.verify_status_code + (res.verify_ok ? " 通过" : " 异常"));
            }
            if (res.duration_ms !== undefined) metaBits.push(Math.round(res.duration_ms) + "ms");
            const logText = [res.stdout_tail, res.stderr_tail, res.error].filter(Boolean).join("\n");
            outEl.innerHTML =
              '<div class="inline-result-box">' +
              '<div style="display:flex;align-items:center;justify-content:space-between;gap:6px;flex-wrap:wrap;">' +
              '<span class="badge ' + (res.success ? "level-success" : "level-error") + '">' + statusText + "</span>" +
              '<span class="mono" style="font-size:11px;color:var(--text-tertiary);">' + escapeHtml(metaBits.join(" · ")) + "</span>" +
              "</div>" +
              (logText ? "<pre>" + escapeHtml(logText.slice(0, 800)) + "</pre>" : "") +
              "</div>";
          }
          showToast(res.success ? "修复命令运行成功！" : "修复命令运行失败: " + (res.error || ""), res.success ? "success" : "warning");
          await loadAgentLogs();
        } catch (err) {
          showToast("运行失败: " + err.message, "error");
        } finally {
          btn.disabled = false;
          btn.textContent = "手动试运行";
        }
      });
    });

    box.querySelectorAll(".rb-btn-edit").forEach(function (btn) {
      btn.addEventListener("click", function () {
        const rb = state.runbooks.find(function (x) { return x.id === btn.getAttribute("data-id"); });
        if (rb) openRunbookModal(rb);
      });
    });

    box.querySelectorAll(".rb-btn-del").forEach(function (btn) {
      btn.addEventListener("click", async function () {
        const ok = await confirmAction({
          title: "删除修复命令",
          message: "确定删除这条预设修复命令吗？",
        });
        if (!ok) return;
        try {
          await apiFetch("/api/v1/runbooks/" + encodeURIComponent(btn.getAttribute("data-id")), {
            method: "DELETE",
          });
          showToast("已删除修复命令", "success");
          await loadRunbooks();
          await loadDashboardStats();
        } catch (err) {
          showToast("删除失败: " + err.message, "error");
        }
      });
    });
  }

  function openRunbookModal(existingRb) {
    const isEdit = Boolean(existingRb);
    const actType = isEdit ? existingRb.action_type : "exec_argv";
    const httpCfg = (isEdit && existingRb.http_config) || {};
    const existingBodyIsKv =
      httpCfg.json && typeof httpCfg.json === "object" && !Array.isArray(httpCfg.json);
    const existingRawBody = existingBodyIsKv
      ? ""
      : httpCfg.json
      ? JSON.stringify(httpCfg.json)
      : httpCfg.body
      ? String(httpCfg.body)
      : "";

    const templatesHtml = !isEdit
      ? '<div class="form-group">' +
        '<label class="form-label">点一个常见修复场景，一键填好模板：</label>' +
        '<div class="scenario-templates-grid" id="rb-scenario-templates">' +
        RUNBOOK_SCENARIO_TEMPLATES.map(function (tpl) {
          return (
            '<button type="button" class="scenario-tpl-btn" data-rbtpl="' + escapeHtml(tpl.id) + '">' +
            renderTemplateBadge(tpl.iconKey, tpl.tone) +
            '<span class="scenario-tpl-title">' + escapeHtml(tpl.title) + "</span>" +
            '<span class="scenario-tpl-sub">' + escapeHtml(tpl.sub) + "</span>" +
            "</button>"
          );
        }).join("") +
        "</div></div>"
      : "";

    openModal(
      isEdit ? "修改修复命令 · " + existingRb.name : "添加出问题时允许执行的修复命令",
      templatesHtml +
        '<div class="guide-callout">' +
        "只允许执行你提前填好的固定命令，AI 绝不能自己乱敲命令。也可以设置访问某个内部重启网址。保存后默认关闭，按需打开开关即可。" +
        "</div>" +
        '<div class="form-grid">' +
        '<div class="form-group"><label class="form-label">修复动作名称 <span class="tag-required">必填</span></label>' +
        '<input type="text" class="input" id="modal-rb-name" value="' + escapeHtml(isEdit ? existingRb.name : "") + '" placeholder="例如：重启指定 Docker 容器" /></div>' +
        '<div class="form-group"><label class="form-label">怎么执行修复？</label>' +
        '<select class="select" id="modal-rb-type">' +
        '<option value="exec_argv" ' + (actType === "exec_argv" ? "selected" : "") + ">运行本机程序或命令</option>" +
        '<option value="http_request" ' + (actType === "http_request" ? "selected" : "") + ">访问一个网页接口 (HTTP)</option>" +
        "</select></div></div>" +
        '<div class="form-group"><label class="form-label">什么情况下用它？（写给 AI 看，方便出报错时推荐给你）</label>' +
        '<input type="text" class="input" id="modal-rb-desc" value="' + escapeHtml(isEdit ? existingRb.description : "") + '" placeholder="例如：当缓存服务连接超时或卡死时重启容器" /></div>' +
        '<div id="modal-rb-exec-panel" style="display:' + (actType === "exec_argv" ? "block" : "none") + ';">' +
        '<div class="form-group"><label class="form-label">要执行的程序和参数（每行填一个词，不用加引号） <span class="tag-required">必填</span></label>' +
        '<textarea class="textarea mono" rows="3" id="modal-rb-argv" placeholder="例如每行一个词：\ndocker\nrestart\n你的容器名">' +
        escapeHtml(isEdit ? (existingRb.exec_argv || []).join("\n") : "") +
        "</textarea></div>" +
        '<div class="form-group"><label class="form-label">在哪个文件夹下运行（可不填）</label>' +
        '<input type="text" class="input mono" id="modal-rb-cwd" value="' + escapeHtml(isEdit && existingRb.working_dir ? existingRb.working_dir : "") + '" placeholder="留空则默认在当前文件夹运行" /></div></div>' +
        '<div id="modal-rb-http-panel" style="display:' + (actType === "http_request" ? "block" : "none") + ';">' +
        '<div class="form-grid">' +
        '<div class="form-group"><label class="form-label">请求方式</label>' +
        '<select class="select" id="modal-rb-http-method">' +
        ["POST", "GET", "PUT", "DELETE"]
          .map(function (m) {
            return '<option value="' + m + '" ' + ((httpCfg.method || "POST").toUpperCase() === m ? "selected" : "") + ">" + m + "</option>";
          })
          .join("") +
        "</select></div>" +
        '<div class="form-group"><label class="form-label">要访问的网址 <span class="tag-required">必填</span></label>' +
        '<input type="url" class="input mono" id="modal-rb-http-url" value="' + escapeHtml(httpCfg.url || "") + '" placeholder="http://127.0.0.1:8080/restart" /></div></div>' +
        '<div class="form-group"><label class="form-label">附带参数（选填，点“添加一行”逐条填写）</label>' +
        '<div id="modal-rb-http-body-kv"></div></div>' +
        '<div class="form-group"><label class="form-label">自定义请求头（选填，如鉴权令牌）</label>' +
        '<div id="modal-rb-http-headers-kv"></div></div>' +
        '<details class="advanced-fold" style="margin-bottom:12px;"' + (existingRawBody ? " open" : "") + ">" +
        "<summary><span>高级：自定义原始请求文本（一般不用填）</span>" + SVGS.chevronDown + "</summary>" +
        '<div class="advanced-fold-body">' +
        '<textarea class="textarea mono" rows="2" id="modal-rb-http-raw-body" placeholder="只有对方接口要求纯文本或特殊格式时才填这里">' +
        escapeHtml(existingRawBody) +
        "</textarea></div></details></div>" +
        '<div class="form-grid">' +
        '<div class="form-group"><label class="form-label">最多等多久算超时（秒）</label>' +
        '<input type="number" min="1" max="600" class="input mono" id="modal-rb-timeout" value="' + escapeHtml(String(isEdit ? existingRb.timeout_seconds : 30)) + '" /></div>' +
        '<div class="form-group"><label class="form-label">执行完检查哪个网址确认恢复？ <span class="tag-optional">选填</span></label>' +
        '<input type="url" class="input mono" id="modal-rb-verify-url" value="' + escapeHtml(isEdit && existingRb.verify_url ? existingRb.verify_url : "") + '" placeholder="http://127.0.0.1:8080/health" /></div></div>' +
        '<div class="form-group"><div class="switch-row"><span>AI 推荐后必须经你手机点头【批准】才运行（强烈推荐）</span>' +
        '<label class="switch"><input type="checkbox" id="modal-rb-req-apr" ' + (!isEdit || existingRb.require_approval ? "checked" : "") + ' /><span class="switch-slider"></span></label></div></div>' +
        '<div class="switch-row"><span>启用这条修复命令（默认关闭，按需开启）</span>' +
        '<label class="switch"><input type="checkbox" id="modal-rb-enabled" ' + (isEdit && existingRb.enabled ? "checked" : "") + ' /><span class="switch-slider"></span></label></div>',
      '<button type="button" class="btn" id="btn-rb-cancel">取消</button>' +
        '<button type="button" class="btn btn-primary" id="btn-rb-save">保存修复命令</button>'
    );

    renderKvEditor(
      $("modal-rb-http-body-kv"),
      existingBodyIsKv ? httpCfg.json : {},
      "参数名（如 service）",
      "参数值（如 redis）"
    );
    renderKvEditor(
      $("modal-rb-http-headers-kv"),
      httpCfg.headers || {},
      "请求头名称（如 Authorization）",
      "内容（如 Bearer xxx）"
    );

    if (!isEdit && $("rb-scenario-templates")) {
      $("rb-scenario-templates").querySelectorAll(".scenario-tpl-btn").forEach(function (btn) {
        btn.addEventListener("click", function () {
          const tplId = btn.getAttribute("data-rbtpl");
          const tpl = RUNBOOK_SCENARIO_TEMPLATES.find(function (t) { return t.id === tplId; });
          if (!tpl) return;
          $("rb-scenario-templates").querySelectorAll(".scenario-tpl-btn").forEach(function (b) {
            b.classList.toggle("active", b === btn);
          });
          $("modal-rb-name").value = tpl.name;
          $("modal-rb-desc").value = tpl.desc || "";
          $("modal-rb-type").value = tpl.action_type;
          $("modal-rb-timeout").value = String(tpl.timeout || 30);
          const isHttp = tpl.action_type === "http_request";
          $("modal-rb-exec-panel").style.display = isHttp ? "none" : "block";
          $("modal-rb-http-panel").style.display = isHttp ? "block" : "none";
          if (isHttp) {
            $("modal-rb-http-method").value = tpl.method || "POST";
            $("modal-rb-http-url").value = tpl.url || "";
          } else {
            $("modal-rb-argv").value = tpl.argvLines || "";
          }
          showToast("已套用「" + tpl.title + "」模板，按需改一下名称或网址即可保存", "info");
        });
      });
    }

    $("modal-rb-type").addEventListener("change", function (ev) {
      const isHttp = ev.target.value === "http_request";
      $("modal-rb-exec-panel").style.display = isHttp ? "none" : "block";
      $("modal-rb-http-panel").style.display = isHttp ? "block" : "none";
    });

    $("btn-rb-cancel").addEventListener("click", closeModal);
    $("btn-rb-save").addEventListener("click", async function () {
      const name = $("modal-rb-name").value.trim();
      const actionType = $("modal-rb-type").value;
      if (!name) {
        showToast("请先填写修复动作名称", "warning");
        return;
      }
      const payload = {
        name: name,
        description: $("modal-rb-desc").value.trim(),
        enabled: $("modal-rb-enabled").checked,
        action_type: actionType,
        exec_argv: [],
        http_config: {},
        working_dir: $("modal-rb-cwd").value.trim() || null,
        timeout_seconds: Math.max(1, Number($("modal-rb-timeout").value || 30)),
        require_approval: $("modal-rb-req-apr").checked,
        verify_url: $("modal-rb-verify-url").value.trim() || null,
        verify_delay_seconds: isEdit ? Number(existingRb.verify_delay_seconds || 3) : 3,
      };
      if (actionType === "exec_argv") {
        const rawText = $("modal-rb-argv").value.trim();
        const lines = rawText
          .split(/\r?\n/)
          .map(function (l) { return l.trim(); })
          .filter(Boolean);
        payload.exec_argv = lines.length > 1 ? lines : splitArgsSafe(rawText);
        if (!payload.exec_argv.length) {
          showToast("请填写要执行的程序和参数", "warning");
          return;
        }
      } else {
        const url = $("modal-rb-http-url").value.trim();
        if (!url) {
          showToast("请填写要访问的网址", "warning");
          return;
        }
        payload.http_config = { method: $("modal-rb-http-method").value || "POST", url: url };
        const hdrs = collectKvEditor($("modal-rb-http-headers-kv"));
        if (Object.keys(hdrs).length) {
          payload.http_config.headers = hdrs;
        }
        const bodyKv = collectKvEditor($("modal-rb-http-body-kv"));
        const rawBody = ($("modal-rb-http-raw-body") ? $("modal-rb-http-raw-body").value : "").trim();
        if (Object.keys(bodyKv).length) {
          payload.http_config.json = bodyKv;
        } else if (rawBody) {
          try {
            payload.http_config.json = JSON.parse(rawBody);
          } catch (_) {
            payload.http_config.body = rawBody;
          }
        }
      }
      try {
        if (isEdit) {
          await apiFetch("/api/v1/runbooks/" + encodeURIComponent(existingRb.id), {
            method: "PUT",
            body: payload,
          });
          showToast("修复命令已更新", "success");
        } else {
          await apiFetch("/api/v1/runbooks", { method: "POST", body: payload });
          showToast("修复命令已添加", "success");
        }
        closeModal();
        await loadRunbooks();
        await loadDashboardStats();
      } catch (err) {
        showToast("保存失败: " + err.message, "error");
      }
    });
  }

  async function loadAgentLogs() {
    try {
      const logs = await apiFetch("/api/v1/agent-logs?limit=30");
      renderAgentLogsList(logs || []);
    } catch (_) {}
  }

  function populateAgentHistoryPicker(items) {
    const sel = $("ag-pick-history");
    if (!sel) return;
    sel.innerHTML =
      '<option value="">使用下方文本框里的内容</option>' +
      items
        .map(function (it) {
          const displayTitle = cleanTitle(it.title);
          return (
            '<option value="' +
            escapeHtml(it.message_id) +
            '" data-title="' +
            escapeHtml(displayTitle) +
            '" data-content="' +
            escapeHtml(it.content) +
            '">' +
            escapeHtml(displayTitle) +
            "</option>"
          );
        })
        .join("");
  }

  function renderAgentLogsList(logs) {
    const box = $("agent-logs-list");
    if (!logs.length) {
      box.innerHTML = renderEmptyStateHtml({
        icon: "sparkles",
        compact: true,
        title: "暂无 AI 分析记录",
        desc: "点击上方「立即让 AI 帮我分析」即可测试报错归因效果。",
      });
      return;
    }
    box.innerHTML = logs
      .map(function (lg) {
        const ev = String(lg.event_type || "");
        const cls =
          ev === "agent.completed" ||
          ev === "runbook.executed" ||
          ev === "runbook.approved" ||
          ev === "mcp_guard.approved"
            ? "level-success"
            : ev === "agent.failed" ||
              ev === "runbook.rejected" ||
              ev === "mcp_guard.denied"
            ? "level-error"
            : ev === "mcp_guard.blocked" || ev === "runbook.suggested"
            ? "level-warning"
            : "level-info";
        const label = formatAgentEventLabel(ev);
        return (
          '<div class="event-item">' +
          '<div class="event-main">' +
          '<div class="event-title-row"><span class="badge ' +
          cls +
          '">' +
          escapeHtml(label) +
          "</span></div>" +
          '<div class="event-summary">' +
          escapeHtml(lg.summary) +
          "</div></div>" +
          '<div class="event-time">' +
          escapeHtml(formatTime(lg.created_at)) +
          "</div></div>"
        );
      })
      .join("");
  }

  // -------------------------------------------------------------------------
  // 6. Connect Coding AI (MCP), Human Input Approvals & MCP Security Guard Proxy
  // -------------------------------------------------------------------------
  async function loadMcpAndApprovals() {
    renderMcpToolsCards();
    updateMcpPasteGuide();
    try {
      const results = await Promise.all([
        apiFetch("/api/v1/mcp/config-snippets"),
        apiFetch(
          "/api/v1/approvals" +
            (state.approvalStatusFilter ? "?status=" + encodeURIComponent(state.approvalStatusFilter) : "")
        ),
        loadBridgesWorkspace().catch(function () { return null; }),
        loadMcpUpstreams().catch(function () { return null; }),
      ]);
      state.mcpSnippets = results[0];
      renderMcpSnippetCode();
      renderApprovalsList(results[1] || []);
    } catch (err) {
      showToast("加载配置失败: " + err.message, "error");
    }
  }

  const MCP_GUARD_TEMPLATES = [
    {
      id: "db",
      iconKey: "database",
      tone: "info",
      title: "保护数据库（删表/清空前先问我）",
      sub: "查询自动放行，删改数据先发手机确认",
      name: "数据库安全锁",
      transport: "stdio",
      command: "npx",
      args: "-y @modelcontextprotocol/server-postgres",
      rules: [
        {
          name: "放行只读查询",
          tool_pattern: "*select*,*query*,*describe*,*list*,*show*,*read*",
          arg_regex: "",
          action: "allow",
        },
        {
          name: "删表或修改数据前先问我",
          tool_pattern: "*drop*,*delete*,*truncate*,*alter*,*update*,*execute*",
          arg_regex: "(?i)\\b(DROP|DELETE|TRUNCATE|ALTER|UPDATE)\\b",
          action: "require_approval",
        },
      ],
    },
    {
      id: "files",
      iconKey: "folder",
      tone: "warning",
      title: "保护电脑文件（删改重要文件先问我）",
      sub: "读文件直接放行，删改移动前问我",
      name: "文件操作安全锁",
      transport: "stdio",
      command: "npx",
      args: "-y @modelcontextprotocol/server-filesystem",
      rules: [
        {
          name: "放行读取与搜索",
          tool_pattern: "*read*,*list*,*search*,*stat*,*get*",
          arg_regex: "",
          action: "allow",
        },
        {
          name: "删改或移动文件前先问我",
          tool_pattern: "*delete*,*remove*,*unlink*,*write*,*move*,*rename*,*edit*",
          arg_regex: "",
          action: "require_approval",
        },
      ],
    },
    {
      id: "shell",
      iconKey: "terminal",
      tone: "danger",
      title: "保护命令行（执行危险命令先问我）",
      sub: "AI 运行终端命令前先发手机确认",
      name: "命令行安全锁",
      transport: "stdio",
      command: "uvx",
      args: "mcp-server-shell",
      rules: [
        {
          name: "执行命令前先发手机问我",
          tool_pattern: "*run*,*exec*,*shell*,*bash*,*command*,*terminal*",
          arg_regex: "",
          action: "require_approval",
        },
      ],
    },
  ];

  async function loadMcpUpstreams() {
    try {
      state.mcpUpstreams = (await apiFetch("/api/v1/mcp-guard/upstreams")) || [];
    } catch (_) {
      state.mcpUpstreams = [];
    }
    renderMcpUpstreamsList();
  }

  function renderMcpUpstreamsList() {
    const box = $("mcp-upstreams-list-container");
    if (!box) return;
    if (!state.mcpUpstreams.length) {
      box.innerHTML =
        '<div style="grid-column:1/-1;">' +
        renderEmptyStateHtml({
          icon: "shield",
          title: "还没有添加 AI 插件安全锁",
          desc: "给数据库、电脑文件或命令行插件加上安全锁，高危操作前先发手机由你确认。",
        }) +
        "</div>";
      return;
    }

    const origin = window.location.origin;
    box.innerHTML = state.mcpUpstreams
      .map(function (up) {
        const proxyUrl = up.proxy_url || origin + "/mcp/proxy/" + encodeURIComponent(up.id);
        const localProxyCmd = "python -m omnipush mcp-proxy --upstream " + up.id;
        const isHttp = up.transport === "http";
        const targetText = isHttp
          ? up.http_url || "(未填插件网络地址)"
          : [up.command || ""].concat(up.args || []).join(" ");
        const rulesPreview = (up.rules || [])
          .slice(0, 3)
          .map(function (r) {
            const cls =
              r.action === "deny" ? "level-error" : r.action === "allow" ? "level-success" : "level-warning";
            return '<span class="badge ' + cls + '">' + escapeHtml(r.name || r.tool_pattern || r.action) + "</span>";
          })
          .join(" ");

        return (
          '<div class="channel-card ' +
          (up.enabled ? "" : "disabled") +
          '">' +
          "<div>" +
          '<div class="channel-card-top">' +
          '<div class="entity-title-row">' +
          '<span class="entity-icon tone-brand">' +
          (ICONS ? ICONS.renderUi("shield") : "") +
          "</span>" +
          '<div style="min-width:0;">' +
          '<h3 class="channel-name">' +
          '<span class="status-dot ' +
          (up.enabled ? "online" : "") +
          '"></span><span>' +
          escapeHtml(up.name) +
          "</span></h3>" +
          '<div class="channel-meta">' +
          '<span class="badge level-info">' + (isHttp ? "远程网络接口" : "本机运行") + "</span>" +
          "<code>" + escapeHtml(up.id) + "</code>" +
          '<span class="badge">规则 ' + (up.rules || []).length + " 条</span>" +
          "</div></div></div>" +
          '<label class="switch" title="启用或暂停这道安全锁">' +
          '<input type="checkbox" class="mcpup-toggle-chk" data-id="' +
          escapeHtml(up.id) +
          '" ' +
          (up.enabled ? "checked" : "") +
          ' /><span class="switch-slider"></span></label></div>' +
          '<div class="mono" style="margin-top:8px;font-size:11.5px;color:var(--text-secondary);overflow:hidden;text-overflow:ellipsis;white-space:nowrap;" title="' +
          escapeHtml(targetText) +
          '">受管插件：' +
          escapeHtml(targetText) +
          "</div>" +
          (rulesPreview ? '<div style="margin-top:6px;display:flex;gap:5px;flex-wrap:wrap;">' + rulesPreview + "</div>" : "") +
          '<div class="input-with-btn" style="margin-top:8px;">' +
          '<input type="text" class="input mono" value="' + escapeHtml(proxyUrl) + '" readonly style="font-size:11px;height:28px;" />' +
          '<button type="button" class="btn btn-sm mcpup-copy-url" data-val="' + escapeHtml(proxyUrl) + '">复制网络代理地址</button></div>' +
          "</div>" +
          '<div class="channel-actions">' +
          '<button type="button" class="btn btn-sm mcpup-copy-cli" data-val="' + escapeHtml(localProxyCmd) + '">复制本机接入命令</button>' +
          '<div style="display:flex;gap:6px;">' +
          '<button type="button" class="btn btn-sm mcpup-btn-edit" data-id="' + escapeHtml(up.id) + '">编辑</button>' +
          '<button type="button" class="btn btn-sm btn-icon btn-danger mcpup-btn-del" data-id="' + escapeHtml(up.id) + '" title="删除" aria-label="删除">' +
          SVGS.trash +
          "</button></div></div></div>"
        );
      })
      .join("");

    box.querySelectorAll(".mcpup-toggle-chk").forEach(function (chk) {
      chk.addEventListener("change", async function () {
        const id = chk.getAttribute("data-id");
        try {
          await apiFetch("/api/v1/mcp-guard/upstreams/" + encodeURIComponent(id), {
            method: "PUT",
            body: { enabled: chk.checked },
          });
          showToast(chk.checked ? "安全锁已开启" : "安全锁已暂停", "success");
          await loadMcpUpstreams();
          await loadDashboardStats();
        } catch (err) {
          chk.checked = !chk.checked;
          showToast("更新失败: " + err.message, "error");
        }
      });
    });

    box.querySelectorAll(".mcpup-copy-url").forEach(function (btn) {
      btn.addEventListener("click", function () {
        copyText(btn.getAttribute("data-val"), "网络代理地址");
      });
    });

    box.querySelectorAll(".mcpup-copy-cli").forEach(function (btn) {
      btn.addEventListener("click", function () {
        copyText(btn.getAttribute("data-val"), "本机接入命令");
      });
    });

    box.querySelectorAll(".mcpup-btn-edit").forEach(function (btn) {
      btn.addEventListener("click", function () {
        const up = state.mcpUpstreams.find(function (x) { return x.id === btn.getAttribute("data-id"); });
        if (up) openMcpUpstreamModal(up);
      });
    });

    box.querySelectorAll(".mcpup-btn-del").forEach(function (btn) {
      btn.addEventListener("click", async function () {
        const ok = await confirmAction({
          title: "删除安全锁",
          message: "确定删除这道 AI 插件安全锁吗？",
        });
        if (!ok) return;
        try {
          await apiFetch("/api/v1/mcp-guard/upstreams/" + encodeURIComponent(btn.getAttribute("data-id")), {
            method: "DELETE",
          });
          showToast("已删除安全锁配置", "success");
          await loadMcpUpstreams();
          await loadDashboardStats();
        } catch (err) {
          showToast("删除失败: " + err.message, "error");
        }
      });
    });
  }

  function openMcpUpstreamModal(existingUp) {
    const isEdit = Boolean(existingUp);
    const trans = isEdit ? existingUp.transport : "stdio";
    const initRules =
      isEdit && existingUp.rules && existingUp.rules.length
        ? existingUp.rules
        : [
            {
              name: "拦截危险删除与执行操作",
              tool_pattern: "*delete*,*drop*,*remove*,*exec*,*truncate*,*destroy*",
              arg_regex: "(?i)\\b(DROP|DELETE|TRUNCATE|rm\\s+-rf)\\b",
              action: "require_approval",
            },
          ];

    const profOpts =
      '<option value="">默认通知方式</option>' +
      (state.profiles || [])
        .map(function (p) {
          const sel = isEdit && existingUp.approval_profile === p.name ? "selected" : "";
          return '<option value="' + escapeHtml(p.name) + '" ' + sel + ">" + escapeHtml(p.name) + "</option>";
        })
        .join("");

    function buildRuleRowHtml(r) {
      return (
        '<div class="guard-rule-row">' +
        '<input type="text" class="input gr-name" placeholder="规则名称" value="' + escapeHtml(r.name || "") + '" style="height:31px;font-size:12px;" />' +
        '<input type="text" class="input mono gr-pat" placeholder="工具名（如 *delete*）" value="' + escapeHtml(r.tool_pattern || "") + '" style="height:31px;font-size:11.5px;" />' +
        '<input type="text" class="input mono gr-regex" placeholder="触发词（选填，高级）" value="' + escapeHtml(r.arg_regex || "") + '" style="height:31px;font-size:11.5px;" />' +
        '<select class="select gr-act" style="height:31px;font-size:12px;">' +
        '<option value="require_approval" ' + (r.action === "require_approval" ? "selected" : "") + ">先发手机问我</option>" +
        '<option value="allow" ' + (r.action === "allow" ? "selected" : "") + ">直接放行</option>" +
        '<option value="deny" ' + (r.action === "deny" ? "selected" : "") + ">直接禁止</option>" +
        "</select>" +
        '<button type="button" class="btn btn-sm btn-icon btn-danger gr-rm" title="移除规则">' + SVGS.close + "</button>" +
        "</div>"
      );
    }

    const templatesHtml = !isEdit
      ? '<div class="form-group">' +
        '<label class="form-label">点一个常见保护场景，一键填好拦截规则：</label>' +
        '<div class="scenario-templates-grid" id="up-scenario-templates">' +
        MCP_GUARD_TEMPLATES.map(function (tpl) {
          return (
            '<button type="button" class="scenario-tpl-btn" data-uptpl="' + escapeHtml(tpl.id) + '">' +
            renderTemplateBadge(tpl.iconKey, tpl.tone) +
            '<span class="scenario-tpl-title">' + escapeHtml(tpl.title) + "</span>" +
            '<span class="scenario-tpl-sub">' + escapeHtml(tpl.sub) + "</span>" +
            "</button>"
          );
        }).join("") +
        "</div></div>"
      : "";

    openModal(
      isEdit ? "修改 AI 安全锁 · " + existingUp.name : "添加一个要管住的 AI 插件 (MCP)",
      templatesHtml +
        '<div class="form-grid">' +
        '<div class="form-group"><label class="form-label">给这道安全锁起个名字 <span class="tag-required">必填</span></label>' +
        '<input type="text" class="input" id="modal-up-name" value="' + escapeHtml(isEdit ? existingUp.name : "") + '" placeholder="例如：数据库安全锁 / 文件操作安全锁" /></div>' +
        '<div class="form-group"><label class="form-label">这个插件是怎么运行的？</label>' +
        '<select class="select" id="modal-up-transport">' +
        '<option value="stdio" ' + (trans === "stdio" ? "selected" : "") + ">在这台电脑本地运行</option>" +
        '<option value="http" ' + (trans === "http" ? "selected" : "") + ">远程网络接口 (HTTP / SSE)</option>" +
        "</select></div></div>" +
        '<div id="modal-up-stdio-panel" style="display:' + (trans === "stdio" ? "block" : "none") + ';">' +
        '<div class="form-grid">' +
        '<div class="form-group"><label class="form-label">启动程序 <span class="tag-required">必填</span></label>' +
        '<input type="text" class="input mono" id="modal-up-cmd" value="' + escapeHtml(isEdit ? existingUp.command : "") + '" placeholder="例如 npx 或 uvx 或 python" /></div>' +
        '<div class="form-group"><label class="form-label">启动参数（空格分隔）</label>' +
        '<input type="text" class="input mono" id="modal-up-args" value="' + escapeHtml(isEdit ? (existingUp.args || []).join(" ") : "") + '" placeholder="-y @modelcontextprotocol/server-postgres" /></div></div>' +
        '<div class="form-group"><label class="form-label">环境变量（选填，点“添加一行”逐条填写，不用写大括号）</label>' +
        '<div id="modal-up-env-kv"></div></div></div>' +
        '<div id="modal-up-http-panel" style="display:' + (trans === "http" ? "block" : "none") + ';">' +
        '<div class="form-group"><label class="form-label">插件网络地址 <span class="tag-required">必填</span></label>' +
        '<input type="url" class="input mono" id="modal-up-http-url" value="' + escapeHtml(isEdit ? existingUp.http_url : "") + '" placeholder="http://127.0.0.1:9100/mcp" /></div>' +
        '<div class="form-group"><label class="form-label">自定义请求头（选填，点“添加一行”逐条填写）</label>' +
        '<div id="modal-up-headers-kv"></div></div></div>' +
        '<div class="form-group">' +
        '<div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:6px;">' +
        '<label class="form-label" style="margin:0;">哪些操作需要拦住？（从上到下依次判断，没命中的默认放行）</label>' +
        '<button type="button" class="btn btn-sm" id="btn-up-add-rule">+ 添加规则</button></div>' +
        '<div class="guard-rule-row" style="margin-bottom:4px;font-size:11px;color:var(--text-tertiary);font-weight:560;">' +
        "<span>规则名称</span><span>哪些操作受管（工具名）</span><span>触发词（选填，高级）</span><span>处理方式</span><span></span></div>" +
        '<div id="modal-up-rules-box">' + initRules.map(buildRuleRowHtml).join("") + "</div></div>" +
        '<div class="form-grid">' +
        '<div class="form-group"><label class="form-label">手机确认最多等多久（秒）</label>' +
        '<input type="number" min="10" class="input mono" id="modal-up-timeout" value="' + escapeHtml(String(isEdit ? existingUp.approval_timeout_seconds : 300)) + '" /></div>' +
        '<div class="form-group"><label class="form-label">把询问消息发给哪个分组</label>' +
        '<select class="select" id="modal-up-profile">' + profOpts + "</select></div></div>" +
        '<div class="switch-row"><span>启用这道安全锁（默认关闭，按需开启）</span>' +
        '<label class="switch"><input type="checkbox" id="modal-up-enabled" ' + (isEdit && existingUp.enabled ? "checked" : "") + ' /><span class="switch-slider"></span></label></div>',
      '<button type="button" class="btn" id="btn-up-cancel">取消</button>' +
        '<button type="button" class="btn btn-primary" id="btn-up-save">保存安全锁</button>'
    );

    renderKvEditor(
      $("modal-up-env-kv"),
      isEdit && existingUp.env ? existingUp.env : {},
      "变量名（如 DATABASE_URL）",
      "变量值"
    );
    renderKvEditor(
      $("modal-up-headers-kv"),
      isEdit && existingUp.http_headers ? existingUp.http_headers : {},
      "请求头名称（如 Authorization）",
      "内容（如 Bearer xxx）"
    );

    function bindRuleRemoveBtns() {
      $("modal-up-rules-box").querySelectorAll(".gr-rm").forEach(function (btn) {
        btn.onclick = function () { btn.parentElement.remove(); };
      });
    }
    bindRuleRemoveBtns();

    if (!isEdit && $("up-scenario-templates")) {
      $("up-scenario-templates").querySelectorAll(".scenario-tpl-btn").forEach(function (btn) {
        btn.addEventListener("click", function () {
          const tplId = btn.getAttribute("data-uptpl");
          const tpl = MCP_GUARD_TEMPLATES.find(function (t) { return t.id === tplId; });
          if (!tpl) return;
          $("up-scenario-templates").querySelectorAll(".scenario-tpl-btn").forEach(function (b) {
            b.classList.toggle("active", b === btn);
          });
          $("modal-up-name").value = tpl.name;
          $("modal-up-transport").value = tpl.transport || "stdio";
          const isHttp = (tpl.transport || "stdio") === "http";
          $("modal-up-stdio-panel").style.display = isHttp ? "none" : "block";
          $("modal-up-http-panel").style.display = isHttp ? "block" : "none";
          $("modal-up-cmd").value = tpl.command || "";
          $("modal-up-args").value = tpl.args || "";
          $("modal-up-rules-box").innerHTML = (tpl.rules || []).map(buildRuleRowHtml).join("");
          bindRuleRemoveBtns();
          showToast("已套用「" + tpl.title + "」保护规则", "info");
        });
      });
    }

    $("btn-up-add-rule").addEventListener("click", function () {
      const div = document.createElement("div");
      div.innerHTML = buildRuleRowHtml({ name: "新拦截规则", tool_pattern: "*write*,*exec*", arg_regex: "", action: "require_approval" });
      $("modal-up-rules-box").appendChild(div.firstElementChild);
      bindRuleRemoveBtns();
    });

    $("modal-up-transport").addEventListener("change", function (ev) {
      const isHttp = ev.target.value === "http";
      $("modal-up-stdio-panel").style.display = isHttp ? "none" : "block";
      $("modal-up-http-panel").style.display = isHttp ? "block" : "none";
    });

    $("btn-up-cancel").addEventListener("click", closeModal);
    $("btn-up-save").addEventListener("click", async function () {
      const name = $("modal-up-name").value.trim();
      const transport = $("modal-up-transport").value;
      if (!name) {
        showToast("请先给这道安全锁起个名字", "warning");
        return;
      }
      const envObj = collectKvEditor($("modal-up-env-kv"));
      const hdrsObj = collectKvEditor($("modal-up-headers-kv"));
      const rules = [];
      $("modal-up-rules-box").querySelectorAll(".guard-rule-row").forEach(function (row) {
        const rName = row.querySelector(".gr-name").value.trim() || "拦截规则";
        const rPat = row.querySelector(".gr-pat").value.trim();
        const rReg = row.querySelector(".gr-regex").value.trim();
        const rAct = row.querySelector(".gr-act").value || "require_approval";
        if (rPat || rReg) {
          rules.push({ name: rName, tool_pattern: rPat, arg_regex: rReg, action: rAct });
        }
      });

      const payload = {
        name: name,
        enabled: $("modal-up-enabled").checked,
        transport: transport,
        command: $("modal-up-cmd").value.trim(),
        args: splitArgsSafe($("modal-up-args").value),
        env: envObj,
        http_url: $("modal-up-http-url").value.trim(),
        http_headers: hdrsObj,
        rules: rules,
        approval_timeout_seconds: Math.max(10, Number($("modal-up-timeout").value || 300)),
        approval_profile: $("modal-up-profile").value || null,
      };
      try {
        if (isEdit) {
          await apiFetch("/api/v1/mcp-guard/upstreams/" + encodeURIComponent(existingUp.id), {
            method: "PUT",
            body: payload,
          });
          showToast("安全锁已更新", "success");
        } else {
          await apiFetch("/api/v1/mcp-guard/upstreams", { method: "POST", body: payload });
          showToast("安全锁已创建！可复制下方网络地址或本机接入命令填进 AI 工具", "success");
        }
        closeModal();
        await loadMcpUpstreams();
        await loadDashboardStats();
      } catch (err) {
        showToast("保存失败: " + err.message, "error");
      }
    });
  }

  function updateMcpPasteGuide() {
    const el = $("mcp-where-to-paste");
    if (el) {
      el.textContent = MCP_PASTE_GUIDES[state.mcpClient] || MCP_PASTE_GUIDES.cursor;
    }
  }

  async function loadApprovals() {
    try {
      const list = await apiFetch(
        "/api/v1/approvals" +
          (state.approvalStatusFilter ? "?status=" + encodeURIComponent(state.approvalStatusFilter) : "")
      );
      renderApprovalsList(list || []);
    } catch (_) {}
  }

  function renderMcpToolsCards() {
    const box = $("mcp-tools-cards");
    if (!box || box.children.length > 0) return;
    box.innerHTML = MCP_BUILTIN_TOOLS.map(function (t) {
      return (
        '<div class="event-item" style="padding:9px 12px;">' +
        '<div class="event-main">' +
        '<div class="event-title-row"><strong>' +
        escapeHtml(t.title) +
        '</strong><span class="badge">' +
        escapeHtml(t.badge) +
        "</span></div>" +
        '<div class="event-summary">' +
        escapeHtml(t.desc) +
        "</div></div></div>"
      );
    }).join("");
  }

  function renderMcpSnippetCode() {
    const pre = $("mcp-snippet-code");
    if (!pre || !state.mcpSnippets) return;
    const clientData = (state.mcpSnippets.clients || {})[state.mcpClient] || {};

    if (state.mcpClient === "claude_desktop") {
      pre.textContent =
        state.mcpTransport === "stdio"
          ? clientData.json || state.mcpSnippets.stdio.json
          : state.mcpSnippets.http.json;
      return;
    }

    if (state.mcpTransport === "stdio") {
      pre.textContent = clientData.stdio_json || state.mcpSnippets.stdio.json;
    } else {
      pre.textContent = clientData.http_json || clientData.sse_json || state.mcpSnippets.http.json;
    }
  }

  function renderApprovalsList(records) {
    const box = $("approvals-list-container");
    if (!records.length) {
      box.innerHTML = renderEmptyStateHtml({
        icon: "shieldCheck",
        compact: true,
        title: "暂无待你确认的请求",
        desc: "点右上角「发模拟审批」可立即体验手机审批按钮和验证码表单回填。",
      });
      return;
    }

    const statusTextMap = {
      pending: "等你批复",
      approved: "已同意",
      rejected: "已拒绝",
      expired: "已过期",
    };

    box.innerHTML = records
      .map(function (rec) {
        const isPending = rec.status === "pending";
        const attachTokens = rec.attachment_tokens || [];
        const attachHtml = attachTokens.length
          ? '<div class="approval-attachments">' +
            attachTokens
              .map(function (tok) {
                const imgUrl = "/media/" + encodeURIComponent(tok);
                return (
                  '<a href="' + imgUrl + '" target="_blank" rel="noopener" title="点击查看大图">' +
                  '<img class="approval-attach-img" src="' + imgUrl + '" alt="审批附件图" /></a>'
                );
              })
              .join("") +
            "</div>"
          : "";

        const inputFields = rec.input_fields || [];
        const inputFormHtml =
          isPending && inputFields.length
            ? '<div class="approval-input-form" data-apr-form="' +
              escapeHtml(rec.id) +
              '">' +
              '<div style="font-size:11.5px;font-weight:600;color:var(--brand);">需要你填写并回传给 AI 的信息</div>' +
              inputFields
                .map(function (f) {
                  const fType = f.field_type || "text";
                  const reqMark = f.required ? '<span class="tag-required">必填</span>' : '<span class="tag-optional">选填</span>';
                  let ctrl = "";
                  if (fType === "select" && Array.isArray(f.options) && f.options.length) {
                    ctrl =
                      '<select class="select apr-field-inp" data-key="' +
                      escapeHtml(f.key) +
                      '" data-required="' +
                      (f.required ? "1" : "0") +
                      '">' +
                      f.options
                        .map(function (o) {
                          return '<option value="' + escapeHtml(o) + '">' + escapeHtml(o) + "</option>";
                        })
                        .join("") +
                      "</select>";
                  } else {
                    const inpType = fType === "password" ? "password" : fType === "number" ? "number" : "text";
                    ctrl =
                      '<input type="' +
                      inpType +
                      '" class="input apr-field-inp" data-key="' +
                      escapeHtml(f.key) +
                      '" data-required="' +
                      (f.required ? "1" : "0") +
                      '" placeholder="' +
                      escapeHtml(f.placeholder || "") +
                      '" />';
                  }
                  return (
                    '<div class="form-group" style="margin-bottom:4px;">' +
                    '<label class="form-label"><span>' +
                    escapeHtml(f.label || f.key) +
                    reqMark +
                    "</span></label>" +
                    ctrl +
                    "</div>"
                  );
                })
                .join("") +
              "</div>"
            : "";

        const submittedValues = rec.input_values || {};
        const submittedKeys = Object.keys(submittedValues);
        const submittedHtml =
          !isPending && submittedKeys.length
            ? '<div style="margin-top:6px;font-size:12px;color:var(--text-secondary);">回填内容：' +
              submittedKeys
                .map(function (k) {
                  return "<code>" + escapeHtml(k) + "=" + escapeHtml(submittedValues[k]) + "</code>";
                })
                .join(" ") +
              "</div>"
            : "";

        const actionHtml = isPending
          ? '<div style="margin-top:10px;padding-top:10px;border-top:1px solid var(--border-subtle);display:flex;flex-direction:column;gap:8px;">' +
            inputFormHtml +
            '<input type="text" class="input apr-comment-input" data-id="' +
            escapeHtml(rec.id) +
            '" placeholder="顺手写句交代（选填，拒绝时写下批注还会原路发给 AI 纠正操作）..." />' +
            '<div style="display:flex;gap:8px;flex-wrap:wrap;">' +
            (rec.options || ["approve", "reject"])
              .map(function (opt) {
                const lower = String(opt).toLowerCase();
                const isApprove =
                  lower === "approve" || lower === "批准" || lower === "yes" || lower === "submit" || lower === "approve_runbook";
                const isReject = lower === "reject" || lower === "拒绝" || lower === "deny" || lower === "ignore" || lower === "cancel";
                const btnCls = isApprove ? "btn-success" : isReject ? "btn-danger" : "btn-primary";
                const btnLabel =
                  lower === "approve"
                    ? "同意执行"
                    : lower === "approve_runbook"
                    ? "批准自愈执行"
                    : lower === "submit"
                    ? "提交回填信息"
                    : lower === "reject"
                    ? "拒绝"
                    : lower === "ignore"
                    ? "忽略"
                    : opt;
                return (
                  '<button type="button" class="btn btn-sm ' +
                  btnCls +
                  ' apr-decide-btn" data-id="' +
                  escapeHtml(rec.id) +
                  '" data-decision="' +
                  escapeHtml(opt) +
                  '">' +
                  escapeHtml(btnLabel) +
                  "</button>"
                );
              })
              .join("") +
            "</div></div>"
          : '<div style="margin-top:8px;font-size:12px;color:var(--text-secondary);">' +
            "处理结果：<strong>" +
            escapeHtml(rec.decision || rec.status) +
            "</strong>" +
            (rec.comment ? " · 备注：" + escapeHtml(rec.comment) : "") +
            submittedHtml +
            "</div>";

        const tone = isPending ? "warning" : rec.status === "approved" ? "success" : rec.status === "rejected" ? "danger" : "neutral";
        return (
          '<div class="approval-card">' +
          '<div class="approval-card-head">' +
          '<div class="entity-title-row">' +
          '<span class="entity-icon tone-' +
          tone +
          '">' +
          (ICONS ? ICONS.renderUi(isPending ? "shieldAlert" : "shieldCheck") : "") +
          "</span>" +
          '<div style="min-width:0;">' +
          '<h3 class="channel-name">' +
          escapeHtml(cleanTitle(rec.title)) +
          "</h3>" +
          '<div class="channel-meta">' +
          "发起人 <strong>" +
          escapeHtml(rec.requester) +
          "</strong> · " +
          escapeHtml(formatTime(rec.created_at)) +
          (inputFields.length ? ' · <span class="badge level-info">含表单回填</span>' : "") +
          (attachTokens.length ? ' · <span class="badge">附图 ' + attachTokens.length + "</span>" : "") +
          "</div></div></div>" +
          '<span class="badge status-' +
          escapeHtml(rec.status) +
          '">' +
          escapeHtml(statusTextMap[rec.status] || rec.status) +
          "</span></div>" +
          (rec.description ? renderSafeMarkdown(rec.description) : "") +
          attachHtml +
          '<div style="font-size:12px;"><a href="/approve/' +
          encodeURIComponent(rec.token) +
          '" target="_blank" rel="noopener" style="display:inline-flex;align-items:center;gap:4px;color:var(--info);text-decoration:none;">' +
          "<span>预览手机端审批页面</span>" +
          SVGS.external +
          "</a></div>" +
          actionHtml +
          "</div>"
        );
      })
      .join("");

    box.querySelectorAll(".apr-decide-btn").forEach(function (btn) {
      btn.addEventListener("click", async function () {
        const id = btn.getAttribute("data-id");
        const decision = btn.getAttribute("data-decision");
        const lowerDec = String(decision || "").toLowerCase();
        const isRejectLike =
          lowerDec === "reject" || lowerDec === "deny" || lowerDec === "cancel" || lowerDec === "ignore" || lowerDec === "拒绝";
        const commentInp = box.querySelector('.apr-comment-input[data-id="' + id + '"]');
        const comment = commentInp ? commentInp.value.trim() : "";

        const inputValues = {};
        const formWrap = box.querySelector('[data-apr-form="' + id + '"]');
        if (formWrap) {
          let missingKey = null;
          formWrap.querySelectorAll(".apr-field-inp").forEach(function (inp) {
            const k = inp.getAttribute("data-key");
            const req = inp.getAttribute("data-required") === "1";
            const v = inp.value;
            if (req && !String(v || "").trim() && !isRejectLike) {
              missingKey = k;
            }
            if (String(v || "").trim() !== "") {
              inputValues[k] = v;
            }
          });
          if (missingKey) {
            showToast("请先填写必填项：" + missingKey, "warning");
            return;
          }
        }

        const payload = { decision: decision, comment: comment || null };
        if (Object.keys(inputValues).length) {
          payload.input_values = inputValues;
        }
        try {
          await apiFetch("/api/v1/approvals/" + encodeURIComponent(id) + "/decide", {
            method: "POST",
            body: payload,
          });
          showToast("已提交你的决定", "success");
          await loadApprovals();
          await loadDashboardStats();
        } catch (err) {
          showToast("提交失败: " + err.message, "error");
        }
      });
    });
  }

  function openCreateApprovalModal() {
    openModal(
      "发一条模拟审批体验一下",
      '<div class="guide-callout">' +
        "点下方发送后，你的手机/电脑会收到一条带审批链接的通知；可勾选「附带表单输入框」体验让手机填验证码或信息并回传给 AI 的效果。" +
        "</div>" +
        '<div class="form-group">' +
        '<label class="form-label">询问标题</label>' +
        '<input type="text" class="input" id="modal-apr-title" value="代码测试已通过，是否现在部署上线？" /></div>' +
        '<div class="form-group">' +
        '<label class="form-label">具体内容说明</label>' +
        '<textarea class="textarea" id="modal-apr-desc" rows="3">本次共更新 3 个文件，自动化测试全部通过，预计重启耗时 5 秒。</textarea></div>' +
        '<div class="form-group"><div class="switch-row">' +
        '<div><strong>附带演示表单输入项（例如模拟填写 6 位短信验证码）</strong>' +
        '<div class="form-hint">开启后审批卡片将展示大字体输入框，供手机或本页填回参数</div></div>' +
        '<label class="switch"><input type="checkbox" id="modal-apr-with-input" /><span class="switch-slider"></span></label></div></div>' +
        '<details class="advanced-fold">' +
        "<summary><span>更多选填设置（自定义按钮文字、有效时间）</span>" +
        SVGS.chevronDown +
        "</summary>" +
        '<div class="advanced-fold-body"><div class="form-grid">' +
        '<div class="form-group"><label class="form-label">按钮选项（逗号隔开）</label>' +
        '<input type="text" class="input" id="modal-apr-opts" value="approve, reject" /></div>' +
        '<div class="form-group"><label class="form-label">有效时间（秒）</label>' +
        '<input type="number" min="30" class="input mono" id="modal-apr-exp" value="1800" /></div>' +
        "</div></div></details>",
      '<button type="button" class="btn" id="btn-cancel-new-apr">取消</button>' +
        '<button type="button" class="btn btn-primary" id="btn-submit-new-apr">立即发送模拟审批</button>'
    );

    $("btn-cancel-new-apr").addEventListener("click", closeModal);
    $("btn-submit-new-apr").addEventListener("click", async function () {
      const opts = $("modal-apr-opts")
        .value.split(",")
        .map(function (s) { return s.trim(); })
        .filter(Boolean);
      const body = {
        title: $("modal-apr-title").value.trim() || "请求确认",
        description: $("modal-apr-desc").value,
        options: opts.length ? opts : ["approve", "reject"],
        requester: "模拟演练",
        expires_in_seconds: Number($("modal-apr-exp").value || 1800),
        wait: false,
      };
      if ($("modal-apr-with-input") && $("modal-apr-with-input").checked) {
        body.input_fields = [
          {
            key: "verify_code",
            label: "短信 / 二次验证码",
            field_type: "text",
            required: true,
            placeholder: "请输入 6 位数字验证码",
          },
        ];
      }
      try {
        await apiFetch("/api/v1/approvals", { method: "POST", body: body });
        closeModal();
        showToast("模拟审批已发出，可以在右侧列表点预览链接体验！", "success");
        await loadApprovals();
        await loadDashboardStats();
      } catch (err) {
        showToast("发送失败: " + err.message, "error");
      }
    });
  }

  function renderRemoteBridgeStatus() {
    const rb = state.remoteBridge;
    if (!rb) return;
    const tun = rb.tunnel || {};
    const ts =
      (rb && rb.tailscale) ||
      (state.bridgesStatus && state.bridgesStatus.tailscale) ||
      {};
    const tg = rb.telegram || (rb.bridges && rb.bridges.telegram) || {};

    const tunnelAnyOnline = Boolean(ts.running || tun.running);
    setBridgePickerDot("tunnel", {
      running: tunnelAnyOnline,
      public_url:
        (ts.running && ts.public_url) ||
        (tun.running && tun.public_url) ||
        (tunnelAnyOnline ? "online" : ""),
      error: !tunnelAnyOnline ? tun.error || ts.error || "" : "",
    });
    setBridgePickerDot("telegram", tg);
    renderUnverifiedSenderBanner("telegram", tg);

    // Tailscale permanent public URL card
    const tsBadge = $("ts-status-badge");
    const tsHint = $("ts-hint-text");
    const tsStart = $("btn-ts-start");
    const tsStop = $("btn-ts-stop");
    const tsUrlRow = $("ts-url-row");
    const tsUrlInp = $("ts-url-display");

    if (tsBadge && tsHint && tsStart && tsStop && tsUrlRow && tsUrlInp) {
      if (ts.running) {
        tsBadge.textContent = "已开启永久网址";
        tsBadge.className = "badge level-success";
        tsHint.textContent =
          "永久外网网址已自动生效！重启电脑网址也不会变，手机 5G 流量下可直接打开审批页、多人订阅页和高清图片。";
        tsStart.style.display = "none";
        tsStop.style.display = "inline-flex";
        if (ts.public_url) {
          tsUrlRow.style.display = "flex";
          tsUrlInp.value = ts.public_url;
        } else {
          tsUrlRow.style.display = "none";
          tsUrlInp.value = "";
        }
      } else if (ts.installed && ts.logged_in) {
        tsBadge.textContent = "已就绪 · 未开启";
        tsBadge.className = "badge level-info";
        tsHint.textContent = ts.error
          ? ts.error
          : "已检测到本机已登录 Tailscale" +
            (ts.dns_name ? "（设备域名：" + ts.dns_name + "）" : "") +
            "，点右侧按钮即可一键开启免费永久外网网址，重启电脑网址永远不变！";
        tsStart.style.display = "inline-flex";
        tsStop.style.display = "none";
        tsUrlRow.style.display = "none";
        tsUrlInp.value = "";
      } else if (ts.installed) {
        tsBadge.textContent = "请先登录 Tailscale";
        tsBadge.className = "badge level-warning";
        tsHint.textContent =
          ts.error ||
          ts.install_hint ||
          "已检测到电脑安装了 Tailscale，请先打开 Tailscale 客户端完成登录，再回来点右侧按钮一键开启永久外网网址。";
        tsStart.style.display = "inline-flex";
        tsStop.style.display = "none";
        tsUrlRow.style.display = "none";
        tsUrlInp.value = "";
      } else {
        tsBadge.textContent = "未安装 Tailscale";
        tsBadge.className = "badge";
        tsHint.textContent =
          ts.error ||
          ts.install_hint ||
          "不用买域名、个人永久免费！请先前往 tailscale.com 安装并登录客户端，再回来点右侧按钮一键拿到固定不变的 https://设备名.ts.net 永久网址。";
        tsStart.style.display = "inline-flex";
        tsStop.style.display = "none";
        tsUrlRow.style.display = "none";
        tsUrlInp.value = "";
      }
    }

    const badge = $("tunnel-status-badge");
    const hint = $("tunnel-hint-text");
    const btnStart = $("btn-tunnel-start");
    const btnStop = $("btn-tunnel-stop");
    const urlRow = $("tunnel-url-row");
    const urlInp = $("tunnel-url-display");

    if (badge && hint && btnStart && btnStop && urlRow && urlInp) {
      if (tun.running && tun.public_url) {
        badge.textContent = "外网已接通";
        badge.className = "tag-recommend";
        hint.textContent = "已自动将下方公网地址写入审批链接，现在人在外面用手机 5G 流量也能直接点开批复了！";
        btnStart.style.display = "none";
        btnStop.style.display = "inline-flex";
        urlRow.style.display = "flex";
        urlInp.value = tun.public_url;
      } else {
        badge.textContent = tun.installed ? "未开启（点右侧按钮即开）" : "需安装免费组件";
        badge.className = "tag-optional";
        hint.textContent = tun.error
          ? tun.error
          : tun.installed
          ? "已检测到本机 cloudflared，点右侧按钮即可秒开免费临时公网地址（无需注册账号）"
          : tun.install_hint || "在终端执行 winget install Cloudflare.cloudflared 即可免费启用一键外网链接";
        btnStart.style.display = "inline-flex";
        btnStop.style.display = "none";
        urlRow.style.display = "none";
      }
    }

    if ($("tgb-enabled")) {
      $("tgb-enabled").checked = Boolean(tg.enabled);
      $("tgb-bot-token").value = tg.bot_token || "";
      $("tgb-chat-ids").value = (tg.allowed_chat_ids || []).join(", ");
      $("tgb-proxy").value = tg.proxy || "";
      $("tgb-run-status").textContent = tg.last_error
        ? "提示：" + tg.last_error
        : tg.security_warning
        ? tg.security_warning
        : tg.running
        ? "正在后台监听你的手机消息（无需公网 IP）"
        : "未开启";
    }
  }

  // -------------------------------------------------------------------------
  // 7. History & Security Settings
  // -------------------------------------------------------------------------
  async function loadHistory() {
    const qs = new URLSearchParams();
    qs.set("limit", String(state.historyLimit));
    qs.set("offset", String(state.historyOffset));

    const search = $("hist-search").value.trim();
    const level = $("hist-level").value;
    const succ = $("hist-success").value;
    const src = $("hist-source").value.trim();

    if (search) qs.set("search", search);
    if (level) qs.set("level", level);
    if (succ !== "") qs.set("overall_success", succ);
    if (src) qs.set("source", src);

    try {
      const data = await apiFetch("/api/v1/history?" + qs.toString());
      state.historyTotal = Number(data.total || 0);
      $("history-total-count").textContent = state.historyTotal;

      const items = data.items || [];
      const tbody = $("history-table-body");
      if (!items.length) {
        tbody.innerHTML = '<tr><td colspan="7" class="empty-state" style="border:none;">没有找到符合条件的发送记录</td></tr>';
      } else {
        tbody.innerHTML = items
          .map(function (it) {
            const stBadge = it.suppressed_by_rule
              ? '<span class="badge">已按规则屏蔽</span>'
              : it.suppressed_by_dedup
              ? '<span class="badge level-warning">防重复拦下 (' + it.dedup_count + ")</span>"
              : it.queued_by_dnd
              ? '<span class="badge level-info">免打扰暂存</span>'
              : it.overall_success
              ? '<span class="badge level-success">发送成功</span>'
              : '<span class="badge level-error">没发出去</span>';

            const ackBadge =
              it.ack_status === "pending"
                ? ' <span class="badge status-pending">等点“收到”</span>'
                : it.ack_status === "acked"
                ? ' <span class="badge level-success">已点“收到”</span>'
                : it.ack_status === "escalated"
                ? ' <span class="badge level-critical">已换备用方式再催</span>'
                : "";

            const attCount = Array.isArray(it.attachments) ? it.attachments.length : 0;
            const attBadge = attCount > 0 ? ' <span class="badge">附件 ' + attCount + "</span>" : "";
            const topicBadge = it.topic ? ' <span class="badge level-info">#' + escapeHtml(it.topic) + "</span>" : "";

            const aiBadge = it.agent_analysis
              ? '<span class="badge level-info">有分析报告</span>'
              : '<span style="color:var(--text-tertiary);font-size:12px;">—</span>';

            return (
              '<tr data-msgid="' +
              escapeHtml(it.message_id) +
              '">' +
              '<td class="mono" style="white-space:nowrap;font-size:11.5px;color:var(--text-tertiary);">' +
              escapeHtml(formatTime(it.created_at)) +
              "</td>" +
              "<td>" +
              levelBadge(it.level) +
              "</td>" +
              "<td><strong>" +
              escapeHtml(cleanTitle(it.title)) +
              "</strong>" +
              attBadge +
              topicBadge +
              "</td>" +
              "<td><code>" +
              escapeHtml(it.source) +
              "</code>" +
              (it.profile ? ' <span class="badge">' + escapeHtml(it.profile) + "</span>" : "") +
              "</td>" +
              "<td>" +
              stBadge +
              ackBadge +
              "</td>" +
              "<td>" +
              aiBadge +
              "</td>" +
              '<td style="text-align:right;white-space:nowrap;">' +
              '<button type="button" class="btn btn-sm hist-btn-resend" data-id="' +
              escapeHtml(it.message_id) +
              '">重发</button></td></tr>'
            );
          })
          .join("");

        tbody.querySelectorAll(".hist-btn-resend").forEach(function (btn) {
          btn.addEventListener("click", async function (ev) {
            ev.stopPropagation();
            await resendHistoryMessageById(btn.getAttribute("data-id"), btn);
          });
        });

        tbody.querySelectorAll("tr[data-msgid]").forEach(function (tr) {
          tr.addEventListener("click", function () {
            openHistoryDetailDrawer(tr.getAttribute("data-msgid"));
          });
        });
      }

      const page = Math.floor(state.historyOffset / state.historyLimit) + 1;
      const totalPages = Math.max(1, Math.ceil(state.historyTotal / state.historyLimit));
      $("history-page-info").textContent = "第 " + page + " / " + totalPages + " 页";
      $("btn-hist-prev").disabled = state.historyOffset <= 0;
      $("btn-hist-next").disabled = state.historyOffset + state.historyLimit >= state.historyTotal;
    } catch (err) {
      showToast("加载历史记录失败: " + err.message, "error");
    }
  }

  async function openHistoryDetailDrawer(messageId) {
    try {
      const item = await apiFetch("/api/v1/history/" + encodeURIComponent(messageId));
      const resultsArr = Object.values(item.results || {});
      const resultsHtml = resultsArr.length
        ? resultsArr
            .map(function (r) {
              return (
                '<div class="event-item" style="margin-bottom:7px;">' +
                '<div class="event-main">' +
                '<div class="event-title-row">' +
                '<span class="badge ' +
                (r.success ? "level-success" : "level-error") +
                '">' +
                (r.success ? "发送成功" : "发送失败") +
                "</span>" +
                "<strong>" +
                escapeHtml(r.channel_id) +
                "</strong>" +
                (r.used_fallback ? '<span class="badge level-warning">备用通道发出</span>' : "") +
                "</div>" +
                (r.error
                  ? '<div class="event-summary" style="color:var(--danger-text);">' + escapeHtml(r.error) + "</div>"
                  : "") +
                "</div>" +
                '<div class="event-time">' +
                Math.round(r.latency_ms || 0) +
                " ms</div></div>"
              );
            })
            .join("")
        : '<div class="empty-state" style="padding:14px;">没有发送回执（可能被防刷屏拦下、暂存在免打扰里，或当时还未添加接收方式）</div>';

      const attachmentsArr = Array.isArray(item.attachments) ? item.attachments : [];
      const attachmentsHtml = attachmentsArr.length
        ? '<div style="margin-top:14px;">' +
          '<div style="font-size:12.5px;font-weight:600;color:var(--text-secondary);margin-bottom:6px;">附带图片与文件 (' +
          attachmentsArr.length +
          ')</div><div class="drawer-media-grid">' +
          attachmentsArr
            .map(function (att) {
              const href = att.preview_url || (att.token ? "/media/" + encodeURIComponent(att.token) : att.url || "");
              if (!href) {
                return '<span class="badge">' + escapeHtml(att.filename || "附件") + "</span>";
              }
              if (att.kind === "image" || String(att.mime_type || "").indexOf("image/") === 0) {
                return (
                  '<a href="' + escapeHtml(href) + '" target="_blank" rel="noopener" title="' + escapeHtml(att.filename || "图片") + '">' +
                  '<img class="drawer-media-thumb" src="' + escapeHtml(href) + '" alt="' + escapeHtml(att.filename || "附件图片") + '" /></a>'
                );
              }
              return (
                '<a class="btn btn-sm" href="' + escapeHtml(href) + '" target="_blank" rel="noopener">' +
                escapeHtml(att.filename || "下载文件") +
                "</a>"
              );
            })
            .join("") +
          "</div></div>"
        : "";

      const ackStatusBadge =
        item.ack_status === "pending"
          ? '<span class="badge status-pending">重要通知：等待你点“收到”</span>'
          : item.ack_status === "acked"
          ? '<span class="badge level-success">重要通知：已点“收到”</span>'
          : item.ack_status === "escalated"
          ? '<span class="badge level-critical">重要通知：超时已换备用方式再催</span>'
          : "";

      const bodyHtml =
        '<div style="display:flex;gap:7px;align-items:center;flex-wrap:wrap;margin-bottom:12px;">' +
        levelBadge(item.level) +
        '<span class="badge">来源：' +
        escapeHtml(item.source) +
        "</span>" +
        (item.topic ? '<span class="badge level-info">订阅频道 #' + escapeHtml(item.topic) + "</span>" : "") +
        ackStatusBadge +
        '<span class="mono" style="font-size:11.5px;color:var(--text-tertiary);">' +
        escapeHtml(formatTime(item.created_at)) +
        "</span></div>" +
        '<h2 style="font-size:16px;font-weight:620;margin:0 0 12px;">' +
        escapeHtml(cleanTitle(item.title)) +
        "</h2>" +
        (item.url
          ? '<div style="margin-bottom:12px;font-size:12px;">跳转链接：<a href="' +
            escapeHtml(item.url) +
            '" target="_blank" rel="noopener" style="color:var(--info);">' +
            escapeHtml(item.url) +
            "</a></div>"
          : "") +
        '<div class="card" style="padding:14px;background:var(--bg-surface-2);">' +
        '<div style="font-size:11.5px;font-weight:600;color:var(--text-tertiary);margin-bottom:8px;">消息内容</div>' +
        renderSafeMarkdown(item.content) +
        "</div>" +
        attachmentsHtml +
        '<div style="font-size:12.5px;font-weight:600;color:var(--text-secondary);margin:16px 0 8px;">各接收方式发送情况</div>' +
        resultsHtml +
        '<div style="display:flex;align-items:center;justify-content:space-between;margin:16px 0 8px;gap:8px;flex-wrap:wrap;">' +
        '<div style="font-size:12.5px;font-weight:600;color:var(--text-secondary);">消息操作与 AI 分析</div>' +
        '<div style="display:flex;gap:6px;flex-wrap:wrap;">' +
        (item.ack_status === "pending"
          ? '<button type="button" class="btn btn-sm btn-success" id="btn-drawer-quick-ack">我已收到，不用再催</button>'
          : "") +
        '<button type="button" class="btn btn-sm" id="btn-drawer-resend">重新发送这一条</button>' +
        '<button type="button" class="btn btn-sm btn-primary" id="btn-drawer-run-ai">让 AI 分析这条消息</button>' +
        "</div></div>" +
        '<div id="drawer-ai-box" class="card" style="padding:14px;background:var(--bg-surface-2);">' +
        (item.agent_analysis
          ? renderSafeMarkdown(item.agent_analysis)
          : '<div style="color:var(--text-tertiary);font-size:12px;">还没有运行过 AI 分析，需要排查原因可点右上角按钮。</div>') +
        "</div>";

      openDrawer("消息详情", bodyHtml);

      if ($("btn-drawer-quick-ack")) {
        $("btn-drawer-quick-ack").addEventListener("click", async function () {
          const btn = $("btn-drawer-quick-ack");
          btn.disabled = true;
          try {
            const list = (await apiFetch("/api/v1/escalations")) || [];
            const match = list.find(function (e) { return e.message_id === item.message_id && e.status === "pending"; });
            if (!match) {
              showToast("未找到对应的待确认记录（可能已经点过“收到”或已超时）", "warning");
              return;
            }
            await apiFetch("/api/v1/escalations/" + encodeURIComponent(match.id) + "/ack", {
              method: "POST",
              body: {},
            });
            showToast("已标记为“我已收到”，不再继续催促！", "success");
            closeDrawer();
            if (state.activeView === "history") loadHistory();
            if (state.activeView === "routing") loadEscalations();
            await loadDashboardStats();
          } catch (err) {
            showToast("操作失败: " + err.message, "error");
            btn.disabled = false;
          }
        });
      }

      $("btn-drawer-resend").addEventListener("click", async function () {
        await resendHistoryMessageById(item.message_id, $("btn-drawer-resend"));
      });

      $("btn-drawer-run-ai").addEventListener("click", async function () {
        const btn = $("btn-drawer-run-ai");
        btn.disabled = true;
        btn.textContent = "分析中...";
        try {
          const res = await apiFetch("/api/v1/agent/analyze", {
            method: "POST",
            body: { message_id: item.message_id, push_followup: false },
          });
          if (res.success) {
            $("drawer-ai-box").innerHTML = renderSafeMarkdown(res.analysis);
            showToast("AI 分析完成", "success");
            if (state.activeView === "history") loadHistory();
          } else {
            showToast("无法分析: " + (res.error || "请先去「AI 看报错与自动修复」页面填好密钥"), "warning");
          }
        } catch (err) {
          showToast("分析失败: " + err.message, "error");
        } finally {
          btn.disabled = false;
          btn.textContent = "让 AI 分析这条消息";
        }
      });
    } catch (err) {
      showToast("读取详情失败: " + err.message, "error");
    }
  }

  async function resendHistoryMessageById(messageId, btnEl) {
    const origText = btnEl ? btnEl.textContent : "";
    if (btnEl) {
      btnEl.disabled = true;
      btnEl.textContent = "重发中...";
    }
    try {
      const rep = await apiFetch("/api/v1/history/" + encodeURIComponent(messageId) + "/resend", {
        method: "POST",
        body: {},
      });
      if (rep.overall_success) {
        showToast("已重新发送成功！", "success");
      } else {
        showToast("已触发重发，但部分接收方式未打通", "warning");
      }
      await loadDashboardStats();
      if (state.activeView === "history") await loadHistory();
    } catch (err) {
      showToast("重发失败: " + err.message, "error");
    } finally {
      if (btnEl) {
        btnEl.disabled = false;
        btnEl.textContent = origText;
      }
    }
  }

  async function downloadBackupJson() {
    const includeSecrets = $("backup-include-secrets") ? $("backup-include-secrets").checked : false;
    try {
      const bundle = await apiFetch("/api/v1/backup/export?include_secrets=" + String(includeSecrets));
      const blob = new Blob([JSON.stringify(bundle, null, 2)], { type: "application/json" });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      const dateTag = new Date().toISOString().slice(0, 10);
      a.href = url;
      a.download = "omnipush-backup-" + dateTag + (includeSecrets ? "-full" : "-masked") + ".json";
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
      showToast("备份文件已生成并开始下载", "success");
    } catch (err) {
      showToast("导出失败: " + err.message, "error");
    }
  }

  // --- Per-App Access Passwords ---
  async function loadAppTokens() {
    try {
      state.appTokens = (await apiFetch("/api/v1/app-tokens")) || [];
    } catch (_) {
      state.appTokens = [];
    }
    renderAppTokensList();
  }

  function showNewlyIssuedAppToken(tokObj) {
    const banner = $("apptoken-once-banner");
    if (!banner || !tokObj || !tokObj.token) return;
    banner.style.display = "block";
    banner.innerHTML =
      '<div class="token-reveal-box">' +
      '<div style="display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap;">' +
      '<strong style="color:var(--warning-text);">新生成的独立通行密码「' +
      escapeHtml(tokObj.name) +
      '」只在这里展示一次，请立即复制保存！</strong>' +
      '<button type="button" class="btn btn-sm btn-ghost" id="btn-dismiss-once-token">我已存好，关闭提示</button></div>' +
      '<div class="input-with-btn">' +
      '<input type="text" class="input mono" id="once-token-value" value="' +
      escapeHtml(tokObj.token) +
      '" readonly />' +
      '<button type="button" class="btn btn-primary btn-sm" id="btn-copy-once-token">一键复制密码</button></div></div>';
    $("btn-copy-once-token").addEventListener("click", function () {
      copyText(tokObj.token, "软件独立通行密码");
    });
    $("btn-dismiss-once-token").addEventListener("click", function () {
      banner.style.display = "none";
      banner.innerHTML = "";
    });
  }

  function renderAppTokensList() {
    const box = $("apptokens-list-container");
    if (!box) return;
    if (!state.appTokens.length) {
      box.innerHTML = renderEmptyStateHtml({
        icon: "key",
        compact: true,
        title: "还没有软件独立通行密码",
        desc: "点右上角「生成通行密码」，给不同脚本或程序单独发一把密码，可随时限速或停用。",
      });
      return;
    }

    box.innerHTML = state.appTokens
      .map(function (t) {
        const rlText = Number(t.rate_limit_per_minute || 0) > 0 ? t.rate_limit_per_minute + " 次/分" : "不限速";
        return (
          '<div class="list-row-card ' +
          (t.enabled ? "" : "disabled") +
          '">' +
          '<div class="list-row-main">' +
          '<span class="entity-icon tone-brand">' +
          (ICONS ? ICONS.renderUi("key") : "") +
          "</span>" +
          '<div class="list-row-body">' +
          '<div class="list-row-title">' +
          '<span class="status-dot ' +
          (t.enabled ? "online" : "") +
          '"></span><span>' +
          escapeHtml(t.name) +
          "</span> <code>" +
          escapeHtml(t.token) +
          "</code></div>" +
          '<div class="list-row-meta">' +
          (t.default_profile ? '<span class="badge level-info">默认分组: ' + escapeHtml(t.default_profile) + "</span>" : "") +
          '<span class="badge">限速: ' + escapeHtml(rlText) + "</span>" +
          '<span class="badge">累计使用: ' + Number(t.total_calls || 0) + " 次</span>" +
          (t.last_used_at ? "<span>最近使用: " + escapeHtml(formatTime(t.last_used_at)) + "</span>" : "<span>尚未使用</span>") +
          "</div></div></div>" +
          '<div class="list-row-actions">' +
          '<label class="switch" title="启用或停用这把通行密码">' +
          '<input type="checkbox" class="atok-toggle-chk" data-id="' +
          escapeHtml(t.id) +
          '" ' +
          (t.enabled ? "checked" : "") +
          ' /><span class="switch-slider"></span></label>' +
          '<button type="button" class="btn btn-sm atok-btn-edit" data-id="' +
          escapeHtml(t.id) +
          '">编辑</button>' +
          '<button type="button" class="btn btn-sm btn-icon btn-danger atok-btn-del" data-id="' +
          escapeHtml(t.id) +
          '" title="作废并删除" aria-label="作废并删除">' +
          SVGS.trash +
          "</button></div></div>"
        );
      })
      .join("");

    box.querySelectorAll(".atok-toggle-chk").forEach(function (chk) {
      chk.addEventListener("change", async function () {
        const id = chk.getAttribute("data-id");
        try {
          await apiFetch("/api/v1/app-tokens/" + encodeURIComponent(id), {
            method: "PUT",
            body: { enabled: chk.checked },
          });
          showToast(chk.checked ? "通行密码已启用" : "通行密码已停用", "success");
          await loadAppTokens();
        } catch (err) {
          chk.checked = !chk.checked;
          showToast("更新失败: " + err.message, "error");
        }
      });
    });

    box.querySelectorAll(".atok-btn-edit").forEach(function (btn) {
      btn.addEventListener("click", function () {
        const tok = state.appTokens.find(function (x) { return x.id === btn.getAttribute("data-id"); });
        if (tok) openAppTokenModal(tok);
      });
    });

    box.querySelectorAll(".atok-btn-del").forEach(function (btn) {
      btn.addEventListener("click", async function () {
        const ok = await confirmAction({
          title: "作废独立通行密码",
          message: "确定作废并删除这把通行密码吗？使用它的外部程序将立即失效。",
          confirmText: "作废并删除",
        });
        if (!ok) return;
        try {
          await apiFetch("/api/v1/app-tokens/" + encodeURIComponent(btn.getAttribute("data-id")), {
            method: "DELETE",
          });
          showToast("通行密码已作废删除", "success");
          await loadAppTokens();
          await loadDashboardStats();
        } catch (err) {
          showToast("删除失败: " + err.message, "error");
        }
      });
    });
  }

  function openAppTokenModal(existingTok) {
    const isEdit = Boolean(existingTok);
    const profOpts =
      '<option value="">不绑定默认分组</option>' +
      (state.profiles || [])
        .map(function (p) {
          const sel = isEdit && existingTok.default_profile === p.name ? "selected" : "";
          return '<option value="' + escapeHtml(p.name) + '" ' + sel + ">" + escapeHtml(p.name) + "</option>";
        })
        .join("");

    openModal(
      isEdit ? "修改软件独立通行密码 · " + existingTok.name : "生成一个新通行密码",
      '<div class="form-group"><label class="form-label">给哪个软件 / 脚本用？ <span class="tag-required">必填</span></label>' +
        '<input type="text" class="input" id="modal-atok-name" value="' + escapeHtml(isEdit ? existingTok.name : "") + '" placeholder="例如：群晖 NAS 告警脚本 / 实验室服务器" /></div>' +
        '<div class="form-grid">' +
        '<div class="form-group"><label class="form-label">默认发给哪个群发分组 <span class="tag-optional">选填</span></label>' +
        '<select class="select" id="modal-atok-profile">' + profOpts + "</select></div>" +
        '<div class="form-group"><label class="form-label">每分钟最多允许发几条（0 = 不限速）</label>' +
        '<input type="number" min="0" class="input mono" id="modal-atok-rl" value="' + escapeHtml(String(isEdit ? existingTok.rate_limit_per_minute : 60)) + '" /></div></div>' +
        '<div class="switch-row"><span>启用这把通行密码</span>' +
        '<label class="switch"><input type="checkbox" id="modal-atok-enabled" ' + (!isEdit || existingTok.enabled ? "checked" : "") + ' /><span class="switch-slider"></span></label></div>',
      '<button type="button" class="btn" id="btn-atok-cancel">取消</button>' +
        '<button type="button" class="btn btn-primary" id="btn-atok-save">' + (isEdit ? "保存修改" : "立即生成") + "</button>"
    );

    $("btn-atok-cancel").addEventListener("click", closeModal);
    $("btn-atok-save").addEventListener("click", async function () {
      const name = $("modal-atok-name").value.trim();
      if (!name) {
        showToast("请先填写软件或脚本名称", "warning");
        return;
      }
      const payload = {
        name: name,
        default_profile: $("modal-atok-profile").value || null,
        rate_limit_per_minute: Math.max(0, Number($("modal-atok-rl").value || 0)),
        enabled: $("modal-atok-enabled").checked,
      };
      try {
        if (isEdit) {
          await apiFetch("/api/v1/app-tokens/" + encodeURIComponent(existingTok.id), {
            method: "PUT",
            body: payload,
          });
          showToast("通行密码配置已更新", "success");
        } else {
          const created = await apiFetch("/api/v1/app-tokens", { method: "POST", body: payload });
          showNewlyIssuedAppToken(created);
          showToast("新通行密码已生成！请立即复制保存上方密码", "success");
        }
        closeModal();
        await loadAppTokens();
        await loadDashboardStats();
      } catch (err) {
        showToast("操作失败: " + err.message, "error");
      }
    });
  }

  async function handleBackupFileSelected(file) {
    if (!file) return;
    const out = $("backup-import-result");
    try {
      const text = await file.text();
      const parsed = JSON.parse(text);
      const res = await apiFetch("/api/v1/backup/import", {
        method: "POST",
        body: { bundle: parsed, mode: "merge" },
      });
      const c = res.counts || {};
      const parts = [
        Number(c.channels || 0) + " 个接收方式",
        Number(c.profiles || 0) + " 个分组",
        Number(c.rules || 0) + " 条规则",
        Number(c.watchdogs || 0) + " 个看门狗",
      ];
      if (c.watchers) parts.push(Number(c.watchers) + " 个自动盯梢任务");
      if (c.runbooks) parts.push(Number(c.runbooks) + " 个修复命令");
      if (c.topics) parts.push(Number(c.topics) + " 个订阅频道");
      if (c.app_tokens) parts.push(Number(c.app_tokens) + " 个软件通行密码");
      if (c.mcp_guard_upstreams || c.mcp_upstreams) {
        parts.push(Number(c.mcp_guard_upstreams || c.mcp_upstreams) + " 个 AI 安全锁");
      }
      if (c.smtp_relay_upstreams) {
        parts.push(Number(c.smtp_relay_upstreams) + " 个发件邮箱出口");
      }
      if (c.smtp_relay_accounts) {
        parts.push(Number(c.smtp_relay_accounts) + " 套发信独立密码");
      }
      if (out) {
        out.style.display = "block";
        out.innerHTML =
          '<div class="switch-row" style="border-color:var(--success-border);color:var(--success-text);font-size:12.5px;">' +
          "导入恢复成功！已同步 " +
          parts.join("、") +
          "。</div>";
      }
      showToast("全量配置已成功导入恢复！", "success");
      await refreshAllBootstrapData();
      if (state.activeView === "history") {
        await loadHistory();
        await loadAppTokens();
      } else if (state.activeView === "smtp-relay") {
        await loadSmtpRelayWorkspace();
      }
    } catch (err) {
      showToast("导入失败（请检查是否是有效的备份 JSON 文件）: " + err.message, "error");
    }
  }

  function populateSecurityFormFromSettings() {
    $("sec-api-key").value = state.settings.api_key || "";
    $("sec-public-url").value = state.settings.public_base_url || "";
    const allowLocal =
      state.settings.allow_local_no_auth === undefined
        ? true
        : Boolean(state.settings.allow_local_no_auth);
    $("sec-allow-local").checked = allowLocal;
  }

  function generateStrongRandomKey() {
    const chars = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789";
    const bytes = new Uint8Array(24);
    window.crypto.getRandomValues(bytes);
    let out = "opk_";
    for (let i = 0; i < bytes.length; i++) {
      out += chars[bytes[i] % chars.length];
    }
    return out;
  }

  // -------------------------------------------------------------------------
  // 8. SMTP Relay (Per-App Independent Mail Passwords & Multi-Upstream Gateway)
  // -------------------------------------------------------------------------
  function formatSmtpRelayTlsLabel(tlsMode, requireTls) {
    if (tlsMode === "ssl") return "SSL 全程加密";
    if (tlsMode === "starttls") {
      return requireTls ? "STARTTLS 强制加密" : "STARTTLS 加密";
    }
    return "内网直连（不加密）";
  }

  function formatSmtpUpstreamSecurityLabel(sec) {
    if (sec === "ssl") return "SSL 加密";
    if (sec === "starttls") return "STARTTLS";
    return "不加密";
  }

  function getSmtpRelayConnectInfo() {
    const st = state.smtpRelayStatus || {};
    const cfg = st.config || {};
    let host = st.connect_host || cfg.public_host_hint || "";
    if (!host) {
      if (cfg.listen_host === "0.0.0.0") {
        host = window.location.hostname || "127.0.0.1";
      } else {
        host = cfg.listen_host || "127.0.0.1";
      }
    }
    const port = Number(st.bound_port || cfg.listen_port || 2525);
    const tlsLabel = formatSmtpRelayTlsLabel(
      cfg.tls_mode || "plain",
      Boolean(cfg.require_tls_for_auth)
    );
    return { host: String(host), port: port, tlsLabel: tlsLabel };
  }

  function updateSmtpRelayNavBadge(statusObj) {
    const badge = $("nav-badge-smtp-relay");
    if (!badge) return;
    if (statusObj && statusObj.running) {
      const cfg = statusObj.config || {};
      const port = statusObj.bound_port || cfg.listen_port;
      badge.textContent = port ? ":" + port : "运行中";
      badge.style.display = "inline-block";
    } else {
      badge.style.display = "none";
    }
  }

  function syncSmtpRelayTlsFieldsVisibility() {
    const modeEl = $("sr-tls-mode");
    if (!modeEl) return;
    const mode = modeEl.value || "plain";
    const filesWrap = $("sr-tls-files-wrap");
    const reqWrap = $("sr-require-tls-wrap");
    if (filesWrap) {
      filesWrap.style.display = mode === "starttls" || mode === "ssl" ? "" : "none";
    }
    if (reqWrap) {
      reqWrap.style.display = mode === "starttls" ? "" : "none";
    }
  }

  function renderSmtpRelayStatus() {
    const st = state.smtpRelayStatus || {};
    const cfg = st.config || {};
    updateSmtpRelayNavBadge(st);

    const enabledSw = $("sr-enabled-switch");
    if (enabledSw) enabledSw.checked = Boolean(cfg.enabled);

    const statusBadge = $("sr-status-badge");
    if (statusBadge) {
      if (st.running) {
        const port = st.bound_port || cfg.listen_port || 2525;
        statusBadge.className = "badge level-success";
        statusBadge.textContent = "运行中 · 端口 " + port;
      } else if (st.last_error) {
        statusBadge.className = "badge level-error";
        statusBadge.textContent = "启动失败";
      } else if (cfg.enabled) {
        statusBadge.className = "badge level-warning";
        statusBadge.textContent = "未就绪";
      } else {
        statusBadge.className = "badge";
        statusBadge.textContent = "未开启";
      }
    }

    const errBanner = $("sr-error-banner");
    if (errBanner) {
      if (st.last_error) {
        errBanner.style.display = "block";
        errBanner.textContent = "服务异常提示：" + st.last_error;
      } else {
        errBanner.style.display = "none";
        errBanner.textContent = "";
      }
    }

    const conn = getSmtpRelayConnectInfo();
    if ($("sr-info-host")) $("sr-info-host").textContent = conn.host;
    if ($("sr-info-port")) $("sr-info-port").textContent = String(conn.port);
    if ($("sr-info-tls")) {
      $("sr-info-tls").textContent = conn.tlsLabel;
      $("sr-info-tls").className =
        cfg.tls_mode === "plain" || !cfg.tls_mode ? "badge" : "badge level-info";
    }

    if ($("sr-metric-sent-today")) {
      $("sr-metric-sent-today").textContent = String(Number(st.sent_today || 0));
    }
    if ($("sr-metric-upstreams")) {
      $("sr-metric-upstreams").textContent =
        Number(st.enabled_upstreams_count || 0) + " / " + Number(st.upstreams_count || 0);
    }
    if ($("sr-metric-accounts")) {
      $("sr-metric-accounts").textContent =
        Number(st.enabled_accounts_count || 0) + " / " + Number(st.accounts_count || 0);
    }

    // Sync config fold form fields
    const hostSel = $("sr-listen-host");
    if (hostSel) {
      const lh = cfg.listen_host || "127.0.0.1";
      const hasOpt = Array.from(hostSel.options).some(function (o) { return o.value === lh; });
      if (!hasOpt && lh) {
        const opt = document.createElement("option");
        opt.value = lh;
        opt.textContent = "指定监听地址（" + lh + "）";
        hostSel.appendChild(opt);
      }
      hostSel.value = lh;
    }
    if ($("sr-listen-port")) $("sr-listen-port").value = Number(cfg.listen_port || 2525);
    if ($("sr-tls-mode")) $("sr-tls-mode").value = cfg.tls_mode || "plain";
    if ($("sr-tls-cert")) $("sr-tls-cert").value = cfg.tls_cert_path || "";
    if ($("sr-tls-key")) $("sr-tls-key").value = cfg.tls_key_path || "";
    if ($("sr-require-tls")) $("sr-require-tls").checked = Boolean(cfg.require_tls_for_auth);
    if ($("sr-max-size")) $("sr-max-size").value = Number(cfg.max_message_size_mb || 10);
    if ($("sr-public-host")) $("sr-public-host").value = cfg.public_host_hint || "";
    syncSmtpRelayTlsFieldsVisibility();
  }

  async function loadSmtpRelayStatus() {
    try {
      state.smtpRelayStatus = await apiFetch("/api/v1/smtp-relay/status");
      renderSmtpRelayStatus();
      return state.smtpRelayStatus;
    } catch (_) {
      return null;
    }
  }

  function syncSmtpRelayNoUpstreamGuide() {
    const guide = $("sr-no-upstream-guide");
    if (!guide) return;
    const enabledCount = (state.smtpRelayUpstreams || []).filter(function (u) {
      return Boolean(u.enabled);
    }).length;
    guide.style.display = enabledCount === 0 ? "flex" : "none";
  }

  function syncSmtpRelayLogAccountFilter() {
    const sel = $("sr-log-account-filter");
    if (!sel) return;
    const prev = sel.value;
    sel.innerHTML =
      '<option value="">全部软件密码</option>' +
      (state.smtpRelayAccounts || [])
        .map(function (a) {
          return (
            '<option value="' +
            escapeHtml(a.id) +
            '">' +
            escapeHtml(a.name) +
            " (" +
            escapeHtml(a.username) +
            ")</option>"
          );
        })
        .join("");
    if (
      prev &&
      (state.smtpRelayAccounts || []).some(function (a) {
        return a.id === prev;
      })
    ) {
      sel.value = prev;
    }
  }

  function showSmtpRelayOncePassword(account, password) {
    const banner = $("sr-once-password-banner");
    if (!banner || !account || !password) return;
    const conn = getSmtpRelayConnectInfo();
    const isRunning = Boolean(state.smtpRelayStatus && state.smtpRelayStatus.running);
    const fullBundleText =
      "SMTP 服务器: " +
      conn.host +
      "\n端口: " +
      conn.port +
      "\n加密方式: " +
      conn.tlsLabel +
      "\n用户名: " +
      account.username +
      "\n密码: " +
      password;

    banner.style.display = "block";
    banner.innerHTML =
      '<div class="token-reveal-box">' +
      '<div style="display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap;">' +
      '<strong style="color:var(--warning-text);">独立发信密码「' +
      escapeHtml(account.name) +
      '」已生成，请立即复制保存！</strong>' +
      '<div style="display:flex;gap:6px;flex-wrap:wrap;">' +
      '<button type="button" class="btn btn-primary btn-sm" id="btn-sr-copy-bundle">一键复制整套配置</button>' +
      '<button type="button" class="btn btn-sm" id="btn-sr-copy-once-pwd">复制密码</button>' +
      '<button type="button" class="btn btn-sm btn-ghost" id="btn-sr-dismiss-once">关闭</button>' +
      "</div></div>" +
      '<div class="sr-once-grid">' +
      '<div class="sr-once-field"><label>SMTP 服务器</label><input type="text" class="input mono" readonly value="' +
      escapeHtml(conn.host) +
      '" /></div>' +
      '<div class="sr-once-field"><label>端口（' +
      escapeHtml(conn.tlsLabel) +
      '）</label><input type="text" class="input mono" readonly value="' +
      escapeHtml(String(conn.port)) +
      '" /></div>' +
      '<div class="sr-once-field"><label>用户名</label><input type="text" class="input mono" readonly value="' +
      escapeHtml(account.username) +
      '" /></div>' +
      '<div class="sr-once-field"><label>独立密码</label><input type="text" class="input mono" readonly value="' +
      escapeHtml(password) +
      '" /></div>' +
      "</div>" +
      '<div style="font-size:12px;color:var(--text-secondary);">密码只显示这一次；以后忘了随时点「换新密码」就行，不影响其他软件。' +
      (isRunning
        ? ""
        : ' <strong style="color:var(--warning-text);">提示：别忘了打开顶部「邮箱发信中继」总开关，软件才能连上使用。</strong>') +
      "</div></div>";

    $("btn-sr-copy-bundle").addEventListener("click", function () {
      copyText(fullBundleText, "整套发信配置");
    });
    $("btn-sr-copy-once-pwd").addEventListener("click", function () {
      copyText(password, "软件独立密码");
    });
    $("btn-sr-dismiss-once").addEventListener("click", function () {
      banner.style.display = "none";
      banner.innerHTML = "";
    });
    try {
      banner.scrollIntoView({ behavior: "smooth", block: "nearest" });
    } catch (_) {}
  }

  async function loadSmtpRelayAccounts() {
    try {
      state.smtpRelayAccounts = (await apiFetch("/api/v1/smtp-relay/accounts")) || [];
    } catch (_) {
      state.smtpRelayAccounts = [];
    }
    syncSmtpRelayLogAccountFilter();
    renderSmtpRelayAccounts();
  }

  function describeAccountRoute(acc) {
    if (acc.delivery_mode === "push_only") {
      return "不发邮件，直接转手机通知";
    }
    const upMap = {};
    (state.smtpRelayUpstreams || []).forEach(function (u) {
      upMap[u.id] = u.name;
    });
    const ids = Array.isArray(acc.upstream_ids) ? acc.upstream_ids : [];
    const stratLabel = acc.routing_strategy === "round_robin" ? "轮流分摊" : "主备兜底";
    if (!ids.length) {
      return "全部邮箱" + stratLabel;
    }
    const names = ids.map(function (id) {
      return upMap[id] || "已移除邮箱";
    });
    return names.join(" / ") + (names.length > 1 ? " · " + stratLabel : "");
  }

  function renderSmtpRelayAccounts() {
    const box = $("sr-accounts-list");
    if (!box) return;
    syncSmtpRelayNoUpstreamGuide();

    if (!state.smtpRelayAccounts.length) {
      box.innerHTML = renderEmptyStateHtml({
        icon: "key",
        compact: true,
        title: "还没有软件独立发信密码",
        desc: "点右上角「新建独立密码」，给群晖 NAS、博客或脚本各发一套专属密码，单点泄露随时停用。",
      });
      return;
    }

    box.innerHTML = state.smtpRelayAccounts
      .map(function (acc) {
        const routeText = describeAccountRoute(acc);
        const dailyText =
          Number(acc.daily_limit || 0) > 0
            ? Number(acc.sent_today || 0) + " / " + Number(acc.daily_limit)
            : String(Number(acc.sent_today || 0));
        const rcptCount = Array.isArray(acc.allowed_recipients)
          ? acc.allowed_recipients.length
          : 0;

        return (
          '<div class="list-row-card ' +
          (acc.enabled ? "" : "disabled") +
          '">' +
          '<div class="list-row-main">' +
          '<span class="entity-icon tone-info">' +
          (ICONS ? ICONS.renderUi("key") : "") +
          "</span>" +
          '<div class="list-row-body">' +
          '<div class="list-row-title">' +
          '<span class="status-dot ' +
          (acc.enabled ? "online" : "") +
          '"></span>' +
          "<span>" +
          escapeHtml(acc.name) +
          "</span>" +
          '<span class="badge ' +
          (acc.enabled ? "level-success" : "") +
          '">' +
          (acc.enabled ? "已启用" : "已停用") +
          "</span>" +
          "</div>" +
          '<div class="list-row-meta">' +
          "<span>用户名 <code>" +
          escapeHtml(acc.username) +
          "</code></span>" +
          (acc.password_hint
            ? "<span>密码 <code>" + escapeHtml(acc.password_hint) + "</code></span>"
            : "") +
          '<span class="badge level-info">' +
          escapeHtml(routeText) +
          "</span>" +
          (acc.delivery_mode === "both"
            ? '<span class="badge level-info">同时推手机</span>'
            : "") +
          (rcptCount > 0
            ? '<span class="badge">收件白名单 ' + rcptCount + " 条</span>"
            : "") +
          '<span class="badge">今日 ' +
          escapeHtml(dailyText) +
          " · 累计 " +
          Number(acc.total_sent || 0) +
          " 封</span>" +
          (Number(acc.total_failed || 0) > 0
            ? '<span class="badge level-warning">失败 ' +
              Number(acc.total_failed) +
              "</span>"
            : "") +
          "</div></div></div>" +
          '<div class="list-row-actions">' +
          '<label class="switch" title="启用或停用这套独立密码">' +
          '<input type="checkbox" class="sra-toggle-chk" data-id="' +
          escapeHtml(acc.id) +
          '" ' +
          (acc.enabled ? "checked" : "") +
          ' /><span class="switch-slider"></span></label>' +
          '<button type="button" class="btn btn-sm sra-btn-rotate" data-id="' +
          escapeHtml(acc.id) +
          '">换新密码</button>' +
          '<button type="button" class="btn btn-sm sra-btn-edit" data-id="' +
          escapeHtml(acc.id) +
          '">编辑</button>' +
          '<button type="button" class="btn btn-sm btn-icon btn-danger sra-btn-del" data-id="' +
          escapeHtml(acc.id) +
          '" title="删除独立密码" aria-label="删除独立密码">' +
          SVGS.trash +
          "</button>" +
          "</div></div>"
        );
      })
      .join("");

    box.querySelectorAll(".sra-toggle-chk").forEach(function (chk) {
      chk.addEventListener("change", async function () {
        const id = chk.getAttribute("data-id");
        try {
          await apiFetch("/api/v1/smtp-relay/accounts/" + encodeURIComponent(id), {
            method: "PUT",
            body: { enabled: chk.checked },
          });
          showToast(chk.checked ? "独立密码已启用" : "独立密码已停用，对应软件无法继续发信", "success");
          await Promise.all([loadSmtpRelayAccounts(), loadSmtpRelayStatus()]);
        } catch (err) {
          chk.checked = !chk.checked;
          showToast("更新失败: " + err.message, "error");
        }
      });
    });

    box.querySelectorAll(".sra-btn-rotate").forEach(function (btn) {
      btn.addEventListener("click", async function () {
        const id = btn.getAttribute("data-id");
        const acc = state.smtpRelayAccounts.find(function (x) { return x.id === id; });
        if (!acc) return;
        const ok = await confirmAction({
          title: "更换独立密码",
          message: "确定给「" + acc.name + "」换一套新密码吗？旧密码会立刻失效，不影响其他软件。",
          confirmText: "确认换新密码",
          danger: false,
        });
        if (!ok) return;
        btn.disabled = true;
        try {
          const res = await apiFetch(
            "/api/v1/smtp-relay/accounts/" + encodeURIComponent(id) + "/rotate",
            { method: "POST" }
          );
          if (res && res.account && res.password) {
            showSmtpRelayOncePassword(res.account, res.password);
          }
          showToast("已生成新密码！请尽快更新到对应软件里", "success");
          await loadSmtpRelayAccounts();
        } catch (err) {
          showToast("更换密码失败: " + err.message, "error");
        } finally {
          btn.disabled = false;
        }
      });
    });

    box.querySelectorAll(".sra-btn-edit").forEach(function (btn) {
      btn.addEventListener("click", function () {
        const id = btn.getAttribute("data-id");
        const acc = state.smtpRelayAccounts.find(function (x) { return x.id === id; });
        if (acc) openSmtpAccountModal(acc);
      });
    });

    box.querySelectorAll(".sra-btn-del").forEach(function (btn) {
      btn.addEventListener("click", async function () {
        const id = btn.getAttribute("data-id");
        const acc = state.smtpRelayAccounts.find(function (x) { return x.id === id; });
        const label = acc ? acc.name : "这套独立密码";
        const ok = await confirmAction({
          title: "删除独立密码",
          message: "确定删除「" + label + "」吗？使用这套密码的软件将立刻无法继续发信。",
        });
        if (!ok) return;
        try {
          await apiFetch("/api/v1/smtp-relay/accounts/" + encodeURIComponent(id), {
            method: "DELETE",
          });
          showToast("独立密码已删除", "success");
          await Promise.all([
            loadSmtpRelayAccounts(),
            loadSmtpRelayStatus(),
            loadDashboardStats(),
          ]);
        } catch (err) {
          showToast("删除失败: " + err.message, "error");
        }
      });
    });
  }

  function generateSmtpUsername(nameHint) {
    const slug = String(nameHint || "")
      .toLowerCase()
      .replace(/[^a-z0-9_-]+/g, "-")
      .replace(/^-+|-+$/g, "")
      .slice(0, 16);
    const suffix = Math.random().toString(36).slice(2, 6);
    if (slug && slug.length >= 2) {
      const exists = (state.smtpRelayAccounts || []).some(function (a) {
        return String(a.username || "").toLowerCase() === slug;
      });
      return exists ? slug + "-" + suffix : slug;
    }
    return "app-" + suffix;
  }

  function openSmtpAccountModal(existingAcc) {
    const isEdit = Boolean(existingAcc);
    const upstreams = state.smtpRelayUpstreams || [];
    const enabledUpstreams = upstreams.filter(function (u) { return Boolean(u.enabled); });
    const selectedUps = isEdit && Array.isArray(existingAcc.upstream_ids) ? existingAcc.upstream_ids : [];
    const routingStrat = isEdit && existingAcc.routing_strategy ? existingAcc.routing_strategy : "failover";
    const deliveryMode = isEdit && existingAcc.delivery_mode ? existingAcc.delivery_mode : "smtp_only";
    const rewriteMode =
      isEdit && existingAcc.sender_rewrite_mode
        ? existingAcc.sender_rewrite_mode
        : "rewrite_preserve_name";
    const allowedText =
      isEdit && Array.isArray(existingAcc.allowed_recipients)
        ? existingAcc.allowed_recipients.join(", ")
        : "";

    let upstreamSectionHtml = "";
    if (upstreams.length <= 1) {
      const autoHint =
        enabledUpstreams.length === 1
          ? "默认自动使用发件邮箱「" + escapeHtml(enabledUpstreams[0].name) + "」"
          : "默认自动使用已开启的发件邮箱（还没有邮箱时，去「2. 发件邮箱出口」添加一个即可）";
      upstreamSectionHtml =
        '<div class="form-group">' +
        '<label class="form-label">走哪个发件邮箱？</label>' +
        '<div class="form-hint" style="padding:8px 11px;border-radius:7px;background:var(--bg-surface-2);border:1px solid var(--border-subtle);">' +
        autoHint +
        "</div></div>";
    } else {
      const checksHtml = upstreams
        .map(function (u) {
          const checked = selectedUps.indexOf(u.id) !== -1 ? "checked" : "";
          const disTag = u.enabled ? "" : "（已停用）";
          return (
            '<label class="pill-check">' +
            '<input type="checkbox" class="modal-sra-up-chk" value="' +
            escapeHtml(u.id) +
            '" ' +
            checked +
            " />" +
            "<span>" +
            escapeHtml(u.name + disTag) +
            "</span></label>"
          );
        })
        .join("");

      upstreamSectionHtml =
        '<div class="form-group">' +
        '<label class="form-label">走哪个发件邮箱？ <span class="tag-optional">选填</span></label>' +
        '<div class="pill-selector" id="modal-sra-upstreams-box">' +
        checksHtml +
        "</div>" +
        '<span class="form-hint">一个都不勾 = 自动使用全部已开启的发件邮箱</span>' +
        "</div>" +
        '<div class="form-group">' +
        '<label class="form-label" for="modal-sra-strategy">多个邮箱如何配合</label>' +
        '<select class="select" id="modal-sra-strategy">' +
        '<option value="failover" ' +
        (routingStrat === "failover" ? "selected" : "") +
        ">主备兜底（第一个连不上自动换下一个）</option>" +
        '<option value="round_robin" ' +
        (routingStrat === "round_robin" ? "selected" : "") +
        ">轮流分摊（平均分摊发信额度）</option>" +
        "</select></div>";
    }

    const profileOpts =
      '<option value="">不选分组（发到所有已开启的接收方式）</option>' +
      (state.profiles || [])
        .map(function (p) {
          const sel = isEdit && existingAcc.push_profile === p.name ? "selected" : "";
          return (
            '<option value="' +
            escapeHtml(p.name) +
            '" ' +
            sel +
            ">" +
            escapeHtml(p.name) +
            "</option>"
          );
        })
        .join("");

    const showPushWrap = deliveryMode === "push_only" || deliveryMode === "both";

    const bodyHtml =
      '<div class="form-group">' +
      '<label class="form-label" for="modal-sra-name">用途备注 <span class="tag-required">必填</span></label>' +
      '<input type="text" class="input" id="modal-sra-name" value="' +
      escapeHtml(isEdit ? existingAcc.name : "") +
      '" placeholder="例如：群晖 NAS、博客网站、测试脚本" />' +
      "</div>" +
      '<div class="form-group">' +
      '<label class="form-label" for="modal-sra-username">登录用户名 <span class="tag-required">必填</span></label>' +
      '<div class="input-with-btn">' +
      '<input type="text" class="input mono" id="modal-sra-username" value="' +
      escapeHtml(isEdit ? existingAcc.username : "") +
      '" placeholder="如 nas、blog（留空也会自动生成）" autocomplete="off" />' +
      '<button type="button" class="btn btn-sm" id="btn-sra-gen-user">自动生成</button>' +
      "</div>" +
      '<span class="form-hint">填进软件的邮件用户名框；允许字母、数字、下划线或短横线</span>' +
      "</div>" +
      upstreamSectionHtml +
      '<details class="advanced-fold">' +
      "<summary><span>更多权限与防滥用限制（限速、收件人白名单、同时推到手机）</span>" +
      SVGS.chevronDown +
      "</summary>" +
      '<div class="advanced-fold-body">' +
      '<div class="form-grid" style="margin-bottom:10px;">' +
      '<div class="form-group">' +
      '<label class="form-label" for="modal-sra-rpm">每分钟最多发几封</label>' +
      '<input type="number" min="0" step="1" class="input mono" id="modal-sra-rpm" value="' +
      escapeHtml(String(isEdit ? existingAcc.rate_limit_per_minute : 20)) +
      '" />' +
      '<span class="form-hint">0 表示不限</span>' +
      "</div>" +
      '<div class="form-group">' +
      '<label class="form-label" for="modal-sra-daily">每天最多发几封</label>' +
      '<input type="number" min="0" step="1" class="input mono" id="modal-sra-daily" value="' +
      escapeHtml(String(isEdit ? existingAcc.daily_limit : 200)) +
      '" />' +
      '<span class="form-hint">0 表示不限</span>' +
      "</div>" +
      '<div class="form-group">' +
      '<label class="form-label" for="modal-sra-max-rcpt">单封最多发给几个人</label>' +
      '<input type="number" min="1" max="100" step="1" class="input mono" id="modal-sra-max-rcpt" value="' +
      escapeHtml(String(isEdit ? existingAcc.max_recipients_per_mail : 10)) +
      '" />' +
      "</div>" +
      '<div class="form-group">' +
      '<label class="form-label" for="modal-sra-prefix">邮件标题自动加前缀 <span class="tag-optional">选填</span></label>' +
      '<input type="text" class="input" id="modal-sra-prefix" value="' +
      escapeHtml(isEdit ? existingAcc.subject_prefix || "" : "") +
      '" placeholder="如 [NAS] " />' +
      "</div></div>" +
      '<div class="form-group">' +
      '<label class="form-label" for="modal-sra-allowed">允许发给哪些收件人 <span class="tag-optional">选填</span></label>' +
      '<input type="text" class="input mono" id="modal-sra-allowed" value="' +
      escapeHtml(allowedText) +
      '" placeholder="留空不限；填 @qq.com, me@example.com 可防密码泄露后乱发广告" />' +
      "</div>" +
      '<div class="form-group">' +
      '<label class="form-label" for="modal-sra-delivery-mode">收到后怎么转发</label>' +
      '<select class="select" id="modal-sra-delivery-mode">' +
      '<option value="smtp_only" ' +
      (deliveryMode === "smtp_only" ? "selected" : "") +
      ">只用真实邮箱发出（默认）</option>" +
      '<option value="push_only" ' +
      (deliveryMode === "push_only" ? "selected" : "") +
      ">不发邮件，直接转成手机通知（适合只支持发邮件的老软件）</option>" +
      '<option value="both" ' +
      (deliveryMode === "both" ? "selected" : "") +
      ">发出邮件，同时推一份到手机</option>" +
      "</select></div>" +
      '<div class="form-group" id="modal-sra-push-wrap" style="' +
      (showPushWrap ? "" : "display:none;") +
      '">' +
      '<label class="form-label" for="modal-sra-push-profile">转到手机时使用哪个群发分组</label>' +
      '<select class="select" id="modal-sra-push-profile">' +
      profileOpts +
      "</select></div>" +
      '<div class="form-group" style="margin-bottom:0;">' +
      '<label class="form-label" for="modal-sra-rewrite">发件人防拒收处理</label>' +
      '<select class="select" id="modal-sra-rewrite">' +
      '<option value="rewrite_preserve_name" ' +
      (rewriteMode === "rewrite_preserve_name" ? "selected" : "") +
      ">自动改写成真实邮箱地址并保留软件名称（QQ/163 推荐）</option>" +
      '<option value="rewrite_strict" ' +
      (rewriteMode === "rewrite_strict" ? "selected" : "") +
      ">完全使用真实邮箱名称和地址</option>" +
      '<option value="passthrough" ' +
      (rewriteMode === "passthrough" ? "selected" : "") +
      ">原样保留软件填写的发件人（自建邮局/Resend 用）</option>" +
      "</select></div>" +
      "</div></details>" +
      (isEdit
        ? '<div class="switch-row" style="margin-top:12px;"><span>启用这套独立密码</span>' +
          '<label class="switch"><input type="checkbox" id="modal-sra-enabled" ' +
          (existingAcc.enabled ? "checked" : "") +
          ' /><span class="switch-slider"></span></label></div>'
        : "");

    openModal(
      isEdit ? "设置独立发信密码 · " + existingAcc.name : "新建软件独立密码",
      bodyHtml,
      '<button type="button" class="btn" id="btn-sra-cancel">取消</button>' +
        '<button type="button" class="btn btn-primary" id="btn-sra-save">' +
        (isEdit ? "保存修改" : "立即生成密码") +
        "</button>"
    );

    $("btn-sra-cancel").addEventListener("click", closeModal);
    $("btn-sra-gen-user").addEventListener("click", function () {
      $("modal-sra-username").value = generateSmtpUsername($("modal-sra-name").value);
    });
    $("modal-sra-delivery-mode").addEventListener("change", function () {
      const m = $("modal-sra-delivery-mode").value;
      const pw = $("modal-sra-push-wrap");
      if (pw) pw.style.display = m === "push_only" || m === "both" ? "" : "none";
    });

    $("btn-sra-save").addEventListener("click", async function () {
      const saveBtn = $("btn-sra-save");
      const name = $("modal-sra-name").value.trim();
      if (!name) {
        showToast("请先填写用途备注（例如：群晖 NAS）", "warning");
        return;
      }
      let username = $("modal-sra-username").value.trim();
      if (!username) {
        username = generateSmtpUsername(name);
        $("modal-sra-username").value = username;
      }
      if (!/^[a-zA-Z0-9._@+-]{1,64}$/.test(username)) {
        showToast("用户名只能包含英文字母、数字或 . _ @ + -，点「自动生成」最省心", "warning");
        return;
      }

      let chosenUpstreams = isEdit ? (existingAcc.upstream_ids || []) : [];
      if ($("modal-sra-upstreams-box")) {
        chosenUpstreams = Array.from(
          document.querySelectorAll("#modal-sra-upstreams-box .modal-sra-up-chk:checked")
        ).map(function (c) {
          return c.value;
        });
      }

      const allowedList = String($("modal-sra-allowed").value || "")
        .split(/[,，;\n]+/)
        .map(function (s) { return s.trim(); })
        .filter(Boolean);

      const dMode = $("modal-sra-delivery-mode").value || "smtp_only";
      const payload = {
        name: name,
        username: username,
        enabled: isEdit && $("modal-sra-enabled") ? $("modal-sra-enabled").checked : true,
        upstream_ids: chosenUpstreams,
        routing_strategy: $("modal-sra-strategy")
          ? $("modal-sra-strategy").value
          : routingStrat,
        delivery_mode: dMode,
        push_profile:
          dMode === "push_only" || dMode === "both"
            ? $("modal-sra-push-profile").value || null
            : null,
        allowed_recipients: allowedList,
        rate_limit_per_minute: Math.max(0, Number($("modal-sra-rpm").value || 0)),
        daily_limit: Math.max(0, Number($("modal-sra-daily").value || 0)),
        max_recipients_per_mail: Math.max(
          1,
          Math.min(100, Number($("modal-sra-max-rcpt").value || 10))
        ),
        sender_rewrite_mode: $("modal-sra-rewrite").value || "rewrite_preserve_name",
        subject_prefix: $("modal-sra-prefix").value || "",
      };

      saveBtn.disabled = true;
      try {
        if (isEdit) {
          await apiFetch(
            "/api/v1/smtp-relay/accounts/" + encodeURIComponent(existingAcc.id),
            { method: "PUT", body: payload }
          );
          showToast("独立密码设置已保存", "success");
        } else {
          const created = await apiFetch("/api/v1/smtp-relay/accounts", {
            method: "POST",
            body: payload,
          });
          if (created && created.account && created.password) {
            showSmtpRelayOncePassword(created.account, created.password);
          }
          showToast("新独立密码已生成！请立即复制保存上方配置", "success");
        }
        closeModal();
        await Promise.all([
          loadSmtpRelayAccounts(),
          loadSmtpRelayStatus(),
          loadDashboardStats(),
        ]);
      } catch (err) {
        showToast("保存失败: " + err.message, "error");
      } finally {
        saveBtn.disabled = false;
      }
    });
  }

  async function loadSmtpRelayUpstreams() {
    try {
      state.smtpRelayUpstreams = (await apiFetch("/api/v1/smtp-relay/upstreams")) || [];
    } catch (_) {
      state.smtpRelayUpstreams = [];
    }
    syncSmtpRelayNoUpstreamGuide();
    renderSmtpRelayUpstreams();
  }

  function renderSmtpRelayUpstreams() {
    const box = $("sr-upstreams-list");
    if (!box) return;

    if (!state.smtpRelayUpstreams.length) {
      box.innerHTML =
        '<div style="grid-column:1/-1;">' +
        renderEmptyStateHtml({
          icon: "mail",
          title: "还没有添加真实发件邮箱",
          desc: "点右上角「添加发件邮箱」（支持 QQ、163、企业邮、Gmail、Resend 一键预设），或从已有接收方式直接导入。",
        }) +
        "</div>";
      return;
    }

    box.innerHTML = state.smtpRelayUpstreams
      .map(function (u) {
        const dailyText =
          Number(u.daily_limit || 0) > 0
            ? Number(u.sent_today || 0) + " / " + Number(u.daily_limit)
            : String(Number(u.sent_today || 0));
        const dotCls = !u.enabled ? "" : u.last_error ? "reconnecting" : "online";
        const statusLine = u.last_error
          ? '<div style="font-size:12px;color:var(--danger-text);word-break:break-word;">最近异常：' +
            escapeHtml(u.last_error) +
            "</div>"
          : u.last_used_at
          ? '<div style="font-size:12px;color:var(--text-tertiary);">最近发信：' +
            escapeHtml(formatTime(u.last_used_at)) +
            "</div>"
          : '<div style="font-size:12px;color:var(--text-tertiary);">就绪，尚未使用</div>';

        return (
          '<div class="channel-card ' +
          (u.enabled ? "" : "disabled") +
          '">' +
          "<div>" +
          '<div class="channel-card-top">' +
          '<div class="entity-title-row">' +
          '<span class="entity-icon tone-neutral">' +
          (ICONS ? ICONS.renderUi("mail") : "") +
          "</span>" +
          '<div style="min-width:0;">' +
          '<h3 class="channel-name">' +
          '<span class="status-dot ' +
          dotCls +
          '"></span>' +
          "<span>" +
          escapeHtml(u.name) +
          "</span></h3>" +
          '<div class="channel-meta">' +
          "<code>" +
          escapeHtml(u.host + ":" + u.port) +
          "</code>" +
          '<span class="badge">' +
          escapeHtml(formatSmtpUpstreamSecurityLabel(u.security)) +
          "</span>" +
          "</div></div></div>" +
          '<label class="switch" title="启用或暂停此发件邮箱">' +
          '<input type="checkbox" class="sru-toggle-chk" data-id="' +
          escapeHtml(u.id) +
          '" ' +
          (u.enabled ? "checked" : "") +
          ' /><span class="switch-slider"></span></label>' +
          "</div>" +
          '<div class="channel-meta" style="margin-top:8px;">' +
          "<span>账号：" +
          escapeHtml(u.user || "(免认证发信)") +
          "</span>" +
          '<span class="badge">今日 ' +
          escapeHtml(dailyText) +
          "</span>" +
          (Number(u.total_sent || 0) > 0
            ? '<span class="badge">累计 ' + Number(u.total_sent) + " 封</span>"
            : "") +
          "</div>" +
          '<div style="margin-top:8px;">' +
          statusLine +
          "</div></div>" +
          '<div class="channel-actions">' +
          '<button type="button" class="btn btn-sm btn-subtle sru-btn-test" data-id="' +
          escapeHtml(u.id) +
          '">测连接</button>' +
          '<div style="display:flex;gap:6px;">' +
          '<button type="button" class="btn btn-sm sru-btn-edit" data-id="' +
          escapeHtml(u.id) +
          '">编辑</button>' +
          '<button type="button" class="btn btn-sm btn-icon btn-danger sru-btn-del" data-id="' +
          escapeHtml(u.id) +
          '" title="删除发件邮箱" aria-label="删除发件邮箱">' +
          SVGS.trash +
          "</button>" +
          "</div></div></div>"
        );
      })
      .join("");

    box.querySelectorAll(".sru-toggle-chk").forEach(function (chk) {
      chk.addEventListener("change", async function () {
        const id = chk.getAttribute("data-id");
        try {
          await apiFetch("/api/v1/smtp-relay/upstreams/" + encodeURIComponent(id), {
            method: "PUT",
            body: { enabled: chk.checked },
          });
          showToast(chk.checked ? "发件邮箱已启用" : "发件邮箱已暂停", "success");
          await Promise.all([
            loadSmtpRelayUpstreams(),
            loadSmtpRelayStatus(),
            loadSmtpRelayAccounts(),
          ]);
        } catch (err) {
          chk.checked = !chk.checked;
          showToast("更新失败: " + err.message, "error");
        }
      });
    });

    box.querySelectorAll(".sru-btn-test").forEach(function (btn) {
      btn.addEventListener("click", async function () {
        const id = btn.getAttribute("data-id");
        btn.disabled = true;
        const orig = btn.textContent;
        btn.textContent = "测试中...";
        try {
          const res = await apiFetch("/api/v1/smtp-relay/upstreams/test", {
            method: "POST",
            body: { upstream_id: id },
          });
          showToast((res && res.message) || "邮箱登录连接测试通过！", "success");
          await loadSmtpRelayUpstreams();
        } catch (err) {
          showToast("连接测试失败：" + err.message, "error");
          await loadSmtpRelayUpstreams();
        } finally {
          btn.disabled = false;
          btn.textContent = orig;
        }
      });
    });

    box.querySelectorAll(".sru-btn-edit").forEach(function (btn) {
      btn.addEventListener("click", function () {
        const id = btn.getAttribute("data-id");
        const u = state.smtpRelayUpstreams.find(function (x) { return x.id === id; });
        if (u) openSmtpUpstreamModal(u);
      });
    });

    box.querySelectorAll(".sru-btn-del").forEach(function (btn) {
      btn.addEventListener("click", async function () {
        const id = btn.getAttribute("data-id");
        const u = state.smtpRelayUpstreams.find(function (x) { return x.id === id; });
        const label = u ? u.name : "此发件邮箱";
        const ok = await confirmAction({
          title: "删除发件邮箱",
          message: "确定删除发件邮箱「" + label + "」吗？",
        });
        if (!ok) return;
        try {
          await apiFetch("/api/v1/smtp-relay/upstreams/" + encodeURIComponent(id), {
            method: "DELETE",
          });
          showToast("发件邮箱已删除", "success");
          await Promise.all([
            loadSmtpRelayUpstreams(),
            loadSmtpRelayAccounts(),
            loadSmtpRelayStatus(),
            loadDashboardStats(),
          ]);
        } catch (err) {
          showToast("删除失败: " + err.message, "error");
        }
      });
    });
  }

  function inferSmtpPresetFromEmail(email) {
    const addr = String(email || "").trim().toLowerCase();
    const at = addr.lastIndexOf("@");
    if (at === -1) return null;
    const domain = addr.slice(at + 1);
    if (domain === "qq.com" || domain === "foxmail.com") return "qq";
    if (domain === "163.com") return "163";
    if (domain === "126.com") return "126";
    if (domain === "gmail.com" || domain === "googlemail.com") return "gmail";
    return null;
  }

  function openSmtpUpstreamModal(existingUp) {
    const isEdit = Boolean(existingUp);
    const curSec = isEdit && existingUp.security ? existingUp.security : "ssl";
    const presetButtonsHtml = Object.keys(SMTP_RELAY_PRESETS)
      .map(function (key) {
        const p = SMTP_RELAY_PRESETS[key];
        const matched =
          isEdit &&
          String(existingUp.host || "").toLowerCase() === p.host.toLowerCase();
        return (
          '<button type="button" class="btn btn-sm ' +
          (matched ? "btn-primary" : "") +
          '" data-sru-preset="' +
          escapeHtml(key) +
          '">' +
          escapeHtml(p.label) +
          "</button>"
        );
      })
      .join("");

    const bodyHtml =
      '<div class="form-group">' +
      '<label class="form-label">一键填入常用邮箱设置</label>' +
      '<div class="preset-chips" id="modal-sru-presets">' +
      presetButtonsHtml +
      "</div></div>" +
      '<div class="form-group">' +
      '<label class="form-label" for="modal-sru-name">邮箱备注名 <span class="tag-required">必填</span></label>' +
      '<input type="text" class="input" id="modal-sru-name" value="' +
      escapeHtml(isEdit ? existingUp.name : "") +
      '" placeholder="例如：我的 QQ 主邮箱、公司企业邮" />' +
      "</div>" +
      '<div class="form-grid" style="margin-bottom:10px;">' +
      '<div class="form-group">' +
      '<label class="form-label" for="modal-sru-user">发件邮箱账号 <span class="tag-required">必填</span></label>' +
      '<input type="text" class="input mono" id="modal-sru-user" value="' +
      escapeHtml(isEdit ? existingUp.user || "" : "") +
      '" placeholder="例如 123456@qq.com" autocomplete="off" />' +
      "</div>" +
      '<div class="form-group">' +
      '<label class="form-label" for="modal-sru-pass">授权码 / 密码</label>' +
      '<div class="password-wrap">' +
      '<input type="password" class="input mono" id="modal-sru-pass" value="' +
      escapeHtml(isEdit ? existingUp.password || "" : "") +
      '" placeholder="' +
      (isEdit ? "保持 ******** 不改原密码，清空则清除密码" : "填邮箱设置里生成的授权码") +
      '" autocomplete="new-password" />' +
      '<button type="button" class="pwd-eye-btn" data-toggle-pwd="modal-sru-pass" aria-label="显示或隐藏密码"></button>' +
      "</div>" +
      "</div>" +
      '<div class="form-group full">' +
      '<label class="form-label" for="modal-sru-host">发件服务器地址 <span class="tag-required">必填</span></label>' +
      '<input type="text" class="input mono" id="modal-sru-host" value="' +
      escapeHtml(isEdit ? existingUp.host || "" : "") +
      '" placeholder="点上方常用邮箱自动填好，如 smtp.qq.com" />' +
      "</div>" +
      '<div class="form-group">' +
      '<label class="form-label" for="modal-sru-port">端口</label>' +
      '<input type="number" min="1" max="65535" step="1" class="input mono" id="modal-sru-port" value="' +
      escapeHtml(String(isEdit ? existingUp.port : 465)) +
      '" />' +
      "</div>" +
      '<div class="form-group">' +
      '<label class="form-label" for="modal-sru-security">加密方式</label>' +
      '<select class="select" id="modal-sru-security">' +
      '<option value="ssl" ' + (curSec === "ssl" ? "selected" : "") + ">SSL 加密（465 常用）</option>" +
      '<option value="starttls" ' + (curSec === "starttls" ? "selected" : "") + ">STARTTLS 加密（587 常用）</option>" +
      '<option value="plain" ' + (curSec === "plain" ? "selected" : "") + ">不加密（内网用）</option>" +
      "</select></div></div>" +
      '<details class="advanced-fold">' +
      "<summary><span>更多选填（发件人名称、每日限额、超时秒数）</span>" +
      SVGS.chevronDown +
      "</summary>" +
      '<div class="advanced-fold-body">' +
      '<div class="form-grid" style="margin-bottom:10px;">' +
      '<div class="form-group">' +
      '<label class="form-label" for="modal-sru-sender-name">自定义发件人显示名 <span class="tag-optional">选填</span></label>' +
      '<input type="text" class="input" id="modal-sru-sender-name" value="' +
      escapeHtml(isEdit ? existingUp.sender_name || "" : "") +
      '" placeholder="如：家庭告警中心" />' +
      "</div>" +
      '<div class="form-group">' +
      '<label class="form-label" for="modal-sru-sender">自定义发件邮箱 <span class="tag-optional">选填</span></label>' +
      '<input type="text" class="input mono" id="modal-sru-sender" value="' +
      escapeHtml(isEdit ? existingUp.sender || "" : "") +
      '" placeholder="留空默认与发件账号一致" />' +
      "</div>" +
      '<div class="form-group">' +
      '<label class="form-label" for="modal-sru-daily-limit">每日发信上限</label>' +
      '<input type="number" min="0" step="1" class="input mono" id="modal-sru-daily-limit" value="' +
      escapeHtml(String(isEdit ? existingUp.daily_limit : 0)) +
      '" />' +
      '<span class="form-hint">0 表示不限，到达上限自动切下一个邮箱</span>' +
      "</div>" +
      '<div class="form-group">' +
      '<label class="form-label" for="modal-sru-timeout">连接超时（秒）</label>' +
      '<input type="number" min="3" max="120" step="1" class="input mono" id="modal-sru-timeout" value="' +
      escapeHtml(String(isEdit ? existingUp.timeout_seconds : 20)) +
      '" />' +
      "</div></div>" +
      '<div class="switch-row"><span>启用此发件邮箱</span>' +
      '<label class="switch"><input type="checkbox" id="modal-sru-enabled" ' +
      (!isEdit || existingUp.enabled ? "checked" : "") +
      ' /><span class="switch-slider"></span></label></div>' +
      "</div></details>" +
      '<div class="optin-box" style="margin-top:12px;margin-bottom:0;">' +
      '<div style="font-size:12.5px;font-weight:580;color:var(--text-primary);">保存前测一下能不能连上</div>' +
      '<div class="input-with-btn">' +
      '<input type="email" class="input mono" id="modal-sru-test-rcpt" placeholder="选填：填一个收信邮箱可顺便发封测试信" />' +
      '<button type="button" class="btn btn-sm" id="btn-sru-modal-test">先测一下能不能登录</button>' +
      "</div>" +
      '<div class="inline-result-box" id="modal-sru-test-result" style="display:none;"></div>' +
      "</div>";

    openModal(
      isEdit ? "编辑发件邮箱 · " + existingUp.name : "添加真实发件邮箱",
      bodyHtml,
      '<button type="button" class="btn" id="btn-sru-cancel">取消</button>' +
        '<button type="button" class="btn btn-primary" id="btn-sru-save">' +
        (isEdit ? "保存修改" : "保存发件邮箱") +
        "</button>"
    );

    const presetLabels = Object.keys(SMTP_RELAY_PRESETS).map(function (k) {
      return SMTP_RELAY_PRESETS[k].label;
    });

    function applySruPreset(key) {
      const p = SMTP_RELAY_PRESETS[key];
      if (!p) return;
      $("modal-sru-host").value = p.host;
      $("modal-sru-port").value = p.port;
      $("modal-sru-security").value = p.security;
      const curName = $("modal-sru-name").value.trim();
      if (!curName || presetLabels.indexOf(curName) !== -1) {
        $("modal-sru-name").value = p.label;
      }
      document
        .querySelectorAll("#modal-sru-presets [data-sru-preset]")
        .forEach(function (b) {
          b.classList.toggle("btn-primary", b.getAttribute("data-sru-preset") === key);
        });
    }

    document
      .querySelectorAll("#modal-sru-presets [data-sru-preset]")
      .forEach(function (btn) {
        btn.addEventListener("click", function () {
          applySruPreset(btn.getAttribute("data-sru-preset"));
        });
      });

    $("modal-sru-user").addEventListener("blur", function () {
      if (!$("modal-sru-host").value.trim()) {
        const guessed = inferSmtpPresetFromEmail($("modal-sru-user").value);
        if (guessed) applySruPreset(guessed);
      }
    });

    $("modal-sru-security").addEventListener("change", function () {
      const sec = $("modal-sru-security").value;
      const curPort = Number($("modal-sru-port").value || 0);
      if (!curPort || curPort === 465 || curPort === 587 || curPort === 25) {
        $("modal-sru-port").value = sec === "ssl" ? 465 : sec === "starttls" ? 587 : 25;
      }
    });

    function collectUpstreamFormPayload() {
      const rawPass = $("modal-sru-pass").value;
      const passVal = isEdit && rawPass === SECRET_MASK ? SECRET_MASK : rawPass;
      return {
        name: $("modal-sru-name").value.trim(),
        host: $("modal-sru-host").value.trim(),
        port: Math.max(1, Math.min(65535, Number($("modal-sru-port").value || 465))),
        security: $("modal-sru-security").value || "ssl",
        user: $("modal-sru-user").value.trim(),
        password: passVal,
        sender: $("modal-sru-sender").value.trim(),
        sender_name: $("modal-sru-sender-name").value.trim(),
        enabled: $("modal-sru-enabled") ? $("modal-sru-enabled").checked : true,
        daily_limit: Math.max(0, Number($("modal-sru-daily-limit").value || 0)),
        timeout_seconds: Math.max(
          3,
          Math.min(120, Number($("modal-sru-timeout").value || 20))
        ),
      };
    }

    $("btn-sru-modal-test").addEventListener("click", async function () {
      const testBtn = $("btn-sru-modal-test");
      const resBox = $("modal-sru-test-result");
      const payload = collectUpstreamFormPayload();
      if (!payload.host) {
        resBox.style.display = "block";
        resBox.innerHTML =
          '<div style="color:var(--warning-text);font-weight:560;">请先点选上方邮箱预设，或填写发件服务器地址</div>';
        return;
      }
      if (isEdit) {
        payload.upstream_id = existingUp.id;
      }
      const rcpt = $("modal-sru-test-rcpt").value.trim();
      if (rcpt) {
        payload.test_recipient = rcpt;
      }

      testBtn.disabled = true;
      const orig = testBtn.textContent;
      testBtn.textContent = "正在测试...";
      resBox.style.display = "block";
      resBox.innerHTML =
        '<div style="color:var(--text-tertiary);">正在连接 ' +
        escapeHtml(payload.host + ":" + payload.port) +
        " 验证登录...</div>";

      try {
        const res = await apiFetch("/api/v1/smtp-relay/upstreams/test", {
          method: "POST",
          body: payload,
        });
        const msg = (res && res.message) || "登录验证通过，可以正常发信！";
        const extra =
          res && res.detail
            ? "（" + res.detail + "）"
            : res && res.latency_ms !== undefined
            ? "（耗时 " + Number(res.latency_ms) + "ms）"
            : "";
        resBox.innerHTML =
          '<div style="color:var(--success-text);font-weight:580;">' +
          escapeHtml(msg + extra) +
          "</div>";
      } catch (err) {
        resBox.innerHTML =
          '<div style="color:var(--danger-text);font-weight:560;">测试未通过：' +
          escapeHtml(err.message) +
          "</div>";
      } finally {
        testBtn.disabled = false;
        testBtn.textContent = orig;
      }
    });

    $("btn-sru-cancel").addEventListener("click", closeModal);
    $("btn-sru-save").addEventListener("click", async function () {
      const saveBtn = $("btn-sru-save");
      const payload = collectUpstreamFormPayload();
      if (!payload.name) {
        showToast("请先填写邮箱备注名", "warning");
        return;
      }
      if (!payload.host) {
        showToast("请先选择常用邮箱预设，或填写发件服务器地址", "warning");
        return;
      }
      saveBtn.disabled = true;
      try {
        if (isEdit) {
          await apiFetch(
            "/api/v1/smtp-relay/upstreams/" + encodeURIComponent(existingUp.id),
            { method: "PUT", body: payload }
          );
          showToast("发件邮箱设置已更新", "success");
        } else {
          await apiFetch("/api/v1/smtp-relay/upstreams", {
            method: "POST",
            body: payload,
          });
          showToast("发件邮箱已添加！现在可以给软件分配独立密码了", "success");
        }
        closeModal();
        await Promise.all([
          loadSmtpRelayUpstreams(),
          loadSmtpRelayAccounts(),
          loadSmtpRelayStatus(),
          loadDashboardStats(),
        ]);
      } catch (err) {
        showToast("保存失败: " + err.message, "error");
      } finally {
        saveBtn.disabled = false;
      }
    });
  }

  async function loadSmtpRelayLogs() {
    const tbody = $("sr-logs-tbody");
    const params = new URLSearchParams();
    params.set("limit", String(state.smtpRelayLogsLimit));
    params.set("offset", String(state.smtpRelayLogsOffset));
    const accId = $("sr-log-account-filter") ? $("sr-log-account-filter").value : "";
    const stFilter = $("sr-log-status-filter") ? $("sr-log-status-filter").value : "";
    if (accId) params.set("account_id", accId);
    if (stFilter) params.set("status", stFilter);

    try {
      const data = await apiFetch("/api/v1/smtp-relay/logs?" + params.toString());
      state.smtpRelayLogs = (data && data.items) || [];
      state.smtpRelayLogsTotal = Number((data && data.total) || 0);
      renderSmtpRelayLogs();
    } catch (err) {
      if (tbody) {
        tbody.innerHTML =
          '<tr><td colspan="6" style="text-align:center;color:var(--danger-text);padding:18px;">加载记录失败：' +
          escapeHtml(err.message) +
          "</td></tr>";
      }
    }
  }

  function renderSmtpRelayLogs() {
    const tbody = $("sr-logs-tbody");
    if (!tbody) return;
    const total = state.smtpRelayLogsTotal;
    if ($("sr-logs-total")) $("sr-logs-total").textContent = String(total);

    const page = Math.floor(state.smtpRelayLogsOffset / state.smtpRelayLogsLimit) + 1;
    const totalPages = Math.max(1, Math.ceil(total / state.smtpRelayLogsLimit));
    if ($("sr-logs-page-info")) {
      $("sr-logs-page-info").textContent = "第 " + page + " / " + totalPages + " 页";
    }
    if ($("btn-sr-logs-prev")) {
      $("btn-sr-logs-prev").disabled = state.smtpRelayLogsOffset <= 0;
    }
    if ($("btn-sr-logs-next")) {
      $("btn-sr-logs-next").disabled =
        state.smtpRelayLogsOffset + state.smtpRelayLogsLimit >= total;
    }

    if (!state.smtpRelayLogs.length) {
      tbody.innerHTML =
        '<tr><td colspan="6" style="text-align:center;color:var(--text-tertiary);padding:24px;">暂无发信记录</td></tr>';
      return;
    }

    tbody.innerHTML = state.smtpRelayLogs
      .map(function (lg) {
        const rcpts = Array.isArray(lg.rcpt_to)
          ? lg.rcpt_to.join(", ")
          : String(lg.rcpt_to || "-");
        const sourceLabel = lg.account_name || lg.username || "未认证来源";
        const sourceSub =
          lg.account_name && lg.username && lg.account_name !== lg.username
            ? ' <span class="mono" style="font-size:11px;color:var(--text-tertiary);">(' +
              escapeHtml(lg.username) +
              ")</span>"
            : "";
        let exitText = lg.upstream_name || "";
        if (lg.delivery_mode === "push_only") {
          exitText = "转成手机通知";
        } else if (lg.delivery_mode === "both" && exitText) {
          exitText = exitText + " + 手机";
        } else if (!exitText) {
          exitText = "-";
        }

        let statusHtml = "";
        if (lg.status === "sent") {
          const dur = Number(lg.duration_ms || 0);
          statusHtml =
            '<span class="badge level-success">已发出</span>' +
            (dur > 0
              ? ' <span class="mono" style="font-size:11px;color:var(--text-tertiary);">' +
                dur +
                "ms</span>"
              : "");
        } else if (lg.status === "rejected") {
          statusHtml = '<span class="badge level-warning">已拦截</span>';
        } else if (lg.status === "failed") {
          statusHtml = '<span class="badge level-error">失败</span>';
        } else {
          statusHtml = '<span class="badge">' + escapeHtml(lg.status || "未知") + "</span>";
        }

        const errHtml = lg.error_message
          ? '<div class="sr-log-err">' + escapeHtml(lg.error_message) + "</div>"
          : "";

        return (
          "<tr>" +
          '<td class="mono" style="white-space:nowrap;">' +
          escapeHtml(formatTime(lg.created_at)) +
          "</td>" +
          "<td><strong>" +
          escapeHtml(sourceLabel) +
          "</strong>" +
          sourceSub +
          "</td>" +
          '<td class="mono" style="max-width:200px;word-break:break-all;">' +
          escapeHtml(rcpts || "-") +
          "</td>" +
          '<td style="max-width:240px;word-break:break-word;">' +
          escapeHtml(lg.subject || "(无主题)") +
          "</td>" +
          "<td>" +
          escapeHtml(exitText) +
          "</td>" +
          "<td>" +
          statusHtml +
          errHtml +
          "</td></tr>"
        );
      })
      .join("");
  }

  async function loadSmtpRelayWorkspace() {
    await Promise.all([
      loadSmtpRelayStatus(),
      loadSmtpRelayUpstreams(),
      loadSmtpRelayAccounts(),
    ]);
    // Re-render accounts once upstreams are guaranteed loaded so exit names resolve cleanly
    renderSmtpRelayAccounts();
    if (state.smtpRelaySubTab === "logs") {
      await loadSmtpRelayLogs();
    }
  }

  // -------------------------------------------------------------------------
  // Event Listeners & Bootstrap
  // -------------------------------------------------------------------------
  function refreshActiveViewData(viewName) {
    const v = viewName || state.activeView;
    if (v === "dashboard") {
      loadDashboardStats();
    } else if (v === "channels") {
      loadChannelsAndSpecs();
    } else if (v === "routing") {
      loadRoutingAndSettings();
    } else if (v === "smtp-relay") {
      loadRoutingAndSettings();
      loadSmtpRelayWorkspace();
    } else if (v === "watchdog") {
      loadWatchdogs();
      loadWatchers();
    } else if (v === "bridges") {
      loadChannelsAndSpecs();
      loadBridgesWorkspace();
    } else if (v === "playground") {
      loadChannelsAndSpecs();
      loadRoutingAndSettings();
      loadInboxesWorkspace(state.pgSubView !== "noip");
      renderPlaygroundMediaRelayHint();
    } else if (v === "agent") {
      loadAgentWorkspace();
    } else if (v === "mcp") {
      loadMcpAndApprovals();
    } else if (v === "history") {
      loadRoutingAndSettings();
      loadHistory();
      loadAppTokens();
    }
  }

  async function refreshAllBootstrapData() {
    refreshQuickSampleUrl();
    await checkGatewayHealth();
    await Promise.all([
      loadChannelsAndSpecs(),
      loadRoutingAndSettings(),
      loadSmtpRelayStatus().catch(function () { return null; }),
    ]);
    await loadDashboardStats();
    await hydrateRecentEventsToStream();
  }

  function bindGlobalEvents() {
    // Sidebar navigation
    document.querySelectorAll("#sidebar-nav .nav-item").forEach(function (btn) {
      btn.addEventListener("click", function () {
        switchView(btn.getAttribute("data-view"));
      });
    });

    document.querySelectorAll("[data-jump]").forEach(function (btn) {
      btn.addEventListener("click", function () {
        const target = btn.getAttribute("data-jump");
        switchView(target);
        if (btn.id === "chip-jump-watchers") {
          switchWatchdogTab("active");
        }
      });
    });

    // Onboarding Guide Events
    if ($("btn-hide-onboarding")) {
      $("btn-hide-onboarding").addEventListener("click", function () {
        localStorage.setItem(STORAGE_KEY_HIDE_GUIDE, "1");
        $("onboarding-card").style.display = "none";
      });
    }
    if ($("btn-reopen-guide")) {
      $("btn-reopen-guide").addEventListener("click", function () {
        localStorage.removeItem(STORAGE_KEY_HIDE_GUIDE);
        switchView("dashboard");
        $("onboarding-card").style.display = "block";
      });
    }
    if ($("btn-quick-enable-toast")) {
      $("btn-quick-enable-toast").addEventListener("click", quickEnableDesktopToast);
    }
    document.querySelectorAll("[data-quick-spec]").forEach(function (btn) {
      btn.addEventListener("click", function () {
        openChannelModal(btn.getAttribute("data-quick-spec"), null);
      });
    });
    if ($("btn-quick-send-test")) {
      $("btn-quick-send-test").addEventListener("click", async function () {
        const btn = $("btn-quick-send-test");
        const content = ($("quick-test-msg").value || "").trim() || "你好！这是我的第一条测试通知";
        if (!state.channels.some(function (c) { return c.enabled; })) {
          showToast("请先点左边第 1 步添加一种接收方式（或点「开启本机弹窗」）！", "warning");
          return;
        }
        btn.disabled = true;
        btn.textContent = "发送中...";
        try {
          const rep = await apiFetch("/api/v1/push", {
            method: "POST",
            body: { title: "上手测试通知", content: content, level: "success" },
          });
          if (rep.overall_success) {
            showToast("发送成功！快看你的设备通知和下方实时动态", "success");
          } else {
            showToast("已提交，但接收方式返回错误，请点下方动态查看原因", "warning");
          }
          await loadDashboardStats();
        } catch (err) {
          showToast("发送失败: " + err.message, "error");
        } finally {
          btn.disabled = false;
          btn.textContent = "发给我试试";
        }
      });
    }
    if ($("btn-copy-quick-url")) {
      $("btn-copy-quick-url").addEventListener("click", function () {
        copyText($("quick-sample-url").value, "一行调用网址");
      });
    }

    // Command Palette (Ctrl + K)
    if ($("btn-open-cmdk")) {
      $("btn-open-cmdk").addEventListener("click", openCmdk);
    }
    if ($("cmdk-backdrop")) {
      $("cmdk-backdrop").addEventListener("click", function (ev) {
        if (ev.target === $("cmdk-backdrop")) closeCmdk();
      });
    }
    if ($("cmdk-input")) {
      $("cmdk-input").addEventListener("input", function (ev) {
        state.cmdkIndex = 0;
        renderCmdkList(ev.target.value);
      });
    }
    document.addEventListener("keydown", function (ev) {
      if ((ev.ctrlKey || ev.metaKey) && ev.key.toLowerCase() === "k") {
        ev.preventDefault();
        if ($("cmdk-backdrop").classList.contains("open")) closeCmdk();
        else openCmdk();
        return;
      }
      if (ev.key === "Escape") {
        if ($("confirm-backdrop") && $("confirm-backdrop").classList.contains("open")) { closeConfirmModal(false); return; }
        if ($("cmdk-backdrop") && $("cmdk-backdrop").classList.contains("open")) { closeCmdk(); return; }
        if ($("modal-backdrop").classList.contains("open")) { closeModal(); return; }
        if ($("drawer-backdrop").classList.contains("open")) { closeDrawer(); return; }
        closeMobileSidebar();
        return;
      }
      if ($("cmdk-backdrop") && $("cmdk-backdrop").classList.contains("open")) {
        if (ev.key === "ArrowDown" && state.cmdkFiltered.length) {
          ev.preventDefault();
          state.cmdkIndex = (state.cmdkIndex + 1) % state.cmdkFiltered.length;
          renderCmdkList($("cmdk-input").value);
        } else if (ev.key === "ArrowUp" && state.cmdkFiltered.length) {
          ev.preventDefault();
          state.cmdkIndex = (state.cmdkIndex - 1 + state.cmdkFiltered.length) % state.cmdkFiltered.length;
          renderCmdkList($("cmdk-input").value);
        } else if (ev.key === "Enter") {
          ev.preventDefault();
          const item = state.cmdkFiltered[state.cmdkIndex];
          if (item) { closeCmdk(); item.run(); }
        }
      }
    });

    // Topbar buttons
    $("btn-auth-session").addEventListener("click", function () { openAuthSessionModal(); });
    $("btn-global-refresh").addEventListener("click", function () {
      checkGatewayHealth();
      refreshActiveViewData();
      showToast("数据已刷新", "info");
    });

    // Mobile Sidebar Drawer
    if ($("btn-mobile-menu")) {
      $("btn-mobile-menu").addEventListener("click", openMobileSidebar);
    }
    if ($("sidebar-backdrop")) {
      $("sidebar-backdrop").addEventListener("click", closeMobileSidebar);
    }

    // Confirm Modal
    if ($("btn-confirm-close")) {
      $("btn-confirm-close").addEventListener("click", function () { closeConfirmModal(false); });
    }
    if ($("btn-confirm-cancel")) {
      $("btn-confirm-cancel").addEventListener("click", function () { closeConfirmModal(false); });
    }
    if ($("btn-confirm-ok")) {
      $("btn-confirm-ok").addEventListener("click", function () { closeConfirmModal(true); });
    }
    if ($("confirm-backdrop")) {
      $("confirm-backdrop").addEventListener("click", function (ev) {
        if (ev.target === $("confirm-backdrop")) closeConfirmModal(false);
      });
    }

    // Modal & Drawer close
    $("btn-modal-close").addEventListener("click", closeModal);
    $("modal-backdrop").addEventListener("click", function (ev) {
      if (ev.target === $("modal-backdrop")) closeModal();
    });
    $("btn-drawer-close").addEventListener("click", closeDrawer);
    $("drawer-backdrop").addEventListener("click", function (ev) {
      if (ev.target === $("drawer-backdrop")) closeDrawer();
    });

    // Dashboard controls
    $("btn-dashboard-flush-dnd").addEventListener("click", flushDndQueueNow);
    $("btn-sse-pause").addEventListener("click", function () {
      state.ssePaused = !state.ssePaused;
      $("btn-sse-pause").textContent = state.ssePaused ? "恢复刷新" : "暂停刷新";
    });
    $("btn-sse-clear").addEventListener("click", function () {
      $("sse-event-list").innerHTML = renderEmptyStateHtml({
        icon: "inbox",
        compact: true,
        title: "列表已清空",
        desc: "新发出的通知会继续实时显示在这里。",
      });
    });

    // Channels controls
    $("btn-open-new-channel").addEventListener("click", function () {
      openChannelModal(null, null);
    });
    document.querySelectorAll("#channel-category-tabs .chip-tab, #channel-category-tabs .seg-tab").forEach(function (tab) {
      tab.addEventListener("click", function () {
        document.querySelectorAll("#channel-category-tabs .chip-tab, #channel-category-tabs .seg-tab").forEach(function (t) {
          t.classList.remove("active");
        });
        tab.classList.add("active");
        state.selectedCategory = tab.getAttribute("data-cat");
        renderChannelSpecsCatalog();
      });
    });
    $("channel-spec-search").addEventListener("input", function (ev) {
      state.channelSearch = ev.target.value;
      renderChannelSpecsCatalog();
    });

    // Routing sub-tabs & collapsible opt-in boxes
    document.querySelectorAll("#routing-subtabs [data-rtab]").forEach(function (btn) {
      btn.addEventListener("click", function () {
        switchRoutingTab(btn.getAttribute("data-rtab"));
      });
    });
    switchRoutingTab(state.routingSubTab);

    if ($("storm-guard-enabled")) {
      $("storm-guard-enabled").addEventListener("change", function () {
        syncOptinBoxVisibility("storm-guard-enabled", "storm-guard-body");
      });
    }
    syncOptinBoxVisibility("storm-guard-enabled", "storm-guard-body");

    if ($("escalation-enabled")) {
      $("escalation-enabled").addEventListener("change", function () {
        syncOptinBoxVisibility("escalation-enabled", "escalation-body");
      });
    }
    syncOptinBoxVisibility("escalation-enabled", "escalation-body");

    // Routing, Dedup, Message Merge, Reminder Follow-ups & Subscription Channels controls
    $("form-global-dnd").addEventListener("submit", async function (ev) {
      ev.preventDefault();
      const escChannels = Array.from(document.querySelectorAll(".global-esc-ch-chk:checked")).map(
        function (el) { return el.value; }
      );
      try {
        await apiFetch("/api/v1/settings", {
          method: "PUT",
          body: {
            dnd_enabled: $("dnd-enabled-input").checked,
            dnd_start: $("dnd-start-input").value || "23:00",
            dnd_end: $("dnd-end-input").value || "08:00",
            dedup_window_seconds: Number($("global-dedup-input").value || 0),
            dedup_mode: $("global-dedup-mode") ? $("global-dedup-mode").value : "smart",
            storm_guard_enabled: $("storm-guard-enabled") ? $("storm-guard-enabled").checked : false,
            storm_window_seconds: $("storm-window-seconds") ? Math.max(10, Number($("storm-window-seconds").value || 60)) : 60,
            storm_threshold: $("storm-threshold") ? Math.max(2, Number($("storm-threshold").value || 10)) : 10,
            escalation_enabled: $("escalation-enabled") ? $("escalation-enabled").checked : false,
            escalation_ack_timeout_seconds: $("escalation-timeout-seconds")
              ? Math.max(10, Number($("escalation-timeout-seconds").value || 180))
              : 180,
            escalation_channel_ids: escChannels,
          },
        });
        showToast("免打扰、防重复与防漏接设置已保存", "success");
        await loadRoutingAndSettings();
      } catch (err) {
        showToast("保存失败: " + err.message, "error");
      }
    });
    if ($("btn-flush-storm")) {
      $("btn-flush-storm").addEventListener("click", async function () {
        try {
          const res = await apiFetch("/api/v1/storm/flush", { method: "POST", body: {} });
          const flushed = res && (res.flushed || res.count || (Array.isArray(res.reports) && res.reports.length));
          showToast(flushed ? "攒下的合并消息已立即发出！" : "目前没有攒下的合并消息", flushed ? "success" : "info");
          await loadDashboardStats();
        } catch (err) {
          showToast("发出合并消息失败: " + err.message, "error");
        }
      });
    }
    if ($("btn-refresh-escalations")) {
      $("btn-refresh-escalations").addEventListener("click", loadEscalations);
    }
    if ($("btn-new-topic")) {
      $("btn-new-topic").addEventListener("click", function () { openTopicModal(null); });
    }
    $("btn-routing-flush-dnd").addEventListener("click", flushDndQueueNow);
    $("btn-new-profile").addEventListener("click", function () { openProfileModal(null); });
    if ($("btn-new-rule")) {
      $("btn-new-rule").addEventListener("click", function () { openRuleModal(null); });
    }
    if ($("btn-rule-preset-drop")) {
      $("btn-rule-preset-drop").addEventListener("click", function () { addQuickPresetRule("drop"); });
    }
    if ($("btn-rule-preset-critical")) {
      $("btn-rule-preset-critical").addEventListener("click", function () { addQuickPresetRule("critical"); });
    }

    // Watchdog Dual-Tab & Auto-Monitor controls
    document.querySelectorAll("#watchdog-subtabs .subview-btn").forEach(function (btn) {
      btn.addEventListener("click", function () {
        switchWatchdogTab(btn.getAttribute("data-wdtab"));
      });
    });
    if ($("btn-new-watcher")) {
      $("btn-new-watcher").addEventListener("click", function () { openWatcherModal(null); });
    }
    if ($("watcher-allow-lan-input")) {
      $("watcher-allow-lan-input").addEventListener("change", async function (ev) {
        try {
          await apiFetch("/api/v1/settings", {
            method: "PUT",
            body: { watcher_allow_lan_urls: ev.target.checked },
          });
          showToast(
            ev.target.checked ? "已允许监控家里或公司局域网里的设备地址" : "已恢复仅允许监控公网网址",
            "success"
          );
        } catch (err) {
          ev.target.checked = !ev.target.checked;
          showToast("设置失败: " + err.message, "error");
        }
      });
    }
    if ($("btn-new-watchdog")) {
      $("btn-new-watchdog").addEventListener("click", function () { openWatchdogModal(null); });
    }

    // Chat Bots Platform Picker & controls
    document.querySelectorAll("#bridge-picker-tabs [data-brtab]").forEach(function (btn) {
      btn.addEventListener("click", function () {
        switchBridgeTab(btn.getAttribute("data-brtab"));
      });
    });
    switchBridgeTab(state.activeBridgeTab);

    if ($("btn-refresh-bridges")) {
      $("btn-refresh-bridges").addEventListener("click", loadBridgesWorkspace);
    }
    if ($("chatops-enabled-input")) {
      $("chatops-enabled-input").addEventListener("change", async function (ev) {
        try {
          await apiFetch("/api/v1/bridges/chatops/config", {
            method: "PUT",
            body: { chatops_enabled: ev.target.checked },
          });
          showToast(
            ev.target.checked
              ? "已开启在聊天框发消息查电脑状态、改设置"
              : "已关闭聊天框控机指令（仍可在聊天框回复同意或拒绝）",
            "success"
          );
        } catch (err) {
          ev.target.checked = !ev.target.checked;
          showToast("保存失败: " + err.message, "error");
        }
      });
    }
    if ($("btn-wechat-qr-bind")) {
      $("btn-wechat-qr-bind").addEventListener("click", openWeChatQrBindModal);
    }
    if ($("form-bridge-wechat")) {
      $("form-bridge-wechat").addEventListener("submit", function (ev) {
        ev.preventDefault();
        saveNamedBridge(
          "wechat_clawbot",
          {
            enabled: $("br-wechat-enabled").checked,
            wake_fallback_channel_id: $("br-wechat-fallback").value || "",
            allowed_user_ids: parseIdList($("br-wechat-users").value),
          },
          "个人微信机器人"
        );
      });
    }
    if ($("br-wechat-enabled")) {
      $("br-wechat-enabled").addEventListener("change", function () {
        saveNamedBridge(
          "wechat_clawbot",
          {
            enabled: $("br-wechat-enabled").checked,
            wake_fallback_channel_id: $("br-wechat-fallback").value || "",
            allowed_user_ids: parseIdList($("br-wechat-users").value),
          },
          "个人微信机器人"
        );
      });
    }
    if ($("form-bridge-wecom")) {
      $("form-bridge-wecom").addEventListener("submit", function (ev) {
        ev.preventDefault();
        saveNamedBridge(
          "wecom_aibot",
          {
            enabled: $("br-wecom-enabled").checked,
            bot_id: $("br-wecom-bot-id").value.trim(),
            secret: $("br-wecom-secret").value.trim(),
            allowed_user_ids: parseIdList($("br-wecom-users").value),
          },
          "企业微信机器人"
        );
      });
    }
    if ($("br-wecom-enabled")) {
      $("br-wecom-enabled").addEventListener("change", function () {
        saveNamedBridge("wecom_aibot", { enabled: $("br-wecom-enabled").checked }, "企业微信机器人");
      });
    }
    if ($("form-bridge-dingtalk")) {
      $("form-bridge-dingtalk").addEventListener("submit", function (ev) {
        ev.preventDefault();
        saveNamedBridge(
          "dingtalk_stream",
          {
            enabled: $("br-dingtalk-enabled").checked,
            client_id: $("br-dingtalk-client-id").value.trim(),
            client_secret: $("br-dingtalk-client-secret").value.trim(),
            allowed_user_ids: parseIdList($("br-dingtalk-users").value),
          },
          "钉钉机器人"
        );
      });
    }
    if ($("br-dingtalk-enabled")) {
      $("br-dingtalk-enabled").addEventListener("change", function () {
        saveNamedBridge("dingtalk_stream", { enabled: $("br-dingtalk-enabled").checked }, "钉钉机器人");
      });
    }
    if ($("form-bridge-feishu")) {
      $("form-bridge-feishu").addEventListener("submit", function (ev) {
        ev.preventDefault();
        saveNamedBridge(
          "feishu_ws",
          {
            enabled: $("br-feishu-enabled").checked,
            app_id: $("br-feishu-app-id").value.trim(),
            app_secret: $("br-feishu-app-secret").value.trim(),
            allowed_user_ids: parseIdList($("br-feishu-users").value),
          },
          "飞书机器人"
        );
      });
    }
    if ($("br-feishu-enabled")) {
      $("br-feishu-enabled").addEventListener("change", function () {
        saveNamedBridge("feishu_ws", { enabled: $("br-feishu-enabled").checked }, "飞书机器人");
      });
    }
    if ($("br-onebot-mode")) {
      $("br-onebot-mode").addEventListener("change", function () {
        if ($("br-onebot-forward-row")) {
          $("br-onebot-forward-row").style.display = $("br-onebot-mode").value === "forward_ws" ? "flex" : "none";
        }
      });
    }
    if ($("btn-copy-onebot-reverse")) {
      $("btn-copy-onebot-reverse").addEventListener("click", function () {
        copyText($("br-onebot-reverse-url").value, "QQ 机器人接入地址");
      });
    }
    if ($("form-bridge-onebot")) {
      $("form-bridge-onebot").addEventListener("submit", function (ev) {
        ev.preventDefault();
        saveNamedBridge(
          "onebot_ws",
          {
            enabled: $("br-onebot-enabled").checked,
            mode: $("br-onebot-mode").value,
            ws_url: $("br-onebot-ws-url").value.trim(),
            access_token: $("br-onebot-token").value.trim(),
            allowed_user_ids: parseIdList($("br-onebot-users").value),
            allowed_group_ids: parseIdList($("br-onebot-groups").value),
          },
          "QQ 机器人"
        );
      });
    }
    if ($("br-onebot-enabled")) {
      $("br-onebot-enabled").addEventListener("change", function () {
        saveNamedBridge("onebot_ws", { enabled: $("br-onebot-enabled").checked }, "QQ 机器人");
      });
    }
    if ($("btn-wd-preset-daily")) {
      $("btn-wd-preset-daily").addEventListener("click", async function () {
        try {
          await apiFetch("/api/v1/watchdogs", {
            method: "POST",
            body: {
              name: "每日自动备份按时报到检查",
              interval_seconds: 86400,
              grace_seconds: 600,
              enabled: true,
            },
          });
          showToast("已创建每日检查任务！复制报到网址加在你的脚本末尾即可", "success");
          await loadWatchdogs();
        } catch (err) {
          showToast("创建失败: " + err.message, "error");
        }
      });
    }

    // Playground sub-tabs & controls
    document.querySelectorAll("#playground-subtabs .subview-btn").forEach(function (btn) {
      btn.addEventListener("click", function () {
        switchPlaygroundSubView(btn.getAttribute("data-pgview"));
      });
    });

    [
      "pg-title",
      "pg-content",
      "pg-level",
      "pg-format",
      "pg-url",
      "pg-profile",
      "pg-topic",
      "pg-require-ack",
      "pg-tags",
      "pg-analyze",
    ].forEach(
      function (id) {
        const el = $(id);
        if (el) {
          el.addEventListener("input", function () {
            updatePlaygroundSnippets();
            updateWebhookGuide();
            updateCompatGuide();
          });
          el.addEventListener("change", function () {
            updatePlaygroundSnippets();
            updateWebhookGuide();
            updateCompatGuide();
          });
        }
      }
    );

    // Multimodal dropzone, file picker & clipboard paste on composer
    if ($("btn-pg-pick-media") && $("pg-media-input")) {
      $("btn-pg-pick-media").addEventListener("click", function (ev) {
        ev.stopPropagation();
        $("pg-media-input").value = "";
        $("pg-media-input").click();
      });
      $("pg-media-input").addEventListener("change", function (ev) {
        addPlaygroundFiles(ev.target.files);
      });
    }
    if ($("btn-pg-clear-media")) {
      $("btn-pg-clear-media").addEventListener("click", function (ev) {
        ev.stopPropagation();
        state.pgAttachments = [];
        renderPgMediaPreviews();
        updatePlaygroundSnippets();
      });
    }
    if ($("pg-media-dropzone") && $("pg-media-input")) {
      const dz = $("pg-media-dropzone");
      dz.addEventListener("click", function () {
        $("pg-media-input").value = "";
        $("pg-media-input").click();
      });
      dz.addEventListener("dragover", function (ev) {
        ev.preventDefault();
        dz.classList.add("dragover");
      });
      dz.addEventListener("dragleave", function () {
        dz.classList.remove("dragover");
      });
      dz.addEventListener("drop", function (ev) {
        ev.preventDefault();
        dz.classList.remove("dragover");
        if (ev.dataTransfer && ev.dataTransfer.files && ev.dataTransfer.files.length) {
          addPlaygroundFiles(ev.dataTransfer.files);
        }
      });
    }
    if ($("pg-pane-compose")) {
      $("pg-pane-compose").addEventListener("paste", function (ev) {
        const cb = ev.clipboardData || window.clipboardData;
        if (!cb || !cb.items) return;
        const files = [];
        for (let i = 0; i < cb.items.length; i++) {
          const item = cb.items[i];
          if (item && item.kind === "file") {
            const f = item.getAsFile();
            if (f) files.push(f);
          }
        }
        if (files.length) {
          addPlaygroundFiles(files);
        }
      });
    }

    document.querySelectorAll("[data-pg-preset]").forEach(function (btn) {
      btn.addEventListener("click", function () {
        const kind = btn.getAttribute("data-pg-preset");
        if (kind === "info") {
          $("pg-title").value = "每日自动备份已完成";
          $("pg-level").value = "info";
          $("pg-content").value = "数据库与照片文件夹已同步完成，共备份 128 个文件，耗时 18 秒。";
          $("pg-analyze").checked = false;
        } else if (kind === "error") {
          $("pg-title").value = "订单服务连接数据库超时";
          $("pg-level").value = "error";
          $("pg-content").value = "连接 10.20.4.88:3306 超时失败，近 1 分钟已连续报错 15 次，请检查数据库是否宕机。";
          $("pg-analyze").checked = true;
        } else if (kind === "release") {
          $("pg-title").value = "网站新版本部署成功";
          $("pg-level").value = "success";
          $("pg-content").value = "v2.0 新版本已顺利上线，各项检查全部正常。";
          $("pg-analyze").checked = false;
        }
        updatePlaygroundSnippets();
      });
    });

    $("form-playground").addEventListener("submit", async function (ev) {
      ev.preventDefault();
      const btn = $("btn-pg-submit");
      btn.disabled = true;
      const origHtml = btn.innerHTML;
      btn.textContent = "正在发送...";
      try {
        const rep = await apiFetch("/api/v1/push", {
          method: "POST",
          body: collectPlaygroundPayload(),
        });
        renderDispatchReportCard(rep);
        showToast("已发送", "success");
        await loadDashboardStats();
      } catch (err) {
        showToast("发送失败: " + err.message, "error");
      } finally {
        btn.disabled = false;
        btn.innerHTML = origHtml;
      }
    });

    document.querySelectorAll("#pg-code-tabs .chip-tab, #pg-code-tabs .seg-tab").forEach(function (tab) {
      tab.addEventListener("click", function () {
        document.querySelectorAll("#pg-code-tabs .chip-tab, #pg-code-tabs .seg-tab").forEach(function (t) {
          t.classList.remove("active");
        });
        tab.classList.add("active");
        state.pgCodeTab = tab.getAttribute("data-codetab");
        updatePlaygroundSnippets();
      });
    });
    $("btn-copy-pg-code").addEventListener("click", function () {
      copyText($("pg-generated-code").textContent, "代码");
    });

    document.querySelectorAll("#webhook-provider-tabs .chip-tab, #webhook-provider-tabs .seg-tab").forEach(function (tab) {
      tab.addEventListener("click", function () {
        document.querySelectorAll("#webhook-provider-tabs .chip-tab, #webhook-provider-tabs .seg-tab").forEach(function (t) {
          t.classList.remove("active");
        });
        tab.classList.add("active");
        state.webhookProvider = tab.getAttribute("data-wh");
        updateWebhookGuide();
      });
    });
    $("btn-copy-webhook-url").addEventListener("click", function () {
      copyText($("webhook-url-display").value, "回调地址");
    });
    $("btn-sim-webhook").addEventListener("click", async function () {
      const provider = state.webhookProvider;
      const sample = SAMPLE_WEBHOOK_PAYLOADS[provider] || SAMPLE_WEBHOOK_PAYLOADS.qinglong;
      const prof = $("pg-profile").value;
      const url = "/api/v1/webhooks/" + encodeURIComponent(provider) + (prof ? "?profile=" + encodeURIComponent(prof) : "");
      try {
        await apiFetch(url, { method: "POST", headers: sample.headers || {}, body: sample.body });
        showToast("已模拟发出一封 " + provider + " 报警通知", "success");
        await loadDashboardStats();
      } catch (err) {
        showToast("模拟失败: " + err.message, "error");
      }
    });

    // Legacy Compat tabs
    document.querySelectorAll("#compat-protocol-tabs .chip-tab, #compat-protocol-tabs .seg-tab").forEach(function (tab) {
      tab.addEventListener("click", function () {
        document.querySelectorAll("#compat-protocol-tabs .chip-tab, #compat-protocol-tabs .seg-tab").forEach(function (t) {
          t.classList.remove("active");
        });
        tab.classList.add("active");
        state.compatProtocol = tab.getAttribute("data-compat");
        updateCompatGuide();
      });
    });
    $("btn-copy-compat-url").addEventListener("click", function () {
      copyText($("compat-url-display").value, "兼容替换网址");
    });
    $("btn-sim-compat").addEventListener("click", async function () {
      const spec = getCompatSpec(state.compatProtocol);
      try {
        await apiFetch(spec.simPath, { method: "POST", body: spec.simBody });
        showToast("模拟发送成功！老项目换成这个地址就能直接通", "success");
        await loadDashboardStats();
      } catch (err) {
        showToast("模拟失败: " + err.message, "error");
      }
    });

    // Real-time Media Relay Hint one-click enable in Playground Composer
    if ($("btn-pg-enable-media-relay")) {
      $("btn-pg-enable-media-relay").addEventListener("click", async function () {
        const btn = $("btn-pg-enable-media-relay");
        btn.disabled = true;
        const origText = btn.textContent;
        btn.textContent = "开启中...";
        try {
          const updated = await apiFetch("/api/v1/settings", {
            method: "PUT",
            body: {
              media_cloud_relay_enabled: true,
              media_cloud_relay_provider: "ntfy_temp",
            },
          });
          state.settings = Object.assign({}, state.settings || {}, updated || {}, {
            media_cloud_relay_enabled: true,
            media_cloud_relay_provider: "ntfy_temp",
          });
          if ($("noip-relay-enabled")) {
            $("noip-relay-enabled").checked = true;
            syncOptinBoxVisibility("noip-relay-enabled", "noip-relay-body");
          }
          if ($("noip-relay-provider")) {
            $("noip-relay-provider").value = "ntfy_temp";
            syncNoipRelayProviderBoxes();
          }
          renderPlaygroundMediaRelayHint();
          showToast(
            "已开启免公网手机看图！发给钉钉、苹果 Bark 等渠道的图片现在也能在手机流量下直接打开了",
            "success"
          );
          loadInboxesWorkspace(true);
        } catch (err) {
          showToast("开启失败: " + err.message, "error");
        } finally {
          btn.disabled = false;
          btn.textContent = origText;
        }
      });
    }

    // No-Public-IP Permanent Inboxes & Mobile 5G Image Relay (Tab 4 in Playground)
    syncOptinBoxVisibility("noip-cm-enabled", "noip-cm-body");
    syncOptinBoxVisibility("noip-relay-enabled", "noip-relay-body");
    syncNoipRelayProviderBoxes();

    if ($("btn-noip-cm-generate")) {
      $("btn-noip-cm-generate").addEventListener("click", async function () {
        const btn = $("btn-noip-cm-generate");
        btn.disabled = true;
        const origText = btn.textContent;
        btn.textContent = "生成中...";
        try {
          const res = await apiFetch("/api/v1/inboxes/cloud-mailbox/generate", {
            method: "POST",
            body: {},
          });
          if (res && (res.inbox_url || res.public_url) && $("noip-cm-url")) {
            $("noip-cm-url").value = res.inbox_url || res.public_url;
          }
          await loadInboxesWorkspace(false);
          showToast("已生成你的专属永久外网接收网址！", "success");
        } catch (err) {
          showToast("生成失败: " + err.message, "error");
        } finally {
          btn.disabled = false;
          btn.textContent = origText;
        }
      });
    }

    if ($("btn-noip-cm-copy")) {
      $("btn-noip-cm-copy").addEventListener("click", function () {
        const urlVal = $("noip-cm-url") ? $("noip-cm-url").value.trim() : "";
        if (!urlVal) {
          showToast("请先点击「一键生成我的永久外网接收网址」", "warning");
          return;
        }
        copyText(urlVal, "永久外网接收网址");
      });
    }

    if ($("noip-cm-enabled")) {
      $("noip-cm-enabled").addEventListener("change", async function () {
        syncOptinBoxVisibility("noip-cm-enabled", "noip-cm-body");
        const cmData = (state.inboxesStatus && state.inboxesStatus.cloud_mailbox) || {};
        const hasCode = Boolean(
          cmData.inbox_code || ($("noip-cm-url") && $("noip-cm-url").value.trim())
        );
        if (!hasCode) return;
        try {
          await apiFetch("/api/v1/inboxes/cloud-mailbox", {
            method: "PUT",
            body: {
              enabled: $("noip-cm-enabled").checked,
              server_url:
                ($("noip-cm-server") && $("noip-cm-server").value.trim()) ||
                "https://ntfy.sh",
              secret_pin: $("noip-cm-pin") ? $("noip-cm-pin").value.trim() : "",
              default_profile:
                ($("noip-cm-profile") && $("noip-cm-profile").value) || null,
            },
          });
          showToast(
            $("noip-cm-enabled").checked
              ? "已开启云端永久收件网址"
              : "已暂停云端永久收件网址",
            "success"
          );
          await loadInboxesWorkspace(false);
        } catch (err) {
          $("noip-cm-enabled").checked = !$("noip-cm-enabled").checked;
          syncOptinBoxVisibility("noip-cm-enabled", "noip-cm-body");
          showToast("保存失败: " + err.message, "error");
        }
      });
    }

    if ($("form-noip-cm")) {
      $("form-noip-cm").addEventListener("submit", async function (ev) {
        ev.preventDefault();
        try {
          await apiFetch("/api/v1/inboxes/cloud-mailbox", {
            method: "PUT",
            body: {
              enabled: $("noip-cm-enabled") ? $("noip-cm-enabled").checked : true,
              server_url:
                ($("noip-cm-server") && $("noip-cm-server").value.trim()) ||
                "https://ntfy.sh",
              secret_pin: $("noip-cm-pin") ? $("noip-cm-pin").value.trim() : "",
              default_profile:
                ($("noip-cm-profile") && $("noip-cm-profile").value) || null,
            },
          });
          await loadInboxesWorkspace(false);
          showToast("云端永久收件设置已保存！", "success");
        } catch (err) {
          showToast("保存失败: " + err.message, "error");
        }
      });
    }

    if ($("noip-imap-presets")) {
      $("noip-imap-presets").addEventListener("click", function (ev) {
        const btn = ev.target.closest("[data-imap-preset]");
        if (!btn) return;
        const key = btn.getAttribute("data-imap-preset");
        const preset = IMAP_PRESETS[key];
        if (!preset) return;
        if ($("noip-imap-host")) $("noip-imap-host").value = preset.host;
        if ($("noip-imap-port")) $("noip-imap-port").value = preset.port;
        $("noip-imap-presets")
          .querySelectorAll("[data-imap-preset]")
          .forEach(function (b) {
            b.classList.toggle("active", b === btn);
            b.classList.toggle("btn-primary", b === btn);
          });
        if ($("noip-imap-email")) $("noip-imap-email").focus();
        showToast(
          "已自动填入 " +
            preset.label +
            " 的服务器地址和 " +
            preset.port +
            " 端口，只需填邮箱账号和授权码即可",
          "info"
        );
      });
    }

    if ($("btn-noip-imap-test")) {
      $("btn-noip-imap-test").addEventListener("click", async function () {
        const btn = $("btn-noip-imap-test");
        const box = $("noip-imap-test-result");
        const payload = collectImapFormPayload();
        if (!payload.imap_host || !payload.email_address || !payload.email_password) {
          if (box) {
            box.style.display = "block";
            box.innerHTML =
              '<div style="color:var(--warning-text);font-weight:580;">请先点选上方邮箱类型，并填好「邮箱账号」和「邮箱授权码」再测试</div>';
          }
          showToast("请先点选邮箱并填好邮箱账号和授权码", "warning");
          return;
        }
        btn.disabled = true;
        const origText = btn.textContent;
        btn.textContent = "正在连接邮箱测试...";
        if (box) {
          box.style.display = "block";
          box.innerHTML =
            '<div style="font-size:12px;color:var(--text-tertiary);">正在连接 ' +
            escapeHtml(payload.imap_host) +
            " 检查收件箱...</div>";
        }
        try {
          const res = await apiFetch("/api/v1/inboxes/imap/test", {
            method: "POST",
            body: payload,
          });
          if (res && res.ok === false) {
            throw new Error(res.error || res.detail || "邮箱连接测试失败");
          }
          const total =
            res && res.total_messages !== undefined
              ? res.total_messages
              : res && res.message_count !== undefined
              ? res.message_count
              : res && res.total !== undefined
              ? res.total
              : 0;
          const latestSubj =
            (res &&
              (res.latest_subject ||
                res.last_subject ||
                (res.latest_email && res.latest_email.subject))) ||
            "";
          const latestFrom =
            (res &&
              (res.latest_from ||
                res.latest_sender ||
                (res.latest_email && res.latest_email.sender))) ||
            "";
          if (box) {
            box.style.display = "block";
            box.innerHTML =
              '<div style="color:var(--success-text);font-weight:580;margin-bottom:4px;">邮箱连接测试成功！</div>' +
              '<div style="font-size:12px;color:var(--text-secondary);">收件箱共有 <strong>' +
              escapeHtml(String(total)) +
              "</strong> 封邮件" +
              (latestSubj
                ? " · 最新一封标题：「" +
                  escapeHtml(latestSubj) +
                  "」" +
                  (latestFrom ? "（发件人：" + escapeHtml(latestFrom) + "）" : "")
                : "（当前收件箱暂无邮件）") +
              "</div>";
          }
          showToast("邮箱连接成功！点「保存并开启收信转发」即可生效", "success");
        } catch (err) {
          if (box) {
            box.style.display = "block";
            box.innerHTML =
              '<div style="color:var(--danger-text);font-weight:580;margin-bottom:4px;">连接测试未通过</div>' +
              '<div style="font-size:12px;color:var(--text-secondary);">' +
              escapeHtml(err.message) +
              "</div>";
          }
          showToast("邮箱测试失败: " + err.message, "error");
        } finally {
          btn.disabled = false;
          btn.textContent = origText;
        }
      });
    }

    if ($("form-noip-imap")) {
      $("form-noip-imap").addEventListener("submit", async function (ev) {
        ev.preventDefault();
        const rawPayload = collectImapFormPayload();
        const shouldEnable =
          rawPayload.enabled ||
          Boolean(
            rawPayload.imap_host &&
              rawPayload.email_address &&
              rawPayload.email_password
          );
        const payload = Object.assign({}, rawPayload, { enabled: shouldEnable });
        if (
          payload.enabled &&
          (!payload.imap_host || !payload.email_address || !payload.email_password)
        ) {
          showToast("请先点选上方邮箱类型，并填好邮箱账号和授权码", "warning");
          return;
        }
        try {
          await apiFetch("/api/v1/inboxes/imap", {
            method: "PUT",
            body: payload,
          });
          await loadInboxesWorkspace(false);
          showToast(
            payload.enabled
              ? "邮箱收信转发已保存并开启！以后收到新邮件会自动转发给你"
              : "邮箱收信设置已保存",
            "success"
          );
        } catch (err) {
          showToast("保存失败: " + err.message, "error");
        }
      });
    }

    if ($("noip-imap-enabled")) {
      $("noip-imap-enabled").addEventListener("change", async function () {
        const wantEnabled = $("noip-imap-enabled").checked;
        const payload = collectImapFormPayload(wantEnabled);
        const curImap =
          (state.inboxesStatus &&
            (state.inboxesStatus.imap || state.inboxesStatus.imap_email)) ||
          {};
        const hasCreds = Boolean(
          (payload.imap_host && payload.email_address && payload.email_password) ||
            (curImap.imap_host &&
              curImap.email_address &&
              (curImap.email_password || curImap.has_password))
        );
        if (!hasCreds) {
          if (wantEnabled) {
            showToast(
              "请先点选上方邮箱并填好邮箱账号和授权码，再点下方「保存并开启收信转发」",
              "info"
            );
          }
          return;
        }
        try {
          await apiFetch("/api/v1/inboxes/imap", {
            method: "PUT",
            body: payload,
          });
          await loadInboxesWorkspace(false);
          showToast(
            wantEnabled ? "已开启闲置邮箱自动转发" : "已暂停闲置邮箱自动转发",
            "success"
          );
        } catch (err) {
          $("noip-imap-enabled").checked = !wantEnabled;
          showToast("切换失败: " + err.message, "error");
        }
      });
    }

    if ($("noip-relay-enabled")) {
      $("noip-relay-enabled").addEventListener("change", async function () {
        const enabled = $("noip-relay-enabled").checked;
        syncOptinBoxVisibility("noip-relay-enabled", "noip-relay-body");
        if (!enabled && state.settings && state.settings.media_cloud_relay_enabled) {
          try {
            await apiFetch("/api/v1/settings", {
              method: "PUT",
              body: { media_cloud_relay_enabled: false },
            });
            state.settings.media_cloud_relay_enabled = false;
            renderPlaygroundMediaRelayHint();
            await loadInboxesWorkspace(true);
            showToast("已关闭免公网临时云图床发图", "info");
          } catch (err) {
            $("noip-relay-enabled").checked = true;
            syncOptinBoxVisibility("noip-relay-enabled", "noip-relay-body");
            showToast("保存失败: " + err.message, "error");
          }
        }
      });
    }

    if ($("noip-relay-provider")) {
      $("noip-relay-provider").addEventListener("change", syncNoipRelayProviderBoxes);
    }

    if ($("form-noip-media-relay")) {
      $("form-noip-media-relay").addEventListener("submit", async function (ev) {
        ev.preventDefault();
        const enabled = $("noip-relay-enabled")
          ? $("noip-relay-enabled").checked
          : false;
        const provider =
          ($("noip-relay-provider") && $("noip-relay-provider").value) ||
          "ntfy_temp";
        const customUrl = $("noip-relay-custom-url")
          ? $("noip-relay-custom-url").value.trim()
          : "";
        if (enabled && provider === "custom_http" && !customUrl) {
          showToast("使用自定义图床时，请先填写图床上传网址", "warning");
          return;
        }
        try {
          await apiFetch("/api/v1/settings", {
            method: "PUT",
            body: {
              media_cloud_relay_enabled: enabled,
              media_cloud_relay_provider: provider,
              media_cloud_relay_server:
                ($("noip-relay-server") && $("noip-relay-server").value.trim()) ||
                "https://ntfy.sh",
              media_cloud_relay_custom_url: customUrl,
              media_cloud_relay_token: $("noip-relay-token")
                ? $("noip-relay-token").value.trim()
                : "",
              media_cloud_relay_json_path:
                ($("noip-relay-json-path") &&
                  $("noip-relay-json-path").value.trim()) ||
                "data.url",
            },
          });
          await Promise.all([
            loadRoutingAndSettings(),
            loadInboxesWorkspace(false),
          ]);
          showToast("免公网手机看图设置已保存！", "success");
        } catch (err) {
          showToast("保存失败: " + err.message, "error");
        }
      });
    }

    // AI Agent mode cards & presets
    document.querySelectorAll("#ag-mode-cards .mode-card").forEach(function (card) {
      card.addEventListener("click", function () {
        applyAgentModeVisual(card.getAttribute("data-agcard"));
      });
    });
    document.querySelectorAll("[data-llm-preset]").forEach(function (btn) {
      btn.addEventListener("click", function () {
        const p = LLM_PRESETS[btn.getAttribute("data-llm-preset")];
        if (!p) return;
        $("ag-base-url").value = p.base_url;
        $("ag-model").value = p.model;
        if (btn.getAttribute("data-llm-preset") === "ollama") {
          $("ag-api-key").value = "";
        }
        showToast("已为你自动填好 " + p.label + " 的接口网址和模型名", "info");
      });
    });
    document.querySelectorAll("[data-cli-preset]").forEach(function (btn) {
      btn.addEventListener("click", function () {
        const k = btn.getAttribute("data-cli-preset");
        const cliTemplates = {
          claude: 'claude -p "{prompt}"',
          codex: 'codex exec --skip-git-repo-check "{prompt}"',
          dsh: 'dsh --profile headless "{prompt}"',
          dsh_npx: 'npx @deepseek-ai/dsh --profile headless "{prompt}"',
        };
        $("ag-cli-cmd").value = cliTemplates[k] || cliTemplates.claude;
        showToast("已填入命令模板", "info");
      });
    });
    $("form-agent-config").addEventListener("submit", async function (ev) {
      ev.preventDefault();
      const dirs = $("ag-log-dirs")
        .value.split(/\r?\n/)
        .map(function (s) { return s.trim(); })
        .filter(Boolean);
      try {
        await apiFetch("/api/v1/agent/config", {
          method: "PUT",
          body: {
            agent_enabled: $("ag-enabled").checked,
            agent_suggest_runbooks: $("ag-suggest-runbooks") ? $("ag-suggest-runbooks").checked : false,
            agent_mode: $("ag-mode").value,
            agent_dispatch_strategy: $("ag-strategy").value,
            agent_base_url: $("ag-base-url").value.trim(),
            agent_model: $("ag-model").value.trim(),
            agent_api_key: $("ag-api-key").value,
            agent_enable_tools: $("ag-enable-tools").checked,
            agent_push_followup: $("ag-push-followup").checked,
            agent_allowed_log_dirs: dirs,
            agent_cli_command: $("ag-cli-cmd").value.trim(),
            agent_cli_workdir: $("ag-cli-workdir").value.trim(),
            agent_cli_timeout: Number($("ag-cli-timeout").value || 60),
            agent_system_prompt: $("ag-sys-prompt").value,
          },
        });
        showToast("AI 设置已保存", "success");
        await loadAgentWorkspace();
      } catch (err) {
        showToast("保存失败: " + err.message, "error");
      }
    });
    if ($("btn-new-runbook")) {
      $("btn-new-runbook").addEventListener("click", function () { openRunbookModal(null); });
    }

    $("ag-pick-history").addEventListener("change", function (ev) {
      const opt = ev.target.selectedOptions[0];
      if (opt && opt.value) {
        $("ag-test-title").value = opt.getAttribute("data-title") || "";
        $("ag-test-content").value = opt.getAttribute("data-content") || "";
      }
    });
    $("btn-fill-sample-crash").addEventListener("click", function () {
      $("ag-pick-history").value = "";
      $("ag-test-title").value = "磁盘空间不足导致写入失败";
      $("ag-test-content").value =
        "OSError: [Errno 28] No space left on device: '/var/lib/mysql/ibdata1'\nFile 'backup_job.py', line 84, in write_snapshot";
    });
    $("btn-run-agent-analyze").addEventListener("click", async function () {
      const btn = $("btn-run-agent-analyze");
      const out = $("ag-analyze-output");
      btn.disabled = true;
      btn.textContent = "AI 正在思考分析...";
      out.style.display = "none";
      const pickedMsgId = $("ag-pick-history").value;
      const body = pickedMsgId
        ? { message_id: pickedMsgId, push_followup: $("ag-test-followup").checked }
        : {
            title: $("ag-test-title").value.trim() || "报错测试",
            content: $("ag-test-content").value,
            level: "error",
            push_followup: $("ag-test-followup").checked,
          };

      try {
        const res = await apiFetch("/api/v1/agent/analyze", { method: "POST", body: body });
        out.style.display = "block";
        if (res.success) {
          out.innerHTML =
            '<div style="padding:14px;border-radius:9px;border:1px solid var(--border-default);background:var(--bg-surface-2);">' +
            '<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px;flex-wrap:wrap;gap:6px;">' +
            '<span class="badge level-success">分析完成</span>' +
            '<span class="mono" style="font-size:11.5px;color:var(--text-tertiary);">耗时 ' +
            Math.round(res.latency_ms || 0) +
            " ms</span></div>" +
            renderSafeMarkdown(res.analysis) +
            "</div>";
          showToast("AI 分析完成", "success");
        } else {
          out.innerHTML =
            '<div class="switch-row" style="border-color:var(--warning-border);color:var(--warning-text);font-size:12.5px;">' +
            escapeHtml(res.error || "请先在左边填入大模型密钥并点保存") +
            "</div>";
        }
        await loadAgentLogs();
      } catch (err) {
        showToast("分析失败: " + err.message, "error");
      } finally {
        btn.disabled = false;
        btn.textContent = "立即让 AI 帮我分析";
      }
    });
    $("btn-refresh-agent-logs").addEventListener("click", loadAgentLogs);

    // MCP & Approvals controls
    document.querySelectorAll("#mcp-client-tabs .chip-tab, #mcp-client-tabs .seg-tab").forEach(function (tab) {
      tab.addEventListener("click", function () {
        document.querySelectorAll("#mcp-client-tabs .chip-tab, #mcp-client-tabs .seg-tab").forEach(function (t) {
          t.classList.remove("active");
        });
        tab.classList.add("active");
        state.mcpClient = tab.getAttribute("data-mcpclient");
        updateMcpPasteGuide();
        renderMcpSnippetCode();
      });
    });
    document.querySelectorAll("#mcp-transport-tabs .seg-tab").forEach(function (tab) {
      tab.addEventListener("click", function () {
        document.querySelectorAll("#mcp-transport-tabs .seg-tab").forEach(function (t) {
          t.classList.remove("active");
        });
        tab.classList.add("active");
        state.mcpTransport = tab.getAttribute("data-mcptransport");
        renderMcpSnippetCode();
      });
    });
    $("btn-copy-mcp-snippet").addEventListener("click", function () {
      copyText($("mcp-snippet-code").textContent, "接入配置");
    });
    document.querySelectorAll("#approval-status-tabs .seg-tab").forEach(function (tab) {
      tab.addEventListener("click", function () {
        document.querySelectorAll("#approval-status-tabs .seg-tab").forEach(function (t) {
          t.classList.remove("active");
        });
        tab.classList.add("active");
        state.approvalStatusFilter = tab.getAttribute("data-aprstatus");
        loadApprovals();
      });
    });
    $("btn-new-approval").addEventListener("click", openCreateApprovalModal);
    if ($("btn-new-mcp-upstream")) {
      $("btn-new-mcp-upstream").addEventListener("click", function () { openMcpUpstreamModal(null); });
    }
    if ($("btn-new-apptoken")) {
      $("btn-new-apptoken").addEventListener("click", function () { openAppTokenModal(null); });
    }

    // Remote Approval Bridge (Tailscale Permanent URL + Cloudflare Tunnel + Telegram Bot Polling)
    if ($("btn-ts-start")) {
      $("btn-ts-start").addEventListener("click", async function () {
        const btn = $("btn-ts-start");
        btn.disabled = true;
        const origText = btn.textContent;
        btn.textContent = "正在开启永久网址...";
        try {
          const res = await apiFetch("/api/v1/bridges/tailscale/start", {
            method: "POST",
            body: {},
          });
          if (res && res.status) {
            state.remoteBridge = res.status;
            state.bridgesStatus = res.status;
            if (res.tailscale) {
              state.remoteBridge.tailscale = res.tailscale;
              state.bridgesStatus.tailscale = res.tailscale;
            }
          }
          showToast("已开启永久外网网址！重启电脑网址也不会变", "success");
          await Promise.all([
            loadBridgesWorkspace(),
            loadRoutingAndSettings(),
            loadInboxesWorkspace(true),
          ]);
          renderPlaygroundMediaRelayHint();
        } catch (err) {
          showToast("开启 Tailscale 外网网址失败: " + err.message, "error");
        } finally {
          btn.disabled = false;
          btn.textContent = origText;
        }
      });
    }
    if ($("btn-ts-stop")) {
      $("btn-ts-stop").addEventListener("click", async function () {
        const btn = $("btn-ts-stop");
        btn.disabled = true;
        const origText = btn.textContent;
        btn.textContent = "正在关闭...";
        try {
          const res = await apiFetch("/api/v1/bridges/tailscale/stop", {
            method: "POST",
            body: {},
          });
          if (res && res.status) {
            state.remoteBridge = res.status;
            state.bridgesStatus = res.status;
            if (res.tailscale) {
              state.remoteBridge.tailscale = res.tailscale;
              state.bridgesStatus.tailscale = res.tailscale;
            }
          }
          showToast("已关闭 Tailscale 外网网址", "info");
          await Promise.all([
            loadBridgesWorkspace(),
            loadRoutingAndSettings(),
            loadInboxesWorkspace(true),
          ]);
          renderPlaygroundMediaRelayHint();
        } catch (err) {
          showToast("关闭 Tailscale 外网网址失败: " + err.message, "error");
        } finally {
          btn.disabled = false;
          btn.textContent = origText;
        }
      });
    }
    if ($("btn-copy-ts-url")) {
      $("btn-copy-ts-url").addEventListener("click", function () {
        copyText($("ts-url-display").value, "Tailscale 永久外网网址");
      });
    }
    if ($("btn-tunnel-start")) {
      $("btn-tunnel-start").addEventListener("click", async function () {
        const btn = $("btn-tunnel-start");
        btn.disabled = true;
        btn.textContent = "正在申请外网地址...";
        try {
          const res = await apiFetch("/api/v1/remote-bridge/tunnel/start", {
            method: "POST",
            body: { local_url: window.location.origin },
          });
          state.remoteBridge = res.status;
          state.bridgesStatus = res.status;
          renderAllBridgesUI();
          renderRemoteBridgeStatus();
          if (res.tunnel && res.tunnel.running && res.tunnel.public_url) {
            showToast("外网链接已开启！现在手机流量也能直接点审批了", "success");
          } else {
            showToast((res.tunnel && res.tunnel.error) || "未能启动隧道，请看卡片提示", "warning");
          }
          await Promise.all([loadRoutingAndSettings(), loadInboxesWorkspace(true)]);
          renderPlaygroundMediaRelayHint();
        } catch (err) {
          showToast("启动外网隧道失败: " + err.message, "error");
        } finally {
          btn.disabled = false;
          btn.textContent = "一键开启外网链接";
        }
      });
    }
    if ($("btn-tunnel-stop")) {
      $("btn-tunnel-stop").addEventListener("click", async function () {
        try {
          const res = await apiFetch("/api/v1/remote-bridge/tunnel/stop", { method: "POST", body: {} });
          state.remoteBridge = res.status;
          state.bridgesStatus = res.status;
          renderAllBridgesUI();
          renderRemoteBridgeStatus();
          showToast("临时外网链接已关闭", "info");
          await Promise.all([loadRoutingAndSettings(), loadInboxesWorkspace(true)]);
          renderPlaygroundMediaRelayHint();
        } catch (err) {
          showToast("关闭失败: " + err.message, "error");
        }
      });
    }
    if ($("btn-copy-tunnel-url")) {
      $("btn-copy-tunnel-url").addEventListener("click", function () {
        copyText($("tunnel-url-display").value, "临时外网地址");
      });
    }
    if ($("form-tg-bridge")) {
      $("form-tg-bridge").addEventListener("submit", async function (ev) {
        ev.preventDefault();
        const chatIds = parseIdList($("tgb-chat-ids").value);
        try {
          state.remoteBridge = await apiFetch("/api/v1/remote-bridge/telegram", {
            method: "PUT",
            body: {
              enabled: $("tgb-enabled").checked,
              bot_token: $("tgb-bot-token").value.trim(),
              allowed_chat_ids: chatIds,
              proxy: $("tgb-proxy").value.trim(),
            },
          });
          state.bridgesStatus = state.remoteBridge;
          renderAllBridgesUI();
          renderRemoteBridgeStatus();
          showToast("Telegram 远程审批设置已保存", "success");
          await loadDashboardStats();
        } catch (err) {
          showToast("保存失败: " + err.message, "error");
        }
      });
    }
    if ($("tgb-enabled")) {
      $("tgb-enabled").addEventListener("change", function () {
        saveNamedBridge("telegram", { enabled: $("tgb-enabled").checked }, "Telegram 机器人");
      });
    }

    // Backup Export & Import controls
    if ($("btn-export-backup")) {
      $("btn-export-backup").addEventListener("click", downloadBackupJson);
    }
    if ($("btn-trigger-import-backup") && $("input-import-backup")) {
      $("btn-trigger-import-backup").addEventListener("click", function () {
        $("input-import-backup").value = "";
        $("input-import-backup").click();
      });
      $("input-import-backup").addEventListener("change", function (ev) {
        const file = ev.target.files && ev.target.files[0];
        if (file) handleBackupFileSelected(file);
      });
    }

    // History sub-tabs & Security controls
    document.querySelectorAll("#history-subtabs [data-htab]").forEach(function (btn) {
      btn.addEventListener("click", function () {
        switchHistoryTab(btn.getAttribute("data-htab"));
      });
    });
    switchHistoryTab(state.historySubTab);

    $("btn-hist-filter").addEventListener("click", function () {
      state.historyOffset = 0;
      loadHistory();
    });
    $("btn-hist-reset").addEventListener("click", function () {
      $("hist-search").value = "";
      $("hist-level").value = "";
      $("hist-success").value = "";
      $("hist-source").value = "";
      state.historyOffset = 0;
      loadHistory();
    });
    $("btn-hist-prev").addEventListener("click", function () {
      state.historyOffset = Math.max(0, state.historyOffset - state.historyLimit);
      loadHistory();
    });
    $("btn-hist-next").addEventListener("click", function () {
      state.historyOffset += state.historyLimit;
      loadHistory();
    });

    $("btn-sec-gen-key").addEventListener("click", function () {
      const newKey = generateStrongRandomKey();
      const inp = $("sec-api-key");
      inp.type = "text";
      inp.value = newKey;
      syncPasswordEyeButton($("btn-sec-toggle-key"), inp);
      copyText(newKey, "随机生成的密码");
    });
    $("form-security-settings").addEventListener("submit", async function (ev) {
      ev.preventDefault();
      const rawKey = $("sec-api-key").value.trim();
      const pubUrl = $("sec-public-url").value.trim();
      const allowLocal = $("sec-allow-local").checked;
      try {
        await apiFetch("/api/v1/settings", {
          method: "PUT",
          body: {
            api_key: rawKey,
            public_base_url: pubUrl,
            allow_local_no_auth: allowLocal,
          },
        });
        if (rawKey && rawKey !== SECRET_MASK) setSessionApiKey(rawKey);
        else if (!rawKey) setSessionApiKey("");
        connectSSE();
        showToast("密码设置已保存", "success");
        await loadRoutingAndSettings();
      } catch (err) {
        showToast("保存失败: " + err.message, "error");
      }
    });

    // SMTP Relay controls
    document.querySelectorAll("#smtp-relay-subtabs [data-srtab]").forEach(function (btn) {
      btn.addEventListener("click", function () {
        switchSmtpRelayTab(btn.getAttribute("data-srtab"));
      });
    });
    switchSmtpRelayTab(state.smtpRelaySubTab);

    if ($("sr-tls-mode")) {
      $("sr-tls-mode").addEventListener("change", syncSmtpRelayTlsFieldsVisibility);
    }

    if ($("sr-enabled-switch")) {
      $("sr-enabled-switch").addEventListener("change", async function () {
        const sw = $("sr-enabled-switch");
        const nextEnabled = sw.checked;
        sw.disabled = true;
        try {
          const res = await apiFetch("/api/v1/smtp-relay/config", {
            method: "PUT",
            body: { enabled: nextEnabled },
          });
          state.smtpRelayStatus = res;
          renderSmtpRelayStatus();
          if (nextEnabled) {
            if (res && res.running) {
              const p = res.bound_port || (res.config && res.config.listen_port) || 2525;
              showToast("邮箱发信中继已开启（端口 " + p + "）", "success");
            } else {
              showToast(
                (res && res.last_error) || "已尝试开启，但监听未启动，请检查端口或证书设置",
                "warning"
              );
            }
          } else {
            showToast("邮箱发信中继已关闭", "info");
          }
          await loadDashboardStats();
        } catch (err) {
          sw.checked = !nextEnabled;
          showToast("切换失败: " + err.message, "error");
        } finally {
          sw.disabled = false;
        }
      });
    }

    if ($("form-sr-config")) {
      $("form-sr-config").addEventListener("submit", async function (ev) {
        ev.preventDefault();
        const saveBtn = $("btn-sr-save-config");
        if (saveBtn) saveBtn.disabled = true;
        try {
          const payload = {
            enabled: $("sr-enabled-switch") ? $("sr-enabled-switch").checked : false,
            listen_host: $("sr-listen-host").value || "127.0.0.1",
            listen_port: Math.max(
              1,
              Math.min(65535, Number($("sr-listen-port").value || 2525))
            ),
            tls_mode: $("sr-tls-mode").value || "plain",
            tls_cert_path: $("sr-tls-cert") ? $("sr-tls-cert").value.trim() : "",
            tls_key_path: $("sr-tls-key") ? $("sr-tls-key").value.trim() : "",
            require_tls_for_auth: $("sr-require-tls") ? $("sr-require-tls").checked : false,
            max_message_size_mb: Math.max(
              1,
              Math.min(50, Number($("sr-max-size").value || 10))
            ),
            public_host_hint: $("sr-public-host") ? $("sr-public-host").value.trim() : "",
          };
          const res = await apiFetch("/api/v1/smtp-relay/config", {
            method: "PUT",
            body: payload,
          });
          state.smtpRelayStatus = res;
          renderSmtpRelayStatus();
          if (res && res.last_error) {
            showToast("设置已保存，但启动提示：" + res.last_error, "warning");
          } else {
            showToast("发信中继监听设置已保存", "success");
          }
          await loadDashboardStats();
        } catch (err) {
          showToast("保存监听设置失败: " + err.message, "error");
        } finally {
          if (saveBtn) saveBtn.disabled = false;
        }
      });
    }

    if ($("btn-sr-copy-addr")) {
      $("btn-sr-copy-addr").addEventListener("click", function () {
        const conn = getSmtpRelayConnectInfo();
        copyText(conn.host + ":" + conn.port, "发信中继地址");
      });
    }

    if ($("btn-sr-goto-add-upstream")) {
      $("btn-sr-goto-add-upstream").addEventListener("click", function () {
        switchSmtpRelayTab("upstreams");
        openSmtpUpstreamModal(null);
      });
    }

    if ($("btn-sr-new-account")) {
      $("btn-sr-new-account").addEventListener("click", function () {
        openSmtpAccountModal(null);
      });
    }

    if ($("btn-sr-new-upstream")) {
      $("btn-sr-new-upstream").addEventListener("click", function () {
        openSmtpUpstreamModal(null);
      });
    }

    if ($("btn-sr-import-channels")) {
      $("btn-sr-import-channels").addEventListener("click", async function () {
        const btn = $("btn-sr-import-channels");
        btn.disabled = true;
        const orig = btn.textContent;
        btn.textContent = "正在导入...";
        try {
          const res = await apiFetch("/api/v1/smtp-relay/upstreams/import-channels", {
            method: "POST",
          });
          const imported = Number((res && res.imported) || 0);
          const skipped = Number((res && res.skipped) || 0);
          if (imported > 0) {
            showToast(
              "成功导入 " +
                imported +
                " 个发件邮箱" +
                (skipped > 0 ? "（跳过 " + skipped + " 个已存在）" : ""),
              "success"
            );
          } else if (skipped > 0) {
            showToast("已有接收方式里的邮箱都已经导入过了，没有新增", "info");
          } else {
            showToast(
              "在「接收方式」里还没找到已配置的邮箱通道，请直接点「+ 添加发件邮箱」",
              "info"
            );
          }
          await Promise.all([
            loadSmtpRelayUpstreams(),
            loadSmtpRelayAccounts(),
            loadSmtpRelayStatus(),
            loadDashboardStats(),
          ]);
        } catch (err) {
          showToast("导入失败: " + err.message, "error");
        } finally {
          btn.disabled = false;
          btn.textContent = orig;
        }
      });
    }

    if ($("sr-log-account-filter")) {
      $("sr-log-account-filter").addEventListener("change", function () {
        state.smtpRelayLogsOffset = 0;
        loadSmtpRelayLogs();
      });
    }
    if ($("sr-log-status-filter")) {
      $("sr-log-status-filter").addEventListener("change", function () {
        state.smtpRelayLogsOffset = 0;
        loadSmtpRelayLogs();
      });
    }
    if ($("btn-sr-logs-refresh")) {
      $("btn-sr-logs-refresh").addEventListener("click", function () {
        loadSmtpRelayLogs();
      });
    }
    if ($("btn-sr-logs-clear")) {
      $("btn-sr-logs-clear").addEventListener("click", async function () {
        const ok = await confirmAction({
          title: "清空发信记录",
          message: "确定清空所有发信记录吗？清空后无法恢复。",
          confirmText: "确认清空",
        });
        if (!ok) return;
        try {
          await apiFetch("/api/v1/smtp-relay/logs", { method: "DELETE" });
          state.smtpRelayLogsOffset = 0;
          showToast("发信记录已清空", "success");
          await loadSmtpRelayLogs();
        } catch (err) {
          showToast("清空失败: " + err.message, "error");
        }
      });
    }
    if ($("btn-sr-logs-prev")) {
      $("btn-sr-logs-prev").addEventListener("click", function () {
        state.smtpRelayLogsOffset = Math.max(
          0,
          state.smtpRelayLogsOffset - state.smtpRelayLogsLimit
        );
        loadSmtpRelayLogs();
      });
    }
    if ($("btn-sr-logs-next")) {
      $("btn-sr-logs-next").addEventListener("click", function () {
        state.smtpRelayLogsOffset += state.smtpRelayLogsLimit;
        loadSmtpRelayLogs();
      });
    }
  }

  document.addEventListener("DOMContentLoaded", function () {
    const urlParams = new URLSearchParams(window.location.search);
    initTheme();
    if (urlParams.get("theme") === "light" || urlParams.get("theme") === "dark") {
      applyTheme(urlParams.get("theme"));
    }
    initDesktopBridge();
    updateAuthButtonUI();
    initPasswordEyeToggles(document);
    bindGlobalEvents();
    if (urlParams.get("nosse") === "1") {
      setSSEIndicator("online", "实时同步中");
    } else {
      connectSSE();
    }
    refreshAllBootstrapData().then(function () {
      const targetView = urlParams.get("view");
      if (targetView && VIEW_META[targetView]) {
        switchView(targetView);
      }
      const openModalSpec = urlParams.get("open_spec");
      if (openModalSpec) {
        openChannelModal(openModalSpec, null);
      }
    });
  });
})();
