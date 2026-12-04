<div align="center">

<img src="omnipush/web/static/icon.svg" width="92" height="92" alt="OmniPush Logo" />

# OmniPush

**Self-Hosted Universal Push Hub · Zero-Code Active Watchers · NAT-Free ChatOps · Human-in-the-Loop MCP Server & Security Guard Proxy for AI Coding Agents**

<p>
  <a href="https://github.com/Violiate/Omnipush/stargazers"><img src="https://img.shields.io/github/stars/Violiate/Omnipush?style=flat-square&logo=github&color=F59E0B" alt="GitHub Stars" /></a>
  <a href="https://github.com/Violiate/Omnipush/actions/workflows/ci.yml"><img src="https://github.com/Violiate/Omnipush/actions/workflows/ci.yml/badge.svg" alt="CI" /></a>
  <img src="https://img.shields.io/badge/Python-3.10%2B-3776AB?style=flat-square&logo=python&logoColor=white" alt="Python 3.10+" />
  <img src="https://img.shields.io/badge/Channels-22%20Supported-0EA5E9?style=flat-square" alt="22 Channels" />
  <img src="https://img.shields.io/badge/NAT--Free-6%20Bridges%20%2B%20Inbox%20%2B%20IMAP-10B981?style=flat-square" alt="NAT-Free" />
  <img src="https://img.shields.io/badge/MCP-7%20Tools%20%2B%20Guard%20Proxy-8B5CF6?style=flat-square" alt="MCP Ready" />
  <img src="https://img.shields.io/badge/Tests-164%20Offline%20Tests-22C55E?style=flat-square" alt="164 Offline Tests" />
  <img src="https://img.shields.io/badge/Docker%20%26%20Desktop-Ready-2496ED?style=flat-square&logo=docker&logoColor=white" alt="Docker & Desktop" />
  <a href="./LICENSE"><img src="https://img.shields.io/badge/License-MIT-18181B?style=flat-square" alt="License MIT" /></a>
</p>

<p>
  <a href="./README.md">简体中文</a> &nbsp;·&nbsp;
  <strong>English</strong> &nbsp;|&nbsp;
  <a href="#why-omnipush">Why OmniPush</a> &nbsp;·&nbsp;
  <a href="#no-public-ip">NAT-Free Inbox &amp; IMAP</a> &nbsp;·&nbsp;
  <a href="#quick-start">60s Quick Start</a> &nbsp;·&nbsp;
  <a href="#ai-mcp">AI Remote &amp; MCP Guard</a> &nbsp;·&nbsp;
  <a href="#watchers">Active Watchers</a> &nbsp;·&nbsp;
  <a href="#bridges">NAT-Free Bridges</a> &nbsp;·&nbsp;
  <a href="#integrations">22 Channels &amp; Compat</a> &nbsp;·&nbsp;
  <a href="#faq">FAQ</a>
</p>

</div>

---

> **OmniPush in One Sentence**:
> Configure your notification channels **once** in a clean local UI—then let every script, NAS, monitoring stack, payment webhook, and autonomous AI coding agent (**Claude Code, Cursor, Codex CLI, DeepSeek Harness, Antigravity**) send rich text & image alerts, pause for your mobile approval, watch websites/GPUs/logs with zero code, and run AI-assisted diagnosis with human-approved safe Runbooks.

<div align="center">
  <img src="docs/assets/console-dashboard.png" alt="OmniPush Local Console Dashboard (Light Theme)" width="100%" />
  <p><sub>▲ Zero-CDN local web &amp; desktop console (Light / Dark themes + <code>Ctrl+K</code> command palette): live delivery feed, smart deduplication counters, active watchers &amp; pending AI approvals</sub></p>
</div>

> [!TIP]
> **Minimalist by Default (Strict Opt-In)**: Out of the box, OmniPush is a clean, lightweight personal push gateway. Advanced modules—AI diagnosis, whitelist Runbooks, active watchers, bidirectional chat bridges, storm folding, phone-call escalation, and MCP Guard Proxy—are **all disabled by default** and enabled with one click when needed. The web/desktop UI ships **100% local assets with zero external CDN dependencies**, running seamlessly offline or inside private LANs.

---

<a id="why-omnipush"></a>
## 🔥 Why Developers Use OmniPush (6 Real-World Superpowers)

