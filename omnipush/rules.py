from __future__ import annotations

import logging
import re
import threading
import uuid
from typing import Any, Dict, List, Literal, Optional, Tuple, Union

from pydantic import BaseModel, ConfigDict, Field

try:
    from loguru import logger
except ImportError:  # pragma: no cover
    logger = logging.getLogger("omnipush.rules")

from omnipush.models import MessageLevel, PushMessage, utc_now_iso
from omnipush.storage import OmniPushStorage

RuleMatchFieldLiteral = Literal["any", "title", "content", "source"]
RuleActionLiteral = Literal["drop", "upgrade_critical", "set_level", "route"]


class MessageRule(BaseModel):
    """Smart keyword filter, severity escalation, and dynamic routing rule."""

    model_config = ConfigDict(extra="ignore")

    id: str = Field(default_factory=lambda: f"rule_{uuid.uuid4().hex[:10]}")
    name: str
    enabled: bool = True
    keywords: List[str] = Field(default_factory=list)
    match_field: RuleMatchFieldLiteral = "any"
    action: RuleActionLiteral = "drop"
    target_level: Optional[MessageLevel] = None
    target_profile: Optional[str] = None
    extra_channels: List[str] = Field(default_factory=list)
    force_analyze: bool = False
    created_at: str = Field(default_factory=utc_now_iso)


class RuleEvaluationOutcome(BaseModel):
    """Result summary after evaluating a PushMessage against active MessageRules."""

    model_config = ConfigDict(extra="ignore")

    dropped: bool = False
    dropped_by_rule_id: Optional[str] = None
    dropped_by_rule_name: Optional[str] = None
    matched_rule_ids: List[str] = Field(default_factory=list)


