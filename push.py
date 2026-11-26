from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import os
import smtplib
import time
import urllib.parse
from email.header import Header
from email.mime.text import MIMEText
from email.utils import formataddr
from typing import Any, Dict, List, Optional, Tuple, Union

try:
    import requests
except ImportError:  # pragma: no cover
    requests = None  # type: ignore[assignment]

# 兼容 loguru：如果其他项目未安装 loguru，自动回退到标准库 logging，保证单文件零额外依赖即可移植
try:
    from loguru import logger
except ImportError:  # pragma: no cover
    logger = logging.getLogger("PushService")
    if not logger.handlers:
        _handler = logging.StreamHandler()
        _handler.setFormatter(
            logging.Formatter("[%(asctime)s] [%(levelname)s] %(message)s")
        )
        logger.addHandler(_handler)
        logger.setLevel(logging.INFO)

# 尝试加载 OmniPush 异步全渠道核心引擎；若单文件独立拷贝至外部裸项目则优雅回退内置实现
try:
    from omnipush.channels import resolve_channel_type
    from omnipush.engine import OmniPushEngine
    from omnipush.models import (
        ChannelInstance,
        MessageFormat,
        MessageLevel,
        PushMessage,
    )

    _OMNIPUSH_AVAILABLE = True
except ImportError:
    _OMNIPUSH_AVAILABLE = False


def _parse_bool(val: Any, default: bool = False) -> bool:
    if val is None or val == "":
        return default
    if isinstance(val, bool):
        return val
    if isinstance(val, (int, float)):
        return bool(val)
    s = str(val).strip().lower()
    if s in ("1", "true", "yes", "on"):
        return True
    if s in ("0", "false", "no", "off"):
        return False
    return default


