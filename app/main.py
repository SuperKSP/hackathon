from __future__ import annotations

import os
import random
import re
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Literal

from fastapi import Cookie, FastAPI, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app.game.ai_client import OpenAICompatClient
from app.game.engine import GameEngine
from app.game.models import ChatMessage, DialogueIssue, FeedItem, InfluenceAnalysis, PriestDiaryEntry, WorldMemory
from app.game.seed import make_default_world

ROOT = Path(__file__).resolve().parent
STATIC_DIR = ROOT / "static"
IMG_DIR = ROOT / "img"

app = FastAPI()
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
app.mount("/img", StaticFiles(directory=str(IMG_DIR)), name="img")

ai_client = OpenAICompatClient()

_SESSIONS: dict[str, GameEngine] = {}


def _get_engine(session_id: str) -> GameEngine:
    engine = _SESSIONS.get(session_id)
    if engine is None:
        world = make_default_world()
        engine = GameEngine(world=world)
        _SESSIONS[session_id] = engine
    return engine


def _new_session_id() -> str:
    return uuid.uuid4().hex


def _json(data: Any, session_id: str | None = None, set_cookie: bool = False) -> JSONResponse:
    resp = JSONResponse(data)
    if set_cookie and session_id:
        resp.set_cookie("session_id", session_id, httponly=True, samesite="lax")
    return resp


def _require_session(session_id: str | None) -> tuple[str, bool]:
    if session_id:
        return session_id, False
    return _new_session_id(), True


def _build_priest_diary_context(world: WorldMemory) -> dict[str, Any]:
    day = int(world.world.day)
    free_actions = [
        item.model_dump()
        for item in world.worldState.actionHistory
        if int(item.day) == day
    ]
    confessional_chat = [
        item.model_dump()
        for item in world.worldState.chatLog
    ]
    timeline_events = []
    for evt in world.timeline:
        if int(getattr(evt, "day", 0)) != day:
            continue
        if not getattr(evt, "visibleToPlayer", True):
            continue
        data = evt.model_dump()
        timeline_events.append(
            {
                "eventId": data.get("eventId"),
                "type": data.get("type"),
                "importance": data.get("importance"),
                "summaryTruth": data.get("summaryTruth") or "",
                "playerUtterance": data.get("playerUtterance") or "",
                "nodeTags": data.get("nodeTags") or [],
            }
        )
    return {
        "day": day,
        "freeActions": free_actions,
        "confessionalChat": confessional_chat,
        "timelineEvents": timeline_events,
    }


def _normalize_diary_tag(tag: str, *, trim: bool = True) -> str | None:
    text = re.sub(r"[\s,，。.!！?？:：;；、'\"“”‘’\[\]\(\)（）【】<>《》/\\|]+", "", str(tag or ""))
    if not text:
        return None
    if trim and len(text) > 9:
        text = text[:9]
    if 5 <= len(text) <= 9:
        return text
    return None


def _fallback_diary_tags(context: dict[str, Any]) -> list[str]:
    tags: list[str] = []
    if context.get("freeActions"):
        tags.append("白天四处奔走")
    if context.get("confessionalChat"):
        tags.append("教堂里有人倾诉")
    if context.get("timelineEvents"):
        tags.append("镇上暗流未止")
    if not tags:
        tags.append("今日暂无大事")
    return tags[:8]


def _prepare_diary_tags(raw_tags: list[str] | None, context: dict[str, Any]) -> list[str]:
    out: list[str] = []
    for tag in raw_tags or []:
        normalized = _normalize_diary_tag(tag)
        if normalized and normalized not in out:
            out.append(normalized)
        if len(out) >= 8:
            break
    if out:
        return out
    for tag in _fallback_diary_tags(context):
        normalized = _normalize_diary_tag(tag, trim=False)
        if normalized and normalized not in out:
            out.append(normalized)
    return out[:8]


class InteractRequest(BaseModel):
    playerText: str = Field(min_length=1, max_length=400)


