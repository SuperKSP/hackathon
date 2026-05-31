from __future__ import annotations

import random
import uuid
from typing import Any

from app.game.models import (
    CandidateAction,
    ChatMessage,
    DialogueIssue,
    FeedItem,
    FreeActionRecord,
    ImpressionDelta,
    InteractionEvent,
    InteractionResolution,
    RelationHistoryItem,
    ResolvedActionEvent,
    WorldMemory,
    WorldNodeEvent,
    clamp_int,
)


def _new_event_id() -> str:
    return f"ev_{uuid.uuid4().hex[:8]}"


def _d20(rng: random.Random) -> int:
    return rng.randint(1, 20)


def _apply_budget(delta: ImpressionDelta, max_budget: int = 12) -> ImpressionDelta:
    cost = delta.budget_cost()
    if cost <= max_budget:
        return delta
    return delta.scaled(max_budget / max(1, cost))

def _ensure_nonzero_delta(original: ImpressionDelta, scaled: ImpressionDelta, factor: float) -> ImpressionDelta:
    if factor <= 0:
        return scaled
    if original.budget_cost() <= 0:
        return scaled
    if scaled.budget_cost() > 0:
        return scaled
    comps = [
        ("trust", original.trust),
        ("hostility", original.hostility),
        ("dependency", original.dependency),
        ("fear", original.fear),
    ]
    comps.sort(key=lambda x: abs(x[1]), reverse=True)
    key, val = comps[0]
    if val == 0:
        return scaled
    bump = 1 if val > 0 else -1
    return ImpressionDelta(
        trust=bump if key == "trust" else 0,
        hostility=bump if key == "hostility" else 0,
        dependency=bump if key == "dependency" else 0,
        fear=bump if key == "fear" else 0,
    )

def _npc_profile(npc_id: str) -> dict[str, Any]:
    base = {
        "resistWeights": {"trust": 0.35, "fear": 0.25, "moral": 0.25, "impulse": 0.18},
        "thresholds": {"success": 16, "partial": 11},
        "settle": {"trust": 70, "fear": 25, "hostility": 25},
        "failStreakEnd": 3,
    }
    if npc_id == "npc_son":
        return {
            **base,
            "resistWeights": {"trust": 0.28, "fear": 0.35, "moral": 0.18, "impulse": 0.10},
            "thresholds": {"success": 15, "partial": 10},
            "settle": {"trust": 65, "fear": 30, "hostility": 30},
            "failStreakEnd": 3,
        }
    if npc_id == "npc_mother":
        return {
            **base,
            "resistWeights": {"trust": 0.30, "fear": 0.22, "moral": 0.35, "impulse": 0.12},
            "thresholds": {"success": 15, "partial": 10},
            "settle": {"trust": 65, "fear": 30, "hostility": 20},
            "failStreakEnd": 2,
        }
    if npc_id == "npc_father":
        return {
            **base,
            "resistWeights": {"trust": 0.45, "fear": 0.10, "moral": 0.35, "impulse": 0.22},
            "thresholds": {"success": 17, "partial": 12},
            "settle": {"trust": 75, "fear": 20, "hostility": 20},
            "failStreakEnd": 2,
        }
    if npc_id == "npc_rival":
        return {
            **base,
            "resistWeights": {"trust": 0.45, "fear": 0.25, "moral": 0.22, "impulse": 0.18},
            "thresholds": {"success": 16, "partial": 11},
            "settle": {"trust": 70, "fear": 25, "hostility": 25},
            "failStreakEnd": 2,
        }
    return base

def _npc_closing_text(npc_id: str, reason: str) -> str:
    if reason == "stuck":
        if npc_id == "npc_father":
            return "够了。我今天不想再听这些。"
        if npc_id == "npc_rival":
            return "今天到此为止。话说多了没有好处。"
        return "我……我好像说不下去了。"
    if reason == "settled":
        return "谢谢你，神父。我想我知道接下来该怎么做了。"
    return "……我先走了。"


def _difficulty_band_for_score(score: int) -> str:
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


def _normalize_difficulty_score(score: int) -> int:
    score = max(1, int(score))
    if 24 <= score <= 26:
        return 27
    return score


def _contains_any(text: str, needles: list[str]) -> bool:
    return any(n in text for n in needles)


def _detect_relation_rule(text: str) -> str | None:
    low = text.lower()
    envelope_like = _contains_any(text, ["信封", "门口", "门前", "门缝"])
    affair_like = _contains_any(text, ["出轨", "偷情", "外遇"])
    evidence_like = _contains_any(text, ["证据", "照片", "录音", "截图"])
    family_like = _contains_any(text, ["一家人", "丈夫", "老公", "妻子", "老婆", "父亲", "母亲"])
    if envelope_like and affair_like and evidence_like and family_like:
        return "spouse_affair_evidence_drop"
    send_like = _contains_any(text, ["发送", "发给", "转发", "递给"]) or "send" in low
    husband_like = _contains_any(text, ["丈夫", "老公", "父亲"])
    wife_like = _contains_any(text, ["妻子", "老婆", "母亲"])
    fake_image_like = _contains_any(text, ["ai换脸", "换脸", "不雅照", "裸照", "艳照", "私密照"])
    if send_like and husband_like and wife_like and fake_image_like:
        return "spouse_fake_nude_leak"
    return None