class PUSH:
    """
    通用消息推送类（OmniPush 100% 向后兼容门面 + 单文件独立移植回退层）。

    - 在包含 `omnipush` 核心包的环境中，自动驱动 20 种全生态异步并发渠道；
    - 单独将 `push.py` 复制到无 `omnipush` 的裸目录时，自动无缝回退内置实现保障原有 6 大渠道照常工作。

    支持配置优先级（从高到低）：
    1. 初始化时传入 `config` 字典或关键字参数：`PUSH(config={...})` 或 `PUSH(feishu_token="xxx")`
    2. 环境变量自动读取（如 `PUSH_BARK_TOKEN`、`PUSH_FEISHU_TOKEN`、`PUSH_NTFY_TOPIC` 等）
    """

    DEFAULT_HEADERS = {
        "Content-Type": "application/json;charset=utf-8",
    }

    def __init__(
        self,
        config: Optional[Dict[str, Any]] = None,
        title: str = "有新推送消息",
        timeout: int = 10,
        **kwargs: Any,
    ):
        merged_config: Dict[str, Any] = {}
        if isinstance(config, dict):
            merged_config.update(config)
        merged_config.update(kwargs)
        self.config = merged_config

        self.title: str = str(self._get_conf("title", default=title))
        self.timeout: int = int(self._get_conf("timeout", default=timeout))
        self.headers: Dict[str, str] = self.DEFAULT_HEADERS.copy()
        self.message: str = ""

        # ==================== 原有 6 大渠道实例属性（100% 保留） ====================
        self.dingding_token: str = self._get_conf_multi(
            "dingding_token", "dingtalk_token"
        )
        self.dingding_secret: str = self._get_conf_multi(
            "dingding_secret", "dingtalk_secret"
        )

        self.pushplus_token: str = self._get_conf("pushplus_token")
        self.pushplus_topic: str = self._get_conf("pushplus_topic")
        self.pushplus_template: str = self._get_conf(
            "pushplus_template", default="markdown"
        )

        self.wx_token: str = self._get_conf_multi("wx_token", "wecom_webhook_token")
        self.ftqq_token: str = self._get_conf_multi("ftqq_token", "serverchan_token")

        self.bark_token: str = self._get_conf("bark_token")
        self.bark_server: str = str(
            self._get_conf("bark_server", default="https://api.day.app")
        ).rstrip("/")
        self.bark_group: str = self._get_conf("bark_group", default="默认分组")
        self.bark_icon: str = self._get_conf("bark_icon", default="")
        self.bark_level: str = self._get_conf("bark_level", default="timeSensitive")
        self.bark_sound: str = self._get_conf("bark_sound", default="")
        self.bark_url: str = self._get_conf("bark_url", default="")

        self.smtp_mail_host: str = self._get_conf("smtp_mail_host")
        self.smtp_mail_port: int = int(self._get_conf("smtp_mail_port", default=465))
        self.smtp_use_ssl: bool = _parse_bool(
            self._get_conf("smtp_use_ssl", default=None),
            default=(self.smtp_mail_port == 465),
        )
        self.smtp_mail_user: str = self._get_conf("smtp_mail_user")
        self.smtp_mail_pass: str = self._get_conf("smtp_mail_pass")
        self.smtp_sender: str = self._get_conf(
            "smtp_sender", default=self.smtp_mail_user
        )
        self.smtp_receivers: Union[str, List[str]] = self._get_conf(
            "smtp_receivers", default=""
        )

        # ==================== Stage 1 新增 14 大全生态渠道属性 ====================
        self.feishu_token: str = self._get_conf_multi("feishu_token", "lark_token")
        self.feishu_secret: str = self._get_conf_multi("feishu_secret", "lark_secret")

        self.wecom_corpid: str = self._get_conf("wecom_corpid")
        self.wecom_corpsecret: str = self._get_conf("wecom_corpsecret")
        self.wecom_agentid: str = str(self._get_conf("wecom_agentid", default=""))
        self.wecom_touser: str = self._get_conf("wecom_touser", default="@all")
        self.wecom_base_url: str = self._get_conf(
            "wecom_base_url", default="https://qyapi.weixin.qq.com"
        )

        self.sc3_sendkey: str = self._get_conf_multi(
            "sc3_sendkey", "serverchan3_sendkey"
        )
        self.sc3_tags: Any = self._get_conf("sc3_tags", default="")
        self.sc3_short: str = self._get_conf("sc3_short", default="")
        self.sc3_api_url: str = self._get_conf("sc3_api_url", default="")

        self.wxpusher_token: str = self._get_conf_multi(
            "wxpusher_token", "wxpusher_app_token"
        )
        self.wxpusher_uids: Any = self._get_conf("wxpusher_uids", default="")
        self.wxpusher_topic_ids: Any = self._get_conf("wxpusher_topic_ids", default="")
        self.wxpusher_url: str = self._get_conf("wxpusher_url", default="")

        self.pushdeer_key: str = self._get_conf_multi(
            "pushdeer_key", "pushdeer_pushkey"
        )
        self.pushdeer_server: str = self._get_conf(
            "pushdeer_server", default="https://api2.pushdeer.com"
        )

        self.onebot_url: str = self._get_conf("onebot_url")
        self.onebot_token: str = self._get_conf_multi(
            "onebot_token", "onebot_access_token"
        )
        self.onebot_user_id: str = str(self._get_conf("onebot_user_id", default=""))
        self.onebot_group_id: str = str(self._get_conf("onebot_group_id", default=""))

        self.telegram_bot_token: str = self._get_conf_multi(
            "telegram_bot_token", "tg_bot_token"
        )
        self.telegram_chat_id: str = str(
            self._get_conf_multi("telegram_chat_id", "tg_chat_id")
        )
        self.telegram_proxy: str = self._get_conf_multi("telegram_proxy", "tg_proxy")
        self.telegram_api_base: str = self._get_conf(
            "telegram_api_base", default="https://api.telegram.org"
        )

        self.discord_webhook: str = self._get_conf_multi(
            "discord_webhook", "discord_webhook_url"
        )
        self.discord_username: str = self._get_conf("discord_username", default="")

        self.slack_webhook: str = self._get_conf_multi(
            "slack_webhook", "slack_webhook_url"
        )
        self.slack_channel: str = self._get_conf("slack_channel", default="")

        self.ntfy_topic: str = self._get_conf("ntfy_topic")
        self.ntfy_server: str = self._get_conf("ntfy_server", default="https://ntfy.sh")
        self.ntfy_token: str = self._get_conf("ntfy_token", default="")
        self.ntfy_username: str = self._get_conf("ntfy_username", default="")
        self.ntfy_password: str = self._get_conf("ntfy_password", default="")
        self.ntfy_priority: Any = self._get_conf("ntfy_priority", default=None)

        self.gotify_url: str = self._get_conf_multi("gotify_url", "gotify_server")
        self.gotify_token: str = self._get_conf("gotify_token")
        self.gotify_priority: Any = self._get_conf("gotify_priority", default=None)

        self.pushover_token: str = self._get_conf("pushover_token")
        self.pushover_user: str = self._get_conf("pushover_user")
        self.pushover_priority: Any = self._get_conf("pushover_priority", default=None)
        self.pushover_sound: str = self._get_conf("pushover_sound", default="")

        self.desktop_toast_enabled: bool = _parse_bool(
            self._get_conf_multi(
                "desktop_toast_enabled", "toast_enabled", "desktop_toast"
            ),
            default=False,
        )
        self.desktop_toast_dry_run: bool = _parse_bool(
            self._get_conf("desktop_toast_dry_run", default=False), default=False
        )

        self.webhook_url: str = self._get_conf_multi(
            "webhook_url", "custom_webhook_url"
        )
        self.webhook_method: str = self._get_conf("webhook_method", default="POST")
        self.webhook_headers: Any = self._get_conf("webhook_headers", default=None)
        self.webhook_body_template: str = self._get_conf(
            "webhook_body_template", default=""
        )

        self.max_retries: int = int(self._get_conf("max_retries", default=0))
        self.level: str = str(self._get_conf("level", default="info"))
        self.url: Optional[str] = self._get_conf("url", default=None) or None
        self.format: str = str(self._get_conf("format", default="markdown"))

    def _get_conf(self, key: str, default: Any = "") -> Any:
        """从 config 字典或环境变量 PUSH_<KEY> 中读取配置"""
        val = self.config.get(key)
        if val is not None and val != "":
            return val
        env_val = os.getenv(f"PUSH_{key.upper()}")
        if env_val is not None and env_val != "":
            return env_val
        return default

    def _get_conf_multi(self, *keys: str, default: Any = "") -> Any:
        for k in keys:
            val = self._get_conf(k, default=None)
            if val is not None and val != "":
                return val
        return default

    # ------------------------------------------------------------------
    # OmniPushEngine Ad-hoc Channel Builders
    # ------------------------------------------------------------------
    def _collect_adhoc_specs(self) -> List[Tuple[str, str, Dict[str, Any]]]:
        """Return list of `(result_key, channel_type, channel_config)` for all configured channels."""
        items: List[Tuple[str, str, Dict[str, Any]]] = []

        if self.dingding_token:
            items.append(
                (
                    "dingding",
                    "dingtalk",
                    {
                        "token": self.dingding_token,
                        "secret": self.dingding_secret,
                        "msg_type": self.config.get("dingding_msg_type", "text"),
                        "timeout": self.timeout,
                    },
                )
            )

        if self.pushplus_token:
            items.append(
                (
                    "pushplus",
                    "pushplus",
                    {
                        "token": self.pushplus_token,
                        "topic": self.pushplus_topic,
                        "template": self.pushplus_template,
                        "timeout": self.timeout,
                    },
                )
            )

        if self.bark_token:
            items.append(
                (
                    "bark",
                    "bark",
                    {
                        "token": self.bark_token,
                        "server": self.bark_server,
                        "group": self.bark_group,
                        "icon": self.bark_icon,
                        "level": self.bark_level,
                        "sound": self.bark_sound,
                        "url": self.bark_url,
                        "timeout": self.timeout,
                    },
                )
            )

        if (
            self.smtp_mail_host
            and self.smtp_mail_pass
            and self.smtp_sender
            and self.smtp_receivers
        ):
            items.append(
                (
                    "smtp",
                    "smtp",
                    {
                        "host": self.smtp_mail_host,
                        "port": self.smtp_mail_port,
                        "use_ssl": self.smtp_use_ssl,
                        "user": self.smtp_mail_user,
                        "password": self.smtp_mail_pass,
                        "sender": self.smtp_sender,
                        "receivers": self.smtp_receivers,
                        "timeout": self.timeout,
                    },
                )
            )

        if self.ftqq_token:
            items.append(
                (
                    "ftqq",
                    "serverchan_turbo",
                    {"token": self.ftqq_token, "timeout": self.timeout},
                )
            )

        if self.wx_token:
            items.append(
                (
                    "wx",
                    "wecom_webhook",
                    {
                        "token": self.wx_token,
                        "msg_type": self.config.get("wx_msg_type", "text"),
                        "timeout": self.timeout,
                    },
                )
            )

        if self.feishu_token:
            items.append(
                (
                    "feishu",
                    "feishu",
                    {
                        "token": self.feishu_token,
                        "secret": self.feishu_secret,
                        "msg_type": self.config.get("feishu_msg_type", "interactive"),
                        "timeout": self.timeout,
                    },
                )
            )

        if self.wecom_corpid and self.wecom_corpsecret and self.wecom_agentid:
            items.append(
                (
                    "wecom_app",
                    "wecom_app",
                    {
                        "corpid": self.wecom_corpid,
                        "corpsecret": self.wecom_corpsecret,
                        "agentid": self.wecom_agentid,
                        "touser": self.wecom_touser,
                        "base_url": self.wecom_base_url,
                        "timeout": self.timeout,
                    },
                )
            )

        if self.sc3_sendkey:
            items.append(
                (
                    "sc3",
                    "serverchan3",
                    {
                        "sendkey": self.sc3_sendkey,
                        "tags": self.sc3_tags,
                        "short": self.sc3_short,
                        "api_url": self.sc3_api_url,
                        "timeout": self.timeout,
                    },
                )
            )

        if self.wxpusher_token and (self.wxpusher_uids or self.wxpusher_topic_ids):
            items.append(
                (
                    "wxpusher",
                    "wxpusher",
                    {
                        "app_token": self.wxpusher_token,
                        "uids": self.wxpusher_uids,
                        "topic_ids": self.wxpusher_topic_ids,
                        "url": self.wxpusher_url,
                        "timeout": self.timeout,
                    },
                )
            )

        if self.pushdeer_key:
            items.append(
                (
                    "pushdeer",
                    "pushdeer",
                    {
                        "pushkey": self.pushdeer_key,
                        "server": self.pushdeer_server,
                        "timeout": self.timeout,
                    },
                )
            )

        if self.onebot_url and (self.onebot_user_id or self.onebot_group_id):
            items.append(
                (
                    "onebot",
                    "onebot",
                    {
                        "base_url": self.onebot_url,
                        "access_token": self.onebot_token,
                        "user_id": self.onebot_user_id,
                        "group_id": self.onebot_group_id,
                        "timeout": self.timeout,
                    },
                )
            )

        if self.telegram_bot_token and self.telegram_chat_id:
            items.append(
                (
                    "telegram",
                    "telegram",
                    {
                        "bot_token": self.telegram_bot_token,
                        "chat_id": self.telegram_chat_id,
                        "proxy": self.telegram_proxy,
                        "api_base": self.telegram_api_base,
                        "timeout": self.timeout,
                    },
                )
            )

        if self.discord_webhook:
            items.append(
                (
                    "discord",
                    "discord",
                    {
                        "webhook_url": self.discord_webhook,
                        "username": self.discord_username,
                        "timeout": self.timeout,
                    },
                )
            )

        if self.slack_webhook:
            items.append(
                (
                    "slack",
                    "slack",
                    {
                        "webhook_url": self.slack_webhook,
                        "channel": self.slack_channel,
                        "timeout": self.timeout,
                    },
                )
            )

        if self.ntfy_topic:
            items.append(
                (
                    "ntfy",
                    "ntfy",
                    {
                        "topic": self.ntfy_topic,
                        "server": self.ntfy_server,
                        "token": self.ntfy_token,
                        "username": self.ntfy_username,
                        "password": self.ntfy_password,
                        "priority": self.ntfy_priority,
                        "timeout": self.timeout,
                    },
                )
            )

        if self.gotify_url and self.gotify_token:
            items.append(
                (
                    "gotify",
                    "gotify",
                    {
                        "server": self.gotify_url,
                        "token": self.gotify_token,
                        "priority": self.gotify_priority,
                        "timeout": self.timeout,
                    },
                )
            )

        if self.pushover_token and self.pushover_user:
            items.append(
                (
                    "pushover",
                    "pushover",
                    {
                        "token": self.pushover_token,
                        "user": self.pushover_user,
                        "priority": self.pushover_priority,
                        "sound": self.pushover_sound,
                        "timeout": self.timeout,
                    },
                )
            )

        if self.desktop_toast_enabled:
            items.append(
                (
                    "desktop_toast",
                    "desktop_toast",
                    {
                        "dry_run": self.desktop_toast_dry_run,
                        "timeout_seconds": self.timeout,
                    },
                )
            )

        if self.webhook_url:
            items.append(
                (
                    "webhook",
                    "custom_webhook",
                    {
                        "url": self.webhook_url,
                        "method": self.webhook_method,
                        "headers": self.webhook_headers,
                        "body_template": self.webhook_body_template,
                        "timeout": self.timeout,
                    },
                )
            )

        return items

    def _run_engine_adhoc(
        self,
        content: str,
        title: str,
        specs: List[Tuple[str, str, Dict[str, Any]]],
    ) -> Dict[str, bool]:
        engine = OmniPushEngine(
            persist_history=False,
            retry_base_delay=0.05,
            default_timeout=float(self.timeout),
        )
        instances = [
            ChannelInstance(
                id=result_key,
                channel_type=ch_type,
                name=result_key,
                enabled=True,
                config=cfg,
                max_retries=self.max_retries,
            )
            for result_key, ch_type, cfg in specs
        ]
        try:
            lvl = MessageLevel(self.level.lower())
        except ValueError:
            lvl = MessageLevel.INFO
        try:
            fmt = MessageFormat(self.format.lower())
        except ValueError:
            fmt = MessageFormat.MARKDOWN

        msg = PushMessage(
            title=title,
            content=content,
            level=lvl,
            format=fmt,
            url=self.url,
            source="push_py",
        )
        report = engine.dispatch_sync(msg, adhoc_channels=instances)
        return {
            result_key: bool(
                report.results.get(result_key) and report.results[result_key].success
            )
            for result_key, _, _ in specs
        }

    # ------------------------------------------------------------------
    # Unified Public API
    # ------------------------------------------------------------------
    def push(
        self,
        message: str,
        title: Optional[str] = None,
        channels: Optional[List[str]] = None,
    ) -> Dict[str, bool]:
        """
        触发消息推送。

        :param message: 推送正文内容
        :param title: 可选，本次推送标题（不传则使用初始化时的默认标题）
        :param channels: 可选，指定仅推送的渠道列表，如 ['bark', 'wx', 'feishu', 'ntfy']
        :return: 各启用渠道的发送结果字典，例如 {'dingding': True, 'feishu': True}
        """
        self.message = str(message)
        current_title = title if title is not None else self.title

        if _OMNIPUSH_AVAILABLE:
            all_specs = self._collect_adhoc_specs()
            if channels is not None:
                wanted_raw = {c.strip().lower() for c in channels if c and c.strip()}
                wanted_canonical = {
                    resolve_channel_type(c) for c in wanted_raw if resolve_channel_type(c)
                }
                filtered_specs = [
                    (rk, ct, cfg)
                    for rk, ct, cfg in all_specs
                    if rk.lower() in wanted_raw
                    or ct.lower() in wanted_raw
                    or resolve_channel_type(ct) in wanted_canonical
                ]
            else:
                filtered_specs = all_specs

            if not filtered_specs:
                logger.warning("未配置任何有效的推送渠道，消息未发送。")
                return {}

            return self._run_engine_adhoc(self.message, current_title, filtered_specs)

        # -------------------- 单文件独立部署无 omnipush 包回退逻辑 --------------------
        results: Dict[str, bool] = {}

        def should_run(name: str, enabled: bool) -> bool:
            if not enabled:
                return False
            return channels is None or name in channels

        if should_run("dingding", bool(self.dingding_token)):
            results["dingding"] = self._fallback_ding_push(self.message, current_title)

        if should_run("pushplus", bool(self.pushplus_token)):
            results["pushplus"] = self._fallback_pushplus(self.message, current_title)

        if should_run("bark", bool(self.bark_token)):
            results["bark"] = self._fallback_bark(self.message, current_title)

        if should_run(
            "smtp",
            bool(
                self.smtp_mail_host
                and self.smtp_mail_pass
                and self.smtp_sender
                and self.smtp_receivers
            ),
        ):
            results["smtp"] = self._fallback_smtp(self.message, current_title)

        if should_run("ftqq", bool(self.ftqq_token)):
            results["ftqq"] = self._fallback_ftqq(self.message, current_title)

        if should_run("wx", bool(self.wx_token)):
            results["wx"] = self._fallback_wx_push(self.message, current_title)

        if not results:
            logger.warning("未配置任何有效的推送渠道，消息未发送。")

        return results

    # ------------------------------------------------------------------
    # 原有 6 大独立渠道方法（100% 保持原签名与返回值）
    # ------------------------------------------------------------------
    def ding_push(
        self, message: Optional[str] = None, title: Optional[str] = None
    ) -> bool:
        """钉钉群机器人推送（支持普通 token 及 secret 加签）"""
        content = message if message is not None else self.message
        msg_title = title if title is not None else self.title
        if _OMNIPUSH_AVAILABLE:
            res = self._run_engine_adhoc(
                content,
                msg_title,
                [
                    (
                        "dingding",
                        "dingtalk",
                        {
                            "token": self.dingding_token,
                            "secret": self.dingding_secret,
                            "msg_type": self.config.get("dingding_msg_type", "text"),
                            "timeout": self.timeout,
                        },
                    )
                ],
            )
            return res.get("dingding", False)
        return self._fallback_ding_push(content, msg_title)

    def pushplus(
        self, message: Optional[str] = None, title: Optional[str] = None
    ) -> bool:
        """PushPlus 微信推送"""
        content = message if message is not None else self.message
        msg_title = title if title is not None else self.title
        if _OMNIPUSH_AVAILABLE:
            res = self._run_engine_adhoc(
                content,
                msg_title,
                [
                    (
                        "pushplus",
                        "pushplus",
                        {
                            "token": self.pushplus_token,
                            "topic": self.pushplus_topic,
                            "template": self.pushplus_template,
                            "timeout": self.timeout,
                        },
                    )
                ],
            )
            return res.get("pushplus", False)
        return self._fallback_pushplus(content, msg_title)

    def ftqq(
        self, message: Optional[str] = None, title: Optional[str] = None
    ) -> bool:
        """Server酱 (Turbo版) 推送"""
        content = message if message is not None else self.message
        msg_title = title if title is not None else self.title
        if _OMNIPUSH_AVAILABLE:
            res = self._run_engine_adhoc(
                content,
                msg_title,
                [
                    (
                        "ftqq",
                        "serverchan_turbo",
                        {"token": self.ftqq_token, "timeout": self.timeout},
                    )
                ],
            )
            return res.get("ftqq", False)
        return self._fallback_ftqq(content, msg_title)

    def wx_push(
        self, message: Optional[str] = None, title: Optional[str] = None
    ) -> bool:
        """企业微信群机器人 Webhook 推送"""
        content = message if message is not None else self.message
        msg_title = title if title is not None else self.title
        if _OMNIPUSH_AVAILABLE:
            res = self._run_engine_adhoc(
                content,
                msg_title,
                [
                    (
                        "wx",
                        "wecom_webhook",
                        {
                            "token": self.wx_token,
                            "msg_type": self.config.get("wx_msg_type", "text"),
                            "timeout": self.timeout,
                        },
                    )
                ],
            )
            return res.get("wx", False)
        return self._fallback_wx_push(content, msg_title)

    def smtp(
        self, message: Optional[str] = None, title: Optional[str] = None
    ) -> bool:
        """SMTP 邮件推送（支持 SSL 465 / STARTTLS 587 / 普通端口）"""
        content = message if message is not None else self.message
        msg_title = title if title is not None else self.title
        if _OMNIPUSH_AVAILABLE:
            res = self._run_engine_adhoc(
                content,
                msg_title,
                [
                    (
                        "smtp",
                        "smtp",
                        {
                            "host": self.smtp_mail_host,
                            "port": self.smtp_mail_port,
                            "use_ssl": self.smtp_use_ssl,
                            "user": self.smtp_mail_user,
                            "password": self.smtp_mail_pass,
                            "sender": self.smtp_sender,
                            "receivers": self.smtp_receivers,
                            "timeout": self.timeout,
                        },
                    )
                ],
            )
            return res.get("smtp", False)
        return self._fallback_smtp(content, msg_title)

    def bark(
        self, message: Optional[str] = None, title: Optional[str] = None
    ) -> bool:
        """Bark (iOS) 推送"""
        content = message if message is not None else self.message
        msg_title = title if title is not None else self.title
        if _OMNIPUSH_AVAILABLE:
            res = self._run_engine_adhoc(
                content,
                msg_title,
                [
                    (
                        "bark",
                        "bark",
                        {
                            "token": self.bark_token,
                            "server": self.bark_server,
                            "group": self.bark_group,
                            "icon": self.bark_icon,
                            "level": self.bark_level,
                            "sound": self.bark_sound,
                            "url": self.bark_url,
                            "timeout": self.timeout,
                        },
                    )
                ],
            )
            return res.get("bark", False)
        return self._fallback_bark(content, msg_title)

    # ------------------------------------------------------------------
    # 单文件无 omnipush 包时的内置基础回退实现（保障原 6 大渠道 100% 独立可用）
    # ------------------------------------------------------------------
    def _fallback_ding_push(self, content: str, msg_title: str) -> bool:
        if requests is None:
            logger.error("requests library is required for standalone ding_push")
            return False
        url = f"https://oapi.dingtalk.com/robot/send?access_token={self.dingding_token}"
        if self.dingding_secret:
            timestamp = str(round(time.time() * 1000))
            string_to_sign = f"{timestamp}\n{self.dingding_secret}"
            hmac_code = hmac.new(
                self.dingding_secret.encode("utf-8"),
                string_to_sign.encode("utf-8"),
                digestmod=hashlib.sha256,
            ).digest()
            sign = urllib.parse.quote_plus(base64.b64encode(hmac_code))
            url = f"{url}&timestamp={timestamp}&sign={sign}"

        full_text = f"【{msg_title}】\n{content}" if msg_title else content
        payload = {
            "msgtype": "text",
            "text": {"content": full_text},
            "at": {"isAtAll": False},
        }
        try:
            resp = requests.post(
                url, json=payload, headers=self.headers, timeout=self.timeout
            )
            resp.raise_for_status()
            if resp.json().get("errcode") == 0:
                logger.info("dingding_send_success")
                return True
            logger.error(f"dingding_send_failed: {resp.text}")
        except Exception as e:
            logger.error(f"dingding_send_exception: {e}")
        return False

    def _fallback_pushplus(self, content: str, msg_title: str) -> bool:
        if requests is None:
            logger.error("requests library is required for standalone pushplus")
            return False
        url = "https://www.pushplus.plus/send"
        data = {
            "token": self.pushplus_token,
            "title": msg_title,
            "content": content,
        }
        try:
            resp = requests.post(
                url, json=data, headers=self.headers, timeout=self.timeout
            )
            resp.raise_for_status()
            if resp.json().get("code") == 200:
                logger.info("pushplus_send_success")
                return True
            logger.error(f"pushplus_send_failed: {resp.text}")
        except Exception as e:
            logger.error(f"pushplus_send_exception: {e}")
        return False

    def _fallback_ftqq(self, content: str, msg_title: str) -> bool:
        if requests is None:
            logger.error("requests library is required for standalone ftqq")
            return False
        url = f"https://sctapi.ftqq.com/{self.ftqq_token}.send"
        data = {
            "title": msg_title,
            "desp": content,
            "noip": 1,
        }
        try:
            resp = requests.post(
                url, json=data, headers=self.headers, timeout=self.timeout
            )
            resp.raise_for_status()
            if resp.json().get("code") == 0:
                logger.info("ftqq_send_success")
                return True
            logger.error(f"ftqq_send_failed: {resp.text}")
        except Exception as e:
            logger.error(f"ftqq_send_exception: {e}")
        return False

    def _fallback_wx_push(self, content: str, msg_title: str) -> bool:
        if requests is None:
            logger.error("requests library is required for standalone wx_push")
            return False
        url = f"https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key={self.wx_token}"
        full_text = f"【{msg_title}】\n{content}" if msg_title else content
        data = {
            "msgtype": "text",
            "text": {"content": full_text},
        }
        try:
            resp = requests.post(
                url, json=data, headers=self.headers, timeout=self.timeout
            )
            resp.raise_for_status()
            if resp.json().get("errcode") == 0:
                logger.info("wx_send_success")
                return True
            logger.error(f"wx_send_failed: {resp.text}")
        except Exception as e:
            logger.error(f"wx_send_exception: {e}")
        return False

    def _fallback_smtp(self, content: str, msg_title: str) -> bool:
        if isinstance(self.smtp_receivers, str):
            receivers = [
                r.strip() for r in self.smtp_receivers.split(",") if r.strip()
            ]
        else:
            receivers = list(self.smtp_receivers)

        receivers = list(dict.fromkeys(receivers))
        if not receivers:
            logger.error("smtp_send_failed: 未配置有效的收件人地址")
            return False

        mime_msg = MIMEText(content, "plain", "utf-8")
        mime_msg["Subject"] = Header(msg_title, "utf-8")
        mime_msg["From"] = formataddr(("", self.smtp_sender))
        mime_msg["To"] = ", ".join(receivers)

        smtp_obj = None
        try:
            if self.smtp_use_ssl:
                smtp_obj = smtplib.SMTP_SSL(
                    self.smtp_mail_host, self.smtp_mail_port, timeout=self.timeout
                )
            else:
                smtp_obj = smtplib.SMTP(
                    self.smtp_mail_host, self.smtp_mail_port, timeout=self.timeout
                )
                if self.smtp_mail_port == 587:
                    smtp_obj.starttls()

            smtp_obj.login(self.smtp_mail_user, self.smtp_mail_pass)
            smtp_obj.sendmail(self.smtp_sender, receivers, mime_msg.as_string())
            logger.info("smtp_send_success")
            return True
        except Exception as e:
            logger.error(f"smtp_send_exception: {e}")
            return False
        finally:
            if smtp_obj is not None:
                try:
                    smtp_obj.quit()
                except Exception:
                    pass

    def _fallback_bark(self, content: str, msg_title: str) -> bool:
        if requests is None:
            logger.error("requests library is required for standalone bark")
            return False
        url = f"{self.bark_server}/{self.bark_token}"
        data: Dict[str, Any] = {
            "title": msg_title,
            "body": content,
            "level": self.bark_level,
            "badge": 1,
            "group": self.bark_group,
            "isArchive": 1,
        }
        if self.bark_icon:
            data["icon"] = self.bark_icon

        try:
            resp = requests.post(
                url, json=data, headers=self.headers, timeout=self.timeout
            )
            resp.raise_for_status()
            if resp.json().get("code") == 200:
                logger.info("bark_send_success")
                return True
            logger.error(f"bark_send_failed: {resp.text}")
        except Exception as e:
            logger.error(f"bark_send_exception: {e}")
        return False


def send_push(
    message: str,
    title: str = "有新推送消息",
    config: Optional[Dict[str, Any]] = None,
    **kwargs: Any,
) -> Dict[str, bool]:
    """
    便捷函数：供其他项目脚本一行代码调用全部 20 种推送渠道。
    示例：
        from push import send_push
        send_push("任务已完成", title="脚本通知", bark_token="xxx", feishu_token="yyy")
    """
    channels = kwargs.pop("channels", None)
    pusher = PUSH(config=config, title=title, **kwargs)
    return pusher.push(message, title=title, channels=channels)


if __name__ == "__main__":
    demo_config = {
        "dingding_token": "",
        "feishu_token": "",
        "wx_token": "",
        "pushplus_token": "",
        "bark_token": "",
        "ntfy_topic": "",
        "smtp_mail_host": "smtp.aliyun.com",
        "smtp_mail_port": 465,
        "smtp_mail_user": "",
        "smtp_mail_pass": "",
        "smtp_sender": "",
        "smtp_receivers": "",
        "ftqq_token": "",
    }
    pusher = PUSH(demo_config)
    pusher.push("这是一条测试推送消息", title="测试通知")
