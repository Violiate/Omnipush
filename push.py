from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import smtplib
import time
import urllib.parse
from email.header import Header
from email.mime.text import MIMEText
from email.utils import formataddr
from typing import Any, Dict, List, Optional, Union

import requests

# 兼容 loguru：如果其他项目未安装 loguru，自动回退到标准库 logging，保证单文件零额外依赖即可移植
try:
    from loguru import logger
except ImportError:
    logger = logging.getLogger("PushService")
    if not logger.handlers:
        _handler = logging.StreamHandler()
        _handler.setFormatter(
            logging.Formatter("[%(asctime)s] [%(levelname)s] %(message)s")
        )
        logger.addHandler(_handler)
        logger.setLevel(logging.INFO)


class PUSH:
    """
    通用消息推送类，支持作为独立模块随时复制到其他项目中使用。
    支持渠道：钉钉 (DingTalk)、企业微信 (WeCom)、PushPlus、Server酱 (FTQQ)、Bark、SMTP邮件。

    支持三种配置方式（优先级从高到低）：
    1. 初始化时传入 config 字典或关键字参数：`PUSH(config={...})` 或 `PUSH(bark_token="xxx")`
    2. 环境变量自动读取（如 `PUSH_BARK_TOKEN`、`PUSH_WX_TOKEN` 等）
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
        # 合并传入的 config 字典与关键字参数
        merged_config: Dict[str, Any] = {}
        if isinstance(config, dict):
            merged_config.update(config)
        merged_config.update(kwargs)
        self.config = merged_config

        self.title = self._get_conf("title", default=title)
        self.timeout = int(self._get_conf("timeout", default=timeout))
        self.headers = self.DEFAULT_HEADERS.copy()
        self.message = ""

        # 各渠道配置读取（支持 config 字典键名 或 PUSH_ 前缀环境变量）
        self.dingding_token: str = self._get_conf("dingding_token")
        self.dingding_secret: str = self._get_conf("dingding_secret")

        self.pushplus_token: str = self._get_conf("pushplus_token")
        self.wx_token: str = self._get_conf("wx_token")
        self.ftqq_token: str = self._get_conf("ftqq_token")

        self.bark_token: str = self._get_conf("bark_token")
        self.bark_server: str = self._get_conf(
            "bark_server", default="https://api.day.app"
        ).rstrip("/")
        self.bark_group: str = self._get_conf("bark_group", default="默认分组")
        self.bark_icon: str = self._get_conf("bark_icon", default="")
        self.bark_level: str = self._get_conf("bark_level", default="timeSensitive")

        self.smtp_mail_host: str = self._get_conf("smtp_mail_host")
        self.smtp_mail_port: int = int(self._get_conf("smtp_mail_port", default=465))
        self.smtp_use_ssl: bool = bool(
            self._get_conf("smtp_use_ssl", default=(self.smtp_mail_port == 465))
        )
        self.smtp_mail_user: str = self._get_conf("smtp_mail_user")
        self.smtp_mail_pass: str = self._get_conf("smtp_mail_pass")
        self.smtp_sender: str = self._get_conf(
            "smtp_sender", default=self.smtp_mail_user
        )
        self.smtp_receivers: Union[str, List[str]] = self._get_conf(
            "smtp_receivers", default=""
        )

    def _get_conf(self, key: str, default: Any = "") -> Any:
        """从 config 字典或环境变量 PUSH_<KEY> 中读取配置"""
        val = self.config.get(key)
        if val is not None and val != "":
            return val
        env_val = os.getenv(f"PUSH_{key.upper()}")
        if env_val is not None and env_val != "":
            return env_val
        return default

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
        :param channels: 可选，指定仅推送的渠道列表，如 ['bark', 'wx']
        :return: 各启用渠道的发送结果字典，例如 {'dingding': True, 'bark': True}
        """
        self.message = str(message)
        current_title = title if title is not None else self.title
        results: Dict[str, bool] = {}

        def should_run(name: str, enabled: bool) -> bool:
            if not enabled:
                return False
            return channels is None or name in channels

        if should_run("dingding", bool(self.dingding_token)):
            results["dingding"] = self.ding_push(self.message, current_title)

        if should_run("pushplus", bool(self.pushplus_token)):
            results["pushplus"] = self.pushplus(self.message, current_title)

        if should_run("bark", bool(self.bark_token)):
            results["bark"] = self.bark(self.message, current_title)

        if should_run(
            "smtp",
            bool(
                self.smtp_mail_host
                and self.smtp_mail_pass
                and self.smtp_sender
                and self.smtp_receivers
            ),
        ):
            results["smtp"] = self.smtp(self.message, current_title)

        if should_run("ftqq", bool(self.ftqq_token)):
            results["ftqq"] = self.ftqq(self.message, current_title)

        if should_run("wx", bool(self.wx_token)):
            results["wx"] = self.wx_push(self.message, current_title)

        if not results:
            logger.warning("未配置任何有效的推送渠道，消息未发送。")

        return results

    def ding_push(
        self, message: Optional[str] = None, title: Optional[str] = None
    ) -> bool:
        """钉钉群机器人推送（支持普通 token 及 secret 加签）"""
        content = message if message is not None else self.message
        msg_title = title if title is not None else self.title
        url = f"https://oapi.dingtalk.com/robot/send?access_token={self.dingding_token}"

        # 支持钉钉加签安全设置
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
            res_json = resp.json()
            if res_json.get("errcode") == 0:
                logger.info("dingding_send_success")
                return True
            logger.error(f"dingding_send_failed: {resp.text}")
        except Exception as e:
            logger.error(f"dingding_send_exception: {e}")
        return False

    def pushplus(
        self, message: Optional[str] = None, title: Optional[str] = None
    ) -> bool:
        """PushPlus 微信推送"""
        content = message if message is not None else self.message
        msg_title = title if title is not None else self.title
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
            res_json = resp.json()
            if res_json.get("code") == 200:
                logger.info("pushplus_send_success")
                return True
            logger.error(f"pushplus_send_failed: {resp.text}")
        except Exception as e:
            logger.error(f"pushplus_send_exception: {e}")
        return False

    def ftqq(
        self, message: Optional[str] = None, title: Optional[str] = None
    ) -> bool:
        """Server酱 (Turbo版) 推送"""
        content = message if message is not None else self.message
        msg_title = title if title is not None else self.title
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
            res_json = resp.json()
            if res_json.get("code") == 0:
                logger.info("ftqq_send_success")
                return True
            logger.error(f"ftqq_send_failed: {resp.text}")
        except Exception as e:
            logger.error(f"ftqq_send_exception: {e}")
        return False

    def wx_push(
        self, message: Optional[str] = None, title: Optional[str] = None
    ) -> bool:
        """企业微信群机器人 Webhook 推送"""
        content = message if message is not None else self.message
        msg_title = title if title is not None else self.title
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
            res_json = resp.json()
            if res_json.get("errcode") == 0:
                logger.info("wx_send_success")
                return True
            logger.error(f"wx_send_failed: {resp.text}")
        except Exception as e:
            logger.error(f"wx_send_exception: {e}")
        return False

    def smtp(
        self, message: Optional[str] = None, title: Optional[str] = None
    ) -> bool:
        """SMTP 邮件推送（支持 SSL 465 / STARTTLS 587 / 普通端口，修复群发重复发送问题）"""
        content = message if message is not None else self.message
        msg_title = title if title is not None else self.title

        if isinstance(self.smtp_receivers, str):
            receivers = [
                r.strip() for r in self.smtp_receivers.split(",") if r.strip()
            ]
        else:
            receivers = list(self.smtp_receivers)

        # 去重并保持顺序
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

    def bark(
        self, message: Optional[str] = None, title: Optional[str] = None
    ) -> bool:
        """Bark (iOS) 推送"""
        content = message if message is not None else self.message
        msg_title = title if title is not None else self.title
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
            res_json = resp.json()
            if res_json.get("code") == 200:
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
    便捷函数：供其他项目脚本一行代码调用推送。
    示例：
        from push import send_push
        send_push("任务已完成", title="脚本通知", bark_token="xxx")
    """
    pusher = PUSH(config=config, title=title, **kwargs)
    return pusher.push(message, title=title)


if __name__ == "__main__":
    # 示例用法（测试时填入对应渠道的 token 即可，未填写的渠道会自动跳过）
    demo_config = {
        "dingding_token": "",
        "wx_token": "",
        "pushplus_token": "",
        "bark_token": "",  # 只需要填入 token 即可，不要全部链接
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