### 1. 🤖 Mobile Remote Control & Security Handcuffs for AI Coding Agents
Leaving **Claude Code, Cursor, Codex CLI, or Antigravity** running long tasks while you step away brings two big headaches: **① the agent blocks on a login QR code, 2FA/CAPTCHA, or critical decision**; **② connecting database/shell/GitHub MCP servers risks hallucinated `DROP TABLE` or `rm -rf`**.
- **Human-in-the-Loop MCP (`ask_human_decision` & `ask_human_input`)**: Your AI pushes an approval card or login QR screenshot straight to your phone (**Telegram, WeChat, WeCom, DingTalk, Feishu, QQ, or Web**). Reply `1` to approve or `/code 839201` to pass a 2FA code, and the agent resumes immediately.
- **Zero-Code MCP Security Guard Proxy**: Wrap *any* third-party MCP server in one command (`python -m omnipush mcp-proxy -- npx ...`). High-risk tool calls pause for your phone confirmation. Reject with a note (*"Never delete the whole table—add a WHERE clause!"*), and the proxy returns your instruction directly to the AI so it self-corrects!

### 2. 📲 22 Push Channels Configured Once + Drop-In Legacy Compatibility
Stop rewriting webhook signing, SMTP SSL, or Bark formatting in every project:
- **Unified Multimodal Gateway**: Supports **22 channels** across international and domestic ecosystems—**Bark, Telegram, Discord, Slack, ntfy, Gotify, Pushover, SMTP Email, Voice Call / SMS Webhooks (Twilio / Spug / PushPlus Voice / SmsForwarder), Windows Native Toast, Personal WeChat (ClawBot QR), WeCom, DingTalk, Feishu/Lark, QQ (OneBot), ServerChan, PushPlus, WxPusher, PushDeer, Custom Webhook**. Supports native image/file attachments with automatic signed `/media/{token}` fallback links.
- **Zero-Code Drop-In Replacement (9 Protocols)**: Point existing scripts or NAS alerts at OmniPush instead of **Bark, Gotify, Telegram Bot API, ServerChan, ServerChan³, PushPlus, DingTalk, WeCom, or Feishu**—OmniPush speaks their native request & response formats out of the box.
- **Zero-Intrusion CLI Command Wrapper**: Prefix any long job with `python -m omnipush run -- python train.py`. Output streams normally; you get duration on success, or the last 35 lines of traceback (+ optional AI crash diagnosis) on failure.

### 3. 👀 Zero-Code 7-in-1 Active Watchers + Dead-Man's-Switch Watchdog
Monitor what matters without writing throwaway scrapers or cron scripts:
- **Webpage Monitor + AI Semantic Filter** (*"Only alert me when in stock or under $200"* — skips unchanged pages at **0 tokens**, only asks AI when content changes).
- **NVIDIA GPU Idle / Overheat Watcher** (`nvidia-smi` polling—notifies your phone when a shared lab GPU stays idle for N minutes or overheats).
- **Directory New-File / Image Push** (auto-attaches newly created PNG/JPG renders or camera snapshots straight to your phone).
- **JSON API Field Monitor · RSS/Atom Feeds · Local Log Stream Tail (rotation-safe) · HTTPS SSL Expiry Alerts** + passive `/ping/{slug}` heartbeat watchdogs.

### 4. 🌐 Zero Public IP Needed — 6 Chat Bridges, Permanent Cloud Inbox, IMAP-to-IM & Tailscale Funnel
Running on a home PC, lab workstation, or Synology/fnOS NAS behind NAT? No VPS, no port forwarding, no domain required:
- **6 NAT-Free Outbound Chat Bridges**: **Telegram Polling** (inline buttons), **Personal WeChat ClawBot** (100% local SVG QR scan + sleep fallback wake-up), **WeCom WSS**, **DingTalk Stream**, **Feishu pure-Python binary WebSocket**, **QQ OneBot v11 WS** — say *"Hi"* to auto-detect and bind yourself in one click, then send `/status`, `/recent`, `/pending`, `/dnd on|off|flush`, or `/run <runbook_id>`.
- **Permanent Cloud Inbox (Offline Catch-Up)**: One click generates a permanent public inbox URL (`ntfy`-streamed, optional `secret_pin`) that auto-detects GitHub, Stripe, Grafana, Sentry, GitLab, Uptime Kuma, LemonSqueezy & Afdian webhooks—and **buffers messages for 12 hours while your PC is off**, catching up idempotently on boot!
- **Zero-Dependency IMAP Email Forwarder (with AI Summary)**: Connect Gmail, QQ, 163, 126, Tencent Exmail, or Aliyun Mail to forward bank alerts, server emails, or legacy NAS notifications straight to WeChat/Telegram/Bark—baselines on first run (zero historical spam), extracts image attachments, and optionally uses AI to summarize emails over 200 chars.
- **No Dead `127.0.0.1` Image Links + Tailscale Funnel**: 10+ channels deliver images natively; URL-only channels can opt into an auto-expiring ephemeral cloud relay or custom image host (Lsky / SM.MS); plus one-click **Tailscale Funnel** for a permanent `https://*.ts.net` URL (alongside Cloudflare Quick Tunnel).

