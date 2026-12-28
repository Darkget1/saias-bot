"""현재 반지 마도 저항으로부터 목표까지 최저 비용 감정 경로를 계산한다."""

import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from itertools import groupby

from bots.mado_market import KST, load_snapshot


COMMAND = "/마도저항반지"
MAX_RESISTANCE = 910
MANA_STONE = "탐닉의 마력석"
MANA_FALLBACK = 300
# 1/11 데카 단위. 대성공 10%, 총 2개 획득이면 평균 생산량은 1.1개다.
COST_UNIT = 11
EXPECTED_CRAFT_UNIT = 10


@dataclass(frozen=True)
class Tier:
    name: str
    first: int
    increment: int
    cap: int
    item: str
    ingredients: tuple[tuple[str, int], ...]

    def appraise(self, current):
        return self.first if current < self.first else min(self.cap, current + self.increment)


# 시즌 3 기본 반지 제작법. 거래 불가 세공 보석 1개는 가지고 있다고 가정한다.
TIERS = (
    Tier("잔영", 140, 28, 420, "잔영의 페리도트 링ZZ", (
        ("원념의 영혼석", 6), ("야생의 영혼석", 8), ("공명의 영혼석", 12), ("백금강괴", 2),
    )),
    Tier("서리", 280, 18, 550, "서리의 티어 가넷 링ZZ", (
        ("모독의 영혼석", 6), ("야생의 영혼석", 8), ("동토의 영혼석", 12), ("흑철강괴", 2),
    )),
    Tier("해연", 420, 14, 700, "해연의 페리도트 링ZZ", (
        ("허상의 마력석", 8), ("원념의 영혼석", 55), ("야생의 영혼석", 40), ("공명의 영혼석", 60), ("백금강괴", 4),
    )),
    Tier("혹한", 550, 18, 910, "혹한의 티어 가넷 링ZZ", (
        (MANA_STONE, 8), ("모독의 영혼석", 55), ("야생의 영혼석", 40), ("동토의 영혼석", 60), ("흑철강괴", 4),
    )),
)
RING_MARKET_ITEMS = frozenset(tier.item for tier in TIERS) | frozenset(
    name for tier in TIERS for name, _ in tier.ingredients
)


@dataclass(frozen=True)
class RingGoal:
    first: int
    second: int | None
    target: int

    @property
    def total(self):
        return self.first + (self.second or 0)


@dataclass(frozen=True)
class Option:
    tier: Tier
    method: str
    cost: int


@dataclass(frozen=True)
class Appraisal:
    option: Option
    resistance: int


def parse_goal(param):
    match = re.fullmatch(r"([0-9]{1,4})(?:\s*\+\s*([0-9]{1,4}))?(?:\s+([0-9]{1,4}))?", param.strip())
    if not match:
        raise ValueError("현재 마저와 목표를 정수로 입력해 주세요.")
    first, second, target = (int(value) if value is not None else None for value in match.groups())
    maximum = MAX_RESISTANCE if second is None else 2 * MAX_RESISTANCE
    if target is None:
        target = maximum
    if first > MAX_RESISTANCE or (second is not None and second > MAX_RESISTANCE) or target > maximum:
        raise ValueError(f"현재 마저는 반지당 0~{MAX_RESISTANCE}, 목표는 0~{maximum}으로 입력해 주세요.")
    return RingGoal(first, second, target)


def cheapest_options(prices, expected=False):
    materials = prices.copy()
    if materials.get(MANA_STONE) is None:
        materials[MANA_STONE] = MANA_FALLBACK
    craft_unit = EXPECTED_CRAFT_UNIT if expected else COST_UNIT
    options = []
    for tier in TIERS:
        quotes = [(materials.get(name), count) for name, count in tier.ingredients]
        craft = None
        if all(price is not None for price, _ in quotes):
            craft = sum(price * count for price, count in quotes) * craft_unit
        buy = prices.get(tier.item)
        if buy is not None and (craft is None or buy * COST_UNIT <= craft):
            options.append(Option(tier, "구매", buy * COST_UNIT))
        elif craft is not None:
            options.append(Option(tier, "제작", craft))
    return options


