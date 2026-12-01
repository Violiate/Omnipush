"use strict";

const {
  app,
  BrowserWindow,
  Menu,
  Notification,
  Tray,
  ipcMain,
  nativeImage,
  nativeTheme,
  shell,
} = require("electron");
const { execFileSync, spawn } = require("child_process");
const fs = require("fs");
const http = require("http");
const os = require("os");
const path = require("path");

const HOST = process.env.OMNIPUSH_HOST || "127.0.0.1";
const PORT = parseInt(process.env.OMNIPUSH_PORT || "8765", 10);
const GATEWAY_URL = `http://${HOST}:${PORT}`;
const PROJECT_ROOT = path.resolve(__dirname, "..", "..");
const IS_DEV = process.argv.includes("--dev");

// Self-contained 32x32 RGBA rounded PNG icon (zero external binary image dependency)
const EMBEDDED_TRAY_PNG_DATA_URL =
  "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAACAAAAAgCAYAAABzenr0AAADiUlEQVR42u3XXQcVWwDH4T7FmFljXszMtveMeTEvpr7SEYlEIpFIJBKJRCKRPl+3nce5PGbvPsA5i+fqf7F+i7mZO3f+P/86+1+/fm+sLMxMjAz0dLRcOHOioaaipCAnIyWQcPPyu/d//d7ZWFmYmRgZ6OlouXDmRENNRUlBTkZKICG+fyXi3oNfv++ys7GyMDMxMtDT0XLhzImGmoqSgpyMlEBCTPTgIOLeQwHsbKwszEyMDPR0tFw4c6KhpqKkICcjJZAQEz08CngkgJ2NlYWZiZGBno6WC2dOXDuZLSWQEBM9Ogp4LICdjZWFmYmRgZ6Olgvnx9cv/yfAnhJIiIkeHwU8EcDOxsrCzMTIQE9Hy4Xzk+sBuS0jJZAQEz05CngqgJ2NlYWZiZGBno6Wy9Pbr8/tGSmBhJjo6VHAMwHsbKwszEyMDPR0tFyeXQ8obDkZKYGEmOjZUcBzAexsrCzMTIwM9HS0XJ7fCLDlZKQEEmKi50cBLwSws7GyMDMxMtDT0b64fnlpK8jJSAkkxEQvjgJeCmBnY2VhZmJkoKejfXkjwFaQk5ESSIiJXh4FvBLAzsbKwszEyEBP9+r2x1faC3IyUgIJMdGro4DXAtjZWFmYmRgZ6OleXw+obCUFORkpgYSY6PVRwBsB7GysLMxMjAz0b26/vrKXFORkpAQSYqI3RwFvBbCzsbIwMzEy0L+9HlDbKkoKcjJSAgkx0dujgHcC2NlYWZiZGBne3X59ba8oKcjJSAkkxETvjgLeC2BnY2VhZmJkeH89oLHVVJQU5GSkBBJiovdHAR8EsLOxsjAzMTJ8uBFgq6koKcjJSAkkxEQfjgI+CmBnY2VhZmL8eP3yk62hpqKkICcjJZAQE308CvgkgJ2NlYWZifHTjQBbQ01FSUFORkogISb6dBTwWQA7GysLM9Pn2x/fyd5QU1FSkJOREkiIiT4fBXwRwM7GysLM9OV6wNl2oqGmoqQgJyMlkBATfTkK+CqAnY2Vhfnr7def7ScaaipKCnIyUgIJMdHXo4BvAtjZWFmYmRgZ6OlouXDmRENNRUlBTkZKICEm+nYU8F0AOxsrCzMTIwM9HS0XzpxoqKkoKcjJSAkkxETfr/wb3P0hgI2VhZmJkYGejpYLZ0401FSUFORkpAQS4h9/+DvafwpgZWFmYmSgp6PlwpkTDTUVJQU5GSmB5OcfLv9Pnr8BxLGpCMufW5UAAAAASUVORK5CYII=";

