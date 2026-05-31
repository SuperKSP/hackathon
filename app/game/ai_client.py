from __future__ import annotations

import json
import os
import random
import re
from typing import Any

import httpx
from dotenv import load_dotenv

from app.game.models import Evidence, InfluenceAnalysis, ImpressionDelta


load_dotenv()


def _extract_first_json_object(text: str) -> dict[str, Any] | None:
    match = re.search(r"\{[\s\S]*\}", text)
    if not match:
        return None
    raw = match.group(0)
    try:
        return json.loads(raw)
    except Exception:
        return None


class OpenAICompatClient:
    def __init__(self) -> None:
        self.base_url = os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1").rstrip("/")
        self.api_key = os.getenv("OPENAI_API_KEY", "").strip()
        self.model = os.getenv("OPENAI_MODEL", "gpt-4o-mini")
        self.timeout_s = float(os.getenv("OPENAI_TIMEOUT_S", "12"))

    def enabled(self) -> bool:
        return bool(self.api_key)

    def _chat_completions_url(self) -> str:
        if self.base_url.endswith("/v1"):
            return f"{self.base_url}/chat/completions"
        return f"{self.base_url}/v1/chat/completions"

    async def analyze_influence(
        self,
        npc_id: str,
        npc_name: str,
        npc_persona: str,
        player_text: str,
        impressions_to_player: dict[str, int],
        world_stress: int,
    ) -> InfluenceAnalysis:
        if not self.enabled():
            return self._mock_analysis(npc_id=npc_id, player_text=player_text)

        system = (
            "你是一个游戏导演助手。你只输出 JSON，不要输出任何解释文字。"
            "你要把玩家对 NPC 的一句话，解析成对“NPC->玩家”的四维印象变化建议。"
            "约束：每一维变化范围[-15,15]；总变化预算(四维绝对值之和)不超过25。"
            "输出字段：strategies(array[str]), suggestedToPlayer({trust,hostility,dependency,fear}), impulseTilt(-1..1), moralTilt(-1..1), rationale(string)。"
        )
        user = {
            "npc": {"id": npc_id, "name": npc_name, "persona": npc_persona},
            "playerText": player_text,
            "impressionsToPlayer": impressions_to_player,
            "worldStress": world_stress,
        }

        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": json.dumps(user, ensure_ascii=False)},
            ],
            "temperature": 0.7,
        }
        headers = {"Authorization": f"Bearer {self.api_key}"}
        try:
            async with httpx.AsyncClient(timeout=self.timeout_s) as client:
                resp = await client.post(self._chat_completions_url(), headers=headers, json=payload)
                resp.raise_for_status()
                data = resp.json()
        except Exception as e:
            fallback = self._mock_analysis(npc_id=npc_id, player_text=player_text)
            fallback.rationale = f"fallback:{type(e).__name__}"
            return fallback

        content = data["choices"][0]["message"]["content"]
        obj = _extract_first_json_object(content) or {}

        suggested = obj.get("suggestedToPlayer") or {}
        delta = ImpressionDelta(
            trust=int(suggested.get("trust", 0)),
            hostility=int(suggested.get("hostility", 0)),
            dependency=int(suggested.get("dependency", 0)),
            fear=int(suggested.get("fear", 0)),
        )
        if delta.budget_cost() > 25:
            scale = 25 / max(1, delta.budget_cost())
            delta = delta.scaled(scale)

        return InfluenceAnalysis(
            npcId=npc_id,
            playerText=player_text,
            strategies=[str(s) for s in (obj.get("strategies") or [])][:6],
            suggestedToPlayer=delta,
            impulseTilt=float(obj.get("impulseTilt", 0.0)),
            moralTilt=float(obj.get("moralTilt", 0.0)),
            evidence=Evidence(),
            rationale=str(obj.get("rationale", ""))[:200] or "ai",
        )

    async def classify_dialogue_intent(
        self,
        npc_id: str,
        npc_name: str,
        npc_persona: str,
        player_text: str,
        active_issue: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if not self.enabled():
            return self._classify_dialogue_intent_local(player_text=player_text, active_issue=active_issue or {})

        system = (
            "你是对话意图分类器。你只输出 JSON，不要输出任何解释文字。"
            "把玩家对 NPC 的一句话分类为：smalltalk(无目的闲聊)/emotion(情绪表达与安抚)/functional(明确行动诉求或目标导向)。"
            "严格规则：只有当玩家明确提出“要做什么/让谁去做什么/采取行动/推进某个目标”时才标记为 functional。"
            "如果只是倾诉、共情、安慰、询问感受、泛泛聊天，即使有问号，也不要标记为 functional。"
            "输出字段：intentType(one of: smalltalk|emotion|functional), goal(one of: investigate|confront|seek_help|none), keywords(array[str]<=6), confidence(0..1), rationale(string<=60)。"
        )
        user = {
            "npc": {"id": npc_id, "name": npc_name, "persona": npc_persona},
            "playerText": player_text,
            "activeIssue": active_issue or {},
        }
        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": json.dumps(user, ensure_ascii=False)},
            ],
            "temperature": 0.2,
        }
        headers = {"Authorization": f"Bearer {self.api_key}"}
        try:
            async with httpx.AsyncClient(timeout=self.timeout_s) as client:
                resp = await client.post(self._chat_completions_url(), headers=headers, json=payload)
                resp.raise_for_status()
                data = resp.json()
        except Exception:
            return self._classify_dialogue_intent_local(player_text=player_text, active_issue=active_issue or {})

        content = data["choices"][0]["message"]["content"]
        obj = _extract_first_json_object(content) or {}
        intent_type = str(obj.get("intentType", "")).strip()
        goal = str(obj.get("goal", "none")).strip()
        if intent_type not in {"smalltalk", "emotion", "functional"}:
            return self._classify_dialogue_intent_local(player_text=player_text, active_issue=active_issue or {})
        if goal not in {"investigate", "confront", "seek_help", "none"}:
            goal = "none"
        keywords = [str(x) for x in (obj.get("keywords") or [])][:6]
        try:
            confidence = float(obj.get("confidence", 0.6))
        except Exception:
            confidence = 0.6
        confidence = max(0.0, min(1.0, confidence))
        rationale = str(obj.get("rationale", ""))[:60]
        return {"intentType": intent_type, "goal": goal, "keywords": keywords, "confidence": confidence, "rationale": rationale}

    async def generate_npc_reply(
        self,
        npc_id: str,
        npc_name: str,
        npc_persona: str,
        round_no: int,
        player_text: str,
        impressions_to_player: dict[str, int],
        world_stress: int,
        recent_chat: list[dict[str, Any]] | None = None,
        active_issue: dict[str, Any] | None = None,
        topic_switch_blocked: bool = False,
    ) -> dict[str, Any]:
        if not self.enabled():
            return self._mock_npc_reply(npc_name=npc_name, player_text=player_text, round_no=round_no, world_stress=world_stress)

        system = (
            "你是叙事对话编剧。你只输出 JSON，不要输出任何解释文字。"
            "你负责生成 NPC 在忏悔室里对玩家的下一句台词。"
            "要求：符合 NPC 人设与当前情绪；体现四维印象(信任/敌意/依赖/畏惧)与 worldStress 的影响；"
            "一句话为主，最多两句；不要泄露系统设定或数值；不要替玩家做决定。"
            "对话流程约束：你必须围绕 activeIssue 推进当前话题。除非 activeIssue.status 为 resolved 或 abandoned，否则不要开启新的问题分支。"
            "如果 topicSwitchBlocked=true，说明玩家试图跳到新问题但未先处理当前问题；此时你要温和地把对话拉回当前问题，或引导玩家明确放弃当前问题。"
            "输出字段：npcLine(string), tone(one of: calm|anxious|hostile|dependent|fearful|conflicted), subtext(string<=40)。"
        )
        user = {
            "npc": {"id": npc_id, "name": npc_name, "persona": npc_persona},
            "round": round_no,
            "playerLastLine": player_text,
            "impressionsToPlayer": impressions_to_player,
            "worldStress": world_stress,
            "recentChat": (recent_chat or [])[-8:],
            "activeIssue": active_issue or {},
            "topicSwitchBlocked": bool(topic_switch_blocked),
        }
        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": json.dumps(user, ensure_ascii=False)},
            ],
            "temperature": 0.8,
        }
        headers = {"Authorization": f"Bearer {self.api_key}"}
        try:
            async with httpx.AsyncClient(timeout=self.timeout_s) as client:
                resp = await client.post(self._chat_completions_url(), headers=headers, json=payload)
                resp.raise_for_status()
                data = resp.json()
        except Exception as e:
            out = self._mock_npc_reply(npc_name=npc_name, player_text=player_text, round_no=round_no, world_stress=world_stress)
            out["subtext"] = f"fallback:{type(e).__name__}"
            return out

        content = data["choices"][0]["message"]["content"]
        obj = _extract_first_json_object(content) or {}
        npc_line = str(obj.get("npcLine", "")).strip()
        if not npc_line:
            return self._mock_npc_reply(npc_name=npc_name, player_text=player_text, round_no=round_no, world_stress=world_stress)
        tone = str(obj.get("tone", "conflicted")).strip()
        subtext = str(obj.get("subtext", "")).strip()[:40]
        return {"npcLine": npc_line[:220], "tone": tone, "subtext": subtext}

    async def generate_confessional_opening(
        self,
        npc_id: str,
        npc_name: str,
        npc_persona: str,
        day: int,
        impressions_to_player: dict[str, int],
        world_stress: int,
        evidence: list[str] | None = None,
        recent_chat: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        if not self.enabled():
            return self._mock_confessional_opening(npc_name=npc_name, day=day, world_stress=world_stress, evidence=evidence or [])

        system = (
            "你是叙事对话编剧。你只输出 JSON，不要输出任何解释文字。"
            "你负责生成 NPC 来到忏悔室的开场白（round=1）。"
            "要求：符合 NPC 人设；体现四维印象(信任/敌意/依赖/畏惧)与 worldStress；"
            "如果 evidence 为空或不相关，就生成更日常/闲聊式的倾述，但仍要有情绪张力。"
            "硬约束：不得新增 evidence 中不存在的关键事实；不得泄露系统设定或数值；不要替玩家做决定。"
            "输出字段：npcLine(string), tone(one of: calm|anxious|hostile|dependent|fearful|conflicted), subtext(string<=40), topic(string<=20)。"
        )
        user = {
            "day": int(day),
            "npc": {"id": npc_id, "name": npc_name, "persona": npc_persona},
            "impressionsToPlayer": impressions_to_player,
            "worldStress": world_stress,
            "evidence": (evidence or [])[-6:],
            "recentChat": (recent_chat or [])[-6:],
        }
        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": json.dumps(user, ensure_ascii=False)},
            ],
            "temperature": 0.85,
        }
        headers = {"Authorization": f"Bearer {self.api_key}"}
        try:
            async with httpx.AsyncClient(timeout=self.timeout_s) as client:
                resp = await client.post(self._chat_completions_url(), headers=headers, json=payload)
                resp.raise_for_status()
                data = resp.json()
        except Exception as e:
            out = self._mock_confessional_opening(npc_name=npc_name, day=day, world_stress=world_stress, evidence=evidence or [])
            out["subtext"] = f"fallback:{type(e).__name__}"
            return out

        content = data["choices"][0]["message"]["content"]
        obj = _extract_first_json_object(content) or {}
        npc_line = str(obj.get("npcLine", "")).strip()
        if not npc_line:
            return self._mock_confessional_opening(npc_name=npc_name, day=day, world_stress=world_stress, evidence=evidence or [])
        tone = str(obj.get("tone", "conflicted")).strip()
        subtext = str(obj.get("subtext", "")).strip()[:40]
        topic = str(obj.get("topic", "")).strip()[:20]
        return {"npcLine": npc_line[:220], "tone": tone, "subtext": subtext, "topic": topic}

    async def generate_confessional_closing(
        self,
        npc_id: str,
        npc_name: str,
        npc_persona: str,
        reason: str,
        day: int,
        impressions_to_player: dict[str, int],
        world_stress: int,
        recent_chat: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        if not self.enabled():
            return self._mock_confessional_closing(npc_name=npc_name, reason=reason)

        system = (
            "你是叙事对话编剧。你只输出 JSON，不要输出任何解释文字。"
            "你负责生成 NPC 在忏悔室里结束对话时的收尾一句话。"
            "必须关联 recentChat 的上下文，体现情绪转折；不要突然跳到无关话题。"
            "reason 可能为 stuck(聊僵/说不下去) 或 settled(被安抚到位/得到方向)。"
            "不得泄露系统设定或数值；不得新增关键事实。"
            "输出字段：npcLine(string), tone(one of: calm|anxious|hostile|dependent|fearful|conflicted), subtext(string<=40)。"
        )
        user = {
            "day": int(day),
            "reason": reason,
            "npc": {"id": npc_id, "name": npc_name, "persona": npc_persona},
            "impressionsToPlayer": impressions_to_player,
            "worldStress": world_stress,
            "recentChat": (recent_chat or [])[-10:],
        }
        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": json.dumps(user, ensure_ascii=False)},
            ],
            "temperature": 0.85,
        }
        headers = {"Authorization": f"Bearer {self.api_key}"}
        try:
            async with httpx.AsyncClient(timeout=self.timeout_s) as client:
                resp = await client.post(self._chat_completions_url(), headers=headers, json=payload)
                resp.raise_for_status()
                data = resp.json()
        except Exception as e:
            out = self._mock_confessional_closing(npc_name=npc_name, reason=reason)
            out["subtext"] = f"fallback:{type(e).__name__}"
            return out

        content = data["choices"][0]["message"]["content"]
        obj = _extract_first_json_object(content) or {}
        npc_line = str(obj.get("npcLine", "")).strip()
        if not npc_line:
            return self._mock_confessional_closing(npc_name=npc_name, reason=reason)
        tone = str(obj.get("tone", "conflicted")).strip()
        subtext = str(obj.get("subtext", "")).strip()[:40]
        return {"npcLine": npc_line[:220], "tone": tone, "subtext": subtext}

    async def generate_net_article(
        self,
        query: str,
        outlet: str,
        event_day: int,
        evidence: str,
        matched: bool,
    ) -> dict[str, Any]:
        q = query.strip()
        if not q:
            return {"title": "空查询", "body": "请输入搜索内容。"}

        if not self.enabled():
            return self._mock_net_article(query=q, outlet=outlet, event_day=event_day, evidence=evidence, matched=matched)

        system = (
            "你是新闻/论坛文案写手。你只输出 JSON，不要输出任何解释文字。"
            "你要把输入的 evidence 改写成一段像“本地媒体报道/论坛热帖”的短文。"
            "硬约束：只能使用 evidence 中出现的事实；不得新增关键事实、不得编造人物新行为。"
            "必须包含字段 outlet 与 eventDay，并且正文必须出现 query 原文。"
            "输出字段：title(string<=30), body(string<=280)。"
        )
        user = {
            "query": q,
            "outlet": outlet,
            "eventDay": int(event_day),
            "matched": bool(matched),
            "evidence": evidence,
        }
        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": json.dumps(user, ensure_ascii=False)},
            ],
            "temperature": 0.85,
        }
        headers = {"Authorization": f"Bearer {self.api_key}"}
        try:
            async with httpx.AsyncClient(timeout=self.timeout_s) as client:
                resp = await client.post(self._chat_completions_url(), headers=headers, json=payload)
                resp.raise_for_status()
                data = resp.json()
        except Exception:
            return self._mock_net_article(query=q, outlet=outlet, event_day=event_day, evidence=evidence, matched=matched)

        content = data["choices"][0]["message"]["content"]
        obj = _extract_first_json_object(content) or {}
        title = str(obj.get("title", "")).strip()[:30] or "相关线索"
        body = str(obj.get("body", "")).strip()[:280]
        if q not in body:
            body = f"关键词：{q}\n" + body
        if f"Day {event_day}" not in body:
            body = f"[{outlet} | Day {int(event_day)}]\n" + body
        return {"title": title, "body": body[:280]}

    async def generate_action_feedback(
        self,
        action_label: str,
        location: str,
        player_text: str,
        outcome: str,
        ap_cost: int,
        stat_changes: dict[str, dict[str, int]],
    ) -> dict[str, Any]:
        if not self.enabled():
            return self._mock_action_feedback(action_label, location, player_text, outcome)

        system = (
            "你是游戏中的行为导演。你只输出 JSON，不要输出任何解释。"
            "请根据玩家行为、场景地点、执行结果，写一句简短生动的场景化描述。"
            "格式要求：以“[行为类型]——”开头；随后用第二人称描述玩家刚刚做了什么，并带出结果气氛。"
            "不要输出数值，不要重复 AP 或属性变化，不要超过60字。"
            "输出字段：summary(string)。"
        )
        user = {
            "actionLabel": action_label,
            "location": location,
            "playerText": player_text,
            "outcome": outcome,
            "apCost": ap_cost,
            "statChanges": stat_changes,
        }
        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": json.dumps(user, ensure_ascii=False)},
            ],
            "temperature": 0.8,
        }
        headers = {"Authorization": f"Bearer {self.api_key}"}
        try:
            async with httpx.AsyncClient(timeout=self.timeout_s) as client:
                resp = await client.post(self._chat_completions_url(), headers=headers, json=payload)
                resp.raise_for_status()
                data = resp.json()
        except Exception:
            return self._mock_action_feedback(action_label, location, player_text, outcome)

        content = data["choices"][0]["message"]["content"]
        obj = _extract_first_json_object(content) or {}
        summary = str(obj.get("summary", "")).strip()
        if not summary:
            return self._mock_action_feedback(action_label, location, player_text, outcome)
        return {"summary": summary[:80]}

    async def generate_intel_feedback(
        self,
        action_label: str,
        location: str,
        player_text: str,
        outcome: str,
        intel_context: dict[str, Any],
    ) -> dict[str, Any]:
        if not self.enabled():
            return self._mock_intel_feedback(action_label, location, player_text, outcome, intel_context)

        system = (
            "你是社会模拟游戏里的情报导演。你只输出 JSON，不要输出任何解释。"
            "根据玩家这次探听/偷听/拜访获得的线索，生成 3-5 句逻辑连贯、内容详实的情报反馈。"
            "要求：必须有具体信息增量；符合小镇传闻、街坊闲聊、邻里观察的口吻；"
            "如果结果失败，也要给出有限线索与不确定性，而不是只说没收获。"
            "不要输出数值，不要输出列表，不要编造输入上下文完全没有的新核心事实。"
            "输出字段：summary(string)。"
        )
        user = {
            "actionLabel": action_label,
            "location": location,
            "playerText": player_text,
            "outcome": outcome,
            "intelContext": intel_context,
        }
        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": json.dumps(user, ensure_ascii=False)},
            ],
            "temperature": 0.8,
        }
        headers = {"Authorization": f"Bearer {self.api_key}"}
        try:
            async with httpx.AsyncClient(timeout=self.timeout_s) as client:
                resp = await client.post(self._chat_completions_url(), headers=headers, json=payload)
                resp.raise_for_status()
                data = resp.json()
        except Exception:
            return self._mock_intel_feedback(action_label, location, player_text, outcome, intel_context)

        content = data["choices"][0]["message"]["content"]
        obj = _extract_first_json_object(content) or {}
        summary = str(obj.get("summary", "")).strip()
        if not summary:
            return self._mock_intel_feedback(action_label, location, player_text, outcome, intel_context)
        return {"summary": summary[:320]}

    async def analyze_action_difficulty(
        self,
        location: str,
        player_text: str,
        world_stress: int,
    ) -> dict[str, Any]:
        if not self.enabled():
            return self._mock_action_difficulty(location=location, player_text=player_text, world_stress=world_stress)

        system = (
            "你是游戏行动难度评估器。你只输出 JSON，不要输出任何解释。"
            "你需要只根据玩家输入行为本身、当前地点、worldStress，评估这次行动的难度。"
            "重要：不要考虑玩家的 action/speech 属性，不要考虑玩家强弱。"
            "难度区间固定为：极易(1-3)、容易(4-7)、一般(8-12)、困难(13-18)、极难(19-23)、不可能(27+)。"
            "如果你想给 24-26，请直接改成 27。"
            "输出字段：difficultyScore(int), difficultyBand(string), reasons(array[string]<=3), blockingRequirements(array[string]<=3), confidence(0..1)。"
        )
        user = {
            "location": location,
            "playerText": player_text,
            "worldStress": world_stress,
        }
        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": json.dumps(user, ensure_ascii=False)},
            ],
            "temperature": 0.4,
        }
        headers = {"Authorization": f"Bearer {self.api_key}"}
        try:
            async with httpx.AsyncClient(timeout=self.timeout_s) as client:
                resp = await client.post(self._chat_completions_url(), headers=headers, json=payload)
                resp.raise_for_status()
                data = resp.json()
        except Exception:
            return self._mock_action_difficulty(location=location, player_text=player_text, world_stress=world_stress)

        content = data["choices"][0]["message"]["content"]
        obj = _extract_first_json_object(content) or {}
        score = int(obj.get("difficultyScore", 12))
        if score < 1:
            score = 1
        if 24 <= score <= 26:
            score = 27
        band = str(obj.get("difficultyBand", "")).strip() or self._difficulty_band_for_score(score)
        reasons = [str(x).strip() for x in (obj.get("reasons") or []) if str(x).strip()][:3]
        blocking = [str(x).strip() for x in (obj.get("blockingRequirements") or []) if str(x).strip()][:3]
        confidence = float(obj.get("confidence", 0.75))
        return {
            "difficultyScore": score,
            "difficultyBand": self._difficulty_band_for_score(score) if not band else band,
            "reasons": reasons,
            "blockingRequirements": blocking,
            "confidence": max(0.0, min(1.0, confidence)),
        }

    async def generate_priest_diary(
        self,
        day: int,
        player_name: str,
        player_stats: dict[str, int],
        world_stress: int,
        free_actions: list[dict[str, Any]],
        confessional_chat: list[dict[str, Any]],
        timeline_events: list[dict[str, Any]],
    ) -> dict[str, Any]:
        if not self.enabled():
            return self._mock_priest_diary(
                day=day,
                player_name=player_name,
                free_actions=free_actions,
                confessional_chat=confessional_chat,
                timeline_events=timeline_events,
            )

        system = (
            "你是一名负责撰写‘神父日记’的叙事助手。你只输出 JSON，不要输出任何解释文字。"
            "你会收到玩家当天的自由行动记录、忏悔室完整对话、以及当日关键时间线事件。"
            "任务分两步同时完成：先完整提取今天发生的核心事件，再将其润色为一篇连贯自然的神父日记。"
            "硬要求：不得遗漏输入中出现的重要事件；不得编造输入中不存在的关键事实；必须保持‘第一人称神父日记’口吻；"
            "语言应克制、观察细密、略带自省，符合在小镇教堂中记录一天见闻的身份。"
            "额外要求：highlights 中每条都是一个独立事件标签，长度控制在5到9个汉字，不要写成整句。"
            "输出字段：title(string<=24), body(string<=900), highlights(array[string]<=8)。"
        )
        user = {
            "day": int(day),
            "playerName": player_name,
            "playerStats": player_stats,
            "worldStress": int(world_stress),
            "freeActions": free_actions[-12:],
            "confessionalChat": confessional_chat[-60:],
            "timelineEvents": timeline_events[-12:],
        }
        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": json.dumps(user, ensure_ascii=False)},
            ],
            "temperature": 0.85,
        }
        headers = {"Authorization": f"Bearer {self.api_key}"}
        try:
            async with httpx.AsyncClient(timeout=max(self.timeout_s, 20)) as client:
                resp = await client.post(self._chat_completions_url(), headers=headers, json=payload)
                resp.raise_for_status()
                data = resp.json()
        except Exception:
            return self._mock_priest_diary(
                day=day,
                player_name=player_name,
                free_actions=free_actions,
                confessional_chat=confessional_chat,
                timeline_events=timeline_events,
            )

        content = data["choices"][0]["message"]["content"]
        obj = _extract_first_json_object(content) or {}
        title = str(obj.get("title", "")).strip()[:24]
        body = str(obj.get("body", "")).strip()[:900]
        if not body:
            return self._mock_priest_diary(
                day=day,
                player_name=player_name,
                free_actions=free_actions,
                confessional_chat=confessional_chat,
                timeline_events=timeline_events,
            )
        highlights = [str(x).strip() for x in (obj.get("highlights") or []) if str(x).strip()][:8]
        return {"title": title or f"Day {int(day)} 神父日记", "body": body, "highlights": highlights, "generatedBy": "ai"}

    def _mock_analysis(self, npc_id: str, player_text: str) -> InfluenceAnalysis:
        text = player_text.strip()
        if any(k in text for k in ["威胁", "否则", "不然", "后果"]):
            delta = ImpressionDelta(trust=-4, hostility=2, dependency=0, fear=8)
            strategies = ["威逼"]
            impulse_tilt = 0.2
            moral_tilt = -0.1
        elif any(k in text for k in ["理解", "没关系", "我会", "别怕", "你不必"]):
            delta = ImpressionDelta(trust=8, hostility=-2, dependency=2, fear=-3)
            strategies = ["安抚", "共情"]
            impulse_tilt = -0.1
            moral_tilt = 0.2
        else:
            delta = ImpressionDelta(trust=3, hostility=0, dependency=1, fear=0)
            strategies = ["试探"]
            impulse_tilt = 0.0
            moral_tilt = 0.0

        if delta.budget_cost() > 25:
            delta = delta.scaled(25 / delta.budget_cost())

        return InfluenceAnalysis(
            npcId=npc_id,
            playerText=player_text,
            strategies=strategies,
            suggestedToPlayer=delta,
            impulseTilt=impulse_tilt,
            moralTilt=moral_tilt,
            evidence=Evidence(),
            rationale="mock",
        )

    def _classify_dialogue_intent_local(self, player_text: str, active_issue: dict[str, Any] | None = None) -> dict[str, Any]:
        text = (player_text or "").strip()
        issue = active_issue or {}
        if not text:
            return {"intentType": "smalltalk", "goal": "none", "keywords": [], "confidence": 0.5, "rationale": "empty"}

        emotional_markers = ["我理解", "我明白", "别怕", "没关系", "辛苦了", "慢慢说", "先冷静", "你可以说", "我会听"]
        functional_markers = ["去", "查", "问清楚", "调查", "对质", "摊牌", "求助", "报警", "找", "告诉", "联系", "离开", "搬走", "逃走"]

        if any(m in text for m in emotional_markers):
            return {"intentType": "emotion", "goal": "none", "keywords": [], "confidence": 0.82, "rationale": "安抚与情绪回应"}
        if any(m in text for m in functional_markers):
            goal = "none"
            if any(m in text for m in ["查", "调查", "问清楚", "打听", "证据", "跟踪"]):
                goal = "investigate"
            elif any(m in text for m in ["摊牌", "对质", "吵", "质问", "对峙"]):
                goal = "confront"
            elif any(m in text for m in ["求助", "报警", "找修女", "找神父", "找医生", "找律师"]):
                goal = "seek_help"
            keywords = [w for w in ["工厂", "父亲", "母亲", "儿子", "对手", "证据", "工人"] if w in text][:6]
            return {"intentType": "functional", "goal": goal, "keywords": keywords, "confidence": 0.78, "rationale": "明确提出了行动诉求"}
        if issue and issue.get("status") == "active":
            return {"intentType": "emotion", "goal": "none", "keywords": [], "confidence": 0.55, "rationale": "默认围绕当前问题继续"}
        return {"intentType": "smalltalk", "goal": "none", "keywords": [], "confidence": 0.6, "rationale": "闲聊或泛化表达"}

    def _mock_npc_reply(self, npc_name: str, player_text: str, round_no: int, world_stress: int) -> dict[str, Any]:
        text = player_text.strip()
        if any(k in text for k in ["威胁", "否则", "不然", "后果"]):
            line = "你别这样……我不是来被审判的。"
            tone = "fearful" if world_stress >= 60 else "anxious"
            sub = "对方被逼到墙角"
        elif any(k in text for k in ["理解", "没关系", "我会", "别怕", "你不必"]):
            line = "……谢谢你。我以为没人会站在我这边。"
            tone = "dependent"
            sub = "开始松动"
        else:
            line = "我不知道该信谁，但我真的很累。"
            tone = "conflicted"
            sub = "仍在试探"
        prefix = f"{npc_name}："
        return {"npcLine": f"{prefix}{line}", "tone": tone, "subtext": sub}

    def _mock_confessional_opening(self, npc_name: str, day: int, world_stress: int, evidence: list[str]) -> dict[str, Any]:
        if evidence:
            line = "我本来不想来，但外面的风声让我心里更乱了。"
            tone = "anxious" if world_stress >= 60 else "conflicted"
            sub = "在试探你是否愿意听"
            topic = "风声"
        else:
            line = "我也说不清为什么会来，只是觉得再不说点什么就要喘不过气了。"
            tone = "conflicted"
            sub = "情绪积压"
            topic = "心事"
        return {"npcLine": f"{npc_name}：{line}", "tone": tone, "subtext": sub, "topic": topic}

    def _mock_confessional_closing(self, npc_name: str, reason: str) -> dict[str, Any]:
        if reason == "settled":
            line = "谢谢你，我想我至少知道接下来该先做什么了。"
            tone = "calm"
            sub = "情绪暂时稳定"
        else:
            line = "今天先到这里吧，我再说下去可能也只会更乱。"
            tone = "conflicted"
            sub = "主动收束话题"
        return {"npcLine": f"{npc_name}：{line}", "tone": tone, "subtext": sub}

    def _mock_net_article(self, query: str, outlet: str, event_day: int, evidence: str, matched: bool) -> dict[str, Any]:
        q = query.strip()
        if evidence.strip():
            title = "本地动态回顾" if not matched else "相关线索整理"
            head = f"[{outlet} | Day {int(event_day)}]"
            body = f"{head}\n关键词：{q}\n{evidence.strip()}"
            return {"title": title, "body": body[:280]}
        ads = [
            "【赞助】镇上新开了一家杂货铺，主打“信誉与沉默”。开业首周全场九折。",
            "【推广】匿名心理热线：如果你也被困在无法出口的关系里，试试把话说出来。",
            "【广告】防窥窗帘热销中：让你的生活不再被街坊的目光穿透。",
        ]
        title = "推荐内容"
        body = f"[{outlet} | Day {int(event_day)}]\n关键词：{q}\n你没有找到直接结果。页面弹出了一条推广信息：{random.choice(ads)}"
        return {"title": title, "body": body[:280]}

    def _mock_action_feedback(self, action_label: str, location: str, player_text: str, outcome: str) -> dict[str, Any]:
        mood = "动作顺了下来" if outcome == "success" else "节奏被打断了"
        scene = {
            "home": "屋里",
            "apartment": "公寓里",
            "church": "教堂里",
            "park": "公园里",
            "factory_father": "工厂里",
            "factory_rival": "工厂里",
        }.get(location, location)
        summary = f"[{action_label}]——你尝试在{scene}{player_text}，{mood}。"
        return {"summary": summary[:80]}

    def _mock_intel_feedback(
        self,
        action_label: str,
        location: str,
        player_text: str,
        outcome: str,
        intel_context: dict[str, Any],
    ) -> dict[str, Any]:
        scene = {
            "home": "屋里",
            "apartment": "公寓附近",
            "church": "教堂边上",
            "park": "公园长椅旁",
            "factory_father": "工厂外",
            "factory_rival": "另一家工厂边",
        }.get(location, location)
        relation_lines = [str(x) for x in (intel_context.get("relationHints") or [])[:2]]
        board_lines = [str(x) for x in (intel_context.get("boardHints") or [])[:1]]
        timeline_lines = [str(x) for x in (intel_context.get("timelineHints") or [])[:1]]
        details = relation_lines + board_lines + timeline_lines
        if not details:
            details = ["街坊只反复提到，这一家人表面还撑着体面，底下却已经各有各的防备。"]  # noqa: E501
        if outcome == "success":
            sentences = [
                f"你在{scene}围着“{player_text}”旁敲侧击，闲人们很快就把声音压低了下来。",
                details[0],
                details[1] if len(details) > 1 else "另一个人补了一句，说最近他们家里说话越来越像互相试探。",
                "几个人都不愿把话说死，但你能感觉到，这已经不是普通的家庭冷战了。",
            ]
        else:
            sentences = [
                f"你在{scene}试着打听“{player_text}”，对方先是看了你一眼，没有立刻接话。",
                details[0],
                "剩下的话被他们含在嘴里，只留下几句互相矛盾的猜测。",
                "你没拿到能直接定论的东西，但已经摸到这家人之间确实有事在发酵。",
            ]
        return {"summary": " ".join(s.strip() for s in sentences if s.strip())[:320]}

    def _difficulty_band_for_score(self, score: int) -> str:
        if score <= 3:
            return "极易"
        if score <= 7:
            return "容易"
        if score <= 12:
            return "一般"
        if score <= 18:
            return "困难"
        if score <= 23:
            return "极难"
        return "不可能"

    def _mock_action_difficulty(self, location: str, player_text: str, world_stress: int) -> dict[str, Any]:
        text = player_text.strip()
        score = 10
        reasons = ["行为本身属于常规推进动作"]

        if any(k in text for k in ["阅读", "读", "翻书", "查资料", "学习", "研究", "抄写"]):
            score = 6 if location in {"home", "apartment"} else 8
            reasons = ["这是低风险的常规行为", "当前场景适合安静执行"]
        elif any(k in text for k in ["偷听", "跟踪", "窥探", "潜入"]):
            score = 15 if location in {"apartment", "factory_father", "factory_rival"} else 17
            reasons = ["行动具有隐蔽要求", "容易被打断或暴露"]
        elif any(k in text for k in ["说服", "逼问", "威胁"]):
            score = 16
            reasons = ["需要对局面和对象形成有效压力", "执行难度高于普通交流"]
        elif any(k in text for k in ["整理", "打扫", "修理", "布置", "收拾"]):
            score = 5
            reasons = ["动作本身比较直接", "不依赖复杂前提"]

        if world_stress >= 70 and score < 27:
            score += 2
            reasons = reasons[:2] + ["当前局势紧张，行动更容易失控"]

        if 24 <= score <= 26:
            score = 27
        if score < 1:
            score = 1

        return {
            "difficultyScore": score,
            "difficultyBand": self._difficulty_band_for_score(score),
            "reasons": reasons[:3],
            "blockingRequirements": [],
            "confidence": 0.7,
        }

    def _mock_priest_diary(
        self,
        day: int,
        player_name: str,
        free_actions: list[dict[str, Any]],
        confessional_chat: list[dict[str, Any]],
        timeline_events: list[dict[str, Any]],
    ) -> dict[str, Any]:
        title = f"Day {int(day)} 神父日记"
        action_lines: list[str] = []
        if free_actions:
            for item in free_actions[-4:]:
                action_lines.append(
                    f"白天我在{item.get('location', '某处')}尝试了“{item.get('playerText', '')}”，"
                    f"结果是{('成功' if item.get('outcome') == 'success' else '受挫')}。"
                )
        else:
            action_lines.append("白天并无太多外显的动作，更多时候只是把自己安放在各处观察局势。")

        chat_lines: list[str] = []
        npc_lines = [str(m.get("text", "")).strip() for m in confessional_chat if m.get("role") == "npc" and str(m.get("text", "")).strip()]
        player_lines = [str(m.get("text", "")).strip() for m in confessional_chat if m.get("role") == "player" and str(m.get("text", "")).strip()]
        if npc_lines:
            chat_lines.append(f"在忏悔室里，我记得最清楚的一句，是“{npc_lines[-1][:42]}”。")
        if player_lines:
            chat_lines.append(f"而我自己说出口的话，也仍停在耳边：“{player_lines[-1][:42]}”。")
        if not chat_lines:
            chat_lines.append("今天的忏悔室比往常安静，像一口暂时没有被掀开的井。")

        timeline_lines: list[str] = []
        visible = [str(e.get('summaryTruth', '')).strip() for e in timeline_events if str(e.get('summaryTruth', '')).strip()]
        if visible:
            timeline_lines.append(f"镇上的暗流并未停下，至少有一件事已在明面上留下了痕迹：{visible[-1]}")
        else:
            timeline_lines.append("表面上看，小镇依旧照常运转，可我知道许多裂痕只是还没有响出声音。")

        body = " ".join(
            [
                f"Day {int(day)}。夜深之后，我终于能以{player_name}的身份，把今日留在心里的事慢慢记下。",
                *action_lines,
                *chat_lines,
                *timeline_lines,
                f"愿我在明日仍能分辨何者只是喧声，何者才是真正需要被聆听的苦难。当前的世界压力是 {int(world_stress)}，但更重的或许并不是数字，而是每个人都还未说出口的那部分心事。",
            ]
        )[:900]
        highlights = ["白天四处奔走", "教堂里有人倾诉", "镇上暗流未止"][:8]
        return {"title": title, "body": body, "highlights": highlights, "generatedBy": "mock"}
