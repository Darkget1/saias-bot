"""현재 마도 저항에서 장비별 목표까지 최저 비용 감정 경로를 계산한다."""

import json
import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from itertools import groupby
from pathlib import Path

from bots.mado_market import KST, load_snapshot


RING_COMMAND = "/마도저항반지"
NECKLACE_COMMAND = "/마도저항목걸이"
WEAPON_COMMAND = "/마도저항무기"
ARMOR_COMMAND = "/마도저항방어구"
COMMANDS = {RING_COMMAND, NECKLACE_COMMAND, WEAPON_COMMAND, ARMOR_COMMAND}
ARMOR_MATERIALS = {"중갑", "경갑", "천옷"}
MAX_RESISTANCE = 910
MANA_STONES = {"탐닉의 마력석", "망집의 마력석", "복종의 마력석"}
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
        ("탐닉의 마력석", 8), ("모독의 영혼석", 55), ("야생의 영혼석", 40), ("동토의 영혼석", 60), ("흑철강괴", 4),
    )),
)


def _load_equipment():
    recipes_path = Path(__file__).with_name("mado_equipment_recipes.json")
    recipes = json.loads(recipes_path.read_text(encoding="utf-8"))
    equipment = {}
    for category, slots in recipes.items():
        multiplier = 2 if category == "무기" else 1
        equipment[category] = {}
        for slot, variants in slots.items():
            equipment[category][slot] = tuple(
                Tier(rule.name, rule.first * multiplier, rule.increment * multiplier, rule.cap * multiplier,
                     variants[rule.name]["item"], tuple(variants[rule.name]["ingredients"].items()))
                for rule in TIERS
            )
    return equipment


EQUIPMENT = _load_equipment()
NECKLACE_TIERS = EQUIPMENT["목걸이"]["목걸이"]


def _market_search_groups():
    groups = {f"{tier.name}의": {tier.item} for tier in TIERS}
    materials = {name for tier in TIERS for name, _ in tier.ingredients}
    for slots in EQUIPMENT.values():
        for tiers in slots.values():
            for tier in tiers:
                groups[f"{tier.name}의"].add(tier.item)
                materials.update(name for name, _ in tier.ingredients)
    for name in sorted(materials):
        # 가죽·목재 등의 짧은 검색어는 완제품이나 데코까지 포함한다.
        keyword = next((term for term in ("영혼석", "마력석") if name.endswith(term)), name)
        groups.setdefault(keyword, set()).add(name)
    return groups


MARKET_SEARCH_GROUPS = _market_search_groups()


@dataclass(frozen=True)
class AppraisalGoal:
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


@dataclass(frozen=True)
class TierPrices:
    purchase: int | None
    craft: int | None
    missing_materials: tuple[str, ...]


def parse_goal(param, max_per_slot=MAX_RESISTANCE, allow_pair=True):
    match = re.fullmatch(r"([0-9]{1,4})(?:\s*\+\s*([0-9]{1,4}))?(?:\s+([0-9]{1,4}))?", param.strip())
    if not match:
        raise ValueError("현재 마저와 목표를 정수로 입력해 주세요.")
    first, second, target = (int(value) if value is not None else None for value in match.groups())
    if not allow_pair and second is not None:
        raise ValueError("선택한 부위의 현재 마저를 하나만 입력해 주세요.")
    maximum = max_per_slot if second is None else 2 * max_per_slot
    if target is None:
        target = maximum
    if first > max_per_slot or (second is not None and second > max_per_slot) or target > maximum:
        raise ValueError(f"현재 마저는 장비당 0~{max_per_slot}, 목표는 0~{maximum}으로 입력해 주세요.")
    return AppraisalGoal(first, second, target)


def _tier_prices(prices, tier):
    craft = 0
    missing_materials = []
    for name, count in tier.ingredients:
        price = prices.get(name)
        if price is None and name in MANA_STONES:
            price = MANA_FALLBACK
        if price is None:
            missing_materials.append(name)
        else:
            craft += price * count
    return TierPrices(prices.get(tier.item), None if missing_materials else craft, tuple(missing_materials))


def cheapest_options(prices, expected=False, tiers=TIERS):
    craft_unit = EXPECTED_CRAFT_UNIT if expected else COST_UNIT
    options = []
    for tier in tiers:
        quote = _tier_prices(prices, tier)
        buy = quote.purchase
        craft = quote.craft * craft_unit if quote.craft is not None else None
        if buy is not None and (craft is None or buy * COST_UNIT <= craft):
            options.append(Option(tier, "구매", buy * COST_UNIT))
        elif craft is not None:
            options.append(Option(tier, "제작", craft))
    return options


def plan_appraisals(goal, options):
    """목표까지 가장 적은 데카가 드는 감정 경로를 구한다."""
    dual = goal.second is not None
    high, low = sorted((goal.first, goal.second or 0), reverse=True)
    if goal.total >= goal.target:
        return []

    # 두 반지에서 최고치가 오르면 이전 최고치가 두 번째가 된다.
    # 낮은 반지만 오르는 감정은 그 한 번으로 목표에 닿을 때만 필요하다.
    maximum = max(high, max((option.tier.cap for option in options), default=0))
    cheapest = [None] * (maximum + 1)
    remaining = [None] * (maximum + 1)
    for current in range(maximum, high - 1, -1):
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
    while high + low < goal.target:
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