let mainWindow = null;
let tray = null;
let backendProcess = null;
let managedByElectron = false;
let isQuitting = false;
let trayHintShown = false;

function resolvePythonExecutable() {
  if (process.env.OMNIPUSH_PYTHON) {
    return process.env.OMNIPUSH_PYTHON;
  }
  const winVenv = path.join(PROJECT_ROOT, ".venv", "Scripts", "python.exe");
  if (process.platform === "win32" && fs.existsSync(winVenv)) {
    return winVenv;
  }
  const posixVenv = path.join(PROJECT_ROOT, ".venv", "bin", "python");
  if (process.platform !== "win32" && fs.existsSync(posixVenv)) {
    return posixVenv;
  }
  return process.platform === "win32" ? "python" : "python3";
}

function probeGatewayHealth(timeoutMs = 1200) {
  return new Promise((resolve) => {
    const req = http.get(
      {
        hostname: HOST,
        port: PORT,
        path: "/api/v1/health",
        timeout: timeoutMs,
      },
      (res) => {
        let raw = "";
        res.on("data", (chunk) => {
          raw += chunk;
        });
        res.on("end", () => {
          if (res.statusCode !== 200) {
            resolve(false);
            return;
          }
          try {
            const parsed = JSON.parse(raw);
            resolve(parsed && parsed.status === "ok" && parsed.service === "omnipush");
          } catch (_) {
            resolve(false);
          }
        });
      }
    );
    req.on("timeout", () => {
      req.destroy();
      resolve(false);
    });
    req.on("error", () => {
      resolve(false);
    });
  });
}

async function waitForGatewayReady(maxWaitMs = 18000) {
  const deadline = Date.now() + maxWaitMs;
  while (Date.now() < deadline) {
    const alive = await probeGatewayHealth(900);
    if (alive) return true;
    await new Promise((r) => setTimeout(r, 150));
  }
  return probeGatewayHealth(900);
}

function spawnPythonBackend() {
  const pyCmd = resolvePythonExecutable();
  const args = ["-m", "omnipush", "serve", "--host", HOST, "--port", String(PORT)];
  const childEnv = Object.assign({}, process.env, {
    PYTHONUTF8: "1",
    PYTHONIOENCODING: "utf-8",
  });
  if (app.isPackaged && !childEnv.OMNIPUSH_VERSION) {
    childEnv.OMNIPUSH_VERSION = app.getVersion();
  }
  const child = spawn(pyCmd, args, {
    cwd: PROJECT_ROOT,
    env: childEnv,
    stdio: ["ignore", "pipe", "pipe"],
    windowsHide: true,
  });

  managedByElectron = true;
  backendProcess = child;

  child.stdout.on("data", (buf) => {
    if (IS_DEV) process.stdout.write(`[omnipush-py] ${buf}`);
  });
  child.stderr.on("data", (buf) => {
    if (IS_DEV) process.stderr.write(`[omnipush-py] ${buf}`);
  });
  child.on("exit", (code) => {
    if (backendProcess === child) {
      backendProcess = null;
    }
    if (IS_DEV) {
      console.log(`[Electron] Python backend exited with code ${code}`);
    }
  });
}

function stopPythonBackend() {
  if (!backendProcess) return;
  const proc = backendProcess;
  backendProcess = null;
  try {
    if (process.platform === "win32") {
      spawn("taskkill", ["/pid", String(proc.pid), "/T", "/F"], {
        windowsHide: true,
        stdio: "ignore",
      });
    } else {
      proc.kill("SIGTERM");
    }
  } catch (_) {
    // ignore cleanup error
  }
}

async function ensureBackendRunning() {
  const alreadyHealthy = await probeGatewayHealth();
  if (alreadyHealthy) {
    managedByElectron = false;
    return true;
  }
  spawnPythonBackend();
  return waitForGatewayReady(18000);
}

