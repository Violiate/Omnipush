from __future__ import annotations

import secrets
from typing import Any, Dict, List, Literal, Optional, Set

from omnipush.agent.analyzers import (
    AGENT_SETTING_KEYS,
    load_agent_config,
    save_agent_config,
)
from omnipush.channels import get_channel_plugin
from omnipush.engine import OmniPushEngine
from omnipush.models import (
    AppToken,
    ChannelInstance,
    MCPUpstreamConfig,
    MessageFormat,
    MessageLevel,
    PushDispatchReport,
    PushMessage,
    RoutingProfile,
    RunbookItem,
    SmtpRelayAccount,
    SmtpRelayUpstream,
    TopicItem,
    TopicSubscriber,
    WatcherItem,
    utc_now_iso,
)
from omnipush.rules import MessageRule, RuleManager
from omnipush.storage import OmniPushStorage
from omnipush.watchdog import WatchdogItem, WatchdogManager

SECRET_MASK = "********"

BRIDGE_SETTING_KEYS: tuple[str, ...] = (
    "wechat_clawbot_bridge",
    "wecom_aibot_bridge",
    "dingtalk_stream_bridge",
    "feishu_ws_bridge",
    "onebot_ws_bridge",
    "telegram_approval_bridge",
)

INBOX_SETTING_KEYS: tuple[str, ...] = (
    "cloud_mailbox_config",
    "imap_inbox_config",
)

COMMON_CHANNEL_SECRET_KEYS: frozenset[str] = frozenset(
    {
        "token",
        "secret",
        "secret_pin",
        "password",
        "email_password",
        "passwd",
        "api_key",
        "apikey",
        "bot_token",
        "sendkey",
        "pushkey",
        "corpsecret",
        "app_token",
        "app_secret",
        "client_secret",
        "access_token",
        "authorization",
        "x-api-key",
        "x_api_key",
        "private_key",
    }
)

SENSITIVE_SETTING_KEYS: frozenset[str] = frozenset(
    {
        "api_key",
        "agent_api_key",
        "llm_api_key",
        "openai_api_key",
        "secret",
        "secret_pin",
        "client_secret",
        "app_secret",
        "access_token",
        "bot_token",
        "media_cloud_relay_token",
        "token",
        "password",
        "email_password",
        "passwd",
        "authorization",
        "x-api-key",
        "x_api_key",
        "cookie",
        "private_key",
        "corpsecret",
        "sendkey",
        "pushkey",
    }
)


def is_secret_setting_key(key: str) -> bool:
    """Return True if a setting or config key holds credentials/secrets that must be masked."""
    key_lower = str(key or "").strip().lower()
    if not key_lower:
        return False
    return key_lower in SENSITIVE_SETTING_KEYS or key_lower.endswith(
        (
            "_api_key",
            "-api-key",
            "apikey",
            "secret",
            "password",
            "passwd",
            "token",
            "_pin",
        )
    )


def _is_sensitive_nested_key(key: str) -> bool:
    """Broader secret-key matcher for headers, environment variables, and arbitrary config dicts."""
    key_lower = str(key or "").strip().lower()
    if not key_lower:
        return False
    if is_secret_setting_key(key_lower):
        return True
    return any(
        word in key_lower
        for word in (
            "secret",
            "secret_pin",
            "token",
            "password",
            "passwd",
            "api_key",
            "apikey",
            "api-key",
            "auth",
            "credential",
            "private_key",
            "cookie",
            "dsn",
        )
    )


def _mask_nested_setting(val: Any) -> Any:
    if isinstance(val, dict):
        return {
            nk: (
                SECRET_MASK
                if is_secret_setting_key(nk) and nv not in (None, "")
                else _mask_nested_setting(nv)
            )
            for nk, nv in val.items()
        }
    if isinstance(val, list):
        return [_mask_nested_setting(item) for item in val]
    return val