Location = Literal["town", "church", "home", "park", "apartment", "factory_father", "factory_rival"]


class LocationRequest(BaseModel):
    location: Location


class ConfessionalReplyRequest(BaseModel):
    playerText: str = Field(min_length=1, max_length=400)


class SummonRequest(BaseModel):
    npcId: str


class NetSearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=80)


class DiaryTagRequest(BaseModel):
    day: int = Field(ge=1, le=999)
    op: Literal["add", "remove"]
    tag: str = Field(min_length=1, max_length=40)


@app.get("/")
def index() -> FileResponse:
    return FileResponse(str(STATIC_DIR / "index.html"))


@app.get("/api/state")
async def get_state(session_id: str | None = Cookie(default=None, alias="session_id")) -> JSONResponse:
    session_id, set_cookie = _require_session(session_id)
    engine = _get_engine(session_id)
    world = engine.world
    ws = world.worldState
    if (
        world.world.day >= 2
        and world.world.duty == "player"
        and ws.currentVisitorId
        and engine.confessional_pending()
    ):
        npc_id = ws.currentVisitorId
        has_opening = any(m.role == "npc" and m.npcId == npc_id and (m.round or 0) == 1 for m in ws.chatLog)
        if not has_opening:
            npc = next((n for n in world.cast["npc"] if n["id"] == npc_id), None)
            if npc is not None:
                player_id = world.cast["player"]["id"]
                vec_now = world.impressions[npc_id][player_id].model_dump()
                evidence: list[str] = []
                for p in world.worldState.boardPosts[-3:]:
                    evidence.append(f"[Day {p.day}] {p.title}：{p.body}")
                for evt in world.timeline:
                    if not getattr(evt, "visibleToPlayer", True):
                        continue
                    if str(getattr(evt, "importance", "normal")) == "low":
                        continue
                    if hasattr(evt, "summaryTruth"):
                        text = str(getattr(evt, "summaryTruth", ""))
                        if text:
                            evidence.append(f"[Day {getattr(evt, 'day', 0)}] {text}")
                evidence = evidence[-6:]
                opening = await ai_client.generate_confessional_opening(
                    npc_id=npc_id,
                    npc_name=npc["name"],
                    npc_persona=npc.get("personaText", ""),
                    day=world.world.day,
                    impressions_to_player=vec_now,
                    world_stress=world.world.worldStress,
                    evidence=evidence,
                    recent_chat=[m.model_dump() for m in ws.chatLog][-6:],
                )
                npc_line = str(opening.get("npcLine") or "").strip()
                if npc_line:
                    if not npc_line.startswith(f"{npc['name']}："):
                        npc_line = f"{npc['name']}：" + npc_line
                    ws.chatLog.append(ChatMessage(role="npc", text=npc_line[:260], npcId=npc_id, round=1))
                topic = str(opening.get("topic") or "general")[:20]
                summary = str(opening.get("topic") or "心事")[:20]
                ws.currentIssue = DialogueIssue(
                    issueId=f"iss_{uuid.uuid4().hex[:8]}",
                    npcId=npc_id,
                    summary=summary,
                    topic=topic,
                    status="active",
                )
    visible_timeline = [e.model_dump() for e in world.timeline if getattr(e, "visibleToPlayer", True)][-30:]
    return _json(
        {
            "sessionId": session_id,
            "aiEnabled": ai_client.enabled(),
            "world": world.world.model_dump(),
            "cast": world.cast,
            "impressions": {
                a: {b: v.model_dump() for b, v in edges.items()} for a, edges in world.impressions.items()
            },
            "worldState": world.worldState.model_dump(),
            "timeline": visible_timeline,
        },
        session_id=session_id,
        set_cookie=set_cookie,
    )


@app.post("/api/location")
def set_location(
    payload: LocationRequest,
    session_id: str | None = Cookie(default=None, alias="session_id"),
) -> JSONResponse:
    session_id, set_cookie = _require_session(session_id)
    engine = _get_engine(session_id)
    result = engine.move_to(payload.location)
    return _json(result, session_id=session_id, set_cookie=set_cookie)


