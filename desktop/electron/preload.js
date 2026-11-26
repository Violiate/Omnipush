"use strict";

const { contextBridge, ipcRenderer } = require("electron");

contextBridge.exposeInMainWorld("omnipushDesktop", {
  isElectron: true,
  shell: "Electron Desktop Shell",
  platform: process.platform,
  versions: {
    electron: process.versions.electron,
    chrome: process.versions.chrome,
    node: process.versions.node,
  },
  notify: function (title, body) {
    return ipcRenderer.invoke("omnipush:notify", {
      title: String(title || "OmniPush"),
      body: String(body || ""),
    });
  },
  openExternal: function (url) {
    return ipcRenderer.invoke("omnipush:open-external", String(url || ""));
  },
  getRuntimeInfo: function () {
    return ipcRenderer.invoke("omnipush:get-runtime-info");
  },
});