def _merge_masked_nested_setting(
    incoming: Dict[str, Any], existing: Dict[str, Any]
) -> Dict[str, Any]:
    out = dict(incoming)
    for nk, nv in incoming.items():
        if is_secret_setting_key(nk) and nv == SECRET_MASK and nk in existing:
            out[nk] = existing[nk]
        elif isinstance(nv, dict) and isinstance(existing.get(nk), dict):
            out[nk] = _merge_masked_nested_setting(nv, existing[nk])
    return out


def _mask_sensitive_dict(val: Any) -> Any:
    if isinstance(val, dict):
        return {
            nk: (
                SECRET_MASK
                if _is_sensitive_nested_key(nk) and nv not in (None, "")
                else _mask_sensitive_dict(nv)
            )
            for nk, nv in val.items()
        }
    if isinstance(val, list):
        return [_mask_sensitive_dict(item) for item in val]
    return val


def _restore_masked_sensitive_dict(
    incoming: Dict[str, Any], existing: Dict[str, Any]
) -> Dict[str, Any]:
    out = dict(incoming)
    for nk, nv in incoming.items():
        if _is_sensitive_nested_key(nk) and nv == SECRET_MASK and nk in existing:
            out[nk] = existing[nk]
        elif isinstance(nv, dict) and isinstance(existing.get(nk), dict):
            out[nk] = _restore_masked_sensitive_dict(nv, existing[nk])
    return out


def get_channel_secret_keys(
    channel_type: str, config: Optional[Dict[str, Any]] = None
) -> Set[str]:
    """Identify all password/secret config keys for a channel instance."""
    secret_keys: Set[str] = set()
    plugin = get_channel_plugin(channel_type)
    if plugin is not None:
        for field in plugin.spec.config_fields:
            if field.field_type == "password":
                secret_keys.add(field.key)

    for key in (config or {}).keys():
        key_lower = str(key).strip().lower()
        if (
            key_lower in COMMON_CHANNEL_SECRET_KEYS
            or is_secret_setting_key(key_lower)
        ):
            secret_keys.add(key)

    return secret_keys