@app.get("/api/board")
def board(
    session_id: str | None = Cookie(default=None, alias="session_id"),
) -> JSONResponse:
    session_id, set_cookie = _require_session(session_id)
    engine = _get_engine(session_id)
    return _json({"ok": True, "posts": engine.board_view()}, session_id=session_id, set_cookie=set_cookie)


@app.post("/api/confessional/reply")
async def confessional_reply(
    payload: ConfessionalReplyRequest,
    session_id: str | None = Cookie(default=None, alias="session_id"),
) -> JSONResponse:
    session_id, set_cookie = _require_session(session_id)
    engine = _get_engine(session_id)
    world: WorldMemory = engine.world
    npc_id = world.worldState.currentVisitorId
    if not npc_id:
        return _json({"ok": False, "error": "当前没有来访者"}, session_id=session_id, set_cookie=set_cookie)
    npc = next((n for n in world.cast["npc"] if n["id"] == npc_id), None)
    if npc is None:
        return _json({"ok": False, "error": "NPC不存在"}, session_id=session_id, set_cookie=set_cookie)

    player = world.cast["player"]
    to_player = world.impressions[npc_id][player["id"]].model_dump()
    issue_flow = engine.update_issue_from_player_text(payload.playerText)
    active_issue = world.worldState.currentIssue.model_dump() if world.worldState.currentIssue else {}
    intent = await ai_client.classify_dialogue_intent(
        npc_id=npc_id,
        npc_name=npc["name"],
        npc_persona=npc.get("personaText", ""),
        player_text=payload.playerText,
        active_issue=active_issue,
    )
    intent_type = str(intent.get("intentType") or "functional")
    if issue_flow.get("blocked"):
        intent_type = "emotion"
        intent["intentType"] = intent_type

    analysis: InfluenceAnalysis = await ai_client.analyze_influence(
        npc_id=npc_id,
        npc_name=npc["name"],
        npc_persona=npc.get("personaText", ""),
        player_text=payload.playerText,
        impressions_to_player=to_player,
        world_stress=world.world.worldStress,
    )

    result = engine.confessional_reply(
        text=payload.playerText,
        analysis=analysis.model_dump(),
        delta=analysis.suggestedToPlayer,
        impulse=analysis.impulseTilt,
        moral=analysis.moralTilt,
        intent_type=intent_type,
        intent=intent,
    )

    if result.get("ok") and not result.get("ended") and world.worldState.currentVisitorId == npc_id:
        player_id = world.cast["player"]["id"]
        vec_now = world.impressions[npc_id][player_id].model_dump()
        recent_chat = [m.model_dump() for m in world.worldState.chatLog][-8:]
        reply = await ai_client.generate_npc_reply(
            npc_id=npc_id,
            npc_name=npc["name"],
            npc_persona=npc.get("personaText", ""),
            round_no=int(result.get("roundNo") or (world.worldState.confessionalRound + 1)),
            player_text=payload.playerText,
            impressions_to_player=vec_now,
            world_stress=world.world.worldStress,
            recent_chat=recent_chat,
            active_issue=active_issue,
            topic_switch_blocked=bool(issue_flow.get("blocked")),
        )
        npc_line = str(reply.get("npcLine") or "").strip()
        if npc_line:
            if not npc_line.startswith(f"{npc['name']}："):
                npc_line = f"{npc['name']}：" + npc_line
            world.worldState.chatLog.append(
                ChatMessage(role="npc", text=npc_line[:260], npcId=npc_id, round=int(result.get("roundNo") or 1))
            )

    if result.get("ok") and result.get("ended") and result.get("needsClosing") and world.worldState.currentVisitorId == npc_id:
        player_id = world.cast["player"]["id"]
        vec_now = world.impressions[npc_id][player_id].model_dump()
        recent_chat = [m.model_dump() for m in world.worldState.chatLog][-10:]
        reason = str(result.get("endReason") or "stuck")
        if world.worldState.currentIssue and world.worldState.currentIssue.npcId == npc_id:
            world.worldState.currentIssue.status = "resolved" if reason == "settled" else "abandoned"
        closing = await ai_client.generate_confessional_closing(
            npc_id=npc_id,
            npc_name=npc["name"],
            npc_persona=npc.get("personaText", ""),
            reason=reason,
            day=world.world.day,
            impressions_to_player=vec_now,
            world_stress=world.world.worldStress,
            recent_chat=recent_chat,
        )
        npc_line = str(closing.get("npcLine") or "").strip()
        if npc_line:
            if not npc_line.startswith(f"{npc['name']}："):
                npc_line = f"{npc['name']}：" + npc_line
            world.worldState.chatLog.append(ChatMessage(role="npc", text=npc_line[:260], npcId=npc_id))
        engine.confessional_end()

    return _json(
        {
            "ok": True,
            "result": result,
            "analysis": analysis.model_dump(),
            "intent": intent,
            "issueFlow": issue_flow,
            "world": world.world.model_dump(),
        },
        session_id=session_id,
        set_cookie=set_cookie,
    )


