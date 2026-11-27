from __future__ import annotations

from typing import Any, Dict, List, Literal, Optional, Set

from omnipush.agent.analyzers import (
    AGENT_SETTING_KEYS,
    load_agent_config,
    save_agent_config,
)
from omnipush.channels import get_channel_plugin
from omnipush.engine import OmniPushEngine
from omnipush.models import (
    ChannelInstance,
    MessageFormat,
    MessageLevel,
    PushDispatchReport,
    PushMessage,
    RoutingProfile,
    utc_now_iso,
)
from omnipush.rules import MessageRule, RuleManager
from omnipush.storage import OmniPushStorage
from omnipush.watchdog import WatchdogItem, WatchdogManager

SECRET_MASK = "********"

COMMON_CHANNEL_SECRET_KEYS: frozenset[str] = frozenset(
    {
        "token",
        "secret",
        "password",
        "api_key",
        "bot_token",
        "sendkey",
        "pushkey",
        "corpsecret",
        "app_token",
        "access_token",
    }
)

SENSITIVE_SETTING_KEYS: frozenset[str] = frozenset(
    {
        "api_key",
        "agent_api_key",
        "llm_api_key",
        "openai_api_key",
    }
)


def is_secret_setting_key(key: str) -> bool:
    key_lower = str(key or "").strip().lower()
    return (
        key_lower in SENSITIVE_SETTING_KEYS
        or key_lower == "bot_token"
        or key_lower.endswith(("_api_key", "_secret", "_password", "_token"))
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
    return val


def _merge_masked_nested_setting(incoming: Dict[str, Any], existing: Dict[str, Any]) -> Dict[str, Any]:
    out = dict(incoming)
    for nk, nv in incoming.items():
        if is_secret_setting_key(nk) and nv == SECRET_MASK and nk in existing:
            out[nk] = existing[nk]
        elif isinstance(nv, dict) and isinstance(existing.get(nk), dict):
            out[nk] = _merge_masked_nested_setting(nv, existing[nk])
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
        if key_lower in COMMON_CHANNEL_SECRET_KEYS or key_lower.endswith(
            ("_secret", "_token", "_password", "_api_key")
        ):
            secret_keys.add(key)

    return secret_keys


class BackupManager:
    """
    One-click configuration backup exporter/importer (with safe credential masking
    and secret-preserving re-import) plus history message replay/resend.
    """

    SCHEMA_VERSION = "2.0"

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
        Export channels, profiles, rules, watchdogs, gateway settings, and AI agent config.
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
            "settings": gateway_settings,
            "agent_config": agent_cfg,
        }

    def import_backup(
        self,
        bundle: Dict[str, Any],
        mode: Literal["merge", "replace"] = "merge",
    ) -> Dict[str, int]:
        """
        Import a backup bundle in `"merge"` or `"replace"` mode.
        Preserves stored secrets whenever incoming masked fields contain `"********"`.
        """
        if not isinstance(bundle, dict):
            raise ValueError("Backup bundle must be a JSON object (dict).")
        if mode not in ("merge", "replace"):
            raise ValueError(f"Unsupported import mode: '{mode}'.")

        # Snapshot existing channels BEFORE clearing so masked backups still preserve local secrets
        existing_channels: Dict[str, ChannelInstance] = {
            ch.id: ch for ch in self.storage.list_channels(enabled_only=False)
        }

        if mode == "replace":
            for cid in list(existing_channels.keys()):
                self.storage.delete_channel(cid)
            for prof in self.storage.list_profiles():
                self.storage.delete_profile(prof.name)
            self.rule_manager.clear_rules()
            self.watchdog_manager.clear_watchdogs()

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