def _price_lines(prices, tiers):
    lines = ["\n[개당 비용 근거 · 데카]"]
    for tier in tiers:
        quote = _tier_prices(prices, tier)
        buy = f"{quote.purchase:,}" if quote.purchase is not None else "미조회"
        craft = f"{quote.craft:,}" if quote.craft is not None else "미산출"
        expected = _deca(quote.craft * EXPECTED_CRAFT_UNIT) if quote.craft is not None else "미산출"
        lines.append(tier.item)
        lines.append(f"거래소 {buy} · 일반 제작 {craft} · 대성공 기대 {expected}")
        if quote.missing_materials:
            lines.append(f"재료 시세 미조회 {'·'.join(quote.missing_materials)}")
    return lines


def format_recommendation(goal, snapshot, now, equipment_name, tiers):
    current = str(goal.first) if goal.second is None else f"{goal.first}+{goal.second}"
    lines = [f"{equipment_name} 마저 {current} → 목표 {goal.target}", "최저 비용 감정 순서"]
    used_tiers = set()
    for expected, label in ((False, "일반 제작·구매"), (True, "대성공 기대 제작·구매")):
        options = cheapest_options(snapshot.prices, expected, tiers)
        optimal = plan_appraisals(goal, options)
        lines.append(f"\n[{label}] {_route_text(optimal)}")
        used_tiers.update(step.option.tier for step in optimal or ())
    displayed_tiers = [tier for tier in tiers if not used_tiers or tier in used_tiers]
    lines.extend(_price_lines(snapshot.prices, displayed_tiers))
    when = snapshot.fetched_at.astimezone(KST).strftime("%m-%d %H:%M")
    age = " · 이전 시세" if now - snapshot.fetched_at >= timedelta(days=1) else ""
    lines.append(f"\n모비라이프 최저가 기준 예상 비용 · {when} KST{age}")
    assumption = "대성공 10%·총 2개 기준"
    if tiers is TIERS or tiers is NECKLACE_TIERS:
        assumption += " · 거래 불가 세공 보석 보유 가정"
    lines.append(assumption)
    missing_stones = {name for tier in displayed_tiers for name, _ in tier.ingredients
                      if name in MANA_STONES and snapshot.prices.get(name) is None}
    if missing_stones:
        lines.append(f"미조회 {', '.join(sorted(missing_stones))} · 개당 {MANA_FALLBACK}데카 가정")
    return "\n".join(lines)


USAGE = {
    RING_COMMAND: (f"반지 1개  {RING_COMMAND} 550 [목표]\n"
                   f"반지 2개  {RING_COMMAND} 550+420 [목표합]\n"
                   "목표를 비우면 반지 1개는 910, 두 개의 합은 1820입니다."),
    NECKLACE_COMMAND: (f"사용법  {NECKLACE_COMMAND} 현재마저 [목표]\n"
                       f"예시  {NECKLACE_COMMAND} 420 550\n"
                       "기본 목표는 910입니다."),
    WEAPON_COMMAND: (f"사용법  {WEAPON_COMMAND} 직업 현재마저 [목표]\n"
                     f"예시  {WEAPON_COMMAND} 전사 820 1100\n"
                     "무기에 표시된 수치를 입력하세요. 기본 목표는 1820입니다.\n"
                     f"직업  {', '.join(EQUIPMENT['무기'])}"),
    ARMOR_COMMAND: (f"사용법  {ARMOR_COMMAND} 재질 부위 현재마저 [목표]\n"
                    f"예시  {ARMOR_COMMAND} 중갑 투구 420 550\n"
                    "재질  중갑 · 경갑 · 천옷\n부위  투구 · 상의 · 하의 · 장갑 · 신발\n기본 목표는 910입니다."),
}


def _parse_equipment(command, param):
    if command == RING_COMMAND:
        return "반지", TIERS, parse_goal(param)
    if command == NECKLACE_COMMAND:
        return "목걸이", NECKLACE_TIERS, parse_goal(param, allow_pair=False)
    if command == WEAPON_COMMAND:
        job, *values = param.split()
        tiers = EQUIPMENT["무기"].get(job)
        if tiers is None:
            raise ValueError("목록에 있는 무기 직업을 입력해 주세요.")
        return f"{job} 무기", tiers, parse_goal(" ".join(values), tiers[-1].cap, allow_pair=False)

    material, *parts = param.split(maxsplit=2)
    if material not in ARMOR_MATERIALS:
        raise ValueError("방어구 재질을 중갑, 경갑, 천옷 중에서 골라 주세요.")
    if len(parts) != 2 or parts[0] not in EQUIPMENT[material]:
        raise ValueError("방어구 부위를 투구, 상의, 하의, 장갑, 신발 중에서 골라 주세요.")
    slot, values = parts
    tiers = EQUIPMENT[material][slot]
    return f"{material} {slot}", tiers, parse_goal(values, tiers[-1].cap, allow_pair=False)


def handle_mado_command(chat, command, param, get_db_conn, db_lock):
    usage = USAGE[command]
    if not param:
        chat.reply(usage)
        return
    try:
        label, tiers, goal = _parse_equipment(command, param)
    except ValueError as exc:
        chat.reply(f"{exc}\n\n{usage}")
        return
    if goal.total >= goal.target:
        chat.reply(f"현재 {label} 마저 {goal.total}로 목표 {goal.target}에 도달했습니다. 추가 비용은 0데카입니다.")
        return
    snapshot = load_snapshot(get_db_conn, db_lock)
    if snapshot is None or all(tier.item not in snapshot.prices for tier in tiers):
        chat.reply(f"아직 {label} 거래소 시세가 수집되지 않았습니다. 첫 시세 갱신 후 다시 조회해 주세요.")
        return
    chat.reply(format_recommendation(goal, snapshot, datetime.now(KST), label, tiers))