@app.post("/api/confessional/end")
def confessional_end(
    session_id: str | None = Cookie(default=None, alias="session_id"),
) -> JSONResponse:
    session_id, set_cookie = _require_session(session_id)
    engine = _get_engine(session_id)
    result = engine.confessional_end_with_response()
    return _json(result, session_id=session_id, set_cookie=set_cookie)


@app.post("/api/net/search")
async def net_search(
    payload: NetSearchRequest,
    session_id: str | None = Cookie(default=None, alias="session_id"),
) -> JSONResponse:
    session_id, set_cookie = _require_session(session_id)
    engine = _get_engine(session_id)
    if engine.confessional_pending():
        return _json({"ok": False, "error": "请先完成今日忏悔室接待"}, session_id=session_id, set_cookie=set_cookie)
    if engine.world.world.location != "home":
        return _json({"ok": False, "error": "只能在家上网搜索"}, session_id=session_id, set_cookie=set_cookie)

    q = payload.query.strip()
    if not q:
        return _json({"ok": False, "error": "请输入搜索内容"}, session_id=session_id, set_cookie=set_cookie)

    world = engine.world
    q_low = q.lower()
    synonyms: dict[str, list[str]] = {
        "工厂": ["工厂", "产线", "订单", "车间"],
        "工厂主": ["工厂主", "厂主", "老板"],
        "父亲": ["父亲", "父亲的", "他父亲"],
        "母亲": ["母亲", "她母亲"],
        "儿子": ["儿子", "他儿子"],
        "对手": ["对手", "竞争对手", "竞争者", "竞争对手的"],
        "竞争": ["竞争", "抢单", "挖人"],
    }
    tokens: list[str] = []
    parts = [p for p in q.replace("：", " ").replace(":", " ").replace("，", " ").replace(",", " ").split() if p]
    for p in parts:
        if len(p) >= 2:
            tokens.append(p)
    for key, alts in synonyms.items():
        if key in q:
            tokens.append(key)
            tokens.extend(alts)
    tokens = list(dict.fromkeys(tokens))[:10]

    keyword_recognized = any(k in q for k in synonyms.keys()) or any(t in q for t in ["工厂", "对手", "父亲", "母亲", "儿子", "竞争"])
    if not keyword_recognized:
        ads = [
            "【肯德基疯狂星期四】谁请我吃？",
            "【赞助】匿名心理热线：把话说出来，也许就没那么重。",
            "【广告】防窥窗帘热销中：让你的生活不再被街坊的目光穿透。",
        ]
        body = random.choice(ads)
        item = FeedItem(
            itemId=uuid.uuid4().hex,
            day=world.world.day,
            channel="net",
            title="广告｜肯德基",
            body=body[:360],
            relatedEventIds=[],
        )
        result = engine.push_net_item(item, ap_cost=2)
        return _json({**result, "matched": False, "query": q_low, "ad": True}, session_id=session_id, set_cookie=set_cookie)

    candidates: list[tuple[int, int, str, str]] = []
    for p in world.worldState.boardPosts:
        text = f"{p.title}\n{p.body}"
        score = sum(1 for t in tokens if t.lower() in text.lower())
        candidates.append((score, int(p.day), str(p.postId), text))

    for evt in world.timeline:
        text = ""
        event_id = getattr(evt, "eventId", "")
        day = int(getattr(evt, "day", 0))
        importance = str(getattr(evt, "importance", "normal"))
        if importance == "low":
            continue
        if hasattr(evt, "summaryTruth"):
            text = str(getattr(evt, "summaryTruth", ""))
            tags = getattr(evt, "nodeTags", None)
            if tags:
                text = f"{text}\n" + " ".join([str(x) for x in tags])
        elif hasattr(evt, "summaryTruth") and getattr(evt, "summaryTruth", None):
            text = str(getattr(evt, "summaryTruth", ""))
        elif hasattr(evt, "playerUtterance"):
            text = str(getattr(evt, "playerUtterance", ""))
        if not text:
            continue
        score = sum(1 for t in tokens if t.lower() in text.lower())
        candidates.append((score, day, str(event_id), text))

    candidates.sort(key=lambda x: (x[0], x[1]), reverse=True)
    matched = candidates[0][0] > 0 if candidates else False

    chosen_score = 0
    chosen_day = world.world.day
    chosen_event_id = ""
    chosen_text = ""

    if candidates and matched:
        chosen_score, chosen_day, chosen_event_id, chosen_text = candidates[0]
    else:
        big: list[tuple[int, str, str]] = []
        for p in world.worldState.boardPosts:
            big.append((int(p.day), str(p.postId), f"{p.title}\n{p.body}"))
        for evt in world.timeline:
            imp = str(getattr(evt, "importance", "normal"))
            if imp == "low":
                continue
            if hasattr(evt, "summaryTruth"):
                big.append((int(getattr(evt, "day", 0)), str(getattr(evt, "eventId", "")), str(getattr(evt, "summaryTruth", ""))))
        big.sort(key=lambda x: x[0])
        if big:
            chosen_day, chosen_event_id, chosen_text = big[0]

    outlets = ["暮光镇讯", "晨报·地方版", "海湾观察", "灰塔周刊", "石桥论坛热帖", "晚风新闻网"]
    outlet = random.choice(outlets)

    article = await ai_client.generate_net_article(
        query=q,
        outlet=outlet,
        event_day=int(chosen_day) if chosen_day else int(world.world.day),
        evidence=chosen_text[:480] if chosen_text else "",
        matched=bool(matched),
    )
    title = str(article.get("title") or "相关报道").strip()[:40]
    body = str(article.get("body") or "").strip()
    if q not in body:
        body = f"关键词：{q}\n" + body
    if not body:
        body = f"关键词：{q}\n你没有找到直接结果，页面弹出了一条与本地事务无关的推广信息。"

    item = FeedItem(
        itemId=uuid.uuid4().hex,
        day=world.world.day,
        channel="net",
        title=f"{outlet}｜Day {int(chosen_day) if chosen_day else world.world.day}｜{title}",
        body=body[:360],
        relatedEventIds=[chosen_event_id] if chosen_event_id else [],
    )
    result = engine.push_net_item(item, ap_cost=2)
    return _json({**result, "matched": matched, "query": q_low, "ad": False}, session_id=session_id, set_cookie=set_cookie)


