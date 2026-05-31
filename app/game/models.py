from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field


def clamp_int(value: int, min_value: int = 0, max_value: int = 100) -> int:
    return max(min_value, min(max_value, int(value)))


class ImpressionVec(BaseModel):
    trust: int = Field(ge=0, le=100)
    hostility: int = Field(ge=0, le=100)
    dependency: int = Field(ge=0, le=100)
    fear: int = Field(ge=0, le=100)

    def apply_delta(self, delta: ImpressionDelta) -> ImpressionVec:
        return ImpressionVec(
            trust=clamp_int(self.trust + delta.trust),
            hostility=clamp_int(self.hostility + delta.hostility),
            dependency=clamp_int(self.dependency + delta.dependency),
            fear=clamp_int(self.fear + delta.fear),
        )


class ImpressionDelta(BaseModel):
    trust: int = 0
    hostility: int = 0
    dependency: int = 0
    fear: int = 0

    def budget_cost(self) -> int:
        return abs(self.trust) + abs(self.hostility) + abs(self.dependency) + abs(self.fear)

    def scaled(self, factor: float) -> ImpressionDelta:
        return ImpressionDelta(
            trust=int(round(self.trust * factor)),
            hostility=int(round(self.hostility * factor)),
            dependency=int(round(self.dependency * factor)),
            fear=int(round(self.fear * factor)),
        )


class NpcTraits(BaseModel):
    impulsivity: int = Field(ge=0, le=100)
    moral: int = Field(ge=0, le=100)


class Npc(BaseModel):
    id: str
    name: str
    personaText: str
    traits: NpcTraits


class Player(BaseModel):
    id: str
    name: str
    stats: dict[str, int]


class ApRules(BaseModel):
    maxAP: int = Field(ge=1, le=99)
    regenPerDay: int = Field(ge=0, le=99)


class WorldEntity(BaseModel):
    entityId: str
    type: str
    name: str
    ownerNpcId: str | None = None
    status: str = "active"
    introducedByEventId: str | None = None
    salience: int = Field(default=10, ge=0, le=100)
    traits: dict[str, int] = Field(default_factory=dict)


class BoardPost(BaseModel):
    postId: str
    day: int
    title: str
    body: str
    source: Literal["board"] = "board"


class FeedItem(BaseModel):
    itemId: str
    day: int
    channel: Literal["rumor", "net"]
    title: str | None = None
    body: str
    relatedEventIds: list[str] = Field(default_factory=list)


class ChatMessage(BaseModel):
    role: Literal["npc", "player", "system"]
    text: str
    npcId: str | None = None
    round: int | None = None


class RelationHistoryItem(BaseModel):
    eventId: str | None = None
    day: int
    fromId: str
    toId: str
    fromName: str
    toName: str
    source: str
    note: str = ""
    delta: dict[str, int] = Field(default_factory=dict)
    before: dict[str, int] = Field(default_factory=dict)
    after: dict[str, int] = Field(default_factory=dict)


IssueStatus = Literal["active", "resolved", "abandoned"]


class DialogueIssue(BaseModel):
    issueId: str
    npcId: str
    summary: str
    topic: str = "general"
    status: IssueStatus = "active"


class FreeActionRecord(BaseModel):
    day: int
    location: str
    playerText: str
    actionLabel: str
    outcome: Literal["success", "fail"]
    apCost: int
    difficulty: int
    difficultyBand: str
    roll: int
    summary: str = ""
    relationSummary: str = ""
    eventId: str | None = None


class PriestDiaryEntry(BaseModel):
    day: int
    title: str
    body: str
    highlights: list[str] = Field(default_factory=list)
    generatedBy: Literal["ai", "mock"] = "mock"
    createdAt: str = Field(default_factory=lambda: datetime.utcnow().isoformat() + "Z")