### 5. 🚑 AI Root-Cause Diagnosis + Human-Approved Whitelist Self-Healing (Runbooks)
- Alerts push immediately in **0 seconds**; an optional background AI agent (OpenAI-compatible APIs like OpenAI/DeepSeek/Gemini/Ollama, or local `claude`/`codex`/`dsh` CLI) inspects whitelisted logs and historical alerts via 4 read-only tools and follows up with a diagnostic report.
- **Zero Arbitrary Shell Execution**: AI can *never* synthesize raw shell commands. It can only recommend pre-approved **Runbooks** (`exec_argv` without shell injection, or controlled HTTP webhooks) for you to approve on your phone, followed by automatic `verify_url` health checks.

### 6. 📮 Built-In Multi-Password SMTP Relay (Credential Isolation & N-to-M Mail Gateway)
Most email providers (QQ, 163, Gmail, corporate mail) only give you **one app password**. Sharing that single master password across GitLab, NAS, WordPress, Grafana, and scripts means a single leak forces you to rotate every service!
- **One Real Mailbox, Unlimited Isolated Sub-Passwords**: Store your real SMTP credential(s) once inside OmniPush (opt-in, off by default), and issue a unique SMTP username + PBKDF2-hashed sub-password (`smr_...`) to each app. If one leaks, **disable or rotate it in one click**—all other services keep sending without touching a single config file!
- **Single or Multi-Upstream Outlets + Security Controls**: Route through 1 upstream or pool multiple upstreams with **pinning, automatic failover, or round-robin quota sharing**. Includes per-minute/daily quotas, recipient/domain allowlists, anti-rejection sender rewriting (`Reply-To` preservation), STARTTLS/SSL support, CVE-2023-51764 anti-smuggling hardening, metadata audit logs, and optional **SMTP-to-Push** bridging straight to WeChat/Telegram/Bark!

---

## 🎬 See It in Action

```text
[Local Terminal] Claude Code calls a third-party PostgreSQL MCP server:
  ▶ tool: query_sql("DELETE FROM orders;")

[OmniPush MCP Guard] 🛡️ Matched high-risk rule (*delete* / DELETE). Execution paused & sent to phone!

[Your Phone Chat (Telegram / WeChat / DingTalk / Feishu / QQ)]
  🤖 [High-Risk Action Pending #a8f3]
     Upstream MCP: prod-postgres
     Arguments: DELETE FROM orders;
     💡 Reply `1` to allow, `2` to deny, or `/reject a8f3 <instruction>` to guide the AI

  👤 You: /reject a8f3 Never run an unfiltered DELETE. Back up first and add WHERE status = 'expired'.

[OmniPush MCP Guard] ↩️ Blocked upstream call and returned your note as tool feedback to Claude Code!
[Claude Code] Received human feedback — rewriting query with a backup step and WHERE clause...
```

```mermaid
sequenceDiagram
    participant AI as AI Agent (Claude Code / Cursor / Codex)
    participant Guard as OmniPush Gateway & MCP Guard
    participant Phone as Your Phone (TG / WeChat / DingTalk / Feishu / Web)

    AI->>Guard: High-risk MCP tool call / ask_human_decision / ask_human_input
    Note over AI: Suspended safely until human responds
    Guard->>Phone: NAT-free push card / QR screenshot / quick-reply instructions
    Phone->>Guard: Tap button or reply 1 / 2 / "/code 839201" / rejection note
    Guard->>AI: Instant wake-up: execute safely or return corrective instruction
```

