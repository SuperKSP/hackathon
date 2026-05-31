from __future__ import annotations

from app.game.models import (
    ApRules,
    ImpressionVec,
    Npc,
    NpcTraits,
    Player,
    WorldInfo,
    WorldMemory,
)


def make_default_world(max_days: int = 14, max_ap: int = 10, regen: int = 6) -> WorldMemory:
    npcs = [
        Npc(
            id="npc_father",
            name="父亲",
            personaText="食品工厂主。老练、克制、擅长压迫式控制。",
            traits=NpcTraits(impulsivity=30, moral=40),
        ),
        Npc(
            id="npc_mother",
            name="母亲",
            personaText="家庭主妇。压抑、羞耻与渴望并存，情绪长期积压。",
            traits=NpcTraits(impulsivity=45, moral=70),
        ),
        Npc(
            id="npc_son",
            name="儿子",
            personaText="学生。长期被父母强势控制，对自由强烈渴望。",
            traits=NpcTraits(impulsivity=70, moral=60),
        ),
        Npc(
            id="npc_rival",
            name="竞争对手",
            personaText="经营同类型工厂。精于算计，表面礼貌，暗地狠辣。",
            traits=NpcTraits(impulsivity=40, moral=35),
        ),
        Npc(
            id="npc_nun",
            name="修女",
            personaText="与玩家轮班，永远正向、温和、富有同理心。",
            traits=NpcTraits(impulsivity=20, moral=85),
        ),
    ]

    player = Player(id="player_priest", name="神父", stats={"action": 55, "speech": 70})

    cast = {
        "npc": [n.model_dump() for n in npcs],
        "player": player.model_dump(),
    }

    base = ImpressionVec(trust=50, hostility=10, dependency=10, fear=5)
    impressions: dict[str, dict[str, ImpressionVec]] = {n.id: {} for n in npcs}

    all_targets = [n.id for n in npcs] + [player.id]
    for n in npcs:
        for t in all_targets:
            if t == n.id:
                continue
            impressions[n.id][t] = base

    impressions["npc_father"]["npc_rival"] = ImpressionVec(trust=10, hostility=70, dependency=0, fear=20)
    impressions["npc_mother"]["npc_father"] = ImpressionVec(trust=30, hostility=25, dependency=45, fear=20)
    impressions["npc_son"]["npc_father"] = ImpressionVec(trust=15, hostility=55, dependency=30, fear=45)
    impressions["npc_son"]["npc_mother"] = ImpressionVec(trust=35, hostility=15, dependency=35, fear=10)
    impressions["npc_father"][player.id] = ImpressionVec(trust=35, hostility=10, dependency=0, fear=0)
    impressions["npc_mother"][player.id] = ImpressionVec(trust=55, hostility=5, dependency=20, fear=10)
    impressions["npc_son"][player.id] = ImpressionVec(trust=45, hostility=15, dependency=10, fear=20)
    impressions["npc_rival"][player.id] = ImpressionVec(trust=25, hostility=20, dependency=0, fear=0)

    world = WorldInfo(
        day=1,
        maxDays=max_days,
        worldStress=5,
        apRules=ApRules(maxAP=max_ap, regenPerDay=regen),
        ap=max_ap,
        location="town",
    )

    return WorldMemory(world=world, cast=cast, impressions=impressions)
