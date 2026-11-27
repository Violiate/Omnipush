/* OmniPush Studio Desktop Console — Beginner-Friendly UX & Progressive Disclosure */
(function () {
  "use strict";

  const STORAGE_KEY_API = "omnipush_api_key";
  const STORAGE_KEY_THEME = "omnipush_theme_v2";
  const STORAGE_KEY_HIDE_GUIDE = "omnipush_hide_onboarding";
  const SECRET_MASK = "********";

  const SVGS = {
    moon: '<svg class="ico" viewBox="0 0 24 24"><path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79Z"/></svg>',
    sun: '<svg class="ico" viewBox="0 0 24 24"><circle cx="12" cy="12" r="4"/><path d="M12 2v2m0 16v2M4.93 4.93l1.41 1.41m11.32 11.32 1.41 1.41M2 12h2m16 0h2M4.93 19.07l1.41-1.41m11.32-11.32 1.41-1.41"/></svg>',
    close: '<svg class="ico" viewBox="0 0 24 24"><path d="M18 6 6 18M6 6l12 12"/></svg>',
    plus: '<svg class="ico" viewBox="0 0 24 24"><path d="M12 5v14M5 12h14"/></svg>',
    trash: '<svg class="ico" viewBox="0 0 24 24"><path d="M3 6h18m-2 0v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6m3 0V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2"/></svg>',
    external: '<svg class="ico" style="width:12px;height:12px;" viewBox="0 0 24 24"><path d="M7 17 17 7M8 7h9v9"/></svg>',
    arrowRight: '<svg class="ico" style="width:13px;height:13px;" viewBox="0 0 24 24"><path d="M5 12h14m-6-6 6 6-6 6"/></svg>',
    chevronDown: '<svg class="ico fold-chevron" viewBox="0 0 24 24"><path d="m6 9 6 6 6-6"/></svg>',
  };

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
  };

  const MCP_PASTE_GUIDES = {
    cursor: "打开 Cursor 设置 (Settings) → 左侧点击 MCP → 点击 Add new global MCP server，把下方复制的内容粘贴进去保存即可。",
    claude_code: "在你的项目根目录新建一个名为 .mcp.json 的文件，把下方复制的内容粘贴进去保存，重启 Claude Code 即可生效。",
    codex: "Codex 使用 TOML 格式（不是 JSON）：打开用户目录下的 ~/.codex/config.toml（Windows 在 C:\\Users\\你的用户名\\.codex\\config.toml），把下方 TOML 段落粘贴到末尾保存，或者直接运行代码块第一行的 codex mcp add 命令自动写入。",
    deepseek_harness: "DeepSeek Harness (dsh) 使用 YAML 插件格式：在你的 Harness Profile 配置文件插件列表中粘贴下方 @deepseek-ai/dsh-mcp-client 配置块保存即可（工具会自动注册为 mcp__omnipush__send_notification 与 mcp__omnipush__ask_human_decision）。",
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

  const VIEW_META = {
    dashboard: {
      title: "首页与快速上手",
      subtitle: "3 步配好你的手机或电脑通知，随时查看最新收发动态",
    },
    channels: {
      title: "接收方式（发到哪）",
      subtitle: "添加或管理你的手机、微信、飞书、钉钉、邮箱等通知接收渠道",
    },
    routing: {
      title: "群发分组、免打扰与过滤规则",
      subtitle: "设置夜间睡觉静音时段、关键词屏蔽废话、危险词强制响铃，以及一键多发分组",
    },
    watchdog: {
      title: "防失联看门狗",
      subtitle: "监控定时任务、NAS 与服务器是否按时报到——万一死机、断电或没启动，主动发警报叫醒你",
    },
    playground: {
      title: "发消息与接入教程",
      subtitle: "在网页直接发通知，或一键复制代码接到你的脚本、NAS 与现成软件里",
    },
    agent: {
      title: "AI 自动帮看报错",
      subtitle: "收到程序报错通知时，自动让 AI 帮你查原因并补发人话修复建议",
    },
    mcp: {
      title: "连接编程 AI 与远程审批",
      subtitle: "让 Cursor / Claude 干完活通知你，遇到危险操作发手机链接等你点同意",
    },
    history: {
      title: "发送记录与密码设置",
      subtitle: "查看所有历史消息发送详情，管理外网远程调用的访问密码",
    },
  };

  const MCP_BUILTIN_TOOLS = [
    {
      name: "send_notification",
      badge: "发通知给你",
      desc: "AI 跑完耗时任务或遇到报错时，主动往你的手机或电脑发消息汇报结果。",
    },
    {
      name: "ask_human_decision",
      badge: "发链接请你拍板",
      desc: "AI 遇到删文件、上线等大事不敢擅自做主时，发带按钮的链接到你手机并原地暂停，等你点同意后再继续。",
    },
    {
      name: "list_push_channels",
      badge: "查看可用渠道",
      desc: "让 AI 知道你当前配了哪些接收方式（密码会自动隐藏保护）。",
    },
    {
      name: "get_recent_notifications",
      badge: "翻看近期通知",
      desc: "你可以让 AI 帮你回顾今天收到了哪些报错通知并总结规律。",
    },
    {
      name: "flush_dnd_digest",
      badge: "汇总免打扰消息",
      desc: "让 AI 帮你把免打扰期间攒下的通知立即合并发出来。",
    },
    {
      name: "trigger_agent_diagnosis",
      badge: "排查指定报错",
      desc: "让 AI 针对某条报错记录调用诊断引擎分析原因。",
    },
  ];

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
  };

  const state = {
    activeView: "dashboard",
    channelSpecs: [],
    channels: [],
    profiles: [],
    rules: [],
    watchdogs: [],
    remoteBridge: null,
    settings: {},
    agentConfig: {},
    mcpSnippets: null,
    selectedCategory: "recommended",
    channelSearch: "",
    pgSubView: "compose",
    pgCodeTab: "bark",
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
    const el = document.createElement("div");
    el.className = "toast " + kind;
    el.innerHTML =
      '<div style="line-height:1.45;">' +
      escapeHtml(message) +
      '</div><button type="button" class="btn btn-sm btn-icon btn-ghost" style="width:22px;height:22px;">' +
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
      if (navigator.clipboard && navigator.clipboard.writeText) {
        await navigator.clipboard.writeText(text);
      } else {
        const ta = document.createElement("textarea");
        ta.value = text;
        document.body.appendChild(ta);
        ta.select();
        document.execCommand("copy");
        ta.remove();
      }
      showToast((label || "内容") + "已复制", "success");
    } catch (err) {
      showToast("复制失败: " + err.message, "error");
    }
  }

  // -------------------------------------------------------------------------
  // Theme, Desktop Shell & Session Key
  // -------------------------------------------------------------------------
  function initTheme() {
    const saved = localStorage.getItem(STORAGE_KEY_THEME) || "light";
    applyTheme(saved);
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
        ? '<div class="switch-row" style="margin-bottom:14px;border-color:var(--warning-border);color:var(--warning-text);font-size:12.5px;">' +
          escapeHtml(reasonText) +
          "</div>"
        : "") +
        '<div class="form-group">' +
        '<label class="form-label" for="modal-session-key">远程访问密码</label>' +
        '<div class="input-with-btn">' +
        '<input type="password" class="input mono" id="modal-session-key" value="' +
        escapeHtml(currentKey) +
        '" placeholder="输入你在密码设置里设定的访问密码..." />' +
        '<button type="button" class="btn btn-sm" id="modal-toggle-session-key">显示</button>' +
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
    $("modal-toggle-session-key").addEventListener("click", function () {
      const inp = $("modal-session-key");
      const next = inp.type === "password" ? "text" : "password";
      inp.type = next;
      $("modal-toggle-session-key").textContent = next === "password" ? "显示" : "隐藏";
    });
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

  // -------------------------------------------------------------------------
  // Modal, Drawer & Command Palette
  // -------------------------------------------------------------------------
  function openModal(title, bodyHtml, footerHtml) {
    $("modal-title").textContent = title;
    $("modal-body").innerHTML = bodyHtml;
    $("modal-footer").innerHTML = footerHtml || "";
    $("modal-backdrop").classList.add("open");
  }

  function closeModal() {
    $("modal-backdrop").classList.remove("open");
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
      { label: "去首页与快速上手", hint: "页面", run: function () { switchView("dashboard"); } },
      { label: "管理接收方式（添加飞书 / Bark / 微信 / 邮箱）", hint: "页面", run: function () { switchView("channels"); } },
      { label: "发消息与查看接入代码（含免改代码监控命令）", hint: "页面", run: function () { switchView("playground"); } },
      { label: "设置睡觉免打扰、关键词屏蔽与紧急升级规则", hint: "页面", run: function () { switchView("routing"); } },
      { label: "管理防失联看门狗（断电/卡死主动报警）", hint: "页面", run: function () { switchView("watchdog"); } },
      { label: "设置 AI 自动帮看报错", hint: "进阶", run: function () { switchView("agent"); } },
      { label: "连接编程 AI 与免公网手机审批", hint: "进阶", run: function () { switchView("mcp"); } },
      { label: "查看发送记录、密码设置与一键备份恢复", hint: "设置", run: function () { switchView("history"); } },
      { label: "快捷操作：一键开启本机右下角弹窗", hint: "零配置体验", run: function () { quickEnableDesktopToast(); } },
      { label: "快捷操作：添加新的接收方式", hint: "动作", run: function () { switchView("channels"); openChannelModal(null, null); } },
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
      "watchdog.overdue",
      "watchdog.recovered",
      "approval.created",
      "approval.decided",
      "agent.completed",
      "agent.failed",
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
    if (evName.startsWith("agent.") && state.activeView === "agent") loadAgentLogs();
    if (evName.startsWith("message.") && state.activeView === "history") loadHistory();
  }

  function appendSSECard(evName, payload, prepend) {
    if (state.ssePaused && prepend) return;
    const box = $("sse-event-list");
    if (!box) return;
    const empty = box.querySelector(".empty-state");
    if (empty) empty.remove();

    let badgeHtml = '<span class="badge">' + escapeHtml(evName) + "</span>";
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
      badgeHtml = '<span class="badge level-warning">防刷屏拦下</span>';
      title = msg2.title || "重复消息";
      summaryHtml = "短时间内重复发了第 " + Number(rep2.dedup_count || 2) + " 次，已帮你自动静音";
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
      escapeHtml(title) +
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
        if (Number(stats.watchdogs_overdue_count || 0) > 0) {
          wdBadge.textContent = stats.watchdogs_overdue_count;
          wdBadge.style.display = "inline-block";
        } else {
          wdBadge.style.display = "none";
        }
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
        '<div class="empty-state" style="grid-column:1/-1;">你还没有添加任何接收方式。直接从下方「新手推荐」里选一个点「去配置」吧！</div>';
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
          "<div>" +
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
          "</div></div>" +
          '<label class="switch" title="开启或暂停接收">' +
          '<input type="checkbox" class="ch-toggle-enable" data-id="' +
          escapeHtml(ch.id) +
          '" ' +
          (ch.enabled ? "checked" : "") +
          " />" +
          '<span class="switch-slider"></span></label>' +
          "</div></div>" +
          '<div class="channel-actions">' +
          '<button type="button" class="btn btn-sm btn-primary ch-btn-test" data-id="' +
          escapeHtml(ch.id) +
          '">发条测试</button>' +
          '<div style="display:flex;gap:6px;">' +
          '<button type="button" class="btn btn-sm ch-btn-edit" data-id="' +
          escapeHtml(ch.id) +
          '">修改</button>' +
          '<button type="button" class="btn btn-sm btn-icon btn-danger ch-btn-del" title="删除" data-id="' +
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
        if (!window.confirm("确定要删除「" + (ch ? ch.name : id) + "」吗？")) return;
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

  function renderChannelSpecsCatalog() {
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
        '<div class="empty-state" style="grid-column:1/-1;">没找到匹配的接收方式，可以切换到「全部 (20)」查看所有平台</div>';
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
          '<h3 class="channel-name">' +
          escapeHtml(sp.display_name) +
          "</h3>" +
          (isRec ? '<span class="tag-recommend">推荐</span>' : "") +
          "</div>" +
          '<div style="font-size:12.5px;color:var(--text-secondary);line-height:1.55;margin-top:8px;">' +
          escapeHtml(guide.short || sp.description || "") +
          "</div></div>" +
          '<div class="channel-actions">' +
          '<span style="font-size:11.5px;color:var(--text-tertiary);">' +
          escapeHtml(reqHint) +
          "</span>" +
          '<button type="button" class="btn btn-sm btn-primary spec-btn-add" data-type="' +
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
        '<div class="input-with-btn">' +
        '<input type="password" class="input mono" data-cfg-key="' +
        escapeHtml(key) +
        '" data-cfg-type="password" value="' +
        escapeHtml(String(val)) +
        '" placeholder="' +
        escapeHtml(field.placeholder || "") +
        '" autocomplete="off" />' +
        '<button type="button" class="btn btn-sm pwd-reveal-btn">显示</button>' +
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
      dynBox.querySelectorAll(".pwd-reveal-btn").forEach(function (b) {
        b.addEventListener("click", function () {
          const inp = b.parentElement.querySelector("input");
          const next = inp.type === "password" ? "text" : "password";
          inp.type = next;
          b.textContent = next === "password" ? "显示" : "隐藏";
        });
      });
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
  // 3. Groups (Routing Profiles) & Sleep Do-Not-Disturb
  // -------------------------------------------------------------------------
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

      populateSecurityFormFromSettings();
      renderProfilesList();
      renderRulesList();
      syncChannelDependentSelectors();
      refreshQuickSampleUrl();
    } catch (err) {
      showToast("加载设置失败: " + err.message, "error");
    }
  }

  function renderProfilesList() {
    const box = $("profiles-list-container");
    if (!state.profiles.length) {
      box.innerHTML =
        '<div class="empty-state">目前还没有建分组（不建分组也完全不影响正常使用，默认会发给你开启的所有方式）。</div>';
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

        return (
          '<div class="channel-card">' +
          '<div class="channel-card-top">' +
          "<div>" +
          '<h3 class="channel-name"><code>' +
          escapeHtml(prof.name) +
          "</code></h3>" +
          '<div style="font-size:12px;color:var(--text-tertiary);margin-top:3px;">' +
          escapeHtml(prof.description || "无备注") +
          "</div></div>" +
          '<div style="display:flex;gap:6px;">' +
          '<button type="button" class="btn btn-sm prof-btn-edit" data-name="' +
          escapeHtml(prof.name) +
          '">修改</button>' +
          '<button type="button" class="btn btn-sm btn-icon btn-danger prof-btn-del" title="删除分组" data-name="' +
          escapeHtml(prof.name) +
          '">' +
          SVGS.trash +
          "</button></div></div>" +
          '<div style="display:grid;gap:6px;font-size:12px;margin-top:4px;">' +
          "<div><span style='color:var(--text-tertiary);'>同时发给：</span> " +
          (primaries || '<span style="color:var(--text-tertiary)">未选择</span>') +
          "</div>" +
          (failovers
            ? "<div><span style='color:var(--text-tertiary);'>万一失败自动改发：</span> " + failovers + "</div>"
            : "") +
          "</div></div>"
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
        if (!window.confirm("确定要删除分组「" + name + "」吗？")) return;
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
    const lvlSet = new Set(isEdit ? existingProf.trigger_agent_on_levels || [] : ["error", "critical"]);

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
        "<summary><span>展开更多选填项（备注说明、失败备用方式、防刷屏秒数，可略过）</span>" +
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
        '<div class="form-group">' +
        '<label class="form-label">防重复刷屏间隔（秒）</label>' +
        '<input type="number" min="0" class="input mono" id="modal-prof-dedup" value="' +
        escapeHtml(isEdit ? existingProf.dedup_window_seconds : 60) +
        '" /></div>' +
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
      box.innerHTML =
        '<div class="empty-state">还没有添加过滤或升级规则。你可以直接点右上角两个「快捷模板」一键生成常用规则！</div>';
      return;
    }

    const actionLabels = {
      drop: '<span class="badge">静默屏蔽（直接拦下不发）</span>',
      upgrade_critical: '<span class="badge level-critical">升级为紧急呼叫（穿透夜间免打扰）</span>',
      set_level: '<span class="badge level-warning">调整重要程度</span>',
      route: '<span class="badge level-info">转发到指定地方</span>',
    };

    box.innerHTML = state.rules
      .map(function (r) {
        const kwPills = (r.keywords || [])
          .map(function (k) { return "<code>" + escapeHtml(k) + "</code>"; })
          .join(" ");
        return (
          '<div class="channel-card ' +
          (r.enabled ? "" : "disabled") +
          '">' +
          '<div class="channel-card-top">' +
          "<div>" +
          '<h3 class="channel-name">' +
          '<span class="status-dot ' +
          (r.enabled ? "online" : "") +
          '"></span><span>' +
          escapeHtml(r.name) +
          "</span></h3>" +
          '<div style="margin-top:6px;display:flex;gap:6px;flex-wrap:wrap;align-items:center;font-size:12px;">' +
          '<span style="color:var(--text-tertiary);">包含关键词：</span>' +
          kwPills +
          '<span style="color:var(--text-tertiary);margin-left:4px;">→</span>' +
          (actionLabels[r.action] || escapeHtml(r.action)) +
          "</div></div>" +
          '<div style="display:flex;gap:6px;align-items:center;">' +
          '<label class="switch" title="启用或暂停"><input type="checkbox" class="rule-toggle-chk" data-id="' +
          escapeHtml(r.id) +
          '" ' +
          (r.enabled ? "checked" : "") +
          ' /><span class="switch-slider"></span></label>' +
          '<button type="button" class="btn btn-sm rule-btn-edit" data-id="' +
          escapeHtml(r.id) +
          '">修改</button>' +
          '<button type="button" class="btn btn-sm btn-icon btn-danger rule-btn-del" data-id="' +
          escapeHtml(r.id) +
          '">' +
          SVGS.trash +
          "</button></div></div></div>"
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
        if (!window.confirm("确定删除这条规则吗？")) return;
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
        '<div class="empty-state" style="grid-column:1/-1;">还没有添加看门狗任务。你可以点右上角「+ 快捷创建：每日备份检查」立刻体验！</div>';
      return;
    }

    const statusMap = {
      waiting_first_ping: '<span class="badge level-info">等待首次报到</span>',
      healthy: '<span class="badge level-success">按时报到正常</span>',
      overdue: '<span class="badge level-critical">已超时失联！</span>',
      paused: '<span class="badge">已暂停</span>',
    };

    box.innerHTML = state.watchdogs
      .map(function (wd) {
        const pingUrl = wd.ping_url || window.location.origin + "/ping/" + wd.slug;
        return (
          '<div class="channel-card ' +
          (wd.enabled ? "" : "disabled") +
          '">' +
          "<div>" +
          '<div class="channel-card-top">' +
          "<div>" +
          '<h3 class="channel-name">' +
          escapeHtml(wd.name) +
          "</h3>" +
          '<div style="margin-top:6px;display:flex;gap:6px;align-items:center;flex-wrap:wrap;">' +
          (statusMap[wd.status] || escapeHtml(wd.status)) +
          '<span class="badge">' +
          escapeHtml(formatIntervalFriendly(wd.interval_seconds)) +
          "检查一次</span></div></div>" +
          '<button type="button" class="btn btn-sm btn-icon btn-danger wd-btn-del" data-id="' +
          escapeHtml(wd.id) +
          '" title="删除">' +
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
          '<button type="button" class="btn btn-sm btn-primary wd-btn-ping" data-id="' +
          escapeHtml(wd.id) +
          '">模拟报到一次</button>' +
          '<button type="button" class="btn btn-sm wd-btn-edit" data-id="' +
          escapeHtml(wd.id) +
          '">修改周期</button></div></div>'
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
        if (!window.confirm("确定删除这个看门狗任务吗？")) return;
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
    if (selectedChannels.length) payload.channels = selectedChannels;
    if (tags.length) payload.tags = tags;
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
    const p = collectPlaygroundPayload();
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

    const statusLine = rep.suppressed_by_dedup
      ? '<span class="badge level-warning">防刷屏拦下 (重复第 ' + rep.dedup_count + " 次)</span>"
      : rep.queued_by_dnd
      ? '<span class="badge level-info">免打扰时段，已帮你暂存</span>'
      : rep.overall_success
      ? '<span class="badge level-success">发送成功</span>'
      : '<span class="badge level-error">没有发出去</span>';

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
      rowsHtml +
      aiBlock +
      "</div>";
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
    } catch (err) {
      showToast("加载 AI 设置失败: " + err.message, "error");
    }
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
          return (
            '<option value="' +
            escapeHtml(it.message_id) +
            '" data-title="' +
            escapeHtml(it.title) +
            '" data-content="' +
            escapeHtml(it.content) +
            '">' +
            escapeHtml(it.title) +
            "</option>"
          );
        })
        .join("");
  }

  function renderAgentLogsList(logs) {
    const box = $("agent-logs-list");
    if (!logs.length) {
      box.innerHTML = '<div class="empty-state">目前还没有分析记录，点上方「立即让 AI 帮我分析」即可体验。</div>';
      return;
    }
    box.innerHTML = logs
      .map(function (lg) {
        const cls =
          lg.event_type === "agent.completed"
            ? "level-success"
            : lg.event_type === "agent.failed"
            ? "level-error"
            : "level-info";
        return (
          '<div class="event-item">' +
          '<div class="event-main">' +
          '<div class="event-title-row"><span class="badge ' +
          cls +
          '">' +
          escapeHtml(lg.event_type) +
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
  // 6. Connect Coding AI (MCP) & Mobile Approvals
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
        apiFetch("/api/v1/remote-bridge/status"),
      ]);
      state.mcpSnippets = results[0];
      state.remoteBridge = results[2];
      renderMcpSnippetCode();
      renderApprovalsList(results[1] || []);
      renderRemoteBridgeStatus();
    } catch (err) {
      showToast("加载配置失败: " + err.message, "error");
    }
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
        '<div class="event-title-row"><code>' +
        escapeHtml(t.name) +
        '</code><span class="badge">' +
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
      box.innerHTML =
        '<div class="empty-state">目前没有待你确认的请求。想看看手机点按钮确认是什么样子，可以点右上角「发一条模拟审批试试」！</div>';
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
        const actionHtml = isPending
          ? '<div style="margin-top:10px;padding-top:10px;border-top:1px solid var(--border-subtle);display:flex;flex-direction:column;gap:8px;">' +
            '<input type="text" class="input apr-comment-input" data-id="' +
            escapeHtml(rec.id) +
            '" placeholder="顺手写句交代（选填，例如：同意，记得先备份一下）..." />' +
            '<div style="display:flex;gap:8px;flex-wrap:wrap;">' +
            (rec.options || ["approve", "reject"])
              .map(function (opt) {
                const lower = String(opt).toLowerCase();
                const isApprove = lower === "approve" || lower === "批准" || lower === "yes";
                const isReject = lower === "reject" || lower === "拒绝" || lower === "deny";
                const btnCls = isApprove ? "btn-success" : isReject ? "btn-danger" : "btn-primary";
                const btnLabel = isApprove ? "同意执行" : isReject ? "拒绝" : opt;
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
            "</div>";

        return (
          '<div class="channel-card">' +
          '<div class="channel-card-top">' +
          "<div>" +
          '<h3 class="channel-name">' +
          escapeHtml(rec.title) +
          "</h3>" +
          '<div class="channel-meta">' +
          "发起人 <strong>" +
          escapeHtml(rec.requester) +
          "</strong> · " +
          escapeHtml(formatTime(rec.created_at)) +
          "</div></div>" +
          '<span class="badge status-' +
          escapeHtml(rec.status) +
          '">' +
          escapeHtml(statusTextMap[rec.status] || rec.status) +
          "</span></div>" +
          (rec.description ? renderSafeMarkdown(rec.description) : "") +
          '<div style="font-size:12px;"><a href="/approve/' +
          encodeURIComponent(rec.token) +
          '" target="_blank" rel="noopener" style="display:inline-flex;align-items:center;gap:4px;color:var(--info);text-decoration:none;">' +
          "<span>点此预览你在手机上点开链接看到的卡片页面</span>" +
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
        const commentInp = box.querySelector('.apr-comment-input[data-id="' + id + '"]');
        const comment = commentInp ? commentInp.value.trim() : "";
        try {
          await apiFetch("/api/v1/approvals/" + encodeURIComponent(id) + "/decide", {
            method: "POST",
            body: { decision: decision, comment: comment || null },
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
        "点下方发送后，你的手机/电脑会收到一条带审批链接的通知；点开链接就能体验在手机上点「同意 / 拒绝」的效果。" +
        "</div>" +
        '<div class="form-group">' +
        '<label class="form-label">询问标题</label>' +
        '<input type="text" class="input" id="modal-apr-title" value="代码测试已通过，是否现在部署上线？" /></div>' +
        '<div class="form-group">' +
        '<label class="form-label">具体内容说明</label>' +
        '<textarea class="textarea" id="modal-apr-desc" rows="3">本次共更新 3 个文件，自动化测试全部通过，预计重启耗时 5 秒。</textarea></div>' +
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
      try {
        await apiFetch("/api/v1/approvals", {
          method: "POST",
          body: {
            title: $("modal-apr-title").value.trim() || "请求确认",
            description: $("modal-apr-desc").value,
            options: opts.length ? opts : ["approve", "reject"],
            requester: "模拟演练",
            expires_in_seconds: Number($("modal-apr-exp").value || 1800),
            wait: false,
          },
        });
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
    const tg = rb.telegram || {};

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
          : tun.install_hint || "在终端执行 winget install Cloudflare.cloudflared 即可免费启用一键穿透";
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
      $("tgb-run-status").textContent = tg.running
        ? "正在后台轮询监听你的手机点击（无需公网 IP）"
        : tg.last_error
        ? "提示：" + tg.last_error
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
              ? '<span class="badge level-warning">防刷屏拦下 (' + it.dedup_count + ")</span>"
              : it.queued_by_dnd
              ? '<span class="badge level-info">免打扰暂存</span>'
              : it.overall_success
              ? '<span class="badge level-success">发送成功</span>'
              : '<span class="badge level-error">没发出去</span>';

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
              escapeHtml(it.title) +
              "</strong></td>" +
              "<td><code>" +
              escapeHtml(it.source) +
              "</code>" +
              (it.profile ? ' <span class="badge">' + escapeHtml(it.profile) + "</span>" : "") +
              "</td>" +
              "<td>" +
              stBadge +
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

      const bodyHtml =
        '<div style="display:flex;gap:7px;align-items:center;flex-wrap:wrap;margin-bottom:12px;">' +
        levelBadge(item.level) +
        '<span class="badge">来源：' +
        escapeHtml(item.source) +
        "</span>" +
        '<span class="mono" style="font-size:11.5px;color:var(--text-tertiary);">' +
        escapeHtml(formatTime(item.created_at)) +
        "</span></div>" +
        '<h2 style="font-size:16px;font-weight:620;margin:0 0 12px;">' +
        escapeHtml(item.title) +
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
        '<div style="font-size:12.5px;font-weight:600;color:var(--text-secondary);margin:16px 0 8px;">各接收方式发送情况</div>' +
        resultsHtml +
        '<div style="display:flex;align-items:center;justify-content:space-between;margin:16px 0 8px;gap:8px;flex-wrap:wrap;">' +
        '<div style="font-size:12.5px;font-weight:600;color:var(--text-secondary);">消息操作与 AI 分析</div>' +
        '<div style="display:flex;gap:6px;">' +
        '<button type="button" class="btn btn-sm" id="btn-drawer-resend">重新发送这一条</button>' +
        '<button type="button" class="btn btn-sm btn-primary" id="btn-drawer-run-ai">让 AI 分析这条消息</button>' +
        "</div></div>" +
        '<div id="drawer-ai-box" class="card" style="padding:14px;background:var(--bg-surface-2);">' +
        (item.agent_analysis
          ? renderSafeMarkdown(item.agent_analysis)
          : '<div style="color:var(--text-tertiary);font-size:12px;">还没有运行过 AI 分析，需要排查原因可点右上角按钮。</div>') +
        "</div>";

      openDrawer("消息详情", bodyHtml);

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
            showToast("无法分析: " + (res.error || "请先去「AI 自动帮看报错」页面填好密钥"), "warning");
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
      if (out) {
        out.style.display = "block";
        out.innerHTML =
          '<div class="switch-row" style="border-color:var(--success-border);color:var(--success-text);font-size:12.5px;">' +
          "导入恢复成功！已同步 " +
          Number(c.channels || 0) +
          " 个接收方式、" +
          Number(c.profiles || 0) +
          " 个分组、" +
          Number(c.rules || 0) +
          " 条规则、" +
          Number(c.watchdogs || 0) +
          " 个看门狗。</div>";
      }
      showToast("配置已成功导入恢复！", "success");
      await refreshAllBootstrapData();
      if (state.activeView === "history") await loadHistory();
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
    } else if (v === "watchdog") {
      loadWatchdogs();
    } else if (v === "playground") {
      loadChannelsAndSpecs();
      loadRoutingAndSettings();
    } else if (v === "agent") {
      loadAgentWorkspace();
    } else if (v === "mcp") {
      loadMcpAndApprovals();
    } else if (v === "history") {
      loadRoutingAndSettings();
      loadHistory();
    }
  }

  async function refreshAllBootstrapData() {
    refreshQuickSampleUrl();
    await checkGatewayHealth();
    await Promise.all([loadChannelsAndSpecs(), loadRoutingAndSettings()]);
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
        switchView(btn.getAttribute("data-jump"));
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
        if ($("cmdk-backdrop") && $("cmdk-backdrop").classList.contains("open")) { closeCmdk(); return; }
        if ($("modal-backdrop").classList.contains("open")) { closeModal(); return; }
        if ($("drawer-backdrop").classList.contains("open")) { closeDrawer(); }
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
      $("sse-event-list").innerHTML = '<div class="empty-state">列表已清空，新发出的通知会继续实时显示在这里。</div>';
    });

    // Channels controls
    $("btn-open-new-channel").addEventListener("click", function () {
      openChannelModal(null, null);
    });
    document.querySelectorAll("#channel-category-tabs .seg-tab").forEach(function (tab) {
      tab.addEventListener("click", function () {
        document.querySelectorAll("#channel-category-tabs .seg-tab").forEach(function (t) {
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

    // Routing & DND controls
    $("form-global-dnd").addEventListener("submit", async function (ev) {
      ev.preventDefault();
      try {
        await apiFetch("/api/v1/settings", {
          method: "PUT",
          body: {
            dnd_enabled: $("dnd-enabled-input").checked,
            dnd_start: $("dnd-start-input").value || "23:00",
            dnd_end: $("dnd-end-input").value || "08:00",
            dedup_window_seconds: Number($("global-dedup-input").value || 0),
          },
        });
        showToast("免打扰与防刷屏设置已保存", "success");
        await loadRoutingAndSettings();
      } catch (err) {
        showToast("保存失败: " + err.message, "error");
      }
    });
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

    // Watchdog controls
    if ($("btn-new-watchdog")) {
      $("btn-new-watchdog").addEventListener("click", function () { openWatchdogModal(null); });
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

    ["pg-title", "pg-content", "pg-level", "pg-format", "pg-url", "pg-profile", "pg-tags", "pg-analyze"].forEach(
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

    document.querySelectorAll("#pg-code-tabs .seg-tab").forEach(function (tab) {
      tab.addEventListener("click", function () {
        document.querySelectorAll("#pg-code-tabs .seg-tab").forEach(function (t) {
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

    document.querySelectorAll("#webhook-provider-tabs .seg-tab").forEach(function (tab) {
      tab.addEventListener("click", function () {
        document.querySelectorAll("#webhook-provider-tabs .seg-tab").forEach(function (t) {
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
    document.querySelectorAll("#compat-protocol-tabs .seg-tab").forEach(function (tab) {
      tab.addEventListener("click", function () {
        document.querySelectorAll("#compat-protocol-tabs .seg-tab").forEach(function (t) {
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
    $("btn-toggle-ag-key").addEventListener("click", function () {
      const inp = $("ag-api-key");
      const next = inp.type === "password" ? "text" : "password";
      inp.type = next;
      $("btn-toggle-ag-key").textContent = next === "password" ? "显示" : "隐藏";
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
    document.querySelectorAll("#mcp-client-tabs .seg-tab").forEach(function (tab) {
      tab.addEventListener("click", function () {
        document.querySelectorAll("#mcp-client-tabs .seg-tab").forEach(function (t) {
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

    // Remote Approval Bridge (Cloudflare Tunnel + Telegram Bot Polling)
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
          renderRemoteBridgeStatus();
          if (res.tunnel && res.tunnel.running && res.tunnel.public_url) {
            showToast("外网链接已开启！现在手机流量也能直接点审批了", "success");
          } else {
            showToast((res.tunnel && res.tunnel.error) || "未能启动隧道，请看卡片提示", "warning");
          }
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
          renderRemoteBridgeStatus();
          showToast("临时外网链接已关闭", "info");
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
        const chatIds = $("tgb-chat-ids")
          .value.split(/[,，\s]+/)
          .map(function (s) { return s.trim(); })
          .filter(Boolean);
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
          renderRemoteBridgeStatus();
          showToast("Telegram 远程审批设置已保存", "success");
        } catch (err) {
          showToast("保存失败: " + err.message, "error");
        }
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

    // History & Security controls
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

    $("btn-sec-toggle-key").addEventListener("click", function () {
      const inp = $("sec-api-key");
      const next = inp.type === "password" ? "text" : "password";
      inp.type = next;
      $("btn-sec-toggle-key").textContent = next === "password" ? "显示" : "隐藏";
    });
    $("btn-sec-gen-key").addEventListener("click", function () {
      const newKey = generateStrongRandomKey();
      const inp = $("sec-api-key");
      inp.type = "text";
      inp.value = newKey;
      $("btn-sec-toggle-key").textContent = "隐藏";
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
  }

  document.addEventListener("DOMContentLoaded", function () {
    const urlParams = new URLSearchParams(window.location.search);
    initTheme();
    if (urlParams.get("theme") === "light" || urlParams.get("theme") === "dark") {
      applyTheme(urlParams.get("theme"));
    }
    initDesktopBridge();
    updateAuthButtonUI();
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