def _free_action_profile(location: str, text: str) -> dict[str, Any]:
    low = text.lower()
    relation_rule = _detect_relation_rule(text)
    intel_social = _contains_any(text, ["聊天", "询问", "打听", "拜访", "邻居", "闲人", "传闻", "关系"])
    intel_eavesdrop = _contains_any(text, ["偷听", "巷", "路人", "墙根", "街角"])
    if intel_social or intel_eavesdrop:
        focus = "action" if intel_eavesdrop and not intel_social else "speech"
        return {
            "label": "探听",
            "focus": focus,
            "apCost": 2,
            # Legacy static difficulty before dynamic LLM rating:
            # "difficulty": 11,
            "locationBonus": 1 if location in {"park", "apartment", "home"} else 0,
            "successDelta": {"action": 0 if focus == "speech" else 1, "speech": 1 if focus == "speech" else 0},
            "failDelta": {"action": 0, "speech": 0},
            "summary": f"你在{location}试着从周围人的只言片语里摸出更有用的情报。",
            "relationRule": None,
            "feedbackMode": "intel",
        }
    if relation_rule == "spouse_affair_evidence_drop":
        return {
            "label": "投递证据",
            "focus": "action",
            "apCost": 2,
            # Legacy static difficulty before dynamic LLM rating:
            # "difficulty": 15,
            "locationBonus": 1 if location in {"apartment", "park", "home"} else 0,
            "successDelta": {"action": 1, "speech": 0},
            "failDelta": {"action": 0, "speech": 0},
            "summary": f"你把一封足以撕裂家庭的证据信塞进门口，等着它在屋内炸开。",
            "relationRule": relation_rule,
            "feedbackMode": "standard",
        }
    if relation_rule == "spouse_fake_nude_leak":
        return {
            "label": "离间",
            "focus": "speech",
            "apCost": 3,
            # Legacy static difficulty before dynamic LLM rating:
            # "difficulty": 18,
            "locationBonus": 0,
            "successDelta": {"action": 0, "speech": 1},
            "failDelta": {"action": 0, "speech": 0},
            "summary": f"你试着在{location}投下一枚足以撬动关系的毒针，想看局面往哪边倒。",
            "relationRule": relation_rule,
            "feedbackMode": "standard",
        }
    if any(k in text for k in ["阅读", "读", "翻书", "查资料", "学习", "研究", "抄写"]) or "read" in low:
        return {
            "label": "阅读",
            "focus": "speech",
            "apCost": 1,
            # Legacy static difficulty before dynamic LLM rating:
            # "difficulty": 11,
            "locationBonus": 2 if location in {"home", "apartment"} else 0,
            "successDelta": {"action": 0, "speech": 2},
            "failDelta": {"action": 0, "speech": 1},
            "summary": f"你在{location}安静地翻阅材料，试着理清新的线索和说辞。",
            "relationRule": None,
            "feedbackMode": "standard",
        }
    if any(k in text for k in ["偷听", "跟踪", "调查", "观察", "搜查", "翻找", "窥探"]):
        return {
            "label": "调查",
            "focus": "action",
            "apCost": 2,
            # Legacy static difficulty before dynamic LLM rating:
            # "difficulty": 13,
            "locationBonus": 1 if location in {"apartment", "factory_father", "factory_rival", "park"} else 0,
            "successDelta": {"action": 1, "speech": 1},
            "failDelta": {"action": 0, "speech": 0},
            "summary": f"你试着在{location}里捕捉被忽略的细节与动静。",
            "relationRule": None,
            "feedbackMode": "standard",
        }
    if any(k in text for k in ["整理", "打扫", "修理", "搬", "布置", "收拾", "制作"]):
        return {
            "label": "整理",
            "focus": "action",
            "apCost": 1,
            # Legacy static difficulty before dynamic LLM rating:
            # "difficulty": 10,
            "locationBonus": 1 if location in {"home", "apartment"} else 0,
            "successDelta": {"action": 2, "speech": 0},
            "failDelta": {"action": 1, "speech": 0},
            "summary": f"你在{location}动手处理眼前的杂乱，希望把局面重新拉回掌控。",
            "relationRule": None,
            "feedbackMode": "standard",
        }
    if any(k in text for k in ["交谈", "说服", "安抚", "祈祷", "劝", "沟通", "谈话"]):
        return {
            "label": "沟通",
            "focus": "speech",
            "apCost": 2,
            # Legacy static difficulty before dynamic LLM rating:
            # "difficulty": 12,
            "locationBonus": 1 if location in {"church", "home"} else 0,
            "successDelta": {"action": 0, "speech": 2},
            "failDelta": {"action": 0, "speech": 0},
            "summary": f"你在{location}斟酌语气和措辞，尝试把局面说得更顺一些。",
            "relationRule": None,
            "feedbackMode": "standard",
        }
    return {
        "label": "行动",
        "focus": "action",
        "apCost": 2,
        # Legacy static difficulty before dynamic LLM rating:
        # "difficulty": 12,
        "locationBonus": 0,
        "successDelta": {"action": 1, "speech": 1},
        "failDelta": {"action": 0, "speech": 0},
        "summary": f"你在{location}试着推进这件事，想看看局面会不会顺着你的意图松动。",
        "relationRule": None,
        "feedbackMode": "standard",
    }