async function restartPythonBackend() {
  stopPythonBackend();
  await new Promise((r) => setTimeout(r, 350));
  spawnPythonBackend();
  const ok = await waitForGatewayReady(18000);
  if (ok && mainWindow && !mainWindow.isDestroyed()) {
    mainWindow.reload();
  }
  showNativeNotification(
    "OmniPush 后端引擎",
    ok ? "Python 网关引擎已成功重启并恢复就绪。" : "后端引擎重启超时，请检查 Python 环境。"
  );
}

function ensureWindowsAumidRegistered(appId, displayName) {
  if (process.platform !== "win32" || !appId) return;
  try {
    const baseDir = path.join(process.env.LOCALAPPDATA || os.homedir(), "OmniPush");
    fs.mkdirSync(baseDir, { recursive: true });
    const iconPath = path.join(baseDir, "omnipush.png");
    if (!fs.existsSync(iconPath) || fs.statSync(iconPath).size === 0) {
      const b64 = EMBEDDED_TRAY_PNG_DATA_URL.replace(/^data:image\/png;base64,/, "");
      fs.writeFileSync(iconPath, Buffer.from(b64, "base64"));
    }
    const regKey = `HKCU\\Software\\Classes\\AppUserModelId\\${appId}`;
    const opts = { windowsHide: true, stdio: "ignore", timeout: 3000 };
    execFileSync("reg.exe", ["add", regKey, "/v", "DisplayName", "/t", "REG_SZ", "/d", displayName || "OmniPush", "/f"], opts);
    execFileSync("reg.exe", ["add", regKey, "/v", "IconUri", "/t", "REG_SZ", "/d", iconPath, "/f"], opts);
    execFileSync("reg.exe", ["add", regKey, "/v", "IconBackgroundColor", "/t", "REG_SZ", "/d", "FF18181B", "/f"], opts);
    execFileSync("reg.exe", ["add", regKey, "/v", "ShowInSettings", "/t", "REG_DWORD", "/d", "1", "/f"], opts);
  } catch (_) {
    // Non-fatal: fallback gracefully if registry write is restricted
  }
}

function showNativeNotification(title, body) {
  if (Notification.isSupported()) {
    const n = new Notification({
      title: title || "OmniPush",
      body: body || "",
      icon: nativeImage.createFromDataURL(EMBEDDED_TRAY_PNG_DATA_URL),
    });
    n.show();
  }
}

