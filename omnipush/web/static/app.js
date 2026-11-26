/* OmniPush Stage 4 Desktop Web Console — Zero External Dependencies */
(function () {
  "use strict";

  const STORAGE_KEY_API = "omnipush_api_key";
  const STORAGE_KEY_THEME = "omnipush_theme";
  const SECRET_MASK = "********";

  const VIEW_META = {
    dashboard: {
      title: "实时监控总览",
      subtitle: "网关核心投递指标、免打扰暂存队列与 SSE 实时事件流监控",
    },
    channels: {
      title: "推送渠道中心 (20+ 全生态插件)",
      subtitle: "从后端自描述元数据动态生成配置表单，支持保存前草稿连通性测试与主备回退绑定",
    },
    routing: {
      title: "智能路由策略与免打扰",
      subtitle: "多主多备自动故障转移、SHA-256 指纹防刷屏去重与跨午夜免打扰时段编排",
    },
    playground: {
      title: "推送实验室 & 第三方 Webhook 向导",
      subtitle: "在线调试多渠道并发投递，实时生成多语言 SDK 代码与五大生态 Webhook 接入地址",
    },
    agent: {
      title: "AI Agent 智能排障中心",
      subtitle: "内置大模型只读沙箱工具链与外部 CLI 智能体双引擎驱动，自动化定位线上故障根因",
    },
    mcp: {
      title: "双向 MCP 网关 & 远程人工审批台",
      subtitle: "连接 Claude / Cursor / Windsurf / Antigravity，支持手机端与桌面端 Human-in-the-Loop 实时批复",
    },
    history: {
      title: "推送历史审计 & 远程网关安全设置",
      subtitle: "全量投递轨迹检索、单渠道耗时审计、API Key 访问鉴权与公网审批域名管理",
    },
  };

  const MCP_BUILTIN_TOOLS = [
    {
      name: "send_notification",
      badge: "主动推送",
      desc: "发送多渠道 Markdown/HTML 通知，支持指定级别、路由策略组与按需触发 AI 诊断。",
    },
    {
      name: "ask_human_decision",
      badge: "远程审批",
      desc: "向管理员手机推送带 /approve/{token} 卡片的审批请求，异步挂起等待人类点击批准或拒绝并返回备注。",
    },
    {
      name: "list_push_channels",
      badge: "配置枚举",
      desc: "安全列出当前所有已配置的推送渠道（自动脱敏密钥）及智能路由策略组。",
    },
    {
      name: "get_recent_notifications",
      badge: "历史检索",
      desc: "按级别或关键词检索近期通知历史记录、投递状态与关联的 AI 诊断报告。",
    },
    {
      name: "flush_dnd_digest",
      badge: "队列排空",
      desc: "立即排空免打扰队列中暂存的通知，合并生成结构化摘要一次性投递。",
    },
    {
      name: "trigger_agent_diagnosis",
      badge: "根因排障",
      desc: "针对历史 message_id 或临时告警内容立即拉起双引擎 AI Agent 排障并返回诊断报告。",
    },
  ];

  const LLM_PRESETS = {
    deepseek: {
      base_url: "https://api.deepseek.com/v1",
      model: "deepseek-chat",
      label: "DeepSeek 官方 API",
    },
    openai: {
      base_url: "https://api.openai.com/v1",
      model: "gpt-4o-mini",
      label: "OpenAI 官方 API",
    },
    gemini: {
      base_url: "https://generativelanguage.googleapis.com/v1beta/openai",
      model: "gemini-2.5-flash",
      label: "Google Gemini OpenAI 兼容端点",
    },
    ollama: {
      base_url: "http://127.0.0.1:11434/v1",
      model: "qwen2.5:7b",
      label: "本地 Ollama (免 API Key)",
    },
  };

  const SAMPLE_WEBHOOK_PAYLOADS = {
    github: {
      headers: { "X-GitHub-Event": "workflow_run" },
      body: {
        repository: {
          full_name: "omnipush/core-gateway",
          html_url: "https://github.com/omnipush/core-gateway",
        },
        workflow_run: {
          name: "Production Release CI",
          conclusion: "failure",
          head_branch: "main",
          html_url: "https://github.com/omnipush/core-gateway/actions/runs/1024",
          actor: { login: "devops-bot" },
        },
      },
    },
    gitlab: {
      headers: { "X-Gitlab-Event": "Pipeline Hook" },
      body: {
        object_kind: "pipeline",
        project: {
          path_with_namespace: "infra/payment-service",
          web_url: "https://gitlab.example.com/infra/payment-service",
        },
        object_attributes: {
          id: 8842,
          ref: "release/v2.0",
          status: "failed",
          duration: 94,
        },
        user: { name: "Release Runner" },
      },
    },
    grafana: {
      headers: {},
      body: {
        status: "firing",
        title: "[FIRING:1] HighCPUUsage prod-node-03",
        alerts: [
          {
            status: "firing",
            labels: { alertname: "HighCPUUsage", severity: "critical", instance: "10.0.2.15:9100" },
            annotations: { summary: "节点 CPU 持续 5 分钟超过 95%", description: "当前负载 98.4%" },
          },
        ],
      },
    },
    "uptime-kuma": {
      headers: {},
      body: {
        msg: "Connection timeout after 10000ms",
        monitor: { name: "核心支付网关 HTTPS", url: "https://pay.example.com/health" },
        heartbeat: { status: 0, ping: null, time: new Date().toISOString() },
      },
    },
    qinglong: {
      headers: {},
      body: {
        title: "京东签到与资产汇总脚本",
        content: "✅ 今日定时任务执行完毕：成功 12 项，耗时 4.2s。",
        level: "success",
      },
    },
  };

  // Global Reactive State
  const state = {
    activeView: "dashboard",
    channelSpecs: [],
    channels: [],
    profiles: [],
    settings: {},
    agentConfig: {},
    mcpSnippets: null,
    selectedCategory: "all",
    channelSearch: "",
    pgCodeTab: "python",
    webhookProvider: "github",
    compatProtocol: "serverchan",
    mcpClient: "claude_desktop",
    mcpTransport: "stdio",
    approvalStatusFilter: "",
    historyLimit: 15,
    historyOffset: 0,
    historyTotal: 0,
    sseSource: null,
    ssePaused: false,
    sseReconnectTimer: null,
    authModalPrompted: false,
  };

  // -------------------------------------------------------------------------
  // DOM & Escaping Utilities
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
    if (!mdText) return '<p style="color:var(--text-muted)">暂无内容</p>';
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
      let line = lines[i];
      if (/^@@CODEBLOCK_\d+@@$/.test(line.trim())) {
        if (inList) {
          htmlParts.push("</ul>");
          inList = false;
        }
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
        if (!inList) {
          htmlParts.push("<ul>");
          inList = true;
        }
        htmlParts.push("<li>" + formatInlineMd(line.replace(/^\s*[-*]\s+/, "")) + "</li>");
      } else if (line.trim() === "") {
        if (inList) {
          htmlParts.push("</ul>");
          inList = false;
        }
      } else {
        if (inList) {
          htmlParts.push("</ul>");
          inList = false;
        }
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
      .replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, '<a href="$2" target="_blank" rel="noopener" style="color:var(--accent)">$1</a>');
  }

  function formatTime(isoStr) {
    if (!isoStr) return "-";
    const d = new Date(isoStr);
    if (Number.isNaN(d.getTime())) return String(isoStr);
    return d.toLocaleString("zh-CN", { hour12: false });
  }

  function levelBadge(level) {
    const lvl = String(level || "info").toLowerCase();
    return '<span class="badge level-' + escapeHtml(lvl) + '">' + escapeHtml(lvl.toUpperCase()) + "</span>";
  }

  function showToast(message, type) {
    const kind = type || "info";
    const container = $("toast-container");
    if (!container) return;
    const el = document.createElement("div");
    el.className = "toast " + kind;
    const icons = { success: "✅", error: "❌", warning: "⚠️", info: "💡" };
    el.innerHTML =
      '<div style="font-size:13px;line-height:1.45;">' +
      (icons[kind] || "💡") +
      " " +
      escapeHtml(message) +
      '</div><button type="button" class="btn btn-sm btn-ghost" style="padding:2px 6px;">✕</button>';
    el.querySelector("button").addEventListener("click", function () {
      el.remove();
    });
    container.appendChild(el);
    setTimeout(function () {
      if (el.parentNode) el.remove();
    }, 4200);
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
      showToast((label || "内容") + " 已复制到剪贴板", "success");
    } catch (err) {
      showToast("复制失败: " + err.message, "error");
    }
  }

  // -------------------------------------------------------------------------
  // Theme, Desktop Shell & Session API Key Management
  // -------------------------------------------------------------------------
  function initTheme() {
    const saved = localStorage.getItem(STORAGE_KEY_THEME) || "dark";
    applyTheme(saved);
    $("btn-theme-toggle").addEventListener("click", function () {
      const curr = document.documentElement.getAttribute("data-theme") || "dark";
      applyTheme(curr === "dark" ? "light" : "dark");
    });
  }

  function applyTheme(theme) {
    const normalized = theme === "light" ? "light" : "dark";
    document.documentElement.setAttribute("data-theme", normalized);
    localStorage.setItem(STORAGE_KEY_THEME, normalized);
    const btn = $("btn-theme-toggle");
    if (btn) btn.textContent = normalized === "dark" ? "🌙" : "☀️";
  }

  function initDesktopBridge() {
    if (window.omnipushDesktop) {
      const badge = $("electron-shell-badge");
      if (badge) {
        badge.style.display = "inline-flex";
        if (window.omnipushDesktop.versions && window.omnipushDesktop.versions.electron) {
          badge.title = "Electron v" + window.omnipushDesktop.versions.electron + " 桌面客户端壳";
        }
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
  }

  function updateAuthButtonUI() {
    const hasKey = Boolean(getSessionApiKey());
    const lbl = $("auth-session-label");
    const btn = $("btn-auth-session");
    if (lbl) lbl.textContent = hasKey ? "已挂API密钥" : "会话免密";
    if (btn) {
      btn.style.borderColor = hasKey ? "var(--accent-border)" : "";
      btn.style.color = hasKey ? "var(--accent)" : "";
    }
  }

  function openAuthSessionModal(reasonText) {
    const currentKey = getSessionApiKey();
    openModal(
      "🔑 浏览器会话 API Key 解锁",
      (reasonText
        ? '<div class="badge level-warning" style="margin-bottom:12px;padding:6px 10px;">⚠️ ' +
          escapeHtml(reasonText) +
          "</div>"
        : "") +
        '<div class="form-group">' +
        '<label class="form-label" for="modal-session-key">输入网关访问密钥 (`Authorization: Bearer` / `?api_key=`)</label>' +
        '<div class="input-with-btn">' +
        '<input type="password" class="input mono" id="modal-session-key" value="' +
        escapeHtml(currentKey) +
        '" placeholder="输入配置的 api_key..." />' +
        '<button type="button" class="btn btn-sm" id="modal-toggle-session-key">👁</button>' +
        "</div>" +
        '<span class="form-hint">密钥仅保存在当前浏览器 `localStorage` 中，所有 REST 请求与 SSE 实时流将自动携带该凭据。</span>' +
        "</div>",
      '<button type="button" class="btn btn-danger" id="btn-clear-session-key">清除本地密钥</button>' +
        '<div style="display:flex;gap:8px;">' +
        '<button type="button" class="btn" onclick="document.getElementById(\'btn-modal-close\').click()">取消</button>' +
        '<button type="button" class="btn btn-primary" id="btn-save-session-key">解锁并重连</button>' +
        "</div>"
    );

    $("modal-toggle-session-key").addEventListener("click", function () {
      const inp = $("modal-session-key");
      inp.type = inp.type === "password" ? "text" : "password";
    });
    $("btn-clear-session-key").addEventListener("click", function () {
      setSessionApiKey("");
      closeModal();
      connectSSE();
      refreshAllBootstrapData();
      showToast("已清除浏览器会话 API Key", "info");
    });
    $("btn-save-session-key").addEventListener("click", function () {
      const val = $("modal-session-key").value;
      setSessionApiKey(val);
      state.authModalPrompted = false;
      closeModal();
      connectSSE();
      refreshAllBootstrapData();
      showToast("会话密钥已应用，正在重新同步网关数据", "success");
    });
  }

  // -------------------------------------------------------------------------
  // Unified API Fetch Client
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
        openAuthSessionModal("当前网关已启用鉴权（远程访问或关闭了本机免密），请输入 API Key 解锁控制台。");
      }
      throw new Error("未授权 (HTTP 401)：缺少或无效的 API Key");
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
          : "HTTP " + resp.status;
      throw new Error(detail);
    }
    return data;
  }

  // -------------------------------------------------------------------------
  // Modal & Drawer Helpers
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

  // -------------------------------------------------------------------------
  // Navigation & Health Probe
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

  async function checkGatewayHealth() {
    try {
      const res = await fetch("/api/v1/health");
      if (!res.ok) throw new Error("HTTP " + res.status);
      const data = await res.json();
      $("gateway-status-dot").className = "status-dot online";
      $("gateway-status-text").textContent = "网关在线 v" + (data.version || "2.0");
      $("sidebar-version").textContent = "v" + (data.version || "2.0");
    } catch (_) {
      $("gateway-status-dot").className = "status-dot offline";
      $("gateway-status-text").textContent = "网关离线";
    }
  }

  // -------------------------------------------------------------------------
  // Real-time SSE Event Stream (`/api/v1/events`)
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
    if (apiKey) {
      sseUrl += "&api_key=" + encodeURIComponent(apiKey);
    }

    setSSEIndicator("reconnecting", "SSE 连接中...");
    const es = new EventSource(sseUrl);
    state.sseSource = es;

    es.onopen = function () {
      setSSEIndicator("online", "SSE 实时在线");
    };

    es.onerror = function () {
      setSSEIndicator("reconnecting", "断线重连中...");
      es.close();
      state.sseSource = null;
      state.sseReconnectTimer = setTimeout(connectSSE, 3500);
    };

    const eventTypes = [
      "message.dispatched",
      "message.deduplicated",
      "message.dnd_queued",
      "approval.created",
      "approval.decided",
      "agent.completed",
      "agent.failed",
    ];
    eventTypes.forEach(function (evName) {
      es.addEventListener(evName, function (ev) {
        try {
          const payload = JSON.parse(ev.data);
          handleLiveSSEEvent(evName, payload);
        } catch (_) {
          // ignore malformed event
        }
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

    if (evName.startsWith("approval.") && state.activeView === "mcp") {
      loadApprovals();
    }
    if (evName.startsWith("agent.") && state.activeView === "agent") {
      loadAgentLogs();
    }
    if (evName.startsWith("message.") && state.activeView === "history") {
      loadHistory();
    }
  }

  function appendSSECard(evName, payload, prepend) {
    if (state.ssePaused && prepend) return;
    const box = $("sse-event-list");
    if (!box) return;
    const empty = box.querySelector(".empty-state");
    if (empty) empty.remove();

    let badgeHtml = '<span class="badge">' + escapeHtml(evName) + "</span>";
    let title = "";
    let summary = "";
    let msgId = null;
    const ts = payload.timestamp || payload.created_at || new Date().toISOString();

    if (evName === "message.dispatched") {
      const msg = payload.message || {};
      const rep = payload.report || {};
      msgId = rep.message_id || msg.id;
      badgeHtml = levelBadge(msg.level || "info");
      title = msg.title || rep.title || "新通知投递";
      const okCount = Object.values(rep.results || {}).filter(function (r) { return r.success; }).length;
      const totalCh = Object.keys(rep.results || {}).length;
      summary =
        "来源 `" +
        (msg.source || "api") +
        "` · 渠道成功 " +
        okCount +
        "/" +
        totalCh +
        (rep.overall_success ? " ✅" : totalCh === 0 ? " (未匹配启用渠道)" : " ❌");
    } else if (evName === "message.deduplicated") {
      const msg2 = payload.message || {};
      const rep2 = payload.report || {};
      msgId = rep2.message_id || msg2.id;
      badgeHtml = '<span class="badge level-warning">防刷屏去重拦截</span>';
      title = msg2.title || "重复消息抑制";
      summary = "窗口内累计命中第 " + (rep2.dedup_count || 2) + " 次，已静默合并";
    } else if (evName === "message.dnd_queued") {
      const msg3 = payload.message || {};
      msgId = (payload.report || {}).message_id || msg3.id;
      badgeHtml = '<span class="badge level-info">🌙 免打扰暂存</span>';
      title = msg3.title || "消息已入免打扰队列";
      summary = "等待免打扰时段结束或手动汇总发送";
    } else if (evName === "approval.created") {
      const apr = payload.approval || {};
      badgeHtml = '<span class="badge status-pending">⏳ 新人工审批单</span>';
      title = apr.title || "远程人工审批请求";
      summary = "发起方: " + (apr.requester || "system") + " · 等待人工批复";
    } else if (evName === "approval.decided") {
      const apr2 = payload.approval || {};
      badgeHtml =
        '<span class="badge status-' +
        escapeHtml(apr2.status || "approved") +
        '">🛡️ 审批已决断</span>';
      title = apr2.title || "人工审批已完成";
      summary =
        "决策: " +
        (apr2.decision || apr2.status) +
        (apr2.comment ? " · 备注: " + apr2.comment : "");
    } else if (evName === "agent.completed") {
      msgId = payload.message_id;
      badgeHtml = '<span class="badge level-success">🤖 AI 排障完成</span>';
      title = "关联通知 " + (msgId || "") + " 根因诊断已生成";
      summary = String(payload.diagnosis || "").slice(0, 110) + "...";
    } else if (evName === "agent.failed") {
      msgId = payload.message_id;
      badgeHtml = '<span class="badge level-error">🤖 AI 诊断异常</span>';
      title = "AI 排障执行失败";
      summary = payload.error || "未知错误";
    }

    const row = document.createElement("div");
    row.className = "event-item";
    if (msgId) {
      row.style.cursor = "pointer";
      row.title = "点击查看该推送详情 (" + msgId + ")";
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
      "</span>" +
      "</div>" +
      '<div class="event-summary">' +
      escapeHtml(summary) +
      "</div>" +
      "</div>" +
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
  // 1. Dashboard Workbench
  // -------------------------------------------------------------------------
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

      renderLevelBars(stats.by_level || {}, stats.total_pushes || 0);
    } catch (_) {
      // handled by apiFetch
    }
  }

  function renderLevelBars(byLevel, total) {
    const container = $("dashboard-level-bars");
    if (!container) return;
    const levels = [
      { key: "info", color: "var(--accent)", label: "INFO 普通信息" },
      { key: "success", color: "var(--success)", label: "SUCCESS 执行成功" },
      { key: "warning", color: "var(--warning)", label: "WARNING 风险预警" },
      { key: "error", color: "var(--danger)", label: "ERROR 异常报错" },
      { key: "critical", color: "var(--critical)", label: "CRITICAL 紧急穿透" },
      { key: "debug", color: "var(--text-muted)", label: "DEBUG 调试日志" },
    ];
    container.innerHTML = levels
      .map(function (lv) {
        const cnt = Number(byLevel[lv.key] || 0);
        const pct = total > 0 ? Math.min(100, Math.round((cnt / total) * 100)) : 0;
        return (
          '<div style="display:grid;grid-template-columns:145px 1fr 56px;align-items:center;gap:10px;font-size:12.5px;">' +
          '<span style="color:var(--text-secondary);font-weight:600;">' +
          lv.label +
          "</span>" +
          '<div style="height:8px;border-radius:999px;background:var(--bg-surface-elevated);overflow:hidden;">' +
          '<div style="height:100%;width:' +
          pct +
          "%;background:" +
          lv.color +
          ';border-radius:999px;transition:width 0.3s;"></div>' +
          "</div>" +
          '<span class="mono" style="text-align:right;color:var(--text-muted);">' +
          cnt +
          "</span>" +
          "</div>"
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
            message: {
              id: item.message_id,
              title: item.title,
              level: item.level,
              source: item.source,
            },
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
    } catch (_) {
      // ignore initial hydration error
    }
  }

  async function flushDndQueueNow() {
    try {
      const res = await apiFetch("/api/v1/dnd/flush", { method: "POST", body: {} });
      if (res.flushed) {
        showToast("已合并发送免打扰队列摘要 (" + res.title + ")", "success");
      } else {
        showToast("当前免打扰暂存队列为空，无需发送", "info");
      }
      await loadDashboardStats();
    } catch (err) {
      showToast("汇总发送免打扰队列失败: " + err.message, "error");
    }
  }

  // -------------------------------------------------------------------------
  // 2. Channels Center (20+ Self-Describing Specs + CRUD + Draft Test)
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
      showToast("加载渠道配置失败: " + err.message, "error");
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
        '<div class="empty-state" style="grid-column:1/-1;">尚未配置任何推送渠道实例，请点击右上角「新建推送渠道」或从下方 20 种插件库中选择添加。</div>';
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
          escapeHtml(ch.name) +
          "</h3>" +
          '<div class="channel-meta">' +
          '<span class="badge level-info">' +
          escapeHtml(typeTitle) +
          "</span>" +
          '<code style="font-size:11px;">' +
          escapeHtml(ch.id) +
          "</code>" +
          "</div></div>" +
          '<label class="switch" title="启用/停用该渠道">' +
          '<input type="checkbox" class="ch-toggle-enable" data-id="' +
          escapeHtml(ch.id) +
          '" ' +
          (ch.enabled ? "checked" : "") +
          " />" +
          '<span class="switch-slider"></span></label>' +
          "</div>" +
          '<div class="channel-meta" style="margin-top:10px;">' +
          '<span class="badge">重试 ' +
          Number(ch.max_retries || 0) +
          " 次</span>" +
          (ch.fallback_channel_id
            ? '<span class="badge level-warning">备选回退 → ' +
              escapeHtml(fbChannel ? fbChannel.name : ch.fallback_channel_id) +
              "</span>"
            : '<span class="badge">无主备回退</span>') +
          "</div></div>" +
          '<div class="channel-actions">' +
          '<button type="button" class="btn btn-sm btn-primary ch-btn-test" data-id="' +
          escapeHtml(ch.id) +
          '">⚡ 一键测试</button>' +
          '<div style="display:flex;gap:6px;">' +
          '<button type="button" class="btn btn-sm ch-btn-edit" data-id="' +
          escapeHtml(ch.id) +
          '">✏️ 编辑</button>' +
          '<button type="button" class="btn btn-sm btn-danger ch-btn-del" data-id="' +
          escapeHtml(ch.id) +
          '">🗑️</button>' +
          "</div></div></div>"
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
          showToast("渠道状态已" + (chk.checked ? "启用" : "停用"), "success");
          await loadChannelsAndSpecs();
          await loadDashboardStats();
        } catch (err) {
          chk.checked = !chk.checked;
          showToast("更新失败: " + err.message, "error");
        }
      });
    });

    grid.querySelectorAll(".ch-btn-test").forEach(function (btn) {
      btn.addEventListener("click", async function () {
        const id = btn.getAttribute("data-id");
        btn.disabled = true;
        const orig = btn.textContent;
        btn.textContent = "测试中...";
        try {
          const res = await apiFetch(
            "/api/v1/channels/" + encodeURIComponent(id) + "/test",
            { method: "POST", body: {} }
          );
          if (res.success) {
            showToast(
              "连通性测试成功！耗时 " + Math.round(res.latency_ms || 0) + " ms",
              "success"
            );
          } else {
            showToast("测试未通过: " + (res.error || "未知响应"), "error");
          }
        } catch (err) {
          showToast("测试调用失败: " + err.message, "error");
        } finally {
          btn.disabled = false;
          btn.textContent = orig;
        }
      });
    });

    grid.querySelectorAll(".ch-btn-edit").forEach(function (btn) {
      btn.addEventListener("click", function () {
        const id = btn.getAttribute("data-id");
        const ch = state.channels.find(function (c) {
          return c.id === id;
        });
        if (ch) openChannelModal(ch.channel_type, ch);
      });
    });

    grid.querySelectorAll(".ch-btn-del").forEach(function (btn) {
      btn.addEventListener("click", async function () {
        const id = btn.getAttribute("data-id");
        const ch = state.channels.find(function (c) {
          return c.id === id;
        });
        if (!window.confirm("确定要删除渠道「" + (ch ? ch.name : id) + "」吗？")) return;
        try {
          await apiFetch("/api/v1/channels/" + encodeURIComponent(id), {
            method: "DELETE",
          });
          showToast("已删除渠道实例 " + id, "success");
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

    const filtered = state.channelSpecs.filter(function (sp) {
      if (cat !== "all" && sp.category !== cat) return false;
      if (!kw) return true;
      const hay = [
        sp.channel_type,
        sp.display_name,
        sp.description,
        (sp.aliases || []).join(" "),
      ]
        .join(" ")
        .toLowerCase();
      return hay.includes(kw);
    });

    if (!filtered.length) {
      grid.innerHTML =
        '<div class="empty-state" style="grid-column:1/-1;">没有匹配筛选条件的渠道插件</div>';
      return;
    }

    const catLabels = {
      domestic: "🇨🇳 国内生态",
      international: "🌍 国际/自建",
      system: "🖥️ 系统/自定义",
    };

    grid.innerHTML = filtered
      .map(function (sp) {
        return (
          '<div class="channel-card">' +
          "<div>" +
          '<div class="channel-card-top">' +
          '<h3 class="channel-name">' +
          escapeHtml(sp.display_name) +
          "</h3>" +
          '<span class="badge">' +
          escapeHtml(catLabels[sp.category] || sp.category) +
          "</span></div>" +
          '<div class="channel-meta" style="margin:6px 0 8px;">' +
          "<code>" +
          escapeHtml(sp.channel_type) +
          "</code>" +
          (sp.supports_markdown ? '<span class="badge level-info">Markdown</span>' : "") +
          (sp.supports_rich_card ? '<span class="badge level-success">富文本卡片</span>' : "") +
          "</div>" +
          '<div style="font-size:12.5px;color:var(--text-secondary);line-height:1.5;">' +
          escapeHtml(sp.description || "") +
          "</div></div>" +
          '<div class="channel-actions">' +
          '<span style="font-size:11.5px;color:var(--text-muted);">字段数: ' +
          (sp.config_fields || []).length +
          "</span>" +
          '<button type="button" class="btn btn-sm btn-primary spec-btn-add" data-type="' +
          escapeHtml(sp.channel_type) +
          '">➕ 配置此渠道</button>' +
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

  function buildDynamicSpecFieldsHtml(spec, configValues) {
    if (!spec || !spec.config_fields || !spec.config_fields.length) {
      return '<div class="empty-state">该渠道无需额外协议参数</div>';
    }

    return spec.config_fields
      .map(function (field) {
        const key = field.key;
        const hasExisting = configValues && configValues[key] !== undefined && configValues[key] !== null;
        const val = hasExisting
          ? configValues[key]
          : field.default !== null && field.default !== undefined
          ? field.default
          : "";
        const reqStar = field.required ? '<span class="req-star">*</span>' : "";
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
            "</strong> <code>" +
            escapeHtml(key) +
            "</code>" +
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
              return (
                '<option value="' +
                escapeHtml(ov) +
                '" ' +
                selected +
                ">" +
                escapeHtml(o.label || ov) +
                "</option>"
              );
            })
            .join("");
          return (
            '<div class="form-group">' +
            '<label class="form-label"><span>' +
            escapeHtml(field.label) +
            reqStar +
            "</span><code>" +
            escapeHtml(key) +
            "</code></label>" +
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
          const strVal =
            typeof val === "object" && val !== null
              ? JSON.stringify(val, null, 2)
              : String(val);
          return (
            '<div class="form-group full">' +
            '<label class="form-label"><span>' +
            escapeHtml(field.label) +
            reqStar +
            "</span><code>" +
            escapeHtml(key) +
            "</code></label>" +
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
            reqStar +
            "</span><code>" +
            escapeHtml(key) +
            "</code></label>" +
            '<div class="input-with-btn">' +
            '<input type="password" class="input mono" data-cfg-key="' +
            escapeHtml(key) +
            '" data-cfg-type="password" value="' +
            escapeHtml(String(val)) +
            '" placeholder="' +
            escapeHtml(field.placeholder || "") +
            '" autocomplete="off" />' +
            '<button type="button" class="btn btn-sm pwd-reveal-btn">👁</button>' +
            "</div>" +
            (String(val) === SECRET_MASK
              ? '<span class="form-hint" style="color:var(--success);">🔒 已安全存储脱敏密钥；若不修改此项直接保存或测试草稿，将自动沿用原密钥。</span>'
              : hint) +
            "</div>"
          );
        }

        if (field.field_type === "number") {
          return (
            '<div class="form-group">' +
            '<label class="form-label"><span>' +
            escapeHtml(field.label) +
            reqStar +
            "</span><code>" +
            escapeHtml(key) +
            "</code></label>" +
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

        // Default: text
        return (
          '<div class="form-group">' +
          '<label class="form-label"><span>' +
          escapeHtml(field.label) +
          reqStar +
          "</span><code>" +
          escapeHtml(key) +
          "</code></label>" +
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
      })
      .join("");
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
      showToast("渠道规格尚未加载完成，请稍后重试", "warning");
      return;
    }
    const isEdit = Boolean(existingCh);
    const activeType = initialType || state.channelSpecs[0].channel_type;
    const spec = findSpec(activeType) || state.channelSpecs[0];

    const typeOptions = state.channelSpecs
      .map(function (s) {
        return (
          '<option value="' +
          escapeHtml(s.channel_type) +
          '" ' +
          (s.channel_type === spec.channel_type ? "selected" : "") +
          ">" +
          escapeHtml(s.display_name + " (" + s.channel_type + ")") +
          "</option>"
        );
      })
      .join("");

    const fallbackOptions =
      '<option value="">-- 不设置单渠道备选回退 --</option>' +
      state.channels
        .filter(function (c) {
          return !isEdit || c.id !== existingCh.id;
        })
        .map(function (c) {
          const sel =
            isEdit && existingCh.fallback_channel_id === c.id ? "selected" : "";
          return (
            '<option value="' +
            escapeHtml(c.id) +
            '" ' +
            sel +
            ">" +
            escapeHtml(c.name + " [" + c.channel_type + "]") +
            "</option>"
          );
        })
        .join("");

    const bodyHtml =
      '<div class="form-grid">' +
      '<div class="form-group">' +
      '<label class="form-label">渠道插件类型 (`channel_type`)</label>' +
      '<select class="select" id="modal-ch-type" ' +
      (isEdit ? "disabled" : "") +
      ">" +
      typeOptions +
      "</select></div>" +
      '<div class="form-group">' +
      '<label class="form-label">实例显示名称 (`name`)</label>' +
      '<input type="text" class="input" id="modal-ch-name" value="' +
      escapeHtml(isEdit ? existingCh.name : spec.display_name) +
      '" required /></div>' +
      '<div class="form-group">' +
      '<label class="form-label">失败最大重试次数 (`max_retries`)</label>' +
      '<input type="number" min="0" max="10" class="input" id="modal-ch-retries" value="' +
      escapeHtml(isEdit ? existingCh.max_retries : 2) +
      '" /></div>' +
      '<div class="form-group">' +
      '<label class="form-label">失败自动回退渠道 (`fallback_channel_id`)</label>' +
      '<select class="select" id="modal-ch-fallback">' +
      fallbackOptions +
      "</select></div>" +
      "</div>" +
      '<div class="form-group" style="margin-bottom:14px;">' +
      '<div class="switch-row">' +
      "<span>启用该推送渠道实例 (`enabled`)</span>" +
      '<label class="switch"><input type="checkbox" id="modal-ch-enabled" ' +
      (!isEdit || existingCh.enabled ? "checked" : "") +
      ' /><span class="switch-slider"></span></label>' +
      "</div></div>" +
      '<div style="border-top:1px solid var(--border-subtle);padding-top:14px;">' +
      '<div style="font-size:13px;font-weight:700;margin-bottom:10px;color:var(--accent);">⚙️ 渠道协议专属参数</div>' +
      '<div class="form-grid" id="modal-ch-dynamic-fields">' +
      buildDynamicSpecFieldsHtml(spec, isEdit ? existingCh.config : null) +
      "</div></div>" +
      '<div id="modal-draft-test-banner" style="display:none;margin-top:10px;"></div>';

    const footerHtml =
      '<button type="button" class="btn" id="btn-modal-test-draft">⚡ 测试草稿连通性</button>' +
      '<div style="display:flex;gap:8px;">' +
      '<button type="button" class="btn" id="btn-modal-cancel-ch">取消</button>' +
      '<button type="button" class="btn btn-primary" id="btn-modal-save-ch">💾 ' +
      (isEdit ? "保存修改" : "创建渠道") +
      "</button></div>";

    openModal(
      isEdit ? "✏️ 编辑推送渠道 — " + existingCh.name : "➕ 新建推送渠道实例",
      bodyHtml,
      footerHtml
    );

    const dynBox = $("modal-ch-dynamic-fields");
    function bindPasswordToggles() {
      dynBox.querySelectorAll(".pwd-reveal-btn").forEach(function (b) {
        b.addEventListener("click", function () {
          const inp = b.parentElement.querySelector("input");
          inp.type = inp.type === "password" ? "text" : "password";
        });
      });
    }
    bindPasswordToggles();

    $("modal-ch-type").addEventListener("change", function (ev) {
      const nextSpec = findSpec(ev.target.value);
      if (nextSpec) {
        $("modal-ch-name").value = nextSpec.display_name;
        dynBox.innerHTML = buildDynamicSpecFieldsHtml(nextSpec, null);
        bindPasswordToggles();
      }
    });

    $("btn-modal-cancel-ch").addEventListener("click", closeModal);

    $("btn-modal-test-draft").addEventListener("click", async function () {
      const btn = $("btn-modal-test-draft");
      const banner = $("modal-draft-test-banner");
      btn.disabled = true;
      btn.textContent = "⏳ 正在测试连通性...";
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
            '<div class="switch-row" style="border-color:var(--success);color:var(--success);">' +
            "✅ 草稿连通性验证成功！HTTP 状态: " +
            (res.status_code || 200) +
            " · 耗时 " +
            Math.round(res.latency_ms || 0) +
            " ms</div>";
        } else {
          banner.innerHTML =
            '<div class="switch-row" style="border-color:var(--danger);color:var(--danger);">' +
            "❌ 连通性测试失败: " +
            escapeHtml(res.error || "未知错误") +
            "</div>";
        }
      } catch (err) {
        banner.style.display = "block";
        banner.innerHTML =
          '<div class="switch-row" style="border-color:var(--danger);color:var(--danger);">❌ 请求异常: ' +
          escapeHtml(err.message) +
          "</div>";
      } finally {
        btn.disabled = false;
        btn.textContent = "⚡ 测试草稿连通性";
      }
    });

    $("btn-modal-save-ch").addEventListener("click", async function () {
      const payload = {
        channel_type: $("modal-ch-type").value,
        name: $("modal-ch-name").value.trim(),
        enabled: $("modal-ch-enabled").checked,
        max_retries: Number($("modal-ch-retries").value || 0),
        fallback_channel_id: $("modal-ch-fallback").value || null,
        config: collectModalChannelConfig(dynBox),
      };
      try {
        if (isEdit) {
          await apiFetch("/api/v1/channels/" + encodeURIComponent(existingCh.id), {
            method: "PUT",
            body: payload,
          });
          showToast("渠道配置已更新", "success");
        } else {
          await apiFetch("/api/v1/channels", {
            method: "POST",
            body: payload,
          });
          showToast("新推送渠道已创建", "success");
        }
        closeModal();
        await loadChannelsAndSpecs();
        await loadDashboardStats();
      } catch (err) {
        showToast("保存渠道失败: " + err.message, "error");
      }
    });
  }

  // -------------------------------------------------------------------------
  // 3. Routing Profiles & Global DND Workbench
  // -------------------------------------------------------------------------
  async function loadRoutingAndSettings() {
    try {
      const results = await Promise.all([
        apiFetch("/api/v1/settings"),
        apiFetch("/api/v1/profiles"),
        state.channels.length ? Promise.resolve(state.channels) : apiFetch("/api/v1/channels"),
      ]);
      state.settings = results[0] || {};
      state.profiles = results[1] || [];
      state.channels = results[2] || [];

      $("dnd-enabled-input").checked = Boolean(state.settings.dnd_enabled);
      $("dnd-start-input").value = state.settings.dnd_start || "23:00";
      $("dnd-end-input").value = state.settings.dnd_end || "08:00";
      $("global-dedup-input").value = Number(state.settings.dedup_window_seconds || 0);

      populateSecurityFormFromSettings();
      renderProfilesList();
      syncChannelDependentSelectors();
    } catch (err) {
      showToast("加载路由与设置失败: " + err.message, "error");
    }
  }

  function renderProfilesList() {
    const box = $("profiles-list-container");
    if (!state.profiles.length) {
      box.innerHTML =
        '<div class="empty-state">尚未创建智能路由策略组，点击右上角「新建路由组」编排主备渠道与告警分级策略。</div>';
      return;
    }

    const chMap = {};
    state.channels.forEach(function (c) {
      chMap[c.id] = c.name;
    });

    box.innerHTML = state.profiles
      .map(function (prof) {
        const primaries = (prof.channel_ids || [])
          .map(function (id) {
            return '<span class="badge level-info">' + escapeHtml(chMap[id] || id) + "</span>";
          })
          .join(" ");
        const failovers = (prof.failover_channel_ids || [])
          .map(function (id) {
            return '<span class="badge level-warning">' + escapeHtml(chMap[id] || id) + "</span>";
          })
          .join(" ");
        const aiLevels = (prof.trigger_agent_on_levels || [])
          .map(function (lv) {
            return levelBadge(lv);
          })
          .join(" ");

        return (
          '<div class="channel-card">' +
          '<div class="channel-card-top">' +
          "<div>" +
          '<h3 class="channel-name">🧭 <code>' +
          escapeHtml(prof.name) +
          "</code></h3>" +
          '<div style="font-size:12.5px;color:var(--text-secondary);">' +
          escapeHtml(prof.description || "无备注说明") +
          "</div></div>" +
          '<div style="display:flex;gap:6px;">' +
          '<button type="button" class="btn btn-sm prof-btn-edit" data-name="' +
          escapeHtml(prof.name) +
          '">✏️ 编辑</button>' +
          '<button type="button" class="btn btn-sm btn-danger prof-btn-del" data-name="' +
          escapeHtml(prof.name) +
          '">🗑️</button>' +
          "</div></div>" +
          '<div style="display:grid;gap:6px;font-size:12.5px;margin-top:6px;">' +
          "<div><strong>主投递渠道:</strong> " +
          (primaries || '<span style="color:var(--text-muted)">未绑定</span>') +
          "</div>" +
          "<div><strong>Failover 备选:</strong> " +
          (failovers || '<span style="color:var(--text-muted)">无</span>') +
          "</div>" +
          '<div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;">' +
          '<span class="badge">去重窗口: ' +
          Number(prof.dedup_window_seconds || 0) +
          "s</span>" +
          '<span class="badge">' +
          (prof.respect_dnd ? "🌙 遵守免打扰" : "⚡ 忽略免打扰") +
          "</span>" +
          "<span>AI 触发等级: " +
          (aiLevels || "不自动触发") +
          "</span></div></div></div>"
        );
      })
      .join("");

    box.querySelectorAll(".prof-btn-edit").forEach(function (b) {
      b.addEventListener("click", function () {
        const prof = state.profiles.find(function (p) {
          return p.name === b.getAttribute("data-name");
        });
        if (prof) openProfileModal(prof);
      });
    });

    box.querySelectorAll(".prof-btn-del").forEach(function (b) {
      b.addEventListener("click", async function () {
        const name = b.getAttribute("data-name");
        if (!window.confirm("确定要删除路由策略组 `" + name + "` 吗？")) return;
        try {
          await apiFetch("/api/v1/profiles/" + encodeURIComponent(name), {
            method: "DELETE",
          });
          showToast("已删除路由组 " + name, "success");
          await loadRoutingAndSettings();
          await loadDashboardStats();
        } catch (err) {
          showToast("删除路由组失败: " + err.message, "error");
        }
      });
    });
  }

  function openProfileModal(existingProf) {
    const isEdit = Boolean(existingProf);
    const primSet = new Set(isEdit ? existingProf.channel_ids || [] : []);
    const failSet = new Set(isEdit ? existingProf.failover_channel_ids || [] : []);
    const lvlSet = new Set(
      isEdit ? existingProf.trigger_agent_on_levels || [] : ["error", "critical"]
    );

    function renderChPills(cls, selectedSet) {
      if (!state.channels.length) {
        return '<span style="color:var(--text-muted);font-size:12px;">请先在「推送渠道中心」添加渠道实例</span>';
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

    const allLevels = ["debug", "info", "success", "warning", "error", "critical"];
    const lvlPills = allLevels
      .map(function (lv) {
        return (
          '<label class="pill-check"><input type="checkbox" class="prof-lvl-chk" value="' +
          lv +
          '" ' +
          (lvlSet.has(lv) ? "checked" : "") +
          " /><span>" +
          lv.toUpperCase() +
          "</span></label>"
        );
      })
      .join("");

    openModal(
      isEdit ? "✏️ 编辑路由策略组 — " + existingProf.name : "➕ 新建智能路由策略组",
      '<div class="form-grid">' +
        '<div class="form-group">' +
        '<label class="form-label">路由组标识名 (`name`)</label>' +
        '<input type="text" class="input mono" id="modal-prof-name" value="' +
        escapeHtml(isEdit ? existingProf.name : "") +
        '" placeholder="ops-critical" ' +
        (isEdit ? "disabled" : "") +
        " required /></div>" +
        '<div class="form-group">' +
        '<label class="form-label">去重时间窗口 (秒, `dedup_window_seconds`)</label>' +
        '<input type="number" min="0" class="input" id="modal-prof-dedup" value="' +
        escapeHtml(isEdit ? existingProf.dedup_window_seconds : 60) +
        '" /></div></div>' +
        '<div class="form-group">' +
        '<label class="form-label">场景描述 (`description`)</label>' +
        '<input type="text" class="input" id="modal-prof-desc" value="' +
        escapeHtml(isEdit ? existingProf.description : "") +
        '" placeholder="例如：核心生产故障并发推送飞书+Bark，失败自动回退邮件" /></div>' +
        '<div class="form-group">' +
        '<label class="form-label">绑定主投递渠道 (`channel_ids`, 多选并发)</label>' +
        '<div class="pill-selector">' +
        renderChPills("prof-prim-chk", primSet) +
        "</div></div>" +
        '<div class="form-group">' +
        '<label class="form-label">绑定 Failover 备选渠道 (`failover_channel_ids`, 主链路异常时自动激活)</label>' +
        '<div class="pill-selector">' +
        renderChPills("prof-fail-chk", failSet) +
        "</div></div>" +
        '<div class="form-group">' +
        '<label class="form-label">自动拉起 AI Agent 排障的告警等级 (`trigger_agent_on_levels`)</label>' +
        '<div class="pill-selector">' +
        lvlPills +
        "</div></div>" +
        '<div class="form-group">' +
        '<div class="switch-row"><span>遵守全局免打扰时段 (`respect_dnd`)</span>' +
        '<label class="switch"><input type="checkbox" id="modal-prof-dnd" ' +
        (!isEdit || existingProf.respect_dnd ? "checked" : "") +
        ' /><span class="switch-slider"></span></label></div></div>',
      '<button type="button" class="btn" id="btn-prof-cancel">取消</button>' +
        '<button type="button" class="btn btn-primary" id="btn-prof-save">💾 保存路由策略组</button>'
    );

    $("btn-prof-cancel").addEventListener("click", closeModal);
    $("btn-prof-save").addEventListener("click", async function () {
      const name = $("modal-prof-name").value.trim();
      if (!name) {
        showToast("请输入路由策略组名称", "warning");
        return;
      }
      const primIds = Array.from(document.querySelectorAll(".prof-prim-chk:checked")).map(
        function (el) { return el.value; }
      );
      const failIds = Array.from(document.querySelectorAll(".prof-fail-chk:checked")).map(
        function (el) { return el.value; }
      );
      const trigLvls = Array.from(document.querySelectorAll(".prof-lvl-chk:checked")).map(
        function (el) { return el.value; }
      );

      const payload = {
        name: name,
        description: $("modal-prof-desc").value.trim(),
        channel_ids: primIds,
        failover_channel_ids: failIds,
        dedup_window_seconds: Number($("modal-prof-dedup").value || 0),
        respect_dnd: $("modal-prof-dnd").checked,
        trigger_agent_on_levels: trigLvls,
      };

      try {
        if (isEdit) {
          await apiFetch("/api/v1/profiles/" + encodeURIComponent(name), {
            method: "PUT",
            body: payload,
          });
          showToast("路由策略组已更新", "success");
        } else {
          await apiFetch("/api/v1/profiles", {
            method: "POST",
            body: payload,
          });
          showToast("路由策略组已创建", "success");
        }
        closeModal();
        await loadRoutingAndSettings();
        await loadDashboardStats();
      } catch (err) {
        showToast("保存失败: " + err.message, "error");
      }
    });
  }

  // -------------------------------------------------------------------------
  // 4. Playground & Inbound Webhooks Workbench
  // -------------------------------------------------------------------------
  function syncChannelDependentSelectors() {
    const profSelect = $("pg-profile");
    if (profSelect) {
      const prev = profSelect.value;
      profSelect.innerHTML =
        '<option value="">-- 默认（使用所选或全部已启用渠道）--</option>' +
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
        Array.from(pillsBox.querySelectorAll("input:checked")).map(function (i) {
          return i.value;
        })
      );
      if (!state.channels.length) {
        pillsBox.innerHTML =
          '<span style="font-size:12px;color:var(--text-muted);">暂无已配置渠道（可前往「推送渠道中心」添加，如桌面通知 Desktop Toast 或飞书/Bark）</span>';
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
              (c.enabled ? "" : " (已停用)") +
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
    ).map(function (el) {
      return el.value;
    });
    const tagsRaw = $("pg-tags").value.trim();
    const tags = tagsRaw
      ? tagsRaw
          .split(",")
          .map(function (s) { return s.trim(); })
          .filter(Boolean)
      : [];

    const payload = {
      title: $("pg-title").value.trim() || "OmniPush 测试通知",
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

  function updatePlaygroundSnippets() {
    const codeEl = $("pg-generated-code");
    if (!codeEl) return;
    const p = collectPlaygroundPayload();
    const origin = window.location.origin;
    const apiKey = getSessionApiKey();
    const hasConfiguredKey = Boolean(state.settings && state.settings.api_key);
    const bodyToken = apiKey || (hasConfiguredKey ? "你的API密钥" : "");
    const payloadWithToken = bodyToken ? Object.assign({ token: bodyToken }, p) : p;

    if (state.pgCodeTab === "python") {
      const pyContent = JSON.stringify(p.content);
      const pyTitle = JSON.stringify(p.title);
      codeEl.textContent =
        "# 方式一：原 push.py 100% 零改动单函数调用（支持全部 20 种渠道）\n" +
        "from push import send_push\n\n" +
        "send_push(\n" +
        "    message=" + pyContent + ",\n" +
        "    title=" + pyTitle + ",\n" +
        '    level="' + p.level + '",\n' +
        "    desktop_toast_enabled=True,  # 或传入 feishu_token / bark_token / ntfy_topic\n" +
        ")\n\n" +
        "# 方式二：调用本地/远程 OmniPush 网关 REST API（免写 Auth Header，直接在 JSON 传 token 即可）\n" +
        "import httpx\n\n" +
        'resp = httpx.post(\n    "' + origin + '/api/v1/push",\n' +
        "    json=" + JSON.stringify(payloadWithToken, null, 4) + "\n)\n" +
        "print(resp.json())";
      return;
    }

    if (state.pgCodeTab === "curl") {
      const bodyStr = JSON.stringify(payloadWithToken, null, 2).replace(/'/g, "'\\''");
      const hintLine = bodyToken
        ? ""
        : '# 若开启了远程网关密码，直接在下方 JSON 里加一行 "token": "你的密钥" 即可（免写 Header）\n';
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

    // Bark-style GET URL
    const qs = new URLSearchParams();
    if (p.level !== "info") qs.set("level", p.level);
    if (p.format !== "markdown") qs.set("format", p.format);
    if (p.profile) qs.set("profile", p.profile);
    if (p.channels && p.channels.length) qs.set("channels", p.channels.join(","));
    if (p.url) qs.set("url", p.url);
    if (p.analyze) qs.set("analyze", "true");
    if (bodyToken) qs.set("token", bodyToken);
    const queryStr = qs.toString() ? "?" + qs.toString() : "";
    const barkUrl =
      origin +
      "/push/" +
      encodeURIComponent(p.title) +
      "/" +
      encodeURIComponent(p.content) +
      queryStr;

    codeEl.textContent =
      "# 浏览器地址栏、监控探针或任意 Shell 一行 GET 即推：\n" +
      barkUrl +
      "\n\n# 使用 curl 调用：\n" +
      'curl -G "' +
      barkUrl +
      '"';
  }

  function updateWebhookGuide() {
    const provider = state.webhookProvider;
    const origin = window.location.origin;
    const prof = $("pg-profile") ? $("pg-profile").value : "";
    const apiKey = getSessionApiKey();

    const qs = new URLSearchParams();
    if (prof) qs.set("profile", prof);
    if (apiKey) qs.set("api_key", apiKey);
    const fullUrl =
      origin + "/api/v1/webhooks/" + provider + (qs.toString() ? "?" + qs.toString() : "");

    if ($("webhook-url-display")) {
      $("webhook-url-display").value = fullUrl;
    }

    const guides = {
      github:
        "# GitHub Repository -> Settings -> Webhooks -> Add webhook\n" +
        "# Content type: application/json\n" +
        "# 支持自动识别 push / workflow_run (Actions 失败标红) / pull_request / issues / release\n" +
        "Payload URL: " + fullUrl,
      gitlab:
        "# GitLab Project -> Settings -> Webhooks\n" +
        "# 支持 Pipeline Hook (失败自动升级 ERROR)、Push Hook、Merge Request Hook\n" +
        "URL: " + fullUrl,
      grafana:
        "# Grafana Alerting / Prometheus Alertmanager -> Contact points -> Webhook\n" +
        "# 自动解析 firing / resolved 状态与 severity=critical 紧急告警穿透\n" +
        "HTTP POST URL: " + fullUrl,
      "uptime-kuma":
        "# Uptime Kuma -> 设置 -> 通知 -> 通知类型选择 Webhook (application/json)\n" +
        "# 站点 DOWN 自动触发 CRITICAL 穿透告警，恢复 UP 自动发送绿色恢复通知\n" +
        "Post URL: " + fullUrl,
      qinglong:
        "# 青龙面板 (QingLong) -> 系统设置 -> 通知设置 -> 自定义 Webhook\n" +
        '# 请求方式 POST，Content-Type: application/json，Body 模板: {"title":"{{title}}","content":"{{content}}"}\n' +
        "Webhook URL: " + fullUrl,
    };

    const sample = SAMPLE_WEBHOOK_PAYLOADS[provider] || SAMPLE_WEBHOOK_PAYLOADS.qinglong;
    $("webhook-guide-code").textContent =
      guides[provider] +
      "\n\n# 示例入站 JSON 负载预览：\n" +
      JSON.stringify(sample.body, null, 2);
  }

  function getCompatSpec(proto) {
    const baseUrl =
      (state.settings && state.settings.public_base_url
        ? String(state.settings.public_base_url).replace(/\/+$/, "")
        : "") || window.location.origin;
    const rawKey =
      getSessionApiKey() ||
      (state.settings && state.settings.api_key ? "你的API密钥" : "local");
    const prof = $("pg-profile") ? $("pg-profile").value : "";
    const tokenExpr = prof ? rawKey + "@" + prof : rawKey;
    const tipSuffix =
      "\n\n# 💡 定向分流小技巧：把密钥写成 `密钥@路由组名` 或 `密钥@渠道名`（本机免密可直接写 `@feishu` 或 `local@ops`），\n" +
      "#    就算老软件没有选渠道的输入框，也能精准指定走哪条路线！";

    const specs = {
      serverchan: {
        copyUrl: baseUrl + "/" + tokenExpr + ".send",
        simPath: "/" + encodeURIComponent(tokenExpr) + ".send",
        simBody: { title: "方糖兼容接管测试", desp: "老项目无需改代码，换个域名直接推全渠道！", tags: "compat|serverchan" },
        guide:
          "# 【方糖 Server酱 Turbo / 经典版 / Server酱³ (SC³) 无缝替换】\n" +
          "# 原官方地址: https://sctapi.ftqq.com/SCTxxx.send  或  https://xxx.push.ft07.com/send/sctpxxx.send\n" +
          "# 替换为本软件: " + baseUrl + "/" + tokenExpr + ".send  （也支持 " + baseUrl + "/send/" + tokenExpr + ".send）\n" +
          "# 原样伪装返回: {\"code\": 0, \"message\": \"success\", \"data\": {\"errno\": 0, ...}}\n\n" +
          'curl -X POST "' + baseUrl + "/" + tokenExpr + '.send" \\\n' +
          '  -d "title=NAS备份完成&desp=今日快照已同步完成"' +
          tipSuffix,
      },
      pushplus: {
        copyUrl: baseUrl + "/send",
        simPath: "/send",
        simBody: { token: tokenExpr, title: "PushPlus 兼容接管测试", content: "<b>HTML/Markdown</b> 自动识别转发成功！", template: "html" },
        guide:
          "# 【PushPlus (推送加) 无缝替换】\n" +
          "# 原官方地址: http://www.pushplus.plus/send\n" +
          "# 替换为本软件: " + baseUrl + "/send  （或 " + baseUrl + "/compat/pushplus/send）\n" +
          "# 老软件里的 token 框填: " + tokenExpr + " （本机免密时保留原假 token 也能直接通；传 topic 若同名路由组存在会自动匹配）\n" +
          "# 原样伪装返回: {\"code\": 200, \"msg\": \"请求成功\", \"data\": \"msg_xxx\"}\n\n" +
          'curl -X POST "' + baseUrl + '/send" -H "Content-Type: application/json" \\\n' +
          "  -d '" + JSON.stringify({ token: tokenExpr, title: "签到脚本跑完啦", content: "全部账号签到成功", template: "markdown" }) + "'" +
          tipSuffix,
      },
      bark: {
        copyUrl: baseUrl + "/bark/" + tokenExpr,
        simPath: "/bark/push",
        simBody: { device_key: tokenExpr, title: "Bark 自建服务端兼容测试", body: "支持 V1 路径与 V2 JSON 及 critical 级别映射！", level: "timeSensitive" },
        guide:
          "# 【Bark 自建服务器地址无缝替换（支持 V1 URL 路径 & V2 /push JSON）】\n" +
          "# 1) 若老软件让你填「Bark 服务器地址」+「Bark Key」分开填：\n" +
          "#    服务器地址填: " + baseUrl + "/bark   （或直接填根地址 " + baseUrl + "）\n" +
          "#    Bark Key 填: " + tokenExpr + "\n" +
          "# 2) 若老软件让你填包含 Key 的前缀链接：\n" +
          "#    直接填: " + baseUrl + "/bark/" + tokenExpr + "\n" +
          "# 自动把 Bark 的 critical 转为最高紧急穿透级别、group 自动匹配同名路由组！\n" +
          "# 原样伪装返回: {\"code\": 200, \"message\": \"success\", \"timestamp\": ...}\n\n" +
          'curl "' + baseUrl + "/bark/" + tokenExpr + '/编译已完成/所有单元测试通过?level=timeSensitive"' +
          tipSuffix,
      },
      dingtalk: {
        copyUrl: baseUrl + "/robot/send?access_token=" + tokenExpr,
        simPath: "/robot/send?access_token=" + encodeURIComponent(tokenExpr),
        simBody: { msgtype: "markdown", markdown: { title: "钉钉伪装接管测试", text: "### 告警恢复\n- 节点负载已回落正常范围" } },
        guide:
          "# 【钉钉群机器人 Webhook 无缝替换（适合群晖 / 1Panel / 宝塔 / 各类监控）】\n" +
          "# 原官方地址: https://oapi.dingtalk.com/robot/send?access_token=xxx\n" +
          "# 替换为本软件: " + baseUrl + "/robot/send?access_token=" + tokenExpr + "\n" +
          "# 自动解析 text / markdown / actionCard / link，无需加签即可转发到你配置的全部渠道（如 Bark/飞书/TG）！\n" +
          "# 原样伪装返回: {\"errcode\": 0, \"errmsg\": \"ok\"}" +
          tipSuffix,
      },
      wecom: {
        copyUrl: baseUrl + "/cgi-bin/webhook/send?key=" + tokenExpr,
        simPath: "/cgi-bin/webhook/send?key=" + encodeURIComponent(tokenExpr),
        simBody: { msgtype: "markdown", markdown: { content: "# 企微伪装接管测试\n> 磁盘空间巡检正常" } },
        guide:
          "# 【企业微信群机器人 Webhook 无缝替换】\n" +
          "# 原官方地址: https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=xxx\n" +
          "# 替换为本软件: " + baseUrl + "/cgi-bin/webhook/send?key=" + tokenExpr + "\n" +
          "# 自动解析 text / markdown / news 图文卡片！\n" +
          "# 原样伪装返回: {\"errcode\": 0, \"errmsg\": \"ok\"}" +
          tipSuffix,
      },
      feishu: {
        copyUrl: baseUrl + "/open-apis/bot/v2/hook/" + tokenExpr,
        simPath: "/open-apis/bot/v2/hook/" + encodeURIComponent(tokenExpr),
        simBody: { msg_type: "text", content: { text: "飞书机器人 Webhook 伪装接管测试成功！" } },
        guide:
          "# 【飞书群机器人 Webhook 无缝替换】\n" +
          "# 原官方地址: https://open.feishu.cn/open-apis/bot/v2/hook/xxx\n" +
          "# 替换为本软件: " + baseUrl + "/open-apis/bot/v2/hook/" + tokenExpr + "\n" +
          "# 自动提炼 text / post 富文本 / interactive 交互卡片的标题与正文！\n" +
          "# 原样伪装返回: {\"code\": 0, \"msg\": \"success\", \"StatusCode\": 0, \"StatusMessage\": \"success\"}" +
          tipSuffix,
      },
      telegram: {
        copyUrl: baseUrl + "/bot" + tokenExpr + "/sendMessage",
        simPath: "/bot" + encodeURIComponent(tokenExpr) + "/sendMessage",
        simBody: { chat_id: 10001, text: "Telegram Bot API 反代接管测试成功（国内免翻墙直转国内渠道）！" },
        guide:
          "# 【Telegram Bot API 反代模式无缝接管（免代理把国外软件 TG 通知转回国内）】\n" +
          "# 原官方地址: https://api.telegram.org/bot<TOKEN>/sendMessage\n" +
          "# 1) 若软件支持填「自定义 Telegram API 反代域名 / Host」: 直接填 " + baseUrl + "\n" +
          "#    Bot Token 填: " + tokenExpr + " （也支持填 123456:" + tokenExpr + " 格式，chat_id 随便填数字或填路由组名）\n" +
          "# 2) 若软件直接调完整接口网址: 填 " + baseUrl + "/bot" + tokenExpr + "/sendMessage\n" +
          "# 原样伪装返回: {\"ok\": true, \"result\": {\"message_id\": 1, ...}}" +
          tipSuffix,
      },
      gotify: {
        copyUrl: baseUrl + "/message?token=" + tokenExpr,
        simPath: "/message?token=" + encodeURIComponent(tokenExpr),
        simBody: { title: "Gotify 伪装接管测试", message: "priority>=8 自动升级为最高紧急级别！", priority: 6 },
        guide:
          "# 【Gotify 服务端无缝替换】\n" +
          "# Gotify Server URL 填: " + baseUrl + "\n" +
          "# App Token 填: " + tokenExpr + " （同时兼容 ?token= 与 Header X-Gotify-Key）\n" +
          "# 自动将 priority >= 8 映射为 CRITICAL 紧急穿透告警，priority >= 5 映射为 WARNING！\n" +
          "# 原样伪装返回: {\"id\": 1, \"appid\": 1, \"title\": ..., \"message\": ..., \"priority\": ...}" +
          tipSuffix,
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
      ? '<span class="badge level-warning">🛡️ 命中防刷屏去重 (第 ' + rep.dedup_count + " 次)</span>"
      : rep.queued_by_dnd
      ? '<span class="badge level-info">🌙 已进入免打扰暂存队列</span>'
      : rep.overall_success
      ? '<span class="badge level-success">✅ 并发投递成功</span>'
      : '<span class="badge level-error">⚠️ 未投递或渠道报错</span>';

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
              "<strong><code>" +
              escapeHtml(r.channel_id) +
              "</code> (" +
              escapeHtml(r.channel_type) +
              ")</strong>" +
              (r.used_fallback ? '<span class="badge level-warning">Failover 备选生效</span>' : "") +
              "</div>" +
              (r.error
                ? '<div class="event-summary" style="color:var(--danger);">错误: ' +
                  escapeHtml(r.error) +
                  "</div>"
                : "") +
              "</div>" +
              '<div class="event-time mono">' +
              Math.round(r.latency_ms || 0) +
              " ms · 尝试 " +
              (r.attempts || 1) +
              " 次</div></div>"
            );
          })
          .join("")
      : '<div class="form-hint" style="margin-top:8px;">未匹配到已启用的推送渠道（请先在「推送渠道中心」启用至少一个渠道，例如桌面通知 Desktop Toast）。</div>';

    const aiBlock = rep.agent_analysis
      ? '<div style="margin-top:10px;padding:12px;border-radius:10px;background:var(--bg-surface-elevated);border:1px solid var(--accent-border);">' +
        '<div style="font-weight:700;color:var(--accent);margin-bottom:6px;">🤖 内联 AI 诊断报告</div>' +
        renderSafeMarkdown(rep.agent_analysis) +
        "</div>"
      : "";

    box.innerHTML =
      '<div style="padding:14px;border-radius:12px;border:1px solid var(--border-strong);background:var(--bg-surface-elevated);">' +
      '<div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;">' +
      "<div><strong>投递回执:</strong> <code>" +
      escapeHtml(rep.message_id) +
      "</code></div>" +
      statusLine +
      "</div>" +
      rowsHtml +
      aiBlock +
      "</div>";
  }

  // -------------------------------------------------------------------------
  // 5. AI Agent Configuration & Diagnostic Arena
  // -------------------------------------------------------------------------
  async function loadAgentWorkspace() {
    try {
      const results = await Promise.all([
        apiFetch("/api/v1/agent/config"),
        apiFetch("/api/v1/agent-logs?limit=40"),
        apiFetch("/api/v1/history?limit=15"),
      ]);
      const cfg = results[0] || {};
      state.agentConfig = cfg;

      $("ag-enabled").checked = Boolean(cfg.agent_enabled);
      $("ag-mode").value = cfg.agent_mode || "auto";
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
      showToast("加载 AI Agent 配置失败: " + err.message, "error");
    }
  }

  async function loadAgentLogs() {
    try {
      const logs = await apiFetch("/api/v1/agent-logs?limit=40");
      renderAgentLogsList(logs || []);
    } catch (_) {
      // ignore
    }
  }

  function populateAgentHistoryPicker(items) {
    const sel = $("ag-pick-history");
    if (!sel) return;
    sel.innerHTML =
      '<option value="">-- 手动输入模拟故障内容 --</option>' +
      items
        .map(function (it) {
          return (
            '<option value="' +
            escapeHtml(it.message_id) +
            '" data-title="' +
            escapeHtml(it.title) +
            '" data-content="' +
            escapeHtml(it.content) +
            '">[' +
            escapeHtml(String(it.level).toUpperCase()) +
            "] " +
            escapeHtml(it.title) +
            " (" +
            escapeHtml(it.message_id) +
            ")</option>"
          );
        })
        .join("");
  }

  function renderAgentLogsList(logs) {
    const box = $("agent-logs-list");
    if (!logs.length) {
      box.innerHTML =
        '<div class="empty-state">暂无 Agent 诊断审计记录，点击上方「立即拉起 Agent 诊断」开始演练。</div>';
      return;
    }
    box.innerHTML = logs
      .map(function (lg) {
        const cls =
          lg.event_type === "agent.completed"
            ? "level-success"
            : lg.event_type === "agent.failed"
            ? "level-error"
            : lg.event_type === "tool.call"
            ? "level-warning"
            : "level-info";
        const detailStr =
          lg.detail && Object.keys(lg.detail).length
            ? JSON.stringify(lg.detail)
            : "";
        return (
          '<div class="event-item">' +
          '<div class="event-main">' +
          '<div class="event-title-row">' +
          '<span class="badge ' +
          cls +
          '">' +
          escapeHtml(lg.event_type) +
          "</span>" +
          (lg.message_id ? "<code>" + escapeHtml(lg.message_id) + "</code>" : "") +
          "</div>" +
          '<div class="event-summary">' +
          escapeHtml(lg.summary) +
          "</div>" +
          (detailStr
            ? '<div class="mono" style="font-size:11.5px;color:var(--text-muted);margin-top:4px;word-break:break-all;">' +
              escapeHtml(detailStr.slice(0, 260)) +
              "</div>"
            : "") +
          "</div>" +
          '<div class="event-time">' +
          escapeHtml(formatTime(lg.created_at)) +
          "</div></div>"
        );
      })
      .join("");
  }

  // -------------------------------------------------------------------------
  // 6. Bidirectional MCP & Human Approvals Workbench
  // -------------------------------------------------------------------------
  async function loadMcpAndApprovals() {
    renderMcpToolsCards();
    try {
      const results = await Promise.all([
        apiFetch("/api/v1/mcp/config-snippets"),
        apiFetch(
          "/api/v1/approvals" +
            (state.approvalStatusFilter
              ? "?status=" + encodeURIComponent(state.approvalStatusFilter)
              : "")
        ),
      ]);
      state.mcpSnippets = results[0];
      renderMcpSnippetCode();
      renderApprovalsList(results[1] || []);
    } catch (err) {
      showToast("加载 MCP 与审批数据失败: " + err.message, "error");
    }
  }

  async function loadApprovals() {
    try {
      const list = await apiFetch(
        "/api/v1/approvals" +
          (state.approvalStatusFilter
            ? "?status=" + encodeURIComponent(state.approvalStatusFilter)
            : "")
      );
      renderApprovalsList(list || []);
    } catch (_) {
      // ignore
    }
  }

  function renderMcpToolsCards() {
    const box = $("mcp-tools-cards");
    if (!box || box.children.length > 0) return;
    box.innerHTML = MCP_BUILTIN_TOOLS.map(function (t) {
      return (
        '<div class="event-item" style="padding:9px 12px;">' +
        '<div class="event-main">' +
        '<div class="event-title-row"><code style="font-weight:700;color:var(--accent);">' +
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
    const clientData =
      (state.mcpSnippets.clients || {})[state.mcpClient] || {};

    if (state.mcpClient === "claude_desktop") {
      if (state.mcpTransport === "stdio") {
        pre.textContent = clientData.json || state.mcpSnippets.stdio.json;
      } else {
        pre.textContent =
          "// Claude Desktop 推荐使用 stdio 本地直连；远程网关 Streamable HTTP 配置如下：\n" +
          state.mcpSnippets.http.json;
      }
      return;
    }

    if (state.mcpTransport === "stdio") {
      pre.textContent = clientData.stdio_json || state.mcpSnippets.stdio.json;
    } else {
      pre.textContent =
        clientData.http_json ||
        clientData.sse_json ||
        state.mcpSnippets.http.json;
    }
  }

  function renderApprovalsList(records) {
    const box = $("approvals-list-container");
    if (!records.length) {
      box.innerHTML =
        '<div class="empty-state">当前筛选条件下暂无远程人工审批单，可点击右上角「发起模拟审批请求」体验完整闭环。</div>';
      return;
    }

    const statusTextMap = {
      pending: "⏳ 待批复",
      approved: "✅ 已批准",
      rejected: "❌ 已拒绝",
      expired: "⌛ 已超时过期",
    };

    box.innerHTML = records
      .map(function (rec) {
        const isPending = rec.status === "pending";
        const actionHtml = isPending
          ? '<div style="margin-top:10px;padding-top:10px;border-top:1px solid var(--border-subtle);display:flex;flex-direction:column;gap:8px;">' +
            '<input type="text" class="input apr-comment-input" data-id="' +
            escapeHtml(rec.id) +
            '" placeholder="输入审批备注 (如：核验无误准予上线 / 风险过高驳回)..." />' +
            '<div style="display:flex;gap:8px;flex-wrap:wrap;">' +
            (rec.options || ["approve", "reject"])
              .map(function (opt) {
                const lower = String(opt).toLowerCase();
                const btnCls =
                  lower === "approve" || lower === "批准" || lower === "yes"
                    ? "btn-success"
                    : lower === "reject" || lower === "拒绝" || lower === "deny"
                    ? "btn-danger"
                    : "btn-primary";
                return (
                  '<button type="button" class="btn btn-sm ' +
                  btnCls +
                  ' apr-decide-btn" data-id="' +
                  escapeHtml(rec.id) +
                  '" data-decision="' +
                  escapeHtml(opt) +
                  '">👉 决策: ' +
                  escapeHtml(opt) +
                  "</button>"
                );
              })
              .join("") +
            "</div></div>"
          : '<div style="margin-top:8px;font-size:12px;color:var(--text-secondary);">' +
            "最终决策: <code>" +
            escapeHtml(rec.decision || rec.status) +
            "</code>" +
            (rec.comment ? " · 备注: <strong>" + escapeHtml(rec.comment) + "</strong>" : "") +
            "</div>";

        return (
          '<div class="channel-card">' +
          '<div class="channel-card-top">' +
          "<div>" +
          '<h3 class="channel-name">' +
          escapeHtml(rec.title) +
          "</h3>" +
          '<div class="channel-meta">' +
          "<code>" +
          escapeHtml(rec.id) +
          "</code> · 发起方: <strong>" +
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
          '" target="_blank" rel="noopener" style="color:var(--accent);text-decoration:none;">📱 打开手机端独立审批卡片页 (`/approve/' +
          escapeHtml(rec.token.slice(0, 10)) +
          "...`) ↗</a></div>" +
          actionHtml +
          "</div>"
        );
      })
      .join("");

    box.querySelectorAll(".apr-decide-btn").forEach(function (btn) {
      btn.addEventListener("click", async function () {
        const id = btn.getAttribute("data-id");
        const decision = btn.getAttribute("data-decision");
        const commentInp = box.querySelector(
          '.apr-comment-input[data-id="' + id + '"]'
        );
        const comment = commentInp ? commentInp.value.trim() : "";
        try {
          await apiFetch("/api/v1/approvals/" + encodeURIComponent(id) + "/decide", {
            method: "POST",
            body: { decision: decision, comment: comment || null },
          });
          showToast("审批单已完成批复: " + decision, "success");
          await loadApprovals();
          await loadDashboardStats();
        } catch (err) {
          showToast("提交审批决策失败: " + err.message, "error");
        }
      });
    });
  }

  function openCreateApprovalModal() {
    openModal(
      "🛡️ 发起远程人工审批请求",
      '<div class="form-group">' +
        '<label class="form-label">审批事项标题 (`title`)</label>' +
        '<input type="text" class="input" id="modal-apr-title" value="生产环境核心数据库 Schema 变更审批" /></div>' +
        '<div class="form-group">' +
        '<label class="form-label">背景说明 (`description`, 支持 Markdown)</label>' +
        '<textarea class="textarea mono" id="modal-apr-desc" rows="4">- **变更集群**: `prod-mysql-01`\n- **执行语句**: `ALTER TABLE orders ADD COLUMN trace_id VARCHAR(64)`\n- **风险评估**: Online DDL，预计耗时 8 秒。</textarea></div>' +
        '<div class="form-grid">' +
        '<div class="form-group">' +
        '<label class="form-label">可选操作按钮 (`options`, 逗号分隔)</label>' +
        '<input type="text" class="input" id="modal-apr-opts" value="approve, reject" /></div>' +
        '<div class="form-group">' +
        '<label class="form-label">有效期秒数 (`expires_in_seconds`)</label>' +
        '<input type="number" min="30" class="input" id="modal-apr-exp" value="1800" /></div></div>',
      '<button type="button" class="btn" onclick="document.getElementById(\'btn-modal-close\').click()">取消</button>' +
        '<button type="button" class="btn btn-primary" id="btn-submit-new-apr">🚀 发送审批通知并创建审批单</button>'
    );

    $("btn-submit-new-apr").addEventListener("click", async function () {
      const opts = $("modal-apr-opts")
        .value.split(",")
        .map(function (s) { return s.trim(); })
        .filter(Boolean);
      try {
        const res = await apiFetch("/api/v1/approvals", {
          method: "POST",
          body: {
            title: $("modal-apr-title").value.trim() || "人工审批请求",
            description: $("modal-apr-desc").value,
            options: opts.length ? opts : ["approve", "reject"],
            requester: "web-console",
            expires_in_seconds: Number($("modal-apr-exp").value || 1800),
            wait: false,
          },
        });
        closeModal();
        showToast("已创建审批单 " + res.id + " 并触发渠道推送", "success");
        await loadApprovals();
        await loadDashboardStats();
      } catch (err) {
        showToast("发起审批失败: " + err.message, "error");
      }
    });
  }

  // -------------------------------------------------------------------------
  // 7. History Audit & Gateway Security Settings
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
        tbody.innerHTML =
          '<tr><td colspan="6" class="empty-state">没有匹配的推送历史记录</td></tr>';
      } else {
        tbody.innerHTML = items
          .map(function (it) {
            const stBadge = it.suppressed_by_dedup
              ? '<span class="badge level-warning">去重抑制 (' + it.dedup_count + ")</span>"
              : it.queued_by_dnd
              ? '<span class="badge level-info">🌙 免打扰暂存</span>'
              : it.overall_success
              ? '<span class="badge level-success">✅ 成功</span>'
              : '<span class="badge level-error">❌ 未成功</span>';

            const aiBadge = it.agent_analysis
              ? '<span class="badge level-info">🤖 含诊断报告</span>'
              : '<span style="color:var(--text-muted);font-size:12px;">-</span>';

            return (
              '<tr data-msgid="' +
              escapeHtml(it.message_id) +
              '">' +
              '<td class="mono" style="white-space:nowrap;font-size:12px;color:var(--text-secondary);">' +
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
              (it.profile ? ' · <span class="badge">' + escapeHtml(it.profile) + "</span>" : "") +
              "</td>" +
              "<td>" +
              stBadge +
              "</td>" +
              "<td>" +
              aiBadge +
              "</td></tr>"
            );
          })
          .join("");

        tbody.querySelectorAll("tr[data-msgid]").forEach(function (tr) {
          tr.addEventListener("click", function () {
            openHistoryDetailDrawer(tr.getAttribute("data-msgid"));
          });
        });
      }

      const page = Math.floor(state.historyOffset / state.historyLimit) + 1;
      const totalPages = Math.max(1, Math.ceil(state.historyTotal / state.historyLimit));
      $("history-page-info").textContent =
        "第 " + page + " / " + totalPages + " 页";
      $("btn-hist-prev").disabled = state.historyOffset <= 0;
      $("btn-hist-next").disabled =
        state.historyOffset + state.historyLimit >= state.historyTotal;
    } catch (err) {
      showToast("查询历史记录失败: " + err.message, "error");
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
                '<div class="event-item" style="margin-bottom:8px;">' +
                '<div class="event-main">' +
                '<div class="event-title-row">' +
                '<span class="badge ' +
                (r.success ? "level-success" : "level-error") +
                '">' +
                (r.success ? "HTTP " + (r.status_code || 200) : "失败") +
                "</span>" +
                "<code>" +
                escapeHtml(r.channel_id) +
                "</code> (" +
                escapeHtml(r.channel_type) +
                ")" +
                (r.used_fallback ? '<span class="badge level-warning">Failover</span>' : "") +
                "</div>" +
                (r.error
                  ? '<div class="event-summary" style="color:var(--danger);">' +
                    escapeHtml(r.error) +
                    "</div>"
                  : "") +
                "</div>" +
                '<div class="event-time mono">' +
                Math.round(r.latency_ms || 0) +
                " ms · x" +
                (r.attempts || 1) +
                "</div></div>"
              );
            })
            .join("")
        : '<div class="empty-state" style="padding:14px;">无单渠道回执记录（可能命中去重、免打扰入队或当时无启用渠道）</div>';

      const bodyHtml =
        '<div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin-bottom:12px;">' +
        levelBadge(item.level) +
        "<code>" +
        escapeHtml(item.message_id) +
        "</code>" +
        '<span class="badge">来源: ' +
        escapeHtml(item.source) +
        "</span>" +
        '<span style="font-size:12px;color:var(--text-muted);">' +
        escapeHtml(formatTime(item.created_at)) +
        "</span></div>" +
        '<h2 style="font-size:17px;margin:0 0 12px;">' +
        escapeHtml(item.title) +
        "</h2>" +
        (item.url
          ? '<div style="margin-bottom:12px;font-size:12.5px;">🔗 跳转链接: <a href="' +
            escapeHtml(item.url) +
            '" target="_blank" rel="noopener" style="color:var(--accent);">' +
            escapeHtml(item.url) +
            "</a></div>"
          : "") +
        '<div class="card" style="padding:14px;background:var(--bg-surface-elevated);">' +
        '<div style="font-size:12px;font-weight:700;color:var(--text-muted);margin-bottom:8px;">通知正文 (`' +
        escapeHtml(item.format) +
        "`)</div>" +
        renderSafeMarkdown(item.content) +
        "</div>" +
        '<h4 style="margin:14px 0 8px;">📡 各渠道投递详情</h4>' +
        resultsHtml +
        '<div style="display:flex;align-items:center;justify-content:space-between;margin:16px 0 8px;">' +
        '<h4 style="margin:0;">🤖 AI Agent 根因诊断结论</h4>' +
        '<button type="button" class="btn btn-sm btn-primary" id="btn-drawer-run-ai">🔍 对此通知运行 AI 诊断</button>' +
        "</div>" +
        '<div id="drawer-ai-box" class="card" style="padding:14px;background:var(--bg-surface-elevated);">' +
        (item.agent_analysis
          ? renderSafeMarkdown(item.agent_analysis)
          : '<div style="color:var(--text-muted);font-size:12.5px;">该记录尚未关联 AI 诊断报告，可点击右上角按钮按需触发诊断。</div>') +
        "</div>";

      openDrawer("📜 推送详情 — " + item.message_id, bodyHtml);

      $("btn-drawer-run-ai").addEventListener("click", async function () {
        const btn = $("btn-drawer-run-ai");
        btn.disabled = true;
        btn.textContent = "⏳ 正在诊断...";
        try {
          const res = await apiFetch("/api/v1/agent/analyze", {
            method: "POST",
            body: { message_id: item.message_id, push_followup: false },
          });
          if (res.success) {
            $("drawer-ai-box").innerHTML = renderSafeMarkdown(res.analysis);
            showToast("AI 诊断已完成并写回历史记录", "success");
            if (state.activeView === "history") loadHistory();
          } else {
            showToast("AI 诊断未就绪: " + (res.error || "请先在 AI Agent 中心配置密钥"), "warning");
          }
        } catch (err) {
          showToast("触发 AI 诊断失败: " + err.message, "error");
        } finally {
          btn.disabled = false;
          btn.textContent = "🔍 对此通知运行 AI 诊断";
        }
      });
    } catch (err) {
      showToast("读取详情失败: " + err.message, "error");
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
    const bytes = new Uint8Array(28);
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
    await checkGatewayHealth();
    await loadDashboardStats();
    await hydrateRecentEventsToStream();
    await Promise.all([loadChannelsAndSpecs(), loadRoutingAndSettings()]);
  }

  function bindGlobalEvents() {
    // Sidebar navigation
    document.querySelectorAll("#sidebar-nav .nav-item").forEach(function (btn) {
      btn.addEventListener("click", function () {
        switchView(btn.getAttribute("data-view"));
      });
    });

    // Quick jump buttons
    document.querySelectorAll("[data-jump]").forEach(function (btn) {
      btn.addEventListener("click", function () {
        switchView(btn.getAttribute("data-jump"));
      });
    });

    // Topbar buttons
    $("btn-auth-session").addEventListener("click", function () {
      openAuthSessionModal();
    });
    $("btn-global-refresh").addEventListener("click", function () {
      checkGatewayHealth();
      refreshActiveViewData();
      showToast("当前视图数据已刷新", "info");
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
      $("btn-sse-pause").textContent = state.ssePaused ? "▶️ 恢复滚动" : "⏸ 暂停滚动";
    });
    $("btn-sse-clear").addEventListener("click", function () {
      $("sse-event-list").innerHTML =
        '<div class="empty-state">事件面板已清空，继续实时监听新事件...</div>';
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
        showToast("全局免打扰与默认去重配置已保存", "success");
        await loadRoutingAndSettings();
      } catch (err) {
        showToast("保存设置失败: " + err.message, "error");
      }
    });
    $("btn-routing-flush-dnd").addEventListener("click", flushDndQueueNow);
    $("btn-new-profile").addEventListener("click", function () {
      openProfileModal(null);
    });

    // Playground & Webhooks controls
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
          $("pg-title").value = "[OmniPush] 服务状态巡检通知";
          $("pg-level").value = "info";
          $("pg-content").value =
            "### 节点健康检查通过\n- **网关节点**: `hk-edge-01`\n- **平均延迟**: `18.4 ms`\n- **详情**: 所有上游连接池工作正常。";
          $("pg-analyze").checked = false;
        } else if (kind === "error") {
          $("pg-title").value = "[CRITICAL] 支付微服务 Redis 集群连接超时";
          $("pg-level").value = "error";
          $("pg-content").value =
            "```text\nredis.exceptions.TimeoutError: Timeout connecting to 10.20.4.88:6379\n  at OrderCheckoutHandler.lockInventory (checkout.py:142)\n```\n- **影响接口**: `POST /api/orders/checkout`\n- **近 1 分钟报错量**: **128 次**";
          $("pg-analyze").checked = true;
        } else if (kind === "release") {
          $("pg-title").value = "🎉 OmniPush v2.0 生产环境灰度发布完成";
          $("pg-level").value = "success";
          $("pg-content").value =
            "- **发布版本**: `v2.0.0`\n- **变更摘要**: 新增双向 MCP 远程审批与双引擎 AI Agent\n- **自动化验收**: `43/43 All Green`";
          $("pg-analyze").checked = false;
        }
        updatePlaygroundSnippets();
      });
    });

    $("form-playground").addEventListener("submit", async function (ev) {
      ev.preventDefault();
      const btn = $("btn-pg-submit");
      btn.disabled = true;
      const orig = btn.textContent;
      btn.textContent = "⏳ 正在并发推送中...";
      try {
        const rep = await apiFetch("/api/v1/push", {
          method: "POST",
          body: collectPlaygroundPayload(),
        });
        renderDispatchReportCard(rep);
        showToast("推送指令已执行 (" + rep.message_id + ")", "success");
        await loadDashboardStats();
      } catch (err) {
        showToast("推送调用失败: " + err.message, "error");
      } finally {
        btn.disabled = false;
        btn.textContent = orig;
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
      copyText($("pg-generated-code").textContent, "调用代码");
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
      copyText($("webhook-url-display").value, "入站 Webhook 地址");
    });
    $("btn-sim-webhook").addEventListener("click", async function () {
      const provider = state.webhookProvider;
      const sample = SAMPLE_WEBHOOK_PAYLOADS[provider] || SAMPLE_WEBHOOK_PAYLOADS.qinglong;
      const prof = $("pg-profile").value;
      const url =
        "/api/v1/webhooks/" +
        encodeURIComponent(provider) +
        (prof ? "?profile=" + encodeURIComponent(prof) : "");
      try {
        const res = await apiFetch(url, {
          method: "POST",
          headers: sample.headers || {},
          body: sample.body,
        });
        renderDispatchReportCard(res);
        showToast("已模拟发送 " + provider + " 入站 Webhook (" + res.title + ")", "success");
        await loadDashboardStats();
      } catch (err) {
        showToast("模拟 Webhook 失败: " + err.message, "error");
      }
    });

    // Legacy Protocol Disguise Compatibility controls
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
    if ($("btn-copy-compat-url")) {
      $("btn-copy-compat-url").addEventListener("click", function () {
        copyText($("compat-url-display").value, "兼容替换地址");
      });
    }
    if ($("btn-sim-compat")) {
      $("btn-sim-compat").addEventListener("click", async function () {
        const spec = getCompatSpec(state.compatProtocol);
        try {
          const res = await apiFetch(spec.simPath, {
            method: "POST",
            body: spec.simBody,
          });
          showToast(
            "协议兼容测试成功！返回原生回执: " + JSON.stringify(res).slice(0, 90),
            "success"
          );
          await loadDashboardStats();
        } catch (err) {
          showToast("协议兼容测试失败: " + err.message, "error");
        }
      });
    }

    // AI Agent controls
    document.querySelectorAll("[data-llm-preset]").forEach(function (btn) {
      btn.addEventListener("click", function () {
        const p = LLM_PRESETS[btn.getAttribute("data-llm-preset")];
        if (!p) return;
        $("ag-base-url").value = p.base_url;
        $("ag-model").value = p.model;
        if (btn.getAttribute("data-llm-preset") === "ollama") {
          $("ag-api-key").value = "";
        }
        showToast("已填入 " + p.label + " 推荐端点与模型名", "info");
      });
    });
    document.querySelectorAll("[data-cli-preset]").forEach(function (btn) {
      btn.addEventListener("click", function () {
        const k = btn.getAttribute("data-cli-preset");
        $("ag-cli-cmd").value =
          k === "claude" ? 'claude -p "{prompt}"' : 'codex exec "{prompt}"';
        showToast("已填入 " + k.toUpperCase() + " CLI 命令模板", "info");
      });
    });
    $("btn-toggle-ag-key").addEventListener("click", function () {
      const inp = $("ag-api-key");
      inp.type = inp.type === "password" ? "text" : "password";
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
        showToast("AI Agent 双引擎配置已保存", "success");
        await loadAgentWorkspace();
      } catch (err) {
        showToast("保存 AI Agent 配置失败: " + err.message, "error");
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
      $("ag-test-title").value = "[CRITICAL] Kubernetes Pod CrashLoopBackOff — api-gateway";
      $("ag-test-content").value =
        "panic: runtime error: invalid memory address or nil pointer dereference\n[signal SIGSEGV: segmentation violation code=0x1 addr=0x0 pc=0x8f412a]\ngoroutine 42 [running]:\nmain.ProxyUpstream(0xc0001a4000)\n\t/app/cmd/gateway/proxy.go:189 +0x22a\nLast Exit Code: 139 | Restarts: 7 in 5m";
    });
    $("btn-run-agent-analyze").addEventListener("click", async function () {
      const btn = $("btn-run-agent-analyze");
      const out = $("ag-analyze-output");
      btn.disabled = true;
      btn.textContent = "⏳ Agent 正在分析中...";
      out.style.display = "none";
      const pickedMsgId = $("ag-pick-history").value;
      const body = pickedMsgId
        ? {
            message_id: pickedMsgId,
            push_followup: $("ag-test-followup").checked,
          }
        : {
            title: $("ag-test-title").value.trim() || "手动排障演练",
            content: $("ag-test-content").value,
            level: "error",
            push_followup: $("ag-test-followup").checked,
          };

      try {
        const res = await apiFetch("/api/v1/agent/analyze", {
          method: "POST",
          body: body,
        });
        out.style.display = "block";
        if (res.success) {
          out.innerHTML =
            '<div style="padding:14px;border-radius:12px;border:1px solid var(--accent-border);background:var(--bg-surface-elevated);">' +
            '<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px;flex-wrap:wrap;gap:6px;">' +
            '<span class="badge level-success">✅ 诊断完成 · 引擎: ' +
            escapeHtml(res.engine) +
            (res.model ? " (" + escapeHtml(res.model) + ")" : "") +
            "</span>" +
            '<span class="mono" style="font-size:12px;color:var(--text-muted);">耗时 ' +
            Math.round(res.latency_ms || 0) +
            " ms · 工具调用 " +
            (res.tool_calls || []).length +
            " 次</span></div>" +
            renderSafeMarkdown(res.analysis) +
            "</div>";
          showToast("AI 排障诊断完成", "success");
        } else {
          out.innerHTML =
            '<div class="switch-row" style="border-color:var(--warning);color:var(--warning);">⚠️ ' +
            escapeHtml(res.error || "诊断未执行") +
            "</div>";
        }
        await loadAgentLogs();
      } catch (err) {
        showToast("拉起 Agent 诊断失败: " + err.message, "error");
      } finally {
        btn.disabled = false;
        btn.textContent = "🔍 立即拉起 Agent 诊断";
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
      copyText($("mcp-snippet-code").textContent, "MCP 配置 JSON");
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
      inp.type = inp.type === "password" ? "text" : "password";
    });
    $("btn-sec-gen-key").addEventListener("click", function () {
      const newKey = generateStrongRandomKey();
      const inp = $("sec-api-key");
      inp.type = "text";
      inp.value = newKey;
      copyText(newKey, "新生成的 API Key");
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
        if (rawKey && rawKey !== SECRET_MASK) {
          setSessionApiKey(rawKey);
        } else if (!rawKey) {
          setSessionApiKey("");
        }
        connectSSE();
        showToast("网关安全设置已保存并同步本地会话", "success");
        await loadRoutingAndSettings();
      } catch (err) {
        showToast("保存网关安全设置失败: " + err.message, "error");
      }
    });
  }

  // Boot
  document.addEventListener("DOMContentLoaded", function () {
    initTheme();
    initDesktopBridge();
    updateAuthButtonUI();
    bindGlobalEvents();
    connectSSE();
    refreshAllBootstrapData();
  });
})();