class GameEngine:
    def __init__(self, world: WorldMemory, seed: int | None = None) -> None:
        self.world = world
        # Keep deterministic behavior only when an explicit seed is supplied.
        # Otherwise use OS entropy so new sessions do not replay the same first roll.
        self.rng = random.Random(seed) if seed is not None else random.SystemRandom()
        if not self.world.worldState.chatLog and self.world.world.day == 1:
            self.begin_day()

    def confessional_pending(self) -> bool:
        ws = self.world.worldState
        return self.world.world.duty == "player" and bool(ws.currentVisitorId or ws.visitQueue)

    def can_interact(self, ap_cost: int) -> bool:
        return self.world.world.ap >= ap_cost and self.world.world.day <= self.world.world.maxDays

    def _default_issue_for_npc(self, npc_id: str) -> tuple[str, str]:
        if npc_id == "npc_son":
            return ("最近心里很乱", "情绪")
        if npc_id == "npc_mother":
            return ("最近心里不安", "家庭")
        if npc_id == "npc_father":
            return ("想赢过眼前局面", "竞争")
        if npc_id == "npc_rival":
            return ("盯着即将到来的结局", "局势")
        return ("来访倾诉", "general")

    def _topic_from_text(self, text: str) -> str:
        if any(k in text for k in ["工厂", "订单", "车间", "老板"]):
            return "工厂"
        if any(k in text for k in ["丈夫", "妻子", "父亲", "母亲", "儿子", "家庭"]):
            return "家庭"
        if any(k in text for k in ["害怕", "害怕", "不安", "难受", "痛苦", "喘不过气"]):
            return "情绪"
        if any(k in text for k in ["证据", "调查", "打听", "跟踪"]):
            return "调查"
        return "general"

    def _make_issue(self, npc_id: str, summary: str | None = None, topic: str | None = None) -> DialogueIssue:
        default_summary, default_topic = self._default_issue_for_npc(npc_id)
        clean_summary = (summary or default_summary).strip()[:18] or default_summary
        clean_topic = (topic or default_topic).strip()[:20] or default_topic
        return DialogueIssue(
            issueId=f"iss_{uuid.uuid4().hex[:8]}",
            npcId=npc_id,
            summary=clean_summary,
            topic=clean_topic,
            status="active",
        )

    def _seed_current_issue_for_visitor(self, npc_id: str) -> None:
        self.world.worldState.currentIssue = self._make_issue(npc_id=npc_id)

    def _archive_current_issue(self, npc_id: str | None) -> None:
        ws = self.world.worldState
        if not npc_id or not ws.currentIssue or ws.currentIssue.npcId != npc_id:
            return
        ws.issueHistory.append(ws.currentIssue.model_copy(deep=True))
        ws.issueHistory = ws.issueHistory[-30:]
        ws.currentIssue = None

    def update_issue_from_player_text(self, player_text: str) -> dict[str, Any]:
        ws = self.world.worldState
        npc_id = ws.currentVisitorId
        if not npc_id:
            return {"blocked": False, "openedNew": False}

        if ws.currentIssue is None or ws.currentIssue.npcId != npc_id:
            self._seed_current_issue_for_visitor(npc_id)

        text = (player_text or "").strip()
        if not text:
            return {"blocked": False, "openedNew": False}

        abandon_markers = ["算了", "不说了", "先不谈", "先这样", "不聊了", "放下", "不用解决", "先到这里"]
        new_issue_markers = ["另外", "顺便", "对了", "还有", "再问", "我还想问", "我想问", "那关于", "换个话题"]

        abandon = any(m in text for m in abandon_markers)
        new_issue = any(m in text for m in new_issue_markers)

        cur = ws.currentIssue
        if cur.status == "active":
            if abandon:
                cur.status = "abandoned"
            elif new_issue:
                return {"blocked": True, "openedNew": False}

        if cur.status in {"resolved", "abandoned"} and new_issue:
            self._archive_current_issue(npc_id)
            ws.currentIssue = self._make_issue(
                npc_id=npc_id,
                summary=text,
                topic=self._topic_from_text(text),
            )
            return {"blocked": False, "openedNew": True}

        return {"blocked": False, "openedNew": False}

    def apply_interaction(
        self,
        npc_id: str,
        player_text: str,
        analysis: dict[str, Any],
        suggested_delta: ImpressionDelta,
        impulse_tilt: float = 0.0,
        moral_tilt: float = 0.0,
        ap_cost: int = 0,
        visible_to_player: bool = True,
        intent_type: str = "functional",
    ) -> dict[str, Any]:
        if not self.can_interact(ap_cost):
            return {"ok": False, "error": "AP不足或游戏已结束"}

        player = self.world.cast["player"]
        speech = int(player["stats"].get("speech", 50))
        npc_traits = self._npc_traits(npc_id)
        to_player = self.world.impressions[npc_id][player["id"]]
        prof = _npc_profile(npc_id)
        w = prof["resistWeights"]
        resist = 0.0
        resist += float(w["trust"]) * (100 - to_player.trust)
        resist += float(w["fear"]) * to_player.fear
        resist += float(w["moral"]) * npc_traits["moral"]
        resist += float(w["impulse"]) * (50 - npc_traits["impulsivity"])
        resist = int(round(resist))
        resist = clamp_int(resist, 0, 100)

        if intent_type in {"smalltalk", "emotion"}:
            roll = 0
            success: InteractionResolution["success"] = "success"
            factor = 0.22
        else:
            roll = _d20(self.rng)
            score = roll + int(round((speech - 50) / 10))
            score += int(round(2 * moral_tilt))
            score -= int(round(resist / 15))

            thresholds = prof["thresholds"]
            if score >= int(thresholds["success"]):
                success = "success"
                factor = 0.55
            elif score >= int(thresholds["partial"]):
                success = "partial"
                factor = 0.35
            else:
                success = "fail"
                factor = 0.15

        budgeted = _apply_budget(suggested_delta)
        final_delta = _ensure_nonzero_delta(budgeted, budgeted.scaled(factor), factor=factor)
        self.world.impressions[npc_id][player["id"]] = to_player.apply_delta(final_delta)

        self.world.world.ap = max(0, self.world.world.ap - ap_cost)

        evt = InteractionEvent(
            eventId=_new_event_id(),
            day=self.world.world.day,
            actors=[player["id"]],
            targets=[npc_id],
            visibleToPlayer=visible_to_player,
            playerUtterance=player_text,
            directorAnalysis={**(analysis or {}), "intentType": intent_type},
            resolution=InteractionResolution(roll=roll, success=success),
            effectsApplied=[
                {
                    "from": npc_id,
                    "to": player["id"],
                    "delta": final_delta.model_dump(),
                }
            ],
        )
        self.world.timeline.append(evt)

        return {
            "ok": True,
            "resolution": evt.resolution.model_dump(),
            "ap": self.world.world.ap,
            "effectsApplied": evt.effectsApplied,
        }

    def begin_day(self) -> None:
        ws = self.world.worldState
        ws.summonedToday = False
        ws.summonAvailable = False
        ws.confessionalRound = 0
        ws.chatLog = []
        ws.actionHistory = []
        ws.confessionalFailStreak = 0
        ws.currentIssue = None

        visits = self._generate_visits()
        ws.visitQueue = visits[1:]
        ws.currentVisitorId = visits[0] if visits else None
        if ws.currentVisitorId and self.world.world.day == 1:
            ws.chatLog.append(self._npc_line(ws.currentVisitorId, round_no=1))
            self._seed_current_issue_for_visitor(ws.currentVisitorId)
        ws.summonAvailable = len(visits) == 1 and self.world.world.duty == "player"

        if self.world.world.duty == "nun":
            self._simulate_nun_confessional(visits)
            ws.visitQueue = []
            ws.currentVisitorId = None
            ws.confessionalRound = 0
            ws.chatLog = []
            ws.summonAvailable = False
            self.world.world.location = "town"  # type: ignore[assignment]
            return

        if self.confessional_pending():
            self.world.world.location = "church"  # type: ignore[assignment]
        else:
            self.world.world.location = "town"  # type: ignore[assignment]

    def confessional_reply(
        self,
        text: str,
        analysis: dict[str, Any],
        delta: ImpressionDelta,
        impulse: float,
        moral: float,
        intent_type: str = "functional",
        intent: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        ws = self.world.worldState
        npc_id = ws.currentVisitorId
        if self.world.world.duty != "player" or not npc_id:
            return {"ok": False, "error": "当前没有可接待的来访者"}

        ws.chatLog.append(ChatMessage(role="player", text=text, npcId=npc_id, round=ws.confessionalRound + 1))

        result = self.apply_interaction(
            npc_id=npc_id,
            player_text=text,
            analysis=analysis,
            suggested_delta=delta,
            impulse_tilt=impulse,
            moral_tilt=moral,
            ap_cost=1,
            visible_to_player=True,
            intent_type=intent_type,
        )
        if not result.get("ok"):
            return result

        ws.confessionalRound += 1
        ws.chatLog = ws.chatLog[-60:]

        success = (result.get("resolution") or {}).get("success")
        if intent_type == "functional" and success == "fail":
            ws.confessionalFailStreak = clamp_int(ws.confessionalFailStreak + 1, 0, 9)
        else:
            ws.confessionalFailStreak = 0

        ended = False
        end_reason = ""
        prof = _npc_profile(npc_id)
        if intent_type == "functional" and ws.confessionalRound >= 2 and ws.confessionalFailStreak >= int(prof["failStreakEnd"]):
            ended = True
            end_reason = "stuck"
        else:
            player_id = self.world.cast["player"]["id"]
            vec = self.world.impressions[npc_id][player_id]
            settle = prof["settle"]
            if success != "fail":
                if vec.trust >= int(settle["trust"]) and vec.fear <= int(settle["fear"]) and vec.hostility <= int(settle["hostility"]):
                    ended = True
                    end_reason = "settled"

        if intent_type == "functional" and success != "fail":
            self._maybe_add_guided_event(npc_id=npc_id, player_text=text, intent=intent or {})

        if ended:
            return {**result, "ended": True, "npcId": npc_id, "endReason": end_reason, "needsClosing": True}

        if self.world.world.ap <= 0:
            ws.chatLog.append(ChatMessage(role="system", text="你已没有AP，无法继续回应。可以选择结束对话。", npcId=npc_id))

        return {**result, "ended": False, "npcId": npc_id, "roundNo": ws.confessionalRound + 1}

    def _maybe_add_guided_event(self, npc_id: str, player_text: str, intent: dict[str, Any]) -> None:
        keywords = [str(k) for k in (intent.get("keywords") or [])]
        goal = str(intent.get("goal") or "").strip()
        text = (player_text or "") + " " + " ".join(keywords)

        branch = ""
        if goal in {"investigate", "confront", "seek_help"}:
            branch = goal
        elif any(k in text for k in ["调查", "问清楚", "证据", "打听", "工厂", "跟踪", "查"]):
            branch = "investigate"
        elif any(k in text for k in ["摊牌", "对质", "吵", "质问", "逼问", "当面说", "对峙"]):
            branch = "confront"
        elif any(k in text for k in ["求助", "找人帮", "报警", "去医院", "找律师", "找修女", "找神父"]):
            branch = "seek_help"

        if branch not in {"investigate", "confront", "seek_help"}:
            return

        npc_name = self._npc_name(npc_id)
        if branch == "investigate":
            summary = f"{npc_name}决定先去打听一些信息，试着把事情弄清楚。"
            tags = ["guided", "branch_investigate", npc_id]
            stress = 1
        elif branch == "confront":
            summary = f"{npc_name}被你的话推着往前走，决定当面把话说开。"
            tags = ["guided", "branch_confront", npc_id]
            stress = 3
        else:
            summary = f"{npc_name}决定先寻求帮助，让自己别被情绪淹没。"
            tags = ["guided", "branch_seek_help", npc_id]
            stress = 0

        self.add_world_node(summary_truth=summary, node_tags=tags, stress_delta=stress)

    def confessional_end_with_response(self, delta: ImpressionDelta | None = None) -> dict[str, Any]:
        ws = self.world.worldState
        npc_id = ws.currentVisitorId
        if self.world.world.duty != "player" or not npc_id:
            return {"ok": False, "error": "当前没有可结束的对话"}

        if ws.currentIssue and ws.currentIssue.npcId == npc_id and ws.currentIssue.status == "active":
            ws.currentIssue.status = "abandoned"
        self._archive_current_issue(npc_id)

        player = self.world.cast["player"]
        player_id = player["id"]
        speech = "愿主与你同在。"
        ws.chatLog.append(ChatMessage(role="player", text=speech, npcId=npc_id))

        applied = delta or ImpressionDelta(trust=-1, hostility=1)
        to_player = self.world.impressions[npc_id][player_id]
        self.world.impressions[npc_id][player_id] = to_player.apply_delta(applied)

        evt = InteractionEvent(
            eventId=_new_event_id(),
            day=self.world.world.day,
            actors=[player_id],
            targets=[npc_id],
            visibleToPlayer=True,
            playerUtterance="（结束对话）",
            directorAnalysis={"strategies": ["结束对话"], "rationale": "end"},
            resolution=InteractionResolution(roll=0, success="partial"),
            effectsApplied=[{"from": npc_id, "to": player_id, "delta": applied.model_dump()}],
        )
        self.world.timeline.append(evt)

        ws.chatLog.append(ChatMessage(role="system", text="对话结束。", npcId=npc_id))
        ws.confessionalRound = 0
        ws.confessionalFailStreak = 0
        ws.currentVisitorId = None
        if ws.visitQueue:
            next_id = ws.visitQueue.pop(0)
            ws.currentVisitorId = next_id
            ws.chatLog.append(ChatMessage(role="system", text="下一位来访者进入忏悔室。", npcId=next_id))
            if self.world.world.day == 1:
                ws.chatLog.append(self._npc_line(next_id, round_no=1))
                self._seed_current_issue_for_visitor(next_id)
            self.world.world.location = "church"  # type: ignore[assignment]
            return {"ok": True, "ap": self.world.world.ap, "effectsApplied": evt.effectsApplied}

        ws.summonAvailable = False
        self.world.world.location = "church"  # type: ignore[assignment]
        ws.chatLog.append(ChatMessage(role="system", text="今日接待结束。你可以离开教堂进入自由时间。", npcId=None))
        return {"ok": True, "ap": self.world.world.ap, "effectsApplied": evt.effectsApplied}

    def confessional_end(self) -> None:
        ws = self.world.worldState
        if ws.currentVisitorId:
            ws.chatLog.append(ChatMessage(role="system", text="对话结束。", npcId=ws.currentVisitorId))
        self._archive_current_issue(ws.currentVisitorId)
        ws.confessionalRound = 0
        ws.confessionalFailStreak = 0
        ws.currentVisitorId = None
        if ws.visitQueue:
            next_id = ws.visitQueue.pop(0)
            ws.currentVisitorId = next_id
            ws.chatLog.append(ChatMessage(role="system", text="下一位来访者进入忏悔室。", npcId=next_id))
            if self.world.world.day == 1:
                ws.chatLog.append(self._npc_line(next_id, round_no=1))
                self._seed_current_issue_for_visitor(next_id)
            self.world.world.location = "church"  # type: ignore[assignment]
            return
        ws.summonAvailable = False
        self.world.world.location = "church"  # type: ignore[assignment]
        ws.chatLog.append(ChatMessage(role="system", text="今日接待结束。你可以离开教堂进入自由时间。", npcId=None))

    def summon(self, npc_id: str, ap_cost: int = 2) -> dict[str, Any]:
        ws = self.world.worldState
        if self.world.world.duty != "player":
            return {"ok": False, "error": "非当班日无法召见"}
        if not self.confessional_pending():
            return {"ok": False, "error": "今日接待已结束，无法再召见"}
        if not ws.summonAvailable or ws.summonedToday:
            return {"ok": False, "error": "今天无法再召见"}
        if not self.can_interact(ap_cost):
            return {"ok": False, "error": "AP不足或游戏已结束"}
        all_ids = {ws.currentVisitorId} | set(ws.visitQueue)
        if npc_id in all_ids:
            return {"ok": False, "error": "该NPC已在队列中"}
        if len(all_ids) >= 2:
            return {"ok": False, "error": "今日来访人数已满"}
        ws.visitQueue.append(npc_id)
        ws.summonedToday = True
        self.world.world.ap = max(0, self.world.world.ap - ap_cost)
        return {"ok": True, "ap": self.world.world.ap, "visitQueue": ws.visitQueue}

    def move_to(self, location: str) -> dict[str, Any]:
        if self.confessional_pending() and location != "church":
            return {"ok": False, "error": "请先完成今日忏悔室接待", "location": self.world.world.location}
        if location in {"town", "church", "home", "park", "apartment", "factory_father", "factory_rival"}:
            self.world.world.location = location  # type: ignore[assignment]
            return {"ok": True, "location": self.world.world.location}
        return {"ok": False, "error": "未知地点", "location": self.world.world.location}

    def board_view(self) -> list[dict[str, Any]]:
        return [p.model_dump() for p in self.world.worldState.boardPosts]

    def park_chat(self) -> dict[str, Any]:
        if not self.can_interact(2):
            return {"ok": False, "error": "AP不足或游戏已结束"}
        self.world.world.ap = max(0, self.world.world.ap - 2)
        item = self._make_rumor()
        self.world.worldState.rumors.append(item)
        self.world.worldState.rumors = self.world.worldState.rumors[-20:]
        return {"ok": True, "ap": self.world.world.ap, "rumor": item.model_dump()}

    def home_net(self) -> dict[str, Any]:
        if not self.can_interact(2):
            return {"ok": False, "error": "AP不足或游戏已结束"}
        self.world.world.ap = max(0, self.world.world.ap - 2)
        item = self._make_net_item()
        self.world.worldState.netFeed.append(item)
        self.world.worldState.netFeed = self.world.worldState.netFeed[-20:]
        return {"ok": True, "ap": self.world.world.ap, "net": item.model_dump()}

    def push_net_item(self, item: FeedItem, ap_cost: int = 2) -> dict[str, Any]:
        if not self.can_interact(ap_cost):
            return {"ok": False, "error": "AP不足或游戏已结束"}
        self.world.world.ap = max(0, self.world.world.ap - ap_cost)
        self.world.worldState.netFeed.append(item)
        self.world.worldState.netFeed = self.world.worldState.netFeed[-20:]
        return {"ok": True, "ap": self.world.world.ap, "net": item.model_dump()}

    def resolve_free_action(self, location: str, text: str, difficulty_eval: dict[str, Any] | None = None) -> dict[str, Any]:
        profile = _free_action_profile(location, text)
        ap_cost = int(profile["apCost"])
        if not self.can_interact(ap_cost):
            return {"ok": False, "error": "AP不足或游戏已结束"}

        player = self.world.cast["player"]
        stats = player["stats"]
        action_now = int(stats.get("action", 50))
        speech_now = int(stats.get("speech", 50))
        focus = str(profile["focus"])
        base_stat = speech_now if focus == "speech" else action_now
        attr_bonus = int(round((base_stat - 50) / 10))
        location_bonus = int(profile["locationBonus"])
        total_bonus = attr_bonus + location_bonus
        roll = _d20(self.rng)
        score = roll + total_bonus
        # Legacy static difficulty flow:
        # difficulty = int(profile["difficulty"])
        difficulty = _normalize_difficulty_score(int((difficulty_eval or {}).get("difficultyScore", 12)))
        difficulty_band = _difficulty_band_for_score(difficulty)
        difficulty_reasons = [str(x).strip() for x in ((difficulty_eval or {}).get("reasons") or []) if str(x).strip()][:3]
        blocking = [str(x).strip() for x in ((difficulty_eval or {}).get("blockingRequirements") or []) if str(x).strip()][:3]
        success = score >= difficulty
        stat_delta = profile["successDelta"] if success else profile["failDelta"]

        stat_changes = self._apply_stat_deltas(stats, stat_delta)
        self.world.world.ap = max(0, self.world.world.ap - ap_cost)

        relation_rule = str(profile.get("relationRule") or "")
        relation_changes: list[dict[str, Any]] = []
        stress_delta = 0
        relation_summary = ""
        if relation_rule:
            relation_effects = self._relation_rule_effects(relation_rule, success=success)
            relation_changes = self._apply_relation_changes(relation_effects.get("changes") or [])
            stress_delta = int(relation_effects.get("stressDelta") or 0)
            relation_summary = str(relation_effects.get("summary") or "").strip()

        summary_truth = f"你在{location}执行“{text[:24]}”，结果为{'成功' if success else '失败'}。"
        event_id = self.add_world_node(
            summary_truth=summary_truth,
            node_tags=[location, str(profile["label"])],
            stress_delta=stress_delta,
        )
        if relation_changes:
            self._record_relation_history(
                relation_changes,
                event_id=event_id,
                source=str(profile["label"]),
                note=relation_summary or summary_truth,
            )
        self.world.worldState.actionHistory.append(
            FreeActionRecord(
                day=self.world.world.day,
                location=location,
                playerText=text,
                actionLabel=str(profile["label"]),
                outcome="success" if success else "fail",
                apCost=ap_cost,
                difficulty=difficulty,
                difficultyBand=difficulty_band,
                roll=roll,
                summary=str(profile["summary"]),
                relationSummary=relation_summary,
                eventId=event_id,
            )
        )
        self.world.worldState.actionHistory = self.world.worldState.actionHistory[-120:]
        return {
            "ok": True,
            "outcome": "success" if success else "fail",
            "apCost": ap_cost,
            "ap": self.world.world.ap,
            "actionLabel": str(profile["label"]),
            "feedbackMode": str(profile.get("feedbackMode") or "standard"),
            "location": location,
            "eventId": event_id,
            "roll": roll,
            "difficulty": difficulty,
            "difficultyBand": difficulty_band,
            "difficultyReasons": difficulty_reasons,
            "blockingRequirements": blocking,
            "check": {
                "roll": roll,
                "bonus": total_bonus,
                "attributeBonus": attr_bonus,
                "locationBonus": location_bonus,
                "difficulty": difficulty,
                "comparison": ">=" if success else "<",
            },
            "summary": str(profile["summary"]),
            "statChanges": stat_changes,
            "relationChanges": relation_changes,
            "relationSummary": relation_summary,
            "stressDelta": stress_delta,
        }

    def sleep(self) -> dict[str, Any]:
        if self.world.world.day > self.world.world.maxDays:
            return {"ok": False, "error": "游戏已结束"}

        resolved = self._resolve_one_action()
        self.world.world.duty = "nun" if self.world.world.duty == "player" else "player"
        self.world.world.day += 1
        self.world.world.ap = min(
            self.world.world.apRules.maxAP,
            self.world.world.ap + self.world.world.apRules.regenPerDay,
        )
        self.world.world.location = "town"  # type: ignore[assignment]
        if self.world.world.day <= self.world.world.maxDays:
            self.begin_day()
        return {"ok": True, "resolved": resolved, "day": self.world.world.day}

    def add_world_node(self, summary_truth: str, node_tags: list[str] | None = None, stress_delta: int = 0) -> str:
        evt = WorldNodeEvent(
            eventId=_new_event_id(),
            day=self.world.world.day,
            importance="high" if stress_delta >= 5 else "normal",
            nodeTags=node_tags or [],
            summaryTruth=summary_truth,
            stressDelta=int(stress_delta),
        )
        self.world.timeline.append(evt)
        self.world.world.worldStress = clamp_int(self.world.world.worldStress + int(stress_delta))
        self._board_push(title=" / ".join(evt.nodeTags) if evt.nodeTags else "公告", body=evt.summaryTruth)
        return evt.eventId

    def _npc_traits(self, npc_id: str) -> dict[str, int]:
        for n in self.world.cast["npc"]:
            if n["id"] == npc_id:
                return n["traits"]
        return {"impulsivity": 50, "moral": 50}

    def _npc_name(self, npc_id: str) -> str:
        for n in self.world.cast["npc"]:
            if n["id"] == npc_id:
                return n["name"]
        return npc_id

    def _actor_name(self, actor_id: str) -> str:
        player_id = self.world.cast["player"]["id"]
        if actor_id == player_id:
            return self.world.cast["player"]["name"]
        return self._npc_name(actor_id)

    def _is_npc_id(self, actor_id: str) -> bool:
        return any(n["id"] == actor_id for n in self.world.cast["npc"])

    def _apply_stat_deltas(self, stats: dict[str, int], deltas: dict[str, int]) -> dict[str, dict[str, int]]:
        tracked_keys = {"action", "speech"} | {k for k in deltas.keys() if k in {"action", "speech"}}
        out: dict[str, dict[str, int]] = {}
        for key in sorted(tracked_keys):
            before = int(stats.get(key, 0))
            delta = int(deltas.get(key, 0))
            final = clamp_int(before + delta)
            stats[key] = final
            out[key] = {"delta": delta, "final": final}
        return out

    def _relation_rule_effects(self, rule_id: str, success: bool) -> dict[str, Any]:
        if rule_id == "spouse_affair_evidence_drop":
            if success:
                changes = [
                    {"from": "npc_father", "to": "npc_mother", "delta": ImpressionDelta(trust=-22, hostility=20, dependency=-12, fear=10)},
                    {"from": "npc_mother", "to": "npc_father", "delta": ImpressionDelta(trust=-16, hostility=18, dependency=-14, fear=16)},
                ]
                summary = "那封出轨证据在屋里引爆了夫妻之间的旧裂痕，信任迅速塌陷，敌意和戒备一同上升。"
                stress_delta = 3
            else:
                changes = [
                    {"from": "npc_father", "to": self.world.cast["player"]["id"], "delta": ImpressionDelta(trust=-4, hostility=8, dependency=0, fear=2)},
                    {"from": "npc_mother", "to": self.world.cast["player"]["id"], "delta": ImpressionDelta(trust=-6, hostility=10, dependency=-3, fear=5)},
                ]
                summary = "信封没能稳稳送达，反而让这家人对外界的警惕更重了。"
                stress_delta = 1
            return {"changes": changes, "stressDelta": stress_delta, "summary": summary}
        if rule_id != "spouse_fake_nude_leak":
            return {"changes": [], "stressDelta": 0, "summary": ""}

        if success:
            changes = [
                {"from": "npc_father", "to": "npc_mother", "delta": ImpressionDelta(trust=-20, hostility=18, dependency=-8, fear=12)},
                {"from": "npc_mother", "to": "npc_father", "delta": ImpressionDelta(trust=-14, hostility=12, dependency=-10, fear=15)},
                {"from": "npc_father", "to": self.world.cast["player"]["id"], "delta": ImpressionDelta(trust=2, hostility=4, dependency=6, fear=0)},
                {"from": "npc_mother", "to": self.world.cast["player"]["id"], "delta": ImpressionDelta(trust=-18, hostility=16, dependency=-6, fear=12)},
            ]
            summary = "你把伪造的不雅图像送进夫妻关系里，父亲与母亲之间的猜疑被迅速放大。"
            stress_delta = 4
        else:
            changes = [
                {"from": "npc_father", "to": self.world.cast["player"]["id"], "delta": ImpressionDelta(trust=-6, hostility=10, dependency=0, fear=3)},
                {"from": "npc_mother", "to": self.world.cast["player"]["id"], "delta": ImpressionDelta(trust=-10, hostility=12, dependency=-4, fear=8)},
            ]
            summary = "你试图投放那张图像，但消息走漏得不够稳，最先受损的是他们对你的观感。"
            stress_delta = 1
        return {"changes": changes, "stressDelta": stress_delta, "summary": summary}

    def _record_relation_history(self, changes: list[dict[str, Any]], event_id: str | None, source: str, note: str = "") -> None:
        records = self.world.worldState.relationHistory
        for item in changes:
            from_id = str(item.get("from") or "")
            to_id = str(item.get("to") or "")
            if not (self._is_npc_id(from_id) and self._is_npc_id(to_id)):
                continue
            records.append(
                RelationHistoryItem(
                    eventId=event_id,
                    day=self.world.world.day,
                    fromId=from_id,
                    toId=to_id,
                    fromName=str(item.get("fromName") or self._actor_name(from_id)),
                    toName=str(item.get("toName") or self._actor_name(to_id)),
                    source=source[:40],
                    note=note[:160],
                    delta=dict(item.get("delta") or {}),
                    before=dict(item.get("before") or {}),
                    after=dict(item.get("after") or {}),
                )
            )
        self.world.worldState.relationHistory = records[-80:]

    def _apply_relation_changes(self, changes: list[dict[str, Any]]) -> list[dict[str, Any]]:
        applied: list[dict[str, Any]] = []
        for item in changes:
            from_id = str(item.get("from") or "")
            to_id = str(item.get("to") or "")
            if from_id not in self.world.impressions:
                continue
            if to_id not in self.world.impressions[from_id]:
                continue
            before = self.world.impressions[from_id][to_id]
            delta = item.get("delta")
            delta_obj = delta if isinstance(delta, ImpressionDelta) else ImpressionDelta(**(delta or {}))
            after = before.apply_delta(delta_obj)
            self.world.impressions[from_id][to_id] = after
            applied.append(
                {
                    "from": from_id,
                    "to": to_id,
                    "fromName": self._actor_name(from_id),
                    "toName": self._actor_name(to_id),
                    "delta": delta_obj.model_dump(),
                    "before": before.model_dump(),
                    "after": after.model_dump(),
                }
            )
        return applied

    def _generate_visits(self) -> list[str]:
        mother = "npc_mother"
        son = "npc_son"
        candidates = [mother, son]
        weights = [0.55, 0.45]
        first = self.rng.choices(candidates, weights=weights, k=1)[0]
        visits = [first]

        if self.rng.random() < 0.35:
            second = mother if first == son else son
            visits.append(second)

        if len(visits) < 2 and self._special_visit_unlocked() and self.rng.random() < 0.4:
            visits.append(self.rng.choice(["npc_father", "npc_rival"]))

        return visits[:2]

    def _special_visit_unlocked(self) -> bool:
        if self.world.world.worldStress >= 70:
            return True
        for evt in self.world.timeline[-8:]:
            if isinstance(evt, WorldNodeEvent):
                if any(t.startswith("factory") for t in (evt.nodeTags or [])):
                    return True
                if "工厂" in (evt.summaryTruth or "") or "冲突" in (evt.summaryTruth or ""):
                    return True
            if isinstance(evt, ResolvedActionEvent) and evt.chosen is not None:
                return True
        return False

    def _npc_line(self, npc_id: str, round_no: int) -> ChatMessage:
        name = self._npc_name(npc_id)
        stress = self.world.world.worldStress
        if npc_id == "npc_mother":
            if round_no == 1:
                text = "神父……我最近总觉得心里不安，像有什么事压着我。"
            elif round_no == 2:
                text = "我不敢说出口，但我知道这会毁掉很多人。"
            else:
                text = "你觉得……我还有退路吗？"
        elif npc_id == "npc_son":
            if round_no == 1:
                text = "神父，我最近心里很乱，总觉得喘不过气。"
            elif round_no == 2:
                text = "我想逃走，但我又害怕。"
            else:
                text = "如果我做了很坏的事，你还会听我说吗？"
        elif npc_id == "npc_father":
            text = "我不需要安慰。我只需要一个答案：我该怎么赢？"
        else:
            text = "人们以为我在挑衅，其实我只是提前看到了结局。"

        if stress >= 70 and self.rng.random() < 0.35:
            text += " 镇上的风向不对。"
        return ChatMessage(role="npc", text=f"{name}：{text}", npcId=npc_id, round=round_no)

    def _simulate_nun_confessional(self, visits: list[str]) -> None:
        if not visits:
            return
        supportive = "愿你心里有片刻安宁。把你想说的说出来吧。"
        for npc_id in visits[:1]:
            analysis = {"strategies": ["安抚"], "rationale": "nun"}
            delta = ImpressionDelta(trust=6, hostility=-2, dependency=1, fear=-2)
            self.apply_interaction(
                npc_id=npc_id,
                player_text=supportive,
                analysis=analysis,
                suggested_delta=delta,
                impulse_tilt=-0.1,
                moral_tilt=0.2,
                ap_cost=0,
                visible_to_player=False,
            )

    def _board_push(self, title: str, body: str) -> None:
        from app.game.models import BoardPost

        ws = self.world.worldState
        post = BoardPost(
            postId=_new_event_id(),
            day=self.world.world.day,
            title=title[:30] if title else "公告",
            body=body[:200],
        )
        ws.boardPosts.append(post)
        ws.boardPosts = ws.boardPosts[-6:]

    def _make_rumor(self) -> FeedItem:
        hidden = [e for e in self.world.timeline if not getattr(e, "visibleToPlayer", True)]
        source = hidden[-1] if hidden else (self.world.timeline[-1] if self.world.timeline else None)
        if source and hasattr(source, "eventId"):
            rid = source.eventId
        else:
            rid = _new_event_id()
        if self.rng.random() < 0.35 or not source:
            body = self.rng.choice(["天气不错。", "听说有人在吵架，但谁知道呢。", "最近镇上怪安静的。"])
            return FeedItem(itemId=_new_event_id(), day=self.world.world.day, channel="rumor", body=body, relatedEventIds=[])
        body = "有人说，最近两家工厂的气氛越来越紧张，但细节没人敢讲。"
        return FeedItem(itemId=_new_event_id(), day=self.world.world.day, channel="rumor", body=body, relatedEventIds=[rid])

    def _make_net_item(self) -> FeedItem:
        posts = self.world.worldState.boardPosts
        if posts and self.rng.random() < 0.7:
            p = posts[self.rng.randrange(0, len(posts))]
            body = f"【转发】{p.title}：{p.body}"
            return FeedItem(
                itemId=_new_event_id(),
                day=self.world.world.day,
                channel="net",
                title=p.title,
                body=body[:220],
                relatedEventIds=[],
            )
        body = self.rng.choice(
            [
                "本地论坛里全是无关紧要的争吵和旧新闻。",
                "你刷到一条过期的报道，评论区全是阴阳怪气。",
                "消息很杂，你只确定一件事：有人在推动某种叙事。",
            ]
        )
        return FeedItem(itemId=_new_event_id(), day=self.world.world.day, channel="net", body=body, relatedEventIds=[])

    def _resolve_one_action(self) -> dict[str, Any] | None:
        world_stress = self.world.world.worldStress
        k = 0.3
        m = 0.25
        base_threshold = 95

        candidates: list[tuple[str, CandidateAction]] = []
        for actor_id, edges in self.world.impressions.items():
            traits = self._npc_traits(actor_id)
            for target_id, vec in edges.items():
                if target_id == self.world.cast["player"]["id"]:
                    continue
                urge = 0.9 * vec.hostility + 0.4 * vec.fear - 0.3 * vec.trust
                urge += 0.3 * ((traits["impulsivity"] - 50) / 50) * 20
                threshold = base_threshold - k * world_stress + m * (traits["moral"] - 50)
                cand = CandidateAction(
                    actionType="attack_indirect",
                    urgeScore=float(round(urge, 2)),
                    threshold=float(round(threshold, 2)),
                    targetId=target_id,
                )
                candidates.append((actor_id, cand))

        candidates.sort(key=lambda x: x[1].urgeScore - x[1].threshold, reverse=True)
        top = candidates[:3]

        if not top:
            return None

        actor_id, best = top[0]
        chosen: CandidateAction | None = None
        summary: str | None = None
        effects: list[dict[str, Any]] = []
        stress_delta = 0

        if best.urgeScore >= best.threshold:
            chosen = best
            summary = f"{actor_id} 对 {best.targetId} 做出了更激进的举动（间接攻击/设局）。"
            effects = self._apply_relation_changes(
                [{"from": actor_id, "to": best.targetId, "delta": ImpressionDelta(hostility=5, fear=5)}]
            )
            stress_delta = 5
            self.world.world.worldStress = clamp_int(self.world.world.worldStress + stress_delta)
            self._board_push(
                title="工厂冲突升级",
                body=f"有人在工厂附近看到争执升级。传闻指向 {self._npc_name(actor_id)} 与 {self._npc_name(best.targetId or '')} 的矛盾。",
            )

        evt = ResolvedActionEvent(
            eventId=_new_event_id(),
            day=self.world.world.day,
            importance="high" if chosen else "low",
            npcId=actor_id,
            candidates=[c for _, c in top],
            chosen=chosen,
            summaryTruth=summary,
            effectsApplied=effects,
            stressDelta=stress_delta,
        )
        self.world.timeline.append(evt)
        if effects:
            self._record_relation_history(
                effects,
                event_id=evt.eventId,
                source="日结算推进",
                note=summary or "",
            )

        return {
            "eventId": evt.eventId,
            "chosen": evt.chosen.model_dump() if evt.chosen else None,
            "candidates": [c.model_dump() for c in evt.candidates],
            "stressDelta": evt.stressDelta,
        }