---

## 🆚 How OmniPush Compares

| Feature | **OmniPush 2.0** | Cloud Push<br>*(ServerChan / PushPlus)* | One-Way Self-Hosted<br>*(Gotify / ntfy / Bark)* | Notification Libs<br>*(Apprise)* |
| :--- | :---: | :---: | :---: | :---: |
| **Open-Source Self-Hosted / Local SQLite** | ✅ | ❌ | ✅ | ✅ |
| **22 Channels (Global + WeChat/DingTalk/Feishu/Voice)** | ✅ | ⚠️ *(WeChat-centric)* | ❌ *(Dedicated app)* | ⚠️ *(Limited CN/WeChat)* |
| **Drop-In Legacy Protocol Emulation (9 Protocols)** | ✅ | ❌ | ❌ | ❌ |
| **Smart Mask Dedup · Storm Folding · Ack Call Escalation** | ✅ | ❌ | ❌ | ❌ |
| **Zero-Code Active Watchers (AI Web / GPU / Logs / SSL)** | ✅ | ❌ | ❌ | ❌ |
| **NAT-Free Bidirectional Approval & ChatOps (6 Bridges)** | ✅ | ❌ | ❌ | ❌ |
| **NAT-Free Permanent Cloud Inbox & IMAP-to-IM (with AI Summary)** | ✅ *(Offline catch-up)* | ❌ | ❌ | ❌ |
| **Multi-Password SMTP Relay (Credential Isolation · Failover · Allowlist)** | ✅ *(N-to-M + TLS)* | ❌ | ❌ | ❌ |
| **Dead-Link-Free Mobile Images (10+ Native + Relay + Tailscale)** | ✅ | ❌ | ⚠️ *(Needs public URL)* | ❌ |
| **MCP Server for AI Agents (Decision + Form/2FA Input)** | ✅ *(7 Tools)* | ❌ | ❌ | ❌ |
| **Zero-Code MCP Security Guard Proxy (Firewall)** | ✅ | ❌ | ❌ | ❌ |
| **AI Crash Diagnosis + Safe Whitelist Runbooks** | ✅ | ❌ | ❌ | ❌ |
| **Lightweight Desktop Tray App + Docker NAS Ready** | ✅ *(Zero CDN)* | ❌ | ⚠️ *(Server/App only)* | ❌ *(CLI/Library)* |

---

<a id="quick-start"></a>
## ⚡ 60-Second Quick Start

Requires **Python 3.10+** or **Docker**:

### Option A: Lightweight Desktop Client (Zero Electron Bloat, Recommended for PC)
```bash
git clone https://github.com/Violiate/Omnipush.git
cd Omnipush
pip install -r requirements.txt

# Windows: double-click start_desktop.bat, or run:
python -m omnipush desktop
```
> Launches the local `8765` gateway, opens a clean standalone Chrome/Edge `--app` window, and sits in your Windows system tray. Built-in 3-step onboarding lets you test native desktop notifications before adding any keys.

### Option B: Docker / Docker Compose (Synology / fnOS / 1Panel / Homelab / Linux VPS)
```bash
# Option 1: Pull multi-arch image directly (amd64 + arm64, published on release tags)
docker run -d --name omnipush --restart unless-stopped \
  -p 8765:8765 -v ./data:/app/data -e TZ=Asia/Shanghai \
  ghcr.io/violiate/omnipush:latest

# Option 2: Build locally with Docker Compose
git clone https://github.com/Violiate/Omnipush.git
cd Omnipush
docker compose up -d --build
```
Open `http://<YOUR_SERVER_IP>:8765`.
> [!IMPORTANT]
> When exposing OmniPush on a LAN or public network (`0.0.0.0`), generate a master `API Key` in the console security panel (or set `OMNIPUSH_API_KEY` in `docker-compose.yml`). Loopback (`127.0.0.1`) requests are passwordless by default.

### Option C: Standalone Electron Desktop App (Build `.exe`)
```bash
cd desktop/electron && npm install && npm start
# Build Windows NSIS installer & portable .exe:
npm run dist
```

---

### 🚀 Send Your First Notification in 10 Seconds