@app.post("/api/summon")
def summon(
    payload: SummonRequest,
    session_id: str | None = Cookie(default=None, alias="session_id"),
) -> JSONResponse:
    session_id, set_cookie = _require_session(session_id)
    engine = _get_engine(session_id)
    return _json(engine.summon(payload.npcId), session_id=session_id, set_cookie=set_cookie)


@app.post("/api/action")
async def action(
    payload: InteractRequest,
    session_id: str | None = Cookie(default=None, alias="session_id"),
) -> JSONResponse:
    session_id, set_cookie = _require_session(session_id)
    engine = _get_engine(session_id)
    if engine.confessional_pending():
        return _json({"ok": False, "error": "请先完成今日忏悔室接待"}, session_id=session_id, set_cookie=set_cookie)
    loc = engine.world.world.location
    text = payload.playerText.strip()

    if loc == "park":
        if "告示牌" in text or "新闻" in text:
            return _json(
                {"ok": True, "posts": engine.board_view(), "ap": engine.world.world.ap},
                session_id=session_id,
                set_cookie=set_cookie,
            )
        return _json(engine.park_chat(), session_id=session_id, set_cookie=set_cookie)
    if loc == "home":
        if "休息" in text or "睡" in text:
            return _json({"ok": False, "error": "请用休息按钮结束今天"}, session_id=session_id, set_cookie=set_cookie)
        if any(k in text for k in ["上网", "搜索", "网页", "浏览器"]):
            return _json({"ok": False, "error": "请使用上网按钮进行搜索"}, session_id=session_id, set_cookie=set_cookie)
    if loc == "town":
        return _json(
            {"ok": False, "error": "请点击地图热点切换场景；当前小镇场景没有直接文本行动"},
            session_id=session_id,
            set_cookie=set_cookie,
        )
    # Legacy static difficulty flow:
    # result = engine.resolve_free_action(loc, text)
    difficulty_eval = await ai_client.analyze_action_difficulty(
        location=loc,
        player_text=text,
        world_stress=engine.world.world.worldStress,
    )
    result = engine.resolve_free_action(loc, text, difficulty_eval=difficulty_eval)
    if not result.get("ok"):
        return _json(result, session_id=session_id, set_cookie=set_cookie)

    feedback_mode = str(result.get("feedbackMode") or "standard")
    if feedback_mode == "intel":
        family_ids = ["npc_father", "npc_mother", "npc_son"]
        relation_hints: list[str] = []
        for from_id in family_ids:
            for to_id in family_ids:
                if from_id == to_id:
                    continue
                vec = engine.world.impressions.get(from_id, {}).get(to_id)
                if not vec:
                    continue
                relation_hints.append(
                    f"{engine._npc_name(from_id)}对{engine._npc_name(to_id)}："
                    f"trust {vec.trust}, hostility {vec.hostility}, dependency {vec.dependency}, fear {vec.fear}"
                )
        timeline_hints = [
            getattr(evt, "summaryTruth", "")
            for evt in engine.world.timeline
            if getattr(evt, "visibleToPlayer", True) and getattr(evt, "summaryTruth", "")
        ][-4:]
        board_hints = [
            f"{post.title}：{post.body}"
            for post in engine.world.worldState.boardPosts[-3:]
        ]
        intel_context = {
            "day": engine.world.world.day,
            "worldStress": engine.world.world.worldStress,
            "relationHints": relation_hints[:6],
            "timelineHints": timeline_hints,
            "boardHints": board_hints,
            "npcHints": [
                {"name": npc["name"], "persona": npc["personaText"]}
                for npc in engine.world.cast["npc"]
            ],
        }
        feedback = await ai_client.generate_intel_feedback(
            action_label=str(result.get("actionLabel") or "探听"),
            location=loc,
            player_text=text,
            outcome=str(result.get("outcome") or "success"),
            intel_context=intel_context,
        )
    else:
        feedback = await ai_client.generate_action_feedback(
            action_label=str(result.get("actionLabel") or "行动"),
            location=loc,
            player_text=text,
            outcome=str(result.get("outcome") or "success"),
            ap_cost=int(result.get("apCost") or 0),
            stat_changes=result.get("statChanges") or {},
        )
    result["feedback"] = feedback
    result["message"] = "行动完成" if result.get("outcome") == "success" else "行动受挫"
    return _json(result, session_id=session_id, set_cookie=set_cookie)