class RuleManager:
    """
    Thread-safe manager for persistent or in-memory `MessageRule` definitions.
    Evaluates incoming `PushMessage` envelopes prior to DND and deduplication checks.
    """

    SETTINGS_KEY = "message_rules"

    def __init__(self, storage: Optional[OmniPushStorage] = None) -> None:
        self.storage = storage
        self._lock = threading.RLock()
        self._mem_rules: List[MessageRule] = []

    def _load_raw_rules(self) -> List[MessageRule]:
        if self.storage is None:
            return [r.model_copy(deep=True) for r in self._mem_rules]

        raw = self.storage.get_setting(self.SETTINGS_KEY, [])
        if not isinstance(raw, list):
            return []

        parsed: List[MessageRule] = []
        for item in raw:
            try:
                parsed.append(MessageRule.model_validate(item))
            except Exception as exc:  # pragma: no cover
                logger.warning(f"Skipping invalid stored MessageRule entry: {exc}")
        return parsed

    def _persist_rules(self, rules: List[MessageRule]) -> None:
        if self.storage is None:
            self._mem_rules = [r.model_copy(deep=True) for r in rules]
            return
        serialized = [r.model_dump(mode="json") for r in rules]
        self.storage.set_setting(self.SETTINGS_KEY, serialized)

    def list_rules(self) -> List[MessageRule]:
        with self._lock:
            return self._load_raw_rules()

    def get_rule(self, rule_id: str) -> Optional[MessageRule]:
        target = str(rule_id or "").strip()
        if not target:
            return None
        with self._lock:
            for rule in self._load_raw_rules():
                if rule.id == target:
                    return rule
            return None

    def save_rule(self, rule: Union[MessageRule, Dict[str, Any]]) -> MessageRule:
        validated = (
            rule.model_copy(deep=True)
            if isinstance(rule, MessageRule)
            else MessageRule.model_validate(rule)
        )
        with self._lock:
            rules = self._load_raw_rules()
            replaced = False
            for idx, existing in enumerate(rules):
                if existing.id == validated.id:
                    rules[idx] = validated
                    replaced = True
                    break
            if not replaced:
                rules.append(validated)
            self._persist_rules(rules)
            return validated

    def delete_rule(self, rule_id: str) -> bool:
        target = str(rule_id or "").strip()
        if not target:
            return False
        with self._lock:
            rules = self._load_raw_rules()
            kept = [r for r in rules if r.id != target]
            if len(kept) == len(rules):
                return False
            self._persist_rules(kept)
            return True

    def clear_rules(self) -> int:
        with self._lock:
            rules = self._load_raw_rules()
            count = len(rules)
            self._persist_rules([])
            return count

    @staticmethod
    def _extract_candidate_fields(
        msg: PushMessage, match_field: RuleMatchFieldLiteral
    ) -> List[str]:
        if match_field == "title":
            return [msg.title or ""]
        if match_field == "content":
            return [msg.content or ""]
        if match_field == "source":
            return [msg.source or ""]
        return [msg.title or "", msg.content or "", msg.source or ""]

    @staticmethod
    def _keyword_matches(keyword: str, candidates: List[str]) -> bool:
        kw = str(keyword or "").strip()
        if not kw:
            return False

        if kw[:6].lower() == "regex:":
            pattern = kw[6:]
            if not pattern:
                return False
            try:
                compiled = re.compile(pattern, flags=re.IGNORECASE)
            except re.error as exc:
                logger.warning(f"Invalid regex in MessageRule '{kw}': {exc}")
                return False
            return any(compiled.search(text) is not None for text in candidates)

        kw_lower = kw.lower()
        return any(kw_lower in text.lower() for text in candidates)

    @classmethod
    def matches_rule(cls, rule: MessageRule, msg: PushMessage) -> bool:
        if not rule.keywords:
            return False
        candidates = cls._extract_candidate_fields(msg, rule.match_field)
        return any(cls._keyword_matches(kw, candidates) for kw in rule.keywords)

    def evaluate(
        self, msg: PushMessage
    ) -> Tuple[PushMessage, RuleEvaluationOutcome]:
        """
        Evaluate enabled rules in order on a copy of `msg`.
        Skips internal system messages when `msg.extra.get("bypass_rules")` is truthy.
        """
        if bool(msg.extra.get("bypass_rules")):
            return msg, RuleEvaluationOutcome()

        rules = self.list_rules()
        if not rules:
            return msg, RuleEvaluationOutcome()

        current = msg.model_copy(deep=True)
        matched_ids: List[str] = []

        for rule in rules:
            if not rule.enabled:
                continue
            if not self.matches_rule(rule, current):
                continue

            matched_ids.append(rule.id)

            if rule.action == "drop":
                return (
                    current,
                    RuleEvaluationOutcome(
                        dropped=True,
                        dropped_by_rule_id=rule.id,
                        dropped_by_rule_name=rule.name,
                        matched_rule_ids=matched_ids,
                    ),
                )

            if rule.action == "upgrade_critical":
                current.level = MessageLevel.CRITICAL
            elif rule.action == "set_level" and rule.target_level is not None:
                current.level = rule.target_level
            elif rule.action == "route" and rule.target_level is not None:
                current.level = rule.target_level

            if rule.target_profile and rule.target_profile.strip():
                current.profile = rule.target_profile.strip()

            clean_extra = [
                str(ch).strip() for ch in rule.extra_channels if str(ch).strip()
            ]
            if clean_extra:
                if current.profile:
                    existing_extra = list(current.extra.get("_extra_channels") or [])
                    for ch_sel in clean_extra:
                        if ch_sel not in existing_extra:
                            existing_extra.append(ch_sel)
                    current.extra = {
                        **current.extra,
                        "_extra_channels": existing_extra,
                    }
                elif current.channels is not None:
                    merged = list(current.channels)
                    for ch_sel in clean_extra:
                        if ch_sel not in merged:
                            merged.append(ch_sel)
                    current.channels = merged
                elif rule.action == "route":
                    current.channels = list(dict.fromkeys(clean_extra))
                else:
                    base_ids: List[str] = []
                    if self.storage is not None:
                        base_ids = [
                            ch.id for ch in self.storage.list_channels(enabled_only=True)
                        ]
                    current.channels = list(dict.fromkeys([*base_ids, *clean_extra]))

            if rule.force_analyze:
                current.analyze = True

        return current, RuleEvaluationOutcome(
            dropped=False,
            matched_rule_ids=matched_ids,
        )