```bash
# 1. One-line URL push
curl "http://127.0.0.1:8765/push/Training%20Done/Epoch%2050%20finished%20with%20loss%200.023?level=success"

# 2. Wrap any CLI command (live terminal output + duration on success, last 35 crash lines on failure)
python -m omnipush run -- python train.py --epochs 50
python -m omnipush run --only-on-failure -- npm run build

# 3. Direct CLI send
python -m omnipush send --title "Backup Complete" --content "PostgreSQL snapshot archived." --level success
```

**Python with image attachment, Ack escalation & AI diagnosis:**
```python
import requests

requests.post("http://127.0.0.1:8765/api/v1/push", json={
    "title": "Payment API Spike",
    "content": "### Error rate hit 12%\n- Service: `payment-api`\n- Ack within 3m or escalate to voice call",
    "level": "critical",
    "require_ack": True,     # Adds /ack/{token}; escalates to Voice/SMS or critical Bark if unacknowledged
    "analyze": True,         # Triggers background AI log diagnosis
    "attachments": [{"kind": "image", "filename": "latency.png", "url": "https://example.com/latency.png"}],
})
```

---

<a id="ai-mcp"></a>
## 🤖 AI Coding Agent Integration (MCP Server & Security Guard Proxy)

Open **"AI & MCP Guard"** in the console for one-click config generation with auto-detected local Python paths.

### 1. Built-In Bidirectional MCP Server (7 Tools)
| Tool Name | Description |
| :--- | :--- |
| `send_notification` | Send Markdown/HTML/text progress or error alerts to phone/desktop |
| `ask_human_decision` | Push an interactive approval card and suspend until human decides |
| `ask_human_input` | Push a QR screenshot + dynamic form fields and wait for 2FA/CAPTCHA/input |
| `list_push_channels` | List active notification channels and routing profiles |
| `get_recent_notifications` | Retrieve recent alerts and delivery history for context |
| `flush_dnd_digest` | Immediately flush queued Do-Not-Disturb digest messages |
| `trigger_agent_diagnosis` | Trigger backend AI root-cause diagnosis on a specific alert |

<details open>
<summary><b>Claude Desktop / Cursor / Claude Code / Antigravity (JSON · stdio)</b></summary>

```json
{
  "mcpServers": {
    "omnipush": {
      "command": "python",
      "args": ["-m", "omnipush", "mcp"],
      "cwd": "/path/to/OmniPush",
      "env": {
        "PYTHONPATH": "/path/to/OmniPush",
        "OMNIPUSH_SERVER_URL": "http://127.0.0.1:8765"
      }
    }
  }
}
```
</details>

<details>
<summary><b>OpenAI Codex CLI (TOML) · DeepSeek Harness (YAML) · Remote HTTP / SSE</b></summary>

**OpenAI Codex CLI (`~/.codex/config.toml` or `codex mcp add omnipush -- python -m omnipush.mcp`):**
```toml
[mcp_servers.omnipush]
command = "python"
args = ["-m", "omnipush.mcp"]
cwd = "/path/to/OmniPush"

[mcp_servers.omnipush.env]
PYTHONPATH = "/path/to/OmniPush"
OMNIPUSH_SERVER_URL = "http://127.0.0.1:8765"
```

**DeepSeek Harness (`dsh` YAML):**
```yaml
- id: mcp-omnipush
  name: '@deepseek-ai/dsh-mcp-client'
  config:
    serverName: omnipush
    transport: streamable-http
    url: "http://127.0.0.1:8765/mcp"
```

**Remote Streamable HTTP (also supports legacy `/mcp/sse`):**
```json
{
  "mcpServers": {
    "omnipush": {
      "type": "http",
      "url": "http://YOUR_SERVER_IP:8765/mcp",
      "headers": {
        "Authorization": "Bearer YOUR_API_KEY"
      }
    }
  }
}
```
</details>

### 2. Zero-Code MCP Security Guard Proxy
Place OmniPush in front of any risky upstream MCP server (PostgreSQL, Filesystem, SSH, GitHub) with `fnmatch` tool patterns + argument regex rules (`allow` / `deny` / `require_approval`):