@app.post("/api/sleep")
async def sleep(
    session_id: str | None = Cookie(default=None, alias="session_id"),
) -> JSONResponse:
    session_id, set_cookie = _require_session(session_id)
    engine = _get_engine(session_id)
    if engine.confessional_pending():
        return _json({"ok": False, "error": "请先完成今日忏悔室接待"}, session_id=session_id, set_cookie=set_cookie)
    if engine.world.world.location != "home":
        return _json({"ok": False, "error": "只能在家休息结束今天"}, session_id=session_id, set_cookie=set_cookie)
    world = engine.world
    diary_context = _build_priest_diary_context(world)
    diary_payload = await ai_client.generate_priest_diary(
        day=diary_context["day"],
        player_name=world.cast["player"]["name"],
        player_stats=world.cast["player"]["stats"],
        world_stress=world.world.worldStress,
        free_actions=diary_context["freeActions"],
        confessional_chat=diary_context["confessionalChat"],
        timeline_events=diary_context["timelineEvents"],
    )
    result = engine.sleep()
    diary_entry = PriestDiaryEntry(
        day=int(diary_context["day"]),
        title=str(diary_payload.get("title") or f"Day {int(diary_context['day'])} 神父日记")[:24],
        body=str(diary_payload.get("body") or "").strip()[:900],
        highlights=_prepare_diary_tags(diary_payload.get("highlights") or [], diary_context),
        generatedBy="ai" if str(diary_payload.get("generatedBy") or "mock") == "ai" else "mock",
    )
    engine.world.worldState.priestDiaries.append(diary_entry)
    engine.world.worldState.priestDiaries = engine.world.worldState.priestDiaries[-30:]
    return _json(
        {
            "ok": True,
            "result": result,
            "world": engine.world.world.model_dump(),
            "diary": diary_entry.model_dump(),
            "diaryHighlights": diary_payload.get("highlights") or [],
        },
        session_id=session_id,
        set_cookie=set_cookie,
    )