class WorldState(BaseModel):
    entities: list[WorldEntity] = Field(default_factory=list)
    boardPosts: list[BoardPost] = Field(default_factory=list)
    rumors: list[FeedItem] = Field(default_factory=list)
    relationHistory: list[RelationHistoryItem] = Field(default_factory=list)
    netFeed: list[FeedItem] = Field(default_factory=list)
    actionHistory: list[FreeActionRecord] = Field(default_factory=list)
    priestDiaries: list[PriestDiaryEntry] = Field(default_factory=list)
    visitQueue: list[str] = Field(default_factory=list)
    currentVisitorId: str | None = None
    confessionalRound: int = Field(default=0, ge=0, le=9)
    confessionalMaxRounds: int = Field(default=3, ge=1, le=9)
    currentIssue: DialogueIssue | None = None
    issueHistory: list[DialogueIssue] = Field(default_factory=list)
    chatLog: list[ChatMessage] = Field(default_factory=list)
    confessionalFailStreak: int = Field(default=0, ge=0, le=9)
    summonAvailable: bool = False
    summonedToday: bool = False


Importance = Literal["low", "normal", "high"]
TimelineEventType = Literal["interaction", "world_node", "resolved_action"]


class TimelineBase(BaseModel):
    eventId: str
    day: int
    type: TimelineEventType
    importance: Importance = "normal"
    visibleToPlayer: bool = True
    createdAt: str = Field(default_factory=lambda: datetime.utcnow().isoformat() + "Z")


class InteractionResolution(BaseModel):
    roll: int
    success: Literal["fail", "partial", "success"]


class InteractionEvent(TimelineBase):
    type: Literal["interaction"] = "interaction"
    actors: list[str]
    targets: list[str]
    playerUtterance: str
    directorAnalysis: dict[str, Any]
    resolution: InteractionResolution
    effectsApplied: list[dict[str, Any]]


class WorldNodeEvent(TimelineBase):
    type: Literal["world_node"] = "world_node"
    nodeTags: list[str] = Field(default_factory=list)
    summaryTruth: str
    stressDelta: int = 0


class CandidateAction(BaseModel):
    actionType: str
    urgeScore: float
    threshold: float
    targetId: str | None = None


class ResolvedActionEvent(TimelineBase):
    type: Literal["resolved_action"] = "resolved_action"
    npcId: str
    candidates: list[CandidateAction]
    chosen: CandidateAction | None = None
    summaryTruth: str | None = None
    effectsApplied: list[dict[str, Any]] = Field(default_factory=list)
    stressDelta: int = 0


TimelineEvent = InteractionEvent | WorldNodeEvent | ResolvedActionEvent


class WorldInfo(BaseModel):
    day: int
    maxDays: int
    worldStress: int = Field(ge=0, le=100)
    apRules: ApRules
    ap: int = Field(ge=0, le=999)
    duty: Literal["player", "nun"] = "player"
    location: Literal["town", "church", "home", "park", "apartment", "factory_father", "factory_rival"] = "town"


class WorldMemory(BaseModel):
    schemaVersion: str = "1.0"
    world: WorldInfo
    cast: dict[str, Any]
    impressions: dict[str, dict[str, ImpressionVec]]
    worldState: WorldState = Field(default_factory=WorldState)
    timeline: list[TimelineEvent] = Field(default_factory=list)


PersonalMemoryKind = Literal["experienced", "confessed", "heard_rumor", "suspected", "decided"]
Secrecy = Literal["secret", "private", "shareable"]


class PersonalMemoryItem(BaseModel):
    memoryId: str
    day: int
    kind: PersonalMemoryKind
    about: list[str] = Field(default_factory=list)
    summary: str
    emotion: dict[str, int] = Field(default_factory=dict)
    confidence: int = Field(ge=0, le=100, default=50)
    secrecy: Secrecy = "private"


class PersonalMemory(BaseModel):
    schemaVersion: str = "1.0"
    npcId: str
    updatedAtDay: int
    memories: list[PersonalMemoryItem] = Field(default_factory=list)


class Evidence(BaseModel):
    eventIds: list[str] = Field(default_factory=list)
    entityIds: list[str] = Field(default_factory=list)
    factIds: list[str] = Field(default_factory=list)


class InfluenceAnalysis(BaseModel):
    npcId: str
    playerText: str
    strategies: list[str] = Field(default_factory=list)
    suggestedToPlayer: ImpressionDelta = Field(default_factory=ImpressionDelta)
    impulseTilt: float = Field(default=0.0, ge=-1.0, le=1.0)
    moralTilt: float = Field(default=0.0, ge=-1.0, le=1.0)
    evidence: Evidence = Field(default_factory=Evidence)
    rationale: str = ""
