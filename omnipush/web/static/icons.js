/* OmniPush Studio — Local SVG Icon & Visual Identity System (Zero External Dependencies) */
(function () {
  "use strict";

  function svg(body) {
    return (
      '<svg class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" ' +
      'stroke-width="1.65" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' +
      body +
      "</svg>"
    );
  }

  function escapeHtml(value) {
    return String(value == null ? "" : value)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function safeTone(tone) {
    const t = String(tone || "").trim();
    return /^[a-z0-9-]+$/i.test(t) ? t : "neutral";
  }

  function resolveSizeClass(size) {
    if (size === "lg") return " lg";
    if (size === "sm") return " sm";
    return "";
  }

  const ui = {
    moon: svg(
      '<path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79Z"/>'
    ),
    sun: svg(
      '<circle cx="12" cy="12" r="4"/>' +
        '<path d="M12 2v2"/><path d="M12 20v2"/>' +
        '<path d="m4.93 4.93 1.41 1.41"/><path d="m17.66 17.66 1.41 1.41"/>' +
        '<path d="M2 12h2"/><path d="M20 12h2"/>' +
        '<path d="m6.34 17.66-1.41 1.41"/><path d="m19.07 4.93-1.41 1.41"/>'
    ),
    close: svg('<path d="M18 6 6 18"/><path d="m6 6 12 12"/>'),
    plus: svg('<path d="M12 5v14"/><path d="M5 12h14"/>'),
    trash: svg(
      '<path d="M3 6h18"/>' +
        '<path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6"/>' +
        '<path d="M8 6V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2"/>' +
        '<line x1="10" y1="11" x2="10" y2="17"/>' +
        '<line x1="14" y1="11" x2="14" y2="17"/>'
    ),
    edit: svg(
      '<path d="M17 3a2.83 2.83 0 1 1 4 4L7.5 20.5 2 22l1.5-5.5Z"/>' +
        '<path d="m15 5 4 4"/>'
    ),
    copy: svg(
      '<rect width="13" height="13" x="9" y="9" rx="2" ry="2"/>' +
        '<path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/>'
    ),
    check: svg('<path d="M20 6 9 17l-5-5"/>'),
    checkCircle: svg(
      '<circle cx="12" cy="12" r="10"/><path d="m9 12 2 2 4-4"/>'
    ),
    alertTriangle: svg(
      '<path d="m21.73 18-8-14a2 2 0 0 0-3.48 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.73-3Z"/>' +
        '<path d="M12 9v4"/><path d="M12 17h.01"/>'
    ),
    alertCircle: svg(
      '<circle cx="12" cy="12" r="10"/>' +
        '<path d="M12 8v4"/><path d="M12 16h.01"/>'
    ),
    info: svg(
      '<circle cx="12" cy="12" r="10"/>' +
        '<path d="M12 16v-4"/><path d="M12 8h.01"/>'
    ),
    external: svg(
      '<path d="M15 3h6v6"/>' +
        '<path d="M10 14 21 3"/>' +
        '<path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"/>'
    ),
    arrowRight: svg('<path d="M5 12h14"/><path d="m12 5 7 7-7 7"/>'),
    chevronDown: svg('<path d="m6 9 6 6 6-6"/>'),
    refresh: svg(
      '<path d="M21 12a9 9 0 0 0-9-9 9.75 9.75 0 0 0-6.74 2.74L3 8"/>' +
        '<path d="M3 3v5h5"/>' +
        '<path d="M3 12a9 9 0 0 0 9 9 9.75 9.75 0 0 0 6.74-2.74L21 16"/>' +
        '<path d="M16 16h5v5"/>'
    ),
    search: svg(
      '<circle cx="11" cy="11" r="8"/><path d="m21 21-4.35-4.35"/>'
    ),
    menu: svg(
      '<line x1="4" y1="6" x2="20" y2="6"/>' +
        '<line x1="4" y1="12" x2="20" y2="12"/>' +
        '<line x1="4" y1="18" x2="20" y2="18"/>'
    ),
    eye: svg(
      '<path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7-10-7-10-7Z"/>' +
        '<circle cx="12" cy="12" r="3"/>'
    ),
    eyeOff: svg(
      '<path d="M9.88 9.88a3 3 0 1 0 4.24 4.24"/>' +
        '<path d="M10.73 5.08A10.43 10.43 0 0 1 12 5c6.5 0 10 7 10 7a13.16 13.16 0 0 1-1.67 2.68"/>' +
        '<path d="M6.61 6.61A13.53 13.53 0 0 0 2 12s3.5 7 10 7a9.74 9.74 0 0 0 5.39-1.61"/>' +
        '<line x1="2" y1="2" x2="22" y2="22"/>'
    ),
    lock: svg(
      '<rect width="18" height="11" x="3" y="11" rx="2" ry="2"/>' +
        '<path d="M7 11V7a5 5 0 0 1 10 0v4"/>'
    ),
    shield: svg(
      '<path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10Z"/>'
    ),
    shieldCheck: svg(
      '<path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10Z"/>' +
        '<path d="m9 12 2 2 4-4"/>'
    ),
    shieldAlert: svg(
      '<path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10Z"/>' +
        '<path d="M12 8v4"/><path d="M12 16h.01"/>'
    ),
    bell: svg(
      '<path d="M6 8a6 6 0 0 1 12 0c0 7 3 9 3 9H3s3-2 3-9"/>' +
        '<path d="M10.3 21a1.94 1.94 0 0 0 3.4 0"/>'
    ),
    bellRing: svg(
      '<path d="M6 8a6 6 0 0 1 12 0c0 7 3 9 3 9H3s3-2 3-9"/>' +
        '<path d="M10.3 21a1.94 1.94 0 0 0 3.4 0"/>' +
        '<path d="M4 2C2.8 3.7 2 5.7 2 8"/>' +
        '<path d="M22 8c0-2.3-.8-4.3-2-6"/>'
    ),
    bellOff: svg(
      '<path d="M8.7 3A6 6 0 0 1 18 8a21.3 21.3 0 0 0 .6 5"/>' +
        '<path d="M17 17H3s3-2 3-9a4.67 4.67 0 0 1 .3-1.7"/>' +
        '<path d="M10.3 21a1.94 1.94 0 0 0 3.4 0"/>' +
        '<line x1="2" y1="2" x2="22" y2="22"/>'
    ),
    send: svg(
      '<path d="M22 2 11 13"/><path d="m22 2-7 20-4-9-9-4 20-7Z"/>'
    ),
    play: svg('<polygon points="6 3 20 12 6 21 6 3"/>'),
    terminal: svg(
      '<polyline points="4 17 10 11 4 5"/>' +
        '<line x1="12" y1="19" x2="20" y2="19"/>'
    ),
    sparkles: svg(
      '<path d="M9.5 5.5Q9.5 13 17 13Q9.5 13 9.5 20.5Q9.5 13 2 13Q9.5 13 9.5 5.5Z"/>' +
        '<path d="M18.5 3v6"/><path d="M15.5 6h6"/>'
    ),
    sliders: svg(
      '<line x1="3" y1="5" x2="12" y2="5"/>' +
        '<circle cx="14" cy="5" r="2"/>' +
        '<line x1="16" y1="5" x2="21" y2="5"/>' +
        '<line x1="3" y1="12" x2="7" y2="12"/>' +
        '<circle cx="9" cy="12" r="2"/>' +
        '<line x1="11" y1="12" x2="21" y2="12"/>' +
        '<line x1="3" y1="19" x2="14" y2="19"/>' +
        '<circle cx="16" cy="19" r="2"/>' +
        '<line x1="18" y1="19" x2="21" y2="19"/>'
    ),
    mail: svg(
      '<rect width="20" height="16" x="2" y="4" rx="2"/>' +
        '<path d="m22 7-8.97 5.7a1.94 1.94 0 0 1-2.06 0L2 7"/>'
    ),
    inbox: svg(
      '<polyline points="22 12 16 12 14 15 10 15 8 12 2 12"/>' +
        '<path d="M5.45 5.11 2 12v6a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2v-6l-3.45-6.89A2 2 0 0 0 16.76 4H7.24a2 2 0 0 0-1.79 1.11Z"/>'
    ),
    activity: svg(
      '<polyline points="22 12 18 12 15 21 9 3 6 12 2 12"/>'
    ),
    messageSquare: svg(
      '<path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2Z"/>'
    ),
    messageCircle: svg(
      '<path d="M7.9 20A9 9 0 1 0 4 16.1L2 22Z"/>'
    ),
    clock: svg(
      '<circle cx="12" cy="12" r="10"/><polyline points="12 6 12 12 16 14"/>'
    ),
    key: svg(
      '<circle cx="7.5" cy="15.5" r="5"/>' +
        '<path d="M21 2 11.04 11.96"/>' +
        '<path d="m15.5 7.5 2.5 2.5"/>' +
        '<path d="m18.5 4.5 2.5 2.5"/>'
    ),
    database: svg(
      '<ellipse cx="12" cy="5" rx="9" ry="3"/>' +
        '<path d="M3 5v14a9 3 0 0 0 18 0V5"/>' +
        '<path d="M3 12a9 3 0 0 0 18 0"/>'
    ),
    folder: svg(
      '<path d="M20 20a2 2 0 0 0 2-2V8a2 2 0 0 0-2-2h-7.9a2 2 0 0 1-1.69-.9L9.6 3.9A2 2 0 0 0 7.93 3H4a2 2 0 0 0-2 2v13a2 2 0 0 0 2 2Z"/>'
    ),
    fileText: svg(
      '<path d="M15 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7Z"/>' +
        '<path d="M14 2v4a2 2 0 0 0 2 2h4"/>' +
        '<path d="M10 9H8"/><path d="M16 13H8"/><path d="M16 17H8"/>'
    ),
    image: svg(
      '<rect width="18" height="18" x="3" y="3" rx="2" ry="2"/>' +
        '<circle cx="9" cy="9" r="2"/>' +
        '<path d="m21 15-3.086-3.086a2 2 0 0 0-2.828 0L6 21"/>'
    ),
    globe: svg(
      '<circle cx="12" cy="12" r="10"/>' +
        '<path d="M12 2a14.5 14.5 0 0 0 0 20 14.5 14.5 0 0 0 0-20"/>' +
        '<path d="M2 12h20"/>'
    ),
    barChart: svg(
      '<path d="M3 3v18h18"/>' +
        '<path d="M18 17V9"/><path d="M13 17V5"/><path d="M8 17v-3"/>'
    ),
    cpu: svg(
      '<rect width="16" height="16" x="4" y="4" rx="2"/>' +
        '<rect width="6" height="6" x="9" y="9" rx="1"/>' +
        '<path d="M15 2v2"/><path d="M15 20v2"/>' +
        '<path d="M2 15h2"/><path d="M2 9h2"/>' +
        '<path d="M20 15h2"/><path d="M20 9h2"/>' +
        '<path d="M9 2v2"/><path d="M9 20v2"/>'
    ),
    megaphone: svg(
      '<path d="m3 11 18-5v12L3 14v-3Z"/>' +
        '<path d="M11.6 16.8a3 3 0 1 1-5.8-1.6"/>'
    ),
    shoppingBag: svg(
      '<path d="M6 2 3 6v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2V6l-3-4Z"/>' +
        '<path d="M3 6h18"/>' +
        '<path d="M16 10a4 4 0 0 1-8 0"/>'
    ),
    box: svg(
      '<path d="M21 8a2 2 0 0 0-1-1.73l-7-4a2 2 0 0 0-2 0l-7 4A2 2 0 0 0 3 8v8a2 2 0 0 0 1 1.73l7 4a2 2 0 0 0 2 0l7-4A2 2 0 0 0 21 16Z"/>' +
        '<path d="m3.3 7 8.7 5 8.7-5"/>' +
        '<path d="M12 22V12"/>'
    ),
    broom: svg(
      '<path d="M10 8V4a2 2 0 0 1 4 0v4"/>' +
        '<path d="M5 11a3 3 0 0 1 3-3h8a3 3 0 0 1 3 3v1H5Z"/>' +
        '<path d="M5 12 4 19a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2l-1-7"/>' +
        '<path d="M9 17v4"/><path d="M15 17v4"/>'
    ),
    wrench: svg(
      '<path d="M14.7 6.3a1 1 0 0 0 0 1.4l1.6 1.6a1 1 0 0 0 1.4 0l3.77-3.77a6 6 0 0 1-7.94 7.94l-6.91 6.91a2.12 2.12 0 0 1-3-3l6.91-6.91a6 6 0 0 1 7.94-7.94l-3.76 3.76Z"/>'
    ),
    link: svg(
      '<path d="M10 13a5 5 0 0 0 7.54.54l3-3a5 5 0 0 0-7.07-7.07l-1.72 1.71"/>' +
        '<path d="M14 11a5 5 0 0 0-7.54-.54l-3 3a5 5 0 0 0 7.07 7.07l1.71-1.71"/>'
    ),
    rss: svg(
      '<path d="M4 11a9 9 0 0 1 9 9"/>' +
        '<path d="M4 4a16 16 0 0 1 16 16"/>' +
        '<circle cx="5" cy="19" r="1"/>'
    ),
    server: svg(
      '<rect width="20" height="8" x="2" y="2" rx="2" ry="2"/>' +
        '<rect width="20" height="8" x="2" y="14" rx="2" ry="2"/>' +
        '<line x1="6" y1="6" x2="6.01" y2="6"/>' +
        '<line x1="6" y1="18" x2="6.01" y2="18"/>'
    ),
    smartphone: svg(
      '<rect width="14" height="20" x="5" y="2" rx="2" ry="2"/>' +
        '<path d="M12 18h.01"/>'
    ),
    monitor: svg(
      '<rect width="20" height="14" x="2" y="3" rx="2"/>' +
        '<line x1="8" y1="21" x2="16" y2="21"/>' +
        '<line x1="12" y1="17" x2="12" y2="21"/>'
    ),
    phone: svg(
      '<path d="M22 16.92v3a2 2 0 0 1-2.18 2 19.79 19.79 0 0 1-8.63-3.07 19.5 19.5 0 0 1-6-6 19.79 19.79 0 0 1-3.07-8.67A2 2 0 0 1 4.11 2h3a2 2 0 0 1 2 1.72 12.84 12.84 0 0 0 .7 2.81 2 2 0 0 1-.45 2.11L8.09 9.91a16 16 0 0 0 6 6l1.27-1.27a2 2 0 0 1 2.11-.45 12.84 12.84 0 0 0 2.81.7A2 2 0 0 1 22 16.92Z"/>'
    ),
    webhook: svg(
      '<path d="M18 16.98h-5.99c-1.1 0-1.95.94-2.48 1.9A4 4 0 0 1 2 17c.01-.7.2-1.4.57-2"/>' +
        '<path d="m6 17 3.13-5.78c.53-.97.1-2.18-.5-3.1a4 4 0 1 1 6.89-4.06"/>' +
        '<path d="m12 6 3.13 5.73C15.66 12.7 16.9 13 18 13a4 4 0 0 1 0 8"/>'
    ),
    layers: svg(
      '<path d="m12.83 2.18a2 2 0 0 0-1.66 0L2.6 6.08a1 1 0 0 0 0 1.83l8.58 3.91a2 2 0 0 0 1.66 0l8.58-3.9a1 1 0 0 0 0-1.83Z"/>' +
        '<path d="m22 17.65-9.17 4.16a2 2 0 0 1-1.66 0L2 17.65"/>' +
        '<path d="m22 12.65-9.17 4.16a2 2 0 0 1-1.66 0L2 12.65"/>'
    ),
    users: svg(
      '<path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2"/>' +
        '<circle cx="9" cy="7" r="4"/>' +
        '<path d="M22 21v-2a4 4 0 0 0-3-3.87"/>' +
        '<path d="M16 3.13a4 4 0 0 1 0 7.75"/>'
    ),
    zap: svg(
      '<polygon points="13 2 3 14 12 14 11 22 21 10 12 10 13 2"/>'
    ),
    hash: svg(
      '<line x1="4" y1="9" x2="20" y2="9"/>' +
        '<line x1="4" y1="15" x2="20" y2="15"/>' +
        '<line x1="10" y1="3" x2="8" y2="21"/>' +
        '<line x1="16" y1="3" x2="14" y2="21"/>'
    ),
    radio: svg(
      '<path d="M4.9 19.1C1 15.2 1 8.8 4.9 4.9"/>' +
        '<path d="M7.8 16.2c-2.3-2.3-2.3-6.1 0-8.4"/>' +
        '<circle cx="12" cy="12" r="2"/>' +
        '<path d="M16.2 7.8c2.3 2.3 2.3 6.1 0 8.4"/>' +
        '<path d="M19.1 4.9C23 8.8 23 15.2 19.1 19.1"/>'
    ),
    briefcase: svg(
      '<rect width="20" height="14" x="2" y="7" rx="2" ry="2"/>' +
        '<path d="M16 21V5a2 2 0 0 0-2-2h-4a2 2 0 0 0-2 2v16"/>'
    ),
    headphones: svg(
      '<path d="M3 14h3a2 2 0 0 1 2 2v3a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-7a9 9 0 0 1 18 0v7a2 2 0 0 1-2 2h-1a2 2 0 0 1-2-2v-3a2 2 0 0 1 2-2h3"/>'
    ),
    compass: svg(
      '<circle cx="12" cy="12" r="10"/>' +
        '<polygon points="16.24 7.76 14.12 14.12 7.76 16.24 9.88 9.88 16.24 7.76"/>'
    ),
    download: svg(
      '<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/>' +
        '<polyline points="7 10 12 15 17 10"/>' +
        '<line x1="12" y1="15" x2="12" y2="3"/>'
    ),
    upload: svg(
      '<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/>' +
        '<polyline points="17 8 12 3 7 8"/>' +
        '<line x1="12" y1="3" x2="12" y2="15"/>'
    ),
    pause: svg(
      '<rect width="4" height="16" x="6" y="4" rx="1"/>' +
        '<rect width="4" height="16" x="14" y="4" rx="1"/>'
    ),
    filter: svg(
      '<polygon points="22 3 2 3 10 12.46 10 19 14 21 14 12.46 22 3"/>'
    ),
  };

  function renderUi(name, extraClass) {
    const raw = Object.prototype.hasOwnProperty.call(ui, name)
      ? ui[name]
      : ui.info;
    if (!extraClass) return raw;
    const cls = String(extraClass).trim();
    if (!cls) return raw;
    return raw.replace('class="ico"', 'class="ico ' + escapeHtml(cls) + '"');
  }

  const CHANNEL_META = {
    desktop_toast: { icon: "monitor", tone: "neutral" },
    bark: { icon: "bellRing", tone: "danger" },
    pushplus: { icon: "messageCircle", tone: "success" },
    feishu: { icon: "send", tone: "info" },
    dingtalk: { icon: "zap", tone: "info" },
    wecom_webhook: { icon: "briefcase", tone: "info" },
    wecom_app: { icon: "briefcase", tone: "brand" },
    smtp: { icon: "mail", tone: "neutral" },
    serverchan_turbo: { icon: "radio", tone: "warning" },
    serverchan3: { icon: "smartphone", tone: "warning" },
    wxpusher: { icon: "users", tone: "success" },
    pushdeer: { icon: "bell", tone: "neutral" },
    onebot: { icon: "messageSquare", tone: "info" },
    wechat_clawbot: { icon: "messageCircle", tone: "success" },
    telegram: { icon: "send", tone: "info" },
    discord: { icon: "headphones", tone: "brand" },
    slack: { icon: "hash", tone: "brand" },
    ntfy: { icon: "terminal", tone: "success" },
    gotify: { icon: "server", tone: "info" },
    pushover: { icon: "smartphone", tone: "info" },
    custom_webhook: { icon: "webhook", tone: "neutral" },
    voice_sms_webhook: { icon: "phone", tone: "warning" },
  };

  function renderChannelBadge(channelType, size) {
    const meta = Object.prototype.hasOwnProperty.call(CHANNEL_META, channelType)
      ? CHANNEL_META[channelType]
      : { icon: "bell", tone: "neutral" };
    return (
      '<span class="entity-icon tone-' +
      safeTone(meta.tone) +
      resolveSizeClass(size) +
      '">' +
      renderUi(meta.icon) +
      "</span>"
    );
  }

  const BRIDGE_META = {
    wechat_clawbot: "messageCircle",
    feishu_ws: "send",
    dingtalk_stream: "zap",
    wecom_aibot: "briefcase",
    onebot_ws: "messageSquare",
    telegram: "send",
    tunnel: "globe",
  };

  function renderBridgeIcon(bridgeKey) {
    const iconKey = Object.prototype.hasOwnProperty.call(BRIDGE_META, bridgeKey)
      ? BRIDGE_META[bridgeKey]
      : "link";
    return '<span class="bridge-ico">' + renderUi(iconKey) + "</span>";
  }

  const WATCHER_META = {
    webpage: { icon: "globe", tone: "info" },
    json_api: { icon: "barChart", tone: "brand" },
    rss: { icon: "rss", tone: "warning" },
    gpu_idle: { icon: "cpu", tone: "success" },
    file_dir: { icon: "image", tone: "brand" },
    log_stream: { icon: "fileText", tone: "danger" },
    ssl_cert: { icon: "lock", tone: "success" },
  };

  function renderWatcherBadge(watcherType, size) {
    const meta = Object.prototype.hasOwnProperty.call(WATCHER_META, watcherType)
      ? WATCHER_META[watcherType]
      : { icon: "activity", tone: "neutral" };
    return (
      '<span class="entity-icon tone-' +
      safeTone(meta.tone) +
      resolveSizeClass(size) +
      '">' +
      renderUi(meta.icon) +
      "</span>"
    );
  }

  function renderTemplateBadge(iconKey, tone) {
    return (
      '<span class="tpl-icon-badge tone-' +
      safeTone(tone) +
      '">' +
      renderUi(iconKey) +
      "</span>"
    );
  }

  function renderToastIcon(kind) {
    let iconKey = "info";
    if (kind === "success") iconKey = "checkCircle";
    else if (kind === "error" || kind === "danger") iconKey = "alertCircle";
    else if (kind === "warning" || kind === "warn") iconKey = "alertTriangle";
    return '<span class="toast-icon">' + renderUi(iconKey) + "</span>";
  }

  function renderEmptyState(opts) {
    const o = opts || {};
    const compactClass = o.compact ? " compact" : "";
    const iconHtml = renderUi(o.icon || "inbox");
    const titleHtml = escapeHtml(o.title || "");
    const descHtml = o.desc
      ? '<div class="empty-state-desc">' + escapeHtml(o.desc) + "</div>"
      : "";
    const actionsHtml = o.actionHtml
      ? '<div class="empty-state-actions">' + String(o.actionHtml) + "</div>"
      : "";
    return (
      '<div class="empty-state' +
      compactClass +
      '">' +
      '<div class="empty-state-icon">' +
      iconHtml +
      "</div>" +
      '<div class="empty-state-title">' +
      titleHtml +
      "</div>" +
      descHtml +
      actionsHtml +
      "</div>"
    );
  }

  const LEADING_EMOJI_RE =
    /^(?:[\u{1F1E0}-\u{1F1FF}\u{1F300}-\u{1FAFF}\u{2600}-\u{27BF}\u{2300}-\u{23FF}\u{2B00}-\u{2BFF}\u{FE0F}\u{200D}]+\s*)+/u;
  const BRACKET_EMOJI_RE =
    /^((?:【[^】]{1,16}】|\[[^\]]{1,16}\])\s*)(?:[\u{1F1E0}-\u{1F1FF}\u{1F300}-\u{1FAFF}\u{2600}-\u{27BF}\u{2300}-\u{23FF}\u{2B00}-\u{2BFF}\u{FE0F}\u{200D}]+\s*)+/u;

  function cleanDisplayTitle(rawTitle) {
    const trimmed = String(rawTitle == null ? "" : rawTitle).trim();
    if (!trimmed) return "";
    let cleaned = trimmed.replace(LEADING_EMOJI_RE, "").trim();
    cleaned = cleaned.replace(BRACKET_EMOJI_RE, "$1").trim();
    return cleaned || trimmed;
  }

  window.OmniIcons = {
    ui: ui,
    renderUi: renderUi,
    CHANNEL_META: CHANNEL_META,
    renderChannelBadge: renderChannelBadge,
    BRIDGE_META: BRIDGE_META,
    renderBridgeIcon: renderBridgeIcon,
    WATCHER_META: WATCHER_META,
    renderWatcherBadge: renderWatcherBadge,
    renderTemplateBadge: renderTemplateBadge,
    renderToastIcon: renderToastIcon,
    renderEmptyState: renderEmptyState,
    cleanDisplayTitle: cleanDisplayTitle,
  };
})();
