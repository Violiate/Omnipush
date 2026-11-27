# 参与贡献 / Contributing to OmniPush

非常欢迎任何形式的贡献！无论是修复一个 Bug、补充文档、还是新增一个推送渠道、Webhook 适配器或主动感知器，我们都非常期待你的 Pull Request。

Contributions of all kinds are warmly welcome—bug fixes, docs improvements, new push channels, webhook adapters, or active watchers!

---

## 🛠️ 本地开发环境 / Local Setup

```bash
# 1. 克隆并安装依赖（推荐 Python 3.10+）
pip install -r requirements.txt

# 2. 运行全量 154 项无外网单元测试
python -m unittest discover -s tests -v

# 3. 启动本地开发服务（带自动重载）
python -m omnipush serve --host 127.0.0.1 --port 8765 --reload
```

---

## 🔌 如何新增一个推送渠道？/ Adding a New Push Channel

OmniPush 的推送渠道采用声明式插件架构，新增渠道后 **Web/桌面端配置表单会自动渲染**，无需手写前端表单代码：

1. 在 `omnipush/channels/` 对应分类文件（`domestic.py` / `international.py` / `system_custom.py`）中继承 `BaseChannel`。
2. 声明 `spec = ChannelSpec(...)`（包括 `channel_type`、`display_name`、`category`、`aliases` 和 `config_fields`），使用 `@register_channel` 装饰器完成注册。
3. 实现异步 `async def send(self, message, instance, ...)` 方法（可使用 `self.build_media_fallback_lines(...)` 优雅处理媒体附件降级）。
4. 在 `tests/` 中补充对应的离线 mock 单元测试，确保不依赖真实外网即可通过测试。

---

## 🔗 如何新增一个 Webhook 适配器？/ Adding a Webhook Adapter

1. 在 `omnipush/server/webhooks.py` 中编写 `_parse_<platform>_webhook(payload, headers)` 解析函数，并在适配器映射表中注册。
2. 遵循零外链安全规范，URL 统一通过 `_clean_url(...)` 清洗防注入。
3. 在 `tests/` 中补充至少 1 个代表性事件负载的单元测试。

---

## ✅ 提交 PR 前检查清单 / Pre-PR Checklist

- [ ] 运行 `python -m unittest discover -s tests -v` 全部通过（0 外部网络依赖）。
- [ ] 不引入任何外部 CDN 字体、脚本或样式链接（保持前端 100% 本地资产）。
- [ ] 不提交任何个人密钥、`data/*.db` 或 `.env` 敏感文件。
- [ ] 如新增安全相关或高阶功能，保持 **默认关闭（Opt-In）** 原则。