@app.post("/api/diary/tags")
def update_diary_tags(
    payload: DiaryTagRequest,
    session_id: str | None = Cookie(default=None, alias="session_id"),
) -> JSONResponse:
    session_id, set_cookie = _require_session(session_id)
    engine = _get_engine(session_id)
    diaries = engine.world.worldState.priestDiaries
    diary = next((item for item in diaries if int(item.day) == int(payload.day)), None)
    if diary is None:
        return _json({"ok": False, "error": "未找到对应日期的日记"}, session_id=session_id, set_cookie=set_cookie)

    normalized = _normalize_diary_tag(payload.tag, trim=(payload.op == "add"))
    if normalized is None:
        return _json({"ok": False, "error": "标签长度需控制在5到9个字"}, session_id=session_id, set_cookie=set_cookie)

    if payload.op == "add":
        if normalized in diary.highlights:
            return _json({"ok": True, "diary": diary.model_dump()}, session_id=session_id, set_cookie=set_cookie)
        diary.highlights = (diary.highlights + [normalized])[:10]
    else:
        diary.highlights = [item for item in diary.highlights if item != normalized]

    return _json({"ok": True, "diary": diary.model_dump()}, session_id=session_id, set_cookie=set_cookie)


@app.post("/api/reset")
def reset(session_id: str | None = Cookie(default=None, alias="session_id")) -> JSONResponse:
    session_id, set_cookie = _require_session(session_id)
    _SESSIONS[session_id] = GameEngine(world=make_default_world())
    return _json({"ok": True}, session_id=session_id, set_cookie=set_cookie)


@app.post("/api/shutdown")
def shutdown(request: Request) -> JSONResponse:
    host = request.client.host if request.client else ""
    if host not in {"127.0.0.1", "::1"}:
        return JSONResponse({"ok": False, "error": "forbidden"}, status_code=403)

    def _exit() -> None:
        time.sleep(0.2)
        os._exit(0)

    threading.Thread(target=_exit, daemon=True).start()
    return JSONResponse({"ok": True})