```bash
# Zero-config stdio wrapper (intercepts destructive patterns out of the box)
python -m omnipush mcp-proxy -- npx -y @modelcontextprotocol/server-postgres postgres://...

# Load custom rules saved in the OmniPush UI
python -m omnipush mcp-proxy --upstream my-postgres-mcp

# HTTP Guard Proxy endpoint for remote MCP clients:
# http://127.0.0.1:8765/mcp/proxy/<upstream_id>
```

<div align="center">
  <img src="docs/assets/console-mcp-guard.png" alt="OmniPush Dark Mode: AI MCP Config & Security Guard Proxy" width="100%" />
  <p><sub>▲ Dark mode AI &amp; MCP workbench: one-click configs for Cursor / Claude Code / Codex / DeepSeek Harness, plus live intercepted actions &amp; 2FA input approvals</sub></p>
</div>

<div align="center">
  <img src="docs/assets/mobile-approvals.png" alt="OmniPush Mobile Approval Pages: MCP Guard Interception & 2FA Form Relay (Light & Auto Dark Mode)" width="88%" />
  <p><sub>▲ Live mobile confirmation cards (auto Light / Dark mode): left blocks an unfiltered <code>DELETE FROM orders;</code> (rejection notes route straight back to the AI to self-correct); right relays 2FA OTP codes &amp; target env to Claude Code</sub></p>
</div>

---

<a id="watchers"></a>
## 👀 Zero-Code Active Watchers & Heartbeat Watchdogs

Configure visually and verify immediately with **"Test Run"**:

| Watcher | Type | What It Monitors |
| :--- | :--- | :--- |
| **Webpage + AI Semantic** | `webpage` | Strips `<script>/<style>/<svg>`, hashes clean text (**0 tokens when unchanged**), optionally asks AI to judge natural-language conditions on change |
| **NVIDIA GPU Idle / Temp** | `gpu_idle` | Async `nvidia-smi`: alerts once when VRAM stays idle for N minutes (time to launch training!) or when GPU overheats |
| **Folder New File / Image** | `file_dir` | Baselines existing files, then pushes newly stabilized files—auto-attaching `.png/.jpg/.webp/.gif` originals to your phone |
| **Local Log Stream Tail** | `log_stream` | Byte-offset tailing (rotation-safe) matching `ERROR`/`Traceback`/`OOM` regexes; optionally triggers AI diagnosis |
| **JSON API Field** | `json_api` | Dot-path extraction (`data.price`, `items.0.stock`) with `<`, `<=`, `>`, `>=`, `==`, `!=`, `contains`, `changed` |
| **RSS / Atom Feed** | `rss` | Stdlib XXE-safe XML parser tracking new entries |
| **HTTPS SSL Expiry** | `ssl_cert` | Daily warning when TLS certificate remaining days drop below threshold (default 14 days) |
| **Heartbeat Watchdog** | `/ping` | Add `curl http://gateway:8765/ping/daily-backup` to cron jobs—alerts if missed, notifies when recovered |

> External URL watchers enforce SSRF protection by default (cloud metadata `169.254.169.254` is always blocked; LAN targets can be explicitly opted in for homelab NAS/routers).

<div align="center">
  <img src="docs/assets/console-watchers.png" alt="OmniPush Zero-Code Active Watchers Panel" width="100%" />
  <p><sub>▲ Zero-code Active Watchers: NVIDIA A100 idle monitor, AI semantic webpage watcher (0 tokens when unchanged), API log tailing, SSL expiry alerts, folder image push &amp; JSON metrics</sub></p>
</div>

---

<a id="bridges"></a>
## 💬 6 NAT-Free Bidirectional Chat Bridges & Phone ChatOps

All 6 bridges connect outbound via WebSocket or long polling—**no public IP or port forwarding required**:

- **Telegram Polling Bridge** — native Inline Keyboard approve/reject buttons + independent proxy support
- **Personal WeChat (Official ClawBot)** — 100% local JS SVG QR code login + automatic fallback wake-up channel when session sleeps
- **WeCom Smart Bot WSS** — outbound WebSocket with auto-heartbeat
- **DingTalk Stream Bridge** — official Stream WebSocket with native message Ack
- **Feishu / Lark WebSocket** — pure-Python `pbbp2` binary protobuf framing (zero heavy SDKs)
- **QQ OneBot v11 WS** — forward & reverse WebSocket (`/api/v1/bridges/onebot/ws`) for NapCat / Lagrange
- **Tailscale Funnel (Recommended)** — one-click permanent `https://<host>.ts.net` HTTPS URL (automatically restores previous `public_base_url` on stop)
- **Cloudflared Quick Tunnel** — zero-account `https://xxx.trycloudflare.com` fallback for remote mobile approvals & `/media` previews