class BackupManager:
    """
    One-click configuration backup exporter/importer (v2.1, with safe credential masking
    and secret-preserving re-import across all OmniPush 2.0 modules) plus history replay/resend.
    """

    SCHEMA_VERSION = "2.1"

    def __init__(
        self,
        storage: OmniPushStorage,
        engine: OmniPushEngine,
        rule_manager: Optional[RuleManager] = None,
        watchdog_manager: Optional[WatchdogManager] = None,
    ) -> None:
        self.storage = storage
        self.engine = engine
        self.rule_manager = (
            rule_manager
            or getattr(engine, "rule_manager", None)
            or RuleManager(storage=storage)
        )
        self.watchdog_manager = watchdog_manager or WatchdogManager(
            storage=storage, engine=engine
        )

    def export_backup(self, include_secrets: bool = False) -> Dict[str, Any]:
        """
        Export channels, profiles, rules, watchdogs, app_tokens, topics & subscribers,
        active watchers, whitelisted runbooks, MCP guard upstreams, gateway & bridge settings,
        and AI agent config.
        Secrets are masked with `"********"` unless `include_secrets=True`.
        """
        exported_channels: List[Dict[str, Any]] = []
        for ch in self.storage.list_channels(enabled_only=False):
            dumped_ch = ch.model_dump(mode="json")
            if not include_secrets and dumped_ch.get("config"):
                cfg_copy = dict(dumped_ch["config"])
                sec_keys = get_channel_secret_keys(ch.channel_type, cfg_copy)
                for sk in sec_keys:
                    if cfg_copy.get(sk) not in (None, ""):
                        cfg_copy[sk] = SECRET_MASK
                dumped_ch["config"] = cfg_copy
            exported_channels.append(dumped_ch)

        exported_profiles = [
            p.model_dump(mode="json") for p in self.storage.list_profiles()
        ]
        exported_rules = [
            r.model_dump(mode="json") for r in self.rule_manager.list_rules()
        ]
        exported_watchdogs = [
            w.model_dump(mode="json")
            for w in self.watchdog_manager.list_watchdogs()
        ]

        # Stage 7~10 v2.1 resources
        exported_app_tokens: List[Dict[str, Any]] = []
        for tok in self.storage.list_app_tokens():
            dumped_tok = tok.model_dump(mode="json")
            if not include_secrets and dumped_tok.get("token"):
                dumped_tok["token"] = SECRET_MASK
            exported_app_tokens.append(dumped_tok)

        exported_topics: List[Dict[str, Any]] = []
        for topic in self.storage.list_topics():
            dumped_topic = topic.model_dump(mode="json")
            if not include_secrets and dumped_topic.get("invite_code"):
                dumped_topic["invite_code"] = SECRET_MASK
            exported_topics.append(dumped_topic)

        exported_topic_subscribers: List[Dict[str, Any]] = []
        for sub in self.storage.list_topic_subscribers(enabled_only=False):
            dumped_sub = sub.model_dump(mode="json")
            if not include_secrets:
                if dumped_sub.get("config"):
                    cfg_copy = dict(dumped_sub["config"])
                    sec_keys = get_channel_secret_keys(sub.channel_type, cfg_copy)
                    for sk in sec_keys:
                        if cfg_copy.get(sk) not in (None, ""):
                            cfg_copy[sk] = SECRET_MASK
                    dumped_sub["config"] = cfg_copy
                if dumped_sub.get("unsubscribe_token"):
                    dumped_sub["unsubscribe_token"] = SECRET_MASK
            exported_topic_subscribers.append(dumped_sub)

        exported_watchers: List[Dict[str, Any]] = []
        for watcher in self.storage.list_watchers(enabled_only=False):
            dumped_w = watcher.model_dump(mode="json")
            if not include_secrets and isinstance(dumped_w.get("config"), dict):
                dumped_w["config"] = _mask_sensitive_dict(dumped_w["config"])
            exported_watchers.append(dumped_w)

        exported_runbooks: List[Dict[str, Any]] = []
        for rb in self.storage.list_runbooks(enabled_only=False):
            dumped_rb = rb.model_dump(mode="json")
            if not include_secrets and isinstance(dumped_rb.get("http_config"), dict):
                dumped_rb["http_config"] = _mask_sensitive_dict(
                    dumped_rb["http_config"]
                )
            exported_runbooks.append(dumped_rb)

        exported_mcp_upstreams: List[Dict[str, Any]] = []
        for up in self.storage.list_mcp_upstreams(enabled_only=False):
            dumped_up = up.model_dump(mode="json")
            if not include_secrets:
                if isinstance(dumped_up.get("env"), dict):
                    dumped_up["env"] = _mask_sensitive_dict(dumped_up["env"])
                if isinstance(dumped_up.get("http_headers"), dict):
                    dumped_up["http_headers"] = _mask_sensitive_dict(
                        dumped_up["http_headers"]
                    )
            exported_mcp_upstreams.append(dumped_up)

        exported_smtp_relay_upstreams: List[Dict[str, Any]] = []
        for sru in self.storage.list_smtp_relay_upstreams(enabled_only=False):
            dumped_sru = sru.model_dump(mode="json")
            if not include_secrets and dumped_sru.get("password"):
                dumped_sru["password"] = SECRET_MASK
            exported_smtp_relay_upstreams.append(dumped_sru)

        exported_smtp_relay_accounts: List[Dict[str, Any]] = []
        for sra in self.storage.list_smtp_relay_accounts():
            dumped_sra = sra.model_dump(mode="json")
            if not include_secrets:
                if dumped_sra.get("password_hash"):
                    dumped_sra["password_hash"] = SECRET_MASK
                if dumped_sra.get("password_salt"):
                    dumped_sra["password_salt"] = SECRET_MASK
            exported_smtp_relay_accounts.append(dumped_sra)

        all_db_settings = self.storage.get_all_settings()
        excluded_setting_keys = {
            RuleManager.SETTINGS_KEY,
            WatchdogManager.SETTINGS_KEY,
            "agent_config",
            *AGENT_SETTING_KEYS,
        }

        gateway_settings: Dict[str, Any] = {
            "dnd_enabled": bool(all_db_settings.get("dnd_enabled", False)),
            "dnd_start": str(all_db_settings.get("dnd_start", "23:00")),
            "dnd_end": str(all_db_settings.get("dnd_end", "08:00")),
            "dedup_window_seconds": int(
                all_db_settings.get("dedup_window_seconds", 0) or 0
            ),
            "public_base_url": all_db_settings.get("public_base_url", ""),
            "allow_local_no_auth": all_db_settings.get("allow_local_no_auth", True),
            "api_key": all_db_settings.get("api_key", ""),
        }
        # Include all other gateway & 6 interactive bridge configs from settings
        for k, v in all_db_settings.items():
            if k not in excluded_setting_keys:
                gateway_settings[k] = v

        if not include_secrets:
            for k, v in list(gateway_settings.items()):
                if is_secret_setting_key(k) and v not in (None, ""):
                    gateway_settings[k] = SECRET_MASK
                elif isinstance(v, dict):
                    gateway_settings[k] = _mask_nested_setting(v)

        # Export AI Agent configuration (supporting both `agent_api_key` and `llm_api_key`)
        agent_cfg = load_agent_config(self.storage).model_dump(mode="json")
        raw_nested_agent = all_db_settings.get("agent_config")
        if isinstance(raw_nested_agent, dict):
            for k, v in raw_nested_agent.items():
                if v is not None and (k not in agent_cfg or not agent_cfg.get(k)):
                    agent_cfg[k] = v

        effective_llm_key = (
            agent_cfg.get("agent_api_key")
            or agent_cfg.get("llm_api_key")
            or all_db_settings.get("llm_api_key")
            or ""
        )
        agent_cfg["agent_api_key"] = effective_llm_key
        agent_cfg["llm_api_key"] = effective_llm_key

        if not include_secrets:
            for k, v in list(agent_cfg.items()):
                if is_secret_setting_key(k) and v not in (None, ""):
                    agent_cfg[k] = SECRET_MASK

        return {
            "schema_version": self.SCHEMA_VERSION,
            "exported_at": utc_now_iso(),
            "include_secrets": bool(include_secrets),
            "channels": exported_channels,
            "profiles": exported_profiles,
            "rules": exported_rules,
            "watchdogs": exported_watchdogs,
            "app_tokens": exported_app_tokens,
            "topics": exported_topics,
            "topic_subscribers": exported_topic_subscribers,
            "watchers": exported_watchers,
            "runbooks": exported_runbooks,
            "mcp_guard_upstreams": exported_mcp_upstreams,
            "smtp_relay_upstreams": exported_smtp_relay_upstreams,
            "smtp_relay_accounts": exported_smtp_relay_accounts,
            "settings": gateway_settings,
            "agent_config": agent_cfg,
        }

    def import_backup(
        self,
        bundle: Dict[str, Any],
        mode: Literal["merge", "replace"] = "merge",
    ) -> Dict[str, int]:
        """
        Import a backup bundle (v2.0 or v2.1) in `"merge"` or `"replace"` mode.
        Preserves stored secrets whenever incoming masked fields contain `"********"`.
        """
        if not isinstance(bundle, dict):
            raise ValueError("Backup bundle must be a JSON object (dict).")
        if mode not in ("merge", "replace"):
            raise ValueError(f"Unsupported import mode: '{mode}'.")

        # Snapshot existing entities BEFORE clearing so masked backups preserve local secrets
        existing_channels: Dict[str, ChannelInstance] = {
            ch.id: ch for ch in self.storage.list_channels(enabled_only=False)
        }
        existing_app_tokens: Dict[str, AppToken] = {
            tok.id: tok for tok in self.storage.list_app_tokens()
        }
        existing_topics: Dict[str, TopicItem] = {
            t.slug: t for t in self.storage.list_topics()
        }
        existing_topic_subs: Dict[str, TopicSubscriber] = {
            s.id: s for s in self.storage.list_topic_subscribers(enabled_only=False)
        }
        existing_watchers: Dict[str, WatcherItem] = {
            w.id: w for w in self.storage.list_watchers(enabled_only=False)
        }
        existing_runbooks: Dict[str, RunbookItem] = {
            rb.id: rb for rb in self.storage.list_runbooks(enabled_only=False)
        }
        existing_mcp_upstreams: Dict[str, MCPUpstreamConfig] = {
            u.id: u for u in self.storage.list_mcp_upstreams(enabled_only=False)
        }
        existing_smtp_relay_upstreams: Dict[str, SmtpRelayUpstream] = {
            u.id: u for u in self.storage.list_smtp_relay_upstreams(enabled_only=False)
        }
        existing_smtp_relay_accounts: Dict[str, SmtpRelayAccount] = {
            a.id: a for a in self.storage.list_smtp_relay_accounts()
        }

        if mode == "replace":
            for cid in list(existing_channels.keys()):
                self.storage.delete_channel(cid)
            for prof in self.storage.list_profiles():
                self.storage.delete_profile(prof.name)
            self.rule_manager.clear_rules()
            self.watchdog_manager.clear_watchdogs()

            if "app_tokens" in bundle:
                for tid in list(existing_app_tokens.keys()):
                    self.storage.delete_app_token(tid)
            if "topic_subscribers" in bundle:
                for sid in list(existing_topic_subs.keys()):
                    self.storage.delete_topic_subscriber(sid)
            if "topics" in bundle:
                for slug in list(existing_topics.keys()):
                    self.storage.delete_topic(slug)
            if "watchers" in bundle:
                for wid in list(existing_watchers.keys()):
                    self.storage.delete_watcher(wid)
            if "runbooks" in bundle:
                for rbid in list(existing_runbooks.keys()):
                    self.storage.delete_runbook(rbid)
            if "mcp_guard_upstreams" in bundle:
                for uid in list(existing_mcp_upstreams.keys()):
                    self.storage.delete_mcp_upstream(uid)
            if "smtp_relay_upstreams" in bundle:
                for uid in list(existing_smtp_relay_upstreams.keys()):
                    self.storage.delete_smtp_relay_upstream(uid)
            if "smtp_relay_accounts" in bundle:
                for aid in list(existing_smtp_relay_accounts.keys()):
                    self.storage.delete_smtp_relay_account(aid)

        channels_imported = 0
        raw_channels = bundle.get("channels")
        if isinstance(raw_channels, list):
            for item in raw_channels:
                ch = ChannelInstance.model_validate(item)
                prev = existing_channels.get(ch.id)
                if prev is not None and ch.config:
                    merged_cfg = dict(ch.config)
                    sec_keys = get_channel_secret_keys(ch.channel_type, merged_cfg)
                    for sk in sec_keys:
                        if merged_cfg.get(sk) == SECRET_MASK and sk in prev.config:
                            merged_cfg[sk] = prev.config[sk]
                    ch = ch.model_copy(update={"config": merged_cfg})
                self.storage.save_channel(ch)
                channels_imported += 1

        profiles_imported = 0
        raw_profiles = bundle.get("profiles")
        if isinstance(raw_profiles, list):
            for item in raw_profiles:
                prof = RoutingProfile.model_validate(item)
                self.storage.save_profile(prof)
                profiles_imported += 1

        rules_imported = 0
        raw_rules = bundle.get("rules")
        if isinstance(raw_rules, list):
            for item in raw_rules:
                rule = MessageRule.model_validate(item)
                self.rule_manager.save_rule(rule)
                rules_imported += 1

        watchdogs_imported = 0
        raw_watchdogs = bundle.get("watchdogs")
        if isinstance(raw_watchdogs, list):
            for item in raw_watchdogs:
                wd = WatchdogItem.model_validate(item)
                colliding = self.watchdog_manager.get_watchdog(wd.slug)
                if colliding is not None and colliding.id != wd.id:
                    self.watchdog_manager.delete_watchdog(colliding.id)
                self.watchdog_manager.save_watchdog(wd)
                watchdogs_imported += 1

        app_tokens_imported = 0
        raw_app_tokens = bundle.get("app_tokens")
        if isinstance(raw_app_tokens, list):
            for item in raw_app_tokens:
                tok = AppToken.model_validate(item)
                prev_tok = existing_app_tokens.get(tok.id)
                if tok.token == SECRET_MASK:
                    if prev_tok is not None:
                        tok = tok.model_copy(update={"token": prev_tok.token})
                    else:
                        tok = tok.model_copy(
                            update={"token": f"opk_{secrets.token_urlsafe(24)}"}
                        )
                elif (
                    mode == "merge"
                    and prev_tok is not None
                    and prev_tok.token != tok.token
                ):
                    # Allow explicit unmasked token rotation when re-importing in merge mode
                    self.storage.delete_app_token(prev_tok.id)
                self.storage.save_app_token(tok)
                app_tokens_imported += 1

        topics_imported = 0
        raw_topics = bundle.get("topics")
        if isinstance(raw_topics, list):
            for item in raw_topics:
                topic = TopicItem.model_validate(item)
                prev_topic = existing_topics.get(topic.slug)
                if (
                    topic.invite_code == SECRET_MASK
                    and prev_topic is not None
                    and prev_topic.invite_code is not None
                ):
                    topic = topic.model_copy(
                        update={"invite_code": prev_topic.invite_code}
                    )
                self.storage.save_topic(topic)
                topics_imported += 1

        topic_subscribers_imported = 0
        raw_topic_subs = bundle.get("topic_subscribers")
        if isinstance(raw_topic_subs, list):
            for item in raw_topic_subs:
                sub = TopicSubscriber.model_validate(item)
                prev_sub = existing_topic_subs.get(sub.id)
                updates: Dict[str, Any] = {}
                if prev_sub is not None and sub.config:
                    merged_sub_cfg = dict(sub.config)
                    sec_keys = get_channel_secret_keys(
                        sub.channel_type, merged_sub_cfg
                    )
                    for sk in sec_keys:
                        if (
                            merged_sub_cfg.get(sk) == SECRET_MASK
                            and sk in prev_sub.config
                        ):
                            merged_sub_cfg[sk] = prev_sub.config[sk]
                    updates["config"] = merged_sub_cfg

                if sub.unsubscribe_token == SECRET_MASK:
                    if prev_sub is not None:
                        updates["unsubscribe_token"] = prev_sub.unsubscribe_token
                    else:
                        updates["unsubscribe_token"] = secrets.token_urlsafe(24)

                if updates:
                    sub = sub.model_copy(update=updates)

                if (
                    mode == "merge"
                    and prev_sub is not None
                    and prev_sub.unsubscribe_token != sub.unsubscribe_token
                ):
                    self.storage.delete_topic_subscriber(prev_sub.id)

                self.storage.save_topic_subscriber(sub)
                topic_subscribers_imported += 1

        watchers_imported = 0
        raw_watchers = bundle.get("watchers")
        if isinstance(raw_watchers, list):
            for item in raw_watchers:
                watcher = WatcherItem.model_validate(item)
                prev_w = existing_watchers.get(watcher.id)
                if prev_w is not None and watcher.config and prev_w.config:
                    restored_w_cfg = _restore_masked_sensitive_dict(
                        watcher.config, prev_w.config
                    )
                    watcher = watcher.model_copy(update={"config": restored_w_cfg})
                self.storage.save_watcher(watcher)
                watchers_imported += 1

        runbooks_imported = 0
        raw_runbooks = bundle.get("runbooks")
        if isinstance(raw_runbooks, list):
            for item in raw_runbooks:
                rb = RunbookItem.model_validate(item)
                prev_rb = existing_runbooks.get(rb.id)
                if prev_rb is not None and rb.http_config and prev_rb.http_config:
                    restored_http = _restore_masked_sensitive_dict(
                        rb.http_config, prev_rb.http_config
                    )
                    rb = rb.model_copy(update={"http_config": restored_http})
                self.storage.save_runbook(rb)
                runbooks_imported += 1

        mcp_upstreams_imported = 0
        raw_mcp_upstreams = bundle.get("mcp_guard_upstreams")
        if isinstance(raw_mcp_upstreams, list):
            for item in raw_mcp_upstreams:
                up = MCPUpstreamConfig.model_validate(item)
                prev_up = existing_mcp_upstreams.get(up.id)
                if prev_up is not None:
                    up_updates: Dict[str, Any] = {}
                    if up.env and prev_up.env:
                        up_updates["env"] = _restore_masked_sensitive_dict(
                            up.env, prev_up.env
                        )
                    if up.http_headers and prev_up.http_headers:
                        up_updates["http_headers"] = _restore_masked_sensitive_dict(
                            up.http_headers, prev_up.http_headers
                        )
                    if up_updates:
                        up = up.model_copy(update=up_updates)
                self.storage.save_mcp_upstream(up)
                mcp_upstreams_imported += 1

        smtp_relay_upstreams_imported = 0
        raw_smtp_relay_upstreams = bundle.get("smtp_relay_upstreams")
        if isinstance(raw_smtp_relay_upstreams, list):
            for item in raw_smtp_relay_upstreams:
                sru = SmtpRelayUpstream.model_validate(item)
                prev_sru = existing_smtp_relay_upstreams.get(sru.id)
                if sru.password == SECRET_MASK and prev_sru is not None:
                    sru = sru.model_copy(update={"password": prev_sru.password})
                elif sru.password == SECRET_MASK:
                    sru = sru.model_copy(update={"password": ""})
                self.storage.save_smtp_relay_upstream(sru)
                smtp_relay_upstreams_imported += 1

        smtp_relay_accounts_imported = 0
        raw_smtp_relay_accounts = bundle.get("smtp_relay_accounts")
        if isinstance(raw_smtp_relay_accounts, list):
            for item in raw_smtp_relay_accounts:
                sra = SmtpRelayAccount.model_validate(item)
                prev_sra = existing_smtp_relay_accounts.get(sra.id)
                sra_updates: Dict[str, Any] = {}
                if sra.password_hash == SECRET_MASK:
                    if prev_sra is not None:
                        sra_updates["password_hash"] = prev_sra.password_hash
                        sra_updates["password_salt"] = prev_sra.password_salt
                    else:
                        # Masked backup imported onto a clean instance: leave disabled until admin rotates password
                        sra_updates["password_hash"] = ""
                        sra_updates["password_salt"] = ""
                        sra_updates["enabled"] = False
                elif sra.password_salt == SECRET_MASK and prev_sra is not None:
                    sra_updates["password_salt"] = prev_sra.password_salt
                if sra_updates:
                    sra = sra.model_copy(update=sra_updates)
                # Resolve username collision cleanly on merge
                colliding = self.storage.get_smtp_relay_account_by_username(sra.username)
                if colliding is not None and colliding.id != sra.id:
                    self.storage.delete_smtp_relay_account(colliding.id)
                self.storage.save_smtp_relay_account(sra)
                smtp_relay_accounts_imported += 1

        raw_settings = bundle.get("settings")
        if isinstance(raw_settings, dict):
            skip_internal = {
                RuleManager.SETTINGS_KEY,
                WatchdogManager.SETTINGS_KEY,
                "agent_config",
                *AGENT_SETTING_KEYS,
            }
            for k, v in raw_settings.items():
                if k in skip_internal:
                    continue
                if is_secret_setting_key(k) and v == SECRET_MASK:
                    continue
                if isinstance(v, dict):
                    prev_dict = self.storage.get_setting(k, default=None)
                    if isinstance(prev_dict, dict):
                        v = _merge_masked_nested_setting(v, prev_dict)
                self.storage.set_setting(k, v)

        raw_agent_cfg = bundle.get("agent_config")
        if isinstance(raw_agent_cfg, dict):
            ac_updates = dict(raw_agent_cfg)
            inc_agent_key = ac_updates.get("agent_api_key")
            inc_llm_key = ac_updates.get("llm_api_key")

            unmasked_candidates = [
                str(val)
                for val in (inc_agent_key, inc_llm_key)
                if val is not None and val != SECRET_MASK
            ]
            non_empty_candidates = [c for c in unmasked_candidates if c != ""]

            if non_empty_candidates:
                chosen_key = non_empty_candidates[0]
                ac_updates["agent_api_key"] = chosen_key
                if self.storage.get_setting("llm_api_key", None) is not None:
                    self.storage.set_setting("llm_api_key", chosen_key)
            elif inc_agent_key == SECRET_MASK or inc_llm_key == SECRET_MASK:
                # Signal save_agent_config to preserve existing DB secret
                ac_updates["agent_api_key"] = SECRET_MASK
            elif unmasked_candidates:
                ac_updates["agent_api_key"] = unmasked_candidates[0]

            save_agent_config(self.storage, ac_updates)

        return {
            "channels": channels_imported,
            "profiles": profiles_imported,
            "rules": rules_imported,
            "watchdogs": watchdogs_imported,
            "app_tokens": app_tokens_imported,
            "topics": topics_imported,
            "topic_subscribers": topic_subscribers_imported,
            "watchers": watchers_imported,
            "runbooks": runbooks_imported,
            "mcp_guard_upstreams": mcp_upstreams_imported,
            "smtp_relay_upstreams": smtp_relay_upstreams_imported,
            "smtp_relay_accounts": smtp_relay_accounts_imported,
        }

    async def resend_message(self, message_id: str) -> PushDispatchReport:
        """
        Reconstruct a historical PushMessage by `message_id` and re-dispatch it immediately,
        bypassing fingerprint deduplication so operators can replay critical notifications.
        """
        getter = getattr(self.storage, "get_history_detail", None) or self.storage.get_history
        detail = getter(message_id)
        if detail is None:
            raise KeyError(f"History message '{message_id}' not found.")

        raw_fmt = detail.get("format")
        fmt = MessageFormat(raw_fmt) if raw_fmt else MessageFormat.MARKDOWN

        raw_lvl = detail.get("level")
        lvl = MessageLevel(raw_lvl) if raw_lvl else MessageLevel.INFO

        raw_channels = detail.get("channels")
        channels = (
            [str(c) for c in raw_channels if str(c).strip()]
            if isinstance(raw_channels, list)
            else None
        )

        msg = PushMessage(
            title=str(detail.get("title") or "有新推送消息"),
            content=str(detail.get("content") or ""),
            format=fmt,
            level=lvl,
            url=detail.get("url"),
            tags=list(detail.get("tags") or []),
            channels=channels,
            profile=detail.get("profile"),
            source="resend",
            extra={
                "bypass_dedup": True,
                "resent_from": message_id,
            },
        )
        return await self.engine.dispatch(msg)
