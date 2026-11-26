# OmniPush Electron 跨平台桌面客户端壳 (`desktop/electron`)

本目录提供 **模式 B：标准 Electron 跨平台独立桌面客户端壳**。对于无需安装 Node.js 的超轻量秒开体验，可直接使用根目录 `start_desktop.bat` 或 `python -m omnipush desktop`（模式 A：本机 Chrome/Edge `--app` 壳 + Win32 原生托盘）。

---

## 核心特性

1. **后端网关自动探测与子进程托管**：
   - 启动时自动探测 `http://127.0.0.1:8765/api/v1/health`（可通过环境变量 `OMNIPUSH_PORT` 自定义端口）；
   - 若本机尚未运行网关，自动通过 `child_process.spawn` 拉起项目根目录下的 `python -m omnipush serve`，待健康检查就绪后无白屏闪烁呈现主界面；
   - 彻底退出客户端时自动清理托管的 Python 子进程树。
2. **系统托盘后台常驻**：
   - 内置自包含 Base64 PNG 托盘图标（零外部二进制资源强依赖）；
   - 点击窗口右上角关闭按钮默认隐藏至系统托盘保活，双击托盘图标秒级唤起；
   - 右键托盘菜单支持：**打开主控制台**、**发送本机测试通知**、**打开 `/docs` API 文档**、**重启 Python 后端引擎**、**彻底退出**。
3. **安全上下文隔离 (`contextIsolation: true`)**：
   - `preload.js` 通过 `contextBridge` 暴露 `window.omnipushDesktop`，Web 控制台自动识别并在顶部状态栏点亮 **⚡ Electron Desktop Shell** 专属徽章；
   - 外部链接与手机审批页预览自动交由系统默认浏览器安全打开（`shell.openExternal`）。

---

## 开发运行命令

确保项目根目录已安装 Python 依赖（`pip install -r requirements.txt`），且本机已安装 Node.js 18+：

```bash
cd desktop/electron
npm install
npm start
```

开启开发者调试工具运行：

```bash
npm run dev
```

可选环境变量：
- `OMNIPUSH_PORT`：指定本地网关监听端口（默认 `8765`）
- `OMNIPUSH_PYTHON`：指定特定的 Python 解释器绝对路径（默认优先自动识别根目录 `.venv` 虚拟环境）

---

## 打包独立安装包 (Windows NSIS & Portable)

```bash
cd desktop/electron
npm run dist
```

打包产物将输出至 `desktop/electron/dist/` 目录，包含：
- Windows NSIS 安装向导程序（支持自定义安装路径与桌面快捷方式）
- Windows Portable 单文件免安装便携版