<a id="no-public-ip"></a>
### ☁️ NAT-Free Permanent Cloud Inbox, IMAP Email Forwarding & 5G Image Delivery
- **Permanent Cloud Inbox (`CloudMailboxReceiver`)**: One-click permanent outbound-streamed webhook URL (`ntfy.sh` or self-hosted) with 12-hour offline catch-up, idempotent dedup, optional `secret_pin`, and automatic provider detection (GitHub, Stripe, Grafana, Sentry, GitLab, Uptime Kuma, LemonSqueezy, Afdian).
- **Zero-Dependency IMAP Forwarder (`ImapEmailReceiver`)**: Stdlib `imaplib` with presets for Gmail, QQ, 163/126 (with RFC 2971 `ID` handshake), Tencent Exmail, and Aliyun Mail; baselines UID on first run (never spams old emails), filters by keywords, forwards image attachments (<=2MB), and optionally summarizes long emails (>200 chars) via AI.
- **No `127.0.0.1` Dead Media Links**: Automatically suppresses unreachable loopback URLs; delivers images natively across 10+ channels (WeCom Webhook & App, Feishu native image cards, QQ OneBot, Telegram, Discord, ntfy, PushPlus/WxPusher inline images, SMTP) and offers an opt-in auto-expiring cloud relay or custom image host (Lsky / SM.MS) for URL-only channels.

**ChatOps Commands (whitelisted senders only):**
`1` / `approve` · `2` / `reject` · `/code <otp>` · `/input key=val` · `/pending` · `/approve <id> [note]` · `/reject <id> [reason]` · `/status` · `/recent` · `/dnd on|off|flush` · `/run <runbook_id>` · `/help`

---

## 🛡️ Reliability, Anti-Spam, Escalation & Multi-Tenant Essentials

- **Smart Mask Deduplication (`smart`)**: Normalizes timestamps, UUIDs, TraceIDs, and long hex hashes before fingerprinting so crashing loops never spam your phone.
- **Alert Storm Guard**: Automatically buffers burst floods and delivers a single clean digest when the window closes (or on manual flush).
- **Quiet Hours (DND) + Failover + Ack Escalation**: Buffers low-priority noise overnight; critical `require_ack=true` alerts attach `/ack/{token}` and automatically escalate to **Voice Call / SMS Webhooks** or critical Bark ringtones if unacknowledged.
- **Per-App Sub-Tokens (`opk_...`) & Topic Subscriptions**: Issue rate-limited, revocable app tokens; share `/subscribe/{slug}` so teammates self-subscribe (and `/unsubscribe/{token}` anytime).
- **Redacted Full Backup v2.1**: One-click export/import with optional secret masking and smart secret preservation during restore.

---

<a id="integrations"></a>
## 🔌 22 Push Channels · 12 Native Webhooks · 9 Drop-In Protocols

<details>
<summary><b>📋 Expand: All 22 Supported Push Channels</b></summary>

- **International & Self-Hosted (7)**: `bark` (iOS), `telegram` (`tg`), `discord`, `slack`, `ntfy`, `gotify`, `pushover`
- **Chinese Ecosystem (11)**: `wechat_clawbot` (Personal WeChat QR), `dingtalk`, `feishu` (`lark`), `wecom_webhook`, `wecom_app`, `pushplus`, `serverchan_turbo`, `serverchan3`, `wxpusher`, `pushdeer`, `onebot` (QQ / NapCat / Lagrange)
- **System, Escalation & Custom (4)**: `voice_sms_webhook` (`twilio_call` / `spug_voice` / `pushplus_voice` / `sms_forwarder` / `custom_template`), `smtp` (HTML + MIME attachments), `desktop_toast` (Windows WinRT), `custom_webhook` (JSON-safe templates)

</details>

<details>
<summary><b>🔗 Expand: 12 Built-In Ecosystem Webhook Endpoints</b></summary>