function isExternalLink(targetUrl) {
  if (!targetUrl) return false;
  if (!/^https?:\/\//i.test(targetUrl)) return false;
  if (!targetUrl.startsWith(GATEWAY_URL)) return true;
  const rel = targetUrl.slice(GATEWAY_URL.length);
  return (
    rel.startsWith("/approve/") ||
    rel.startsWith("/docs") ||
    rel.startsWith("/redoc")
  );
}

function resolveWindowBackgroundColor() {
  return nativeTheme.shouldUseDarkColors ? "#09090b" : "#f7f7f8";
}

function createMainWindow() {
  const appIcon = nativeImage.createFromDataURL(EMBEDDED_TRAY_PNG_DATA_URL);

  mainWindow = new BrowserWindow({
    width: 1360,
    height: 860,
    minWidth: 960,
    minHeight: 640,
    show: false,
    title: "OmniPush — 通用推送与智能排障中枢",
    backgroundColor: resolveWindowBackgroundColor(),
    autoHideMenuBar: true,
    icon: appIcon,
    webPreferences: {
      preload: path.join(__dirname, "preload.js"),
      contextIsolation: true,
      nodeIntegration: false,
      spellcheck: false,
    },
  });

  mainWindow.once("ready-to-show", () => {
    if (mainWindow && !mainWindow.isDestroyed()) {
      mainWindow.show();
      mainWindow.focus();
      if (IS_DEV) {
        mainWindow.webContents.openDevTools({ mode: "detach" });
      }
    }
  });

  // Intercept popups & external links -> open in OS default browser
  mainWindow.webContents.setWindowOpenHandler(({ url }) => {
    if (/^https?:\/\//i.test(url)) {
      shell.openExternal(url);
    }
    return { action: "deny" };
  });

  mainWindow.webContents.on("will-navigate", (event, url) => {
    if (isExternalLink(url)) {
      event.preventDefault();
      shell.openExternal(url);
    }
  });

  // Hide to system tray instead of killing service when clicking top-right X
  mainWindow.on("close", (event) => {
    if (!isQuitting) {
      event.preventDefault();
      mainWindow.hide();
      if (!trayHintShown) {
        trayHintShown = true;
        showNativeNotification(
          "OmniPush 已最小化至系统托盘",
          "网关服务与实时推送监听仍在后台运行，双击托盘图标可随时唤起主界面。"
        );
      }
    }
  });

  mainWindow.loadURL(`${GATEWAY_URL}/`);
}

function showMainWindow() {
  if (!mainWindow || mainWindow.isDestroyed()) {
    createMainWindow();
    return;
  }
  if (mainWindow.isMinimized()) {
    mainWindow.restore();
  }
  mainWindow.show();
  mainWindow.focus();
}

function createSystemTray() {
  const icon = nativeImage
    .createFromDataURL(EMBEDDED_TRAY_PNG_DATA_URL)
    .resize({ width: 16, height: 16 });
  tray = new Tray(icon);
  tray.setToolTip(`OmniPush 通用推送中枢 (${GATEWAY_URL})`);

  const menu = Menu.buildFromTemplate([
    {
      label: "打开 OmniPush 主控制台",
      click: () => showMainWindow(),
    },
    {
      label: "发送本机测试通知",
      click: () => {
        showNativeNotification(
          "OmniPush 桌面通知测试",
          `当前网关运行正常 (${GATEWAY_URL})，托盘守护在线！`
        );
      },
    },
    {
      label: "浏览器打开 API 文档 (/docs)",
      click: () => shell.openExternal(`${GATEWAY_URL}/docs`),
    },
    { type: "separator" },
    {
      label: "重启 Python 后端引擎",
      click: () => {
        restartPythonBackend();
      },
    },
    { type: "separator" },
    {
      label: "彻底退出 OmniPush",
      click: () => {
        isQuitting = true;
        stopPythonBackend();
        app.quit();
      },
    },
  ]);

  tray.setContextMenu(menu);
  tray.on("double-click", () => showMainWindow());
}

function registerIpcHandlers() {
  ipcMain.handle("omnipush:notify", (_event, payload) => {
    const title = (payload && payload.title) || "OmniPush";
    const body = (payload && payload.body) || "";
    showNativeNotification(title, body);
    return { ok: true };
  });

  ipcMain.handle("omnipush:open-external", async (_event, targetUrl) => {
    if (typeof targetUrl === "string" && /^https?:\/\//i.test(targetUrl)) {
      await shell.openExternal(targetUrl);
      return { ok: true };
    }
    return { ok: false, error: "Only http/https URLs are permitted." };
  });

  ipcMain.handle("omnipush:get-runtime-info", () => {
    return {
      shell: "electron",
      gatewayUrl: GATEWAY_URL,
      managedBackend: managedByElectron,
      platform: process.platform,
      electronVersion: process.versions.electron,
    };
  });
}

// Enforce single desktop shell instance
const gotLock = app.requestSingleInstanceLock();
if (!gotLock) {
  app.quit();
} else {
  app.on("second-instance", () => {
    showMainWindow();
  });

  app.whenReady().then(async () => {
    if (process.platform === "win32") {
      ensureWindowsAumidRegistered("io.omnipush.desktop", "OmniPush");
      ensureWindowsAumidRegistered("OmniPush", "OmniPush");
      app.setAppUserModelId("io.omnipush.desktop");
    }
    nativeTheme.on("updated", () => {
      if (mainWindow && !mainWindow.isDestroyed()) {
        mainWindow.setBackgroundColor(resolveWindowBackgroundColor());
      }
    });
    registerIpcHandlers();
    createSystemTray();
    await ensureBackendRunning();
    createMainWindow();
  });

  app.on("activate", () => {
    showMainWindow();
  });

  app.on("before-quit", () => {
    isQuitting = true;
    stopPythonBackend();
  });
}