def plan_appraisals(goal, options, fixed=False):
    """최저가 또는 각 장비군 상한까지 진행하는 고정 경로를 구한다."""
    dual = goal.second is not None
    high, low = sorted((goal.first, goal.second or 0), reverse=True)
    if goal.total >= goal.target:
        return []

    if not fixed:
        # 두 반지에서 최고치가 오르면 이전 최고치가 두 번째가 된다.
        # 낮은 반지만 오르는 감정은 그 한 번으로 목표에 닿을 때만 필요하다.
        cheapest = [None] * (MAX_RESISTANCE + 1)
        remaining = [None] * (MAX_RESISTANCE + 1)
        for current in range(MAX_RESISTANCE, high - 1, -1):
            for option in options:
                raised = option.tier.appraise(current)
                score = current + raised if dual else raised
                if score >= goal.target:
                    cost = option.cost
                elif raised > current and remaining[raised] is not None:
                    cost = option.cost + remaining[raised]
                else:
                    continue
                if remaining[current] is None or cost < remaining[current]:
                    remaining[current] = cost
                    cheapest[current] = option

    steps = []
    fixed_index = 0
    while high + low < goal.target:
        if fixed:
            while fixed_index < len(options):
                option = options[fixed_index]
                raised = option.tier.appraise(high)
                if raised > high or (dual and high + raised >= goal.target):
                    break
                fixed_index += 1
            else:
                return None
        else:
            option = cheapest[high]
            if option is None:
                return None
            raised = option.tier.appraise(high)
        if dual:
            high, low = max(high, raised), max(low, min(high, raised))
        else:
            high = raised
        steps.append(Appraisal(option, high + low))
    return steps


def _deca(units):
    quotient, remainder = divmod(units, COST_UNIT)
    return f"{units / COST_UNIT:,.2f}" if remainder else f"{quotient:,}"


def _route_text(steps):
    if steps is None:
        return "확인된 시세로 도달 불가"
    segments = []
    for option, group in groupby(steps, key=lambda step: step.option):
        grouped = list(group)
        segments.append(f"{option.tier.name} {len(grouped)}회 {option.method} → {grouped[-1].resistance}")
    total = sum(step.option.cost for step in steps)
    return f"{_deca(total)}데카\n" + " · ".join(segments)


def format_recommendation(goal, snapshot, now):
    current = str(goal.first) if goal.second is None else f"{goal.first}+{goal.second}"
    lines = [f"반지 마저 {current} → 목표 {goal.target}"]
    for expected, label in ((False, "일반 제작·구매"), (True, "대성공 기대 제작·구매")):
        options = cheapest_options(snapshot.prices, expected)
        optimal = plan_appraisals(goal, options)
        fixed = plan_appraisals(goal, options, fixed=True)
        lines.append(f"\n[{label}] {_route_text(optimal)}")
        if fixed is not None and optimal is not None:
            fixed_cost = sum(step.option.cost for step in fixed)
            savings = fixed_cost - sum(step.option.cost for step in optimal)
            lines.append(f"고정 순서 {_deca(fixed_cost)}데카 · {_deca(savings)}데카 절약")
        else:
            lines.append("고정 순서는 확인된 시세로 도달 불가")
    when = snapshot.fetched_at.astimezone(KST).strftime("%m-%d %H:%M")
    age = " · 이전 시세" if now - snapshot.fetched_at >= timedelta(days=1) else ""
    lines += [f"\n모비라이프 최저가 기준 예상 비용 · {when} KST{age}",
              "대성공 10%·총 2개, 거래 불가 세공 보석 보유 기준"]
    if snapshot.prices.get(MANA_STONE) is None:
        lines.append("탐닉의 마력석 미조회 · 300데카 가정")
    return "\n".join(lines)


def handle_mado_ring_command(chat, param, get_db_conn, db_lock):
    usage = (f"반지 1개  {COMMAND} 550 [목표]\n"
             f"반지 2개  {COMMAND} 550+420 [목표합]\n"
             "목표를 비우면 반지 1개는 910, 두 개의 합은 1820입니다.")
    if not param:
        chat.reply(usage)
        return
    try:
        goal = parse_goal(param)
    except ValueError as exc:
        chat.reply(f"{exc}\n\n{usage}")
        return
    if goal.total >= goal.target:
        chat.reply(f"현재 반지 마저 {goal.total}로 목표 {goal.target}에 도달했습니다. 추가 비용은 0데카입니다.")
        return
    snapshot = load_snapshot(get_db_conn, db_lock)
    if snapshot is None:
        chat.reply("아직 반지 거래소 시세가 수집되지 않았습니다. 첫 시세 갱신 후 다시 조회해 주세요.")
        return
    chat.reply(format_recommendation(goal, snapshot, datetime.now(KST)))