| Category | Platform | Endpoint Path |
| :--- | :--- | :--- |
| **DevOps** | GitHub / GitLab | `/api/v1/webhooks/github` · `/api/v1/webhooks/gitlab` |
| **Monitoring** | Grafana & Alertmanager / Uptime Kuma / Sentry / QingLong | `/api/v1/webhooks/grafana` · `/uptime_kuma` · `/sentry` · `/qinglong` |
| **Payments** | Stripe / LemonSqueezy / Afdian | `/api/v1/webhooks/stripe` · `/lemonsqueezy` · `/afdian` |
| **NAS & Smart Home** | Synology DSM / fnOS / Home Assistant | `/api/v1/webhooks/synology` · `/fnos` · `/home_assistant` |

*(Append `?token=YOUR_KEY&profile=YOUR_PROFILE` if remote auth/routing is needed.)*

</details>

<details>
<summary><b>🔄 Expand: 9 Drop-In Legacy Push Protocol Emulators</b></summary>

Swap only the hostname to your OmniPush address (use `token@profile` in single-token fields to target a specific routing group):

| Legacy Protocol | Drop-In OmniPush Endpoint |
| :--- | :--- |
| **Bark** | `http://<host>:8765/bark` (`/bark/push`, `/bark/{key}/{title}/{body}`) |
| **Gotify** | `http://<host>:8765/message?token={key}` (or `X-Gotify-Key`) |
| **Telegram Bot Proxy** | `http://<host>:8765/bot{key}/sendMessage` |
| **ServerChan Turbo / SC3** | `/{key}.send` · `/send/{key}.send` |
| **PushPlus** | `/send` |
| **DingTalk / WeCom / Feishu Bots** | `/robot/send?access_token={key}` · `/cgi-bin/webhook/send?key={key}` · `/open-apis/bot/v2/hook/{key}` |

</details>

<details>
<summary><b>🛠️ Expand: All 6 CLI Subcommands & Running Tests</b></summary>

```bash
python -m omnipush desktop                             # Local gateway + Chrome/Edge app window + system tray
python -m omnipush serve --host 0.0.0.0 --port 8765    # Headless FastAPI server (Docker / NAS / VPS)
python -m omnipush mcp                                 # Bidirectional MCP server over stdio
python -m omnipush send --title "Hi" --content "Done"  # Send a notification from CLI
python -m omnipush run -- python train.py              # Wrap any command with live output & failure traceback push
python -m omnipush mcp-proxy -- <upstream_mcp_cmd>     # Zero-code MCP Security Guard Proxy (or --upstream <id>)

# Run all 154 offline unit tests (Stages 1–12):
python -m unittest discover -s tests -v
```

</details>

---

<a id="faq"></a>
## ❓ FAQ

**Do I need a public IP or domain for mobile approvals and ChatOps?**
> **No.** All 6 bidirectional bridges connect outbound via WebSocket or long polling. You can approve AI actions, send 2FA codes, and run ChatOps commands from anywhere behind NAT. Need mobile browser previews for `/media` attachments? Toggle the built-in Cloudflared temporary tunnel in one click.

**Is AI self-healing safe? Can an LLM run arbitrary shell commands?**
> **Never.** AI diagnosis only uses 4 read-only tools. Self-healing is strictly limited to administrator-vetted **Runbooks** (`exec_argv` without shell interpolation, or explicit HTTP webhooks) and requires your manual mobile approval by default.

**Does the UI require internet access or external CDNs?**
> **No.** Everything—including icons, fonts fallback, command palette (`Ctrl+K`), light/dark themes, and the QR code SVG generator—is bundled locally with zero external CDN requests.

---

<details>
<summary><b>📈 Star History</b></summary>
<br/>

[![Star History Chart](https://api.star-history.com/svg?repos=Violiate/Omnipush&type=Date)](https://star-history.com/#Violiate/Omnipush&Date)

</details>

---

## 🙏 Community & Links

- **[LINUX DO](https://linux.do)** — Thanks to the LINUX DO open-source developer community for feedback and support.

---

<div align="center">

**If OmniPush saved you from babysitting a training job at 3 AM or blocked a rogue AI database delete, please give it a ⭐ Star!**

Licensed under the **MIT License** · See [CONTRIBUTING.md](./CONTRIBUTING.md) — PRs & new channel plugins are always welcome!

</div>
