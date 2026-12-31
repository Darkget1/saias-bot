import sqlite3
import tempfile
import threading
import unittest
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import Mock, patch

from bots.mado_market import (
    KST, MarketError, MarketSnapshot, create_mado_market_table, fetch_search_prices, load_snapshot, refresh_if_due,
)
from bots.mado_resistance import (
    ARMOR_COMMAND,
    ARMOR_MATERIALS,
    COST_UNIT,
    EQUIPMENT,
    MARKET_SEARCH_GROUPS,
    NECKLACE_COMMAND,
    NECKLACE_TIERS,
    RING_COMMAND,
    TIERS,
    WEAPON_COMMAND,
    cheapest_options,
    format_recommendation,
    handle_mado_command,
    parse_goal,
    plan_appraisals,
)


class RingRouteTests(unittest.TestCase):
    def test_two_rings_can_finish_with_a_lower_tier_at_its_cap(self):
        goal = parse_goal("0+0 1100")
        prices = {tier.item: price for tier, price in zip(TIERS, (200, 500, 2700, 4300))}
        options = cheapest_options(prices)
        route = plan_appraisals(goal, options)
        self.assertEqual([(step.option.tier.name, step.resistance) for step in route], [("혹한", 550), ("서리", 1100)])
        self.assertEqual(sum(step.option.cost for step in route) // COST_UNIT, 4800)

    def test_equipment_catalog_has_four_compatible_tiers_for_each_slot(self):
        self.assertEqual(len(EQUIPMENT["무기"]), 21)
        for category, slots in EQUIPMENT.items():
            if category in ARMOR_MATERIALS:
                self.assertEqual(set(slots), {"투구", "상의", "하의", "장갑", "신발"})
            multiplier = 2 if category == "무기" else 1
            for variants in slots.values():
                self.assertEqual([tier.name for tier in variants], [tier.name for tier in TIERS])
                self.assertEqual([tier.cap for tier in variants], [tier.cap * multiplier for tier in TIERS])
                self.assertTrue(all(tier.item in MARKET_SEARCH_GROUPS[f"{tier.name}의"] for tier in variants))

    def test_necklace_craft_uses_both_missing_mana_stones_at_300_each(self):
        tier = NECKLACE_TIERS[-1]
        stones = {"망집의 마력석", "복종의 마력석"}
        prices = {name: 10 for name, _ in tier.ingredients if name not in stones}
        option, = cheapest_options(prices, tiers=(tier,))
        self.assertEqual(option.cost, 4890 * COST_UNIT)
        self.assertEqual(set(dict(tier.ingredients)) & stones, stones)

    def test_has_floor_and_cap_and_never_charges_for_met_goal(self):
        self.assertEqual(TIERS[3].appraise(542), 550)
        self.assertEqual(TIERS[1].appraise(546), 550)
        self.assertEqual(plan_appraisals(parse_goal("550 500"), []), [])
        self.assertIsNone(plan_appraisals(parse_goal("550"), cheapest_options({TIERS[1].item: 100})))
        self.assertEqual(parse_goal("550 + 420").target, 1820)
        with self.assertRaises(ValueError):
            parse_goal("911+0")

    def test_great_success_can_change_purchase_to_craft_and_mana_fallback_is_optional(self):
        tier = TIERS[3]
        stone = "탐닉의 마력석"
        prices = {name: 10 for name, _ in tier.ingredients if name != stone}
        prices[tier.item] = 3900

        normal = cheapest_options(prices)[-1]
        expected = cheapest_options(prices, expected=True)[-1]
        self.assertEqual((normal.method, expected.method, expected.cost), ("구매", "제작", 39900))
        prices[stone] = 100
        self.assertEqual(cheapest_options(prices)[-1].cost, 2390 * COST_UNIT)

    def test_reply_shows_unit_costs_and_explains_missing_ingredient_for_used_tiers(self):
        hae, hok = NECKLACE_TIERS[-2:]
        prices = {name: 10 for tier in (hae, hok) for name, _ in tier.ingredients}
        prices.pop("한파의 영혼석")
        prices.pop("망집의 마력석")
        prices.update({hae.item: 1900, hok.item: 4000})
        now = datetime(2026, 12, 30, 4, tzinfo=KST)
        reply = format_recommendation(parse_goal("634 750"), MarketSnapshot(now, prices), now,
                                      "목걸이", NECKLACE_TIERS)

        self.assertIn("해연 5회 구매 → 700", reply)
        self.assertIn("해연 5회 제작 → 700", reply)
        self.assertIn("거래소 1,900 · 일반 제작 1,990 · 대성공 기대 1,809.09", reply)
        self.assertIn("거래소 4,000 · 일반 제작 미산출 · 대성공 기대 미산출", reply)
        self.assertIn("재료 시세 미조회 한파의 영혼석", reply)
        self.assertIn("망집의 마력석 · 개당 300데카 가정", reply)
        self.assertNotIn(NECKLACE_TIERS[0].item, reply)


class MarketTests(unittest.TestCase):
    def setUp(self):
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.db_path = Path(root) / "mado.sqlite3"
        self.lock = threading.RLock()
        with closing(self.connect()) as conn, conn:
            create_mado_market_table(conn.cursor())

    def connect(self):
        return sqlite3.connect(self.db_path)

    @patch("bots.mado_market._request_prices")
    def test_price_fetch_uses_exact_name_and_only_active_listings(self, request):
        name = TIERS[0].item
        request.side_effect = [
            {"pagination": {"offset": 0, "limit": 2, "count": 2}, "data": [
                {"name": name + " (다른 품목)", "min_price": 100, "total_count": 1, "is_sold_out": False},
                {"name": name, "min_price": 90, "total_count": 0, "is_sold_out": True},
            ]},
            {"pagination": {"offset": 2, "limit": 2, "count": 1}, "data": [
                {"name": name, "min_price": 250, "total_count": 10, "is_sold_out": False},
            ]},
        ]
        missing = "잔영의 그레이트 소드ZZ"
        self.assertEqual(fetch_search_prices("test-key", "잔영의", {name, missing}), {name: 250, missing: None})
        self.assertEqual([call.args[-1] for call in request.call_args_list], [0, 2])

    @patch("bots.mado_market.fetch_search_prices")
    def test_startup_refreshes_once_and_partial_failure_keeps_complete_snapshot(self, fetch):
        now = datetime(2026, 12, 28, 3, 59, tzinfo=KST)
        args = ("test-key", MARKET_SEARCH_GROUPS, self.connect, self.lock)
        fetch.side_effect = lambda key, keyword, names: dict.fromkeys(names, 250)
        self.assertTrue(refresh_if_due(*args, now))
        before = load_snapshot(self.connect, self.lock)
        self.assertEqual(fetch.call_count, len(MARKET_SEARCH_GROUPS))
        self.assertFalse(refresh_if_due(*args, now))

        fetch.side_effect = [{TIERS[0].item: 500}, MarketError("일시 장애")]
        with self.assertRaises(MarketError):
            refresh_if_due(*args, now + timedelta(minutes=1))
        self.assertEqual(load_snapshot(self.connect, self.lock), before)

        fetch.side_effect = lambda key, keyword, names: dict.fromkeys(names, 500)
        self.assertTrue(refresh_if_due(*args, now + timedelta(minutes=16)))
        self.assertFalse(refresh_if_due(*args, now + timedelta(hours=8)))
        self.assertEqual(set(load_snapshot(self.connect, self.lock).prices.values()), {500})

        chat = Mock()
        for command, param, title, route in (
            (RING_COMMAND, "542 550", "반지", "서리 1회 구매 → 550"),
            (NECKLACE_COMMAND, "542 550", "목걸이", "서리 1회 구매 → 550"),
            (WEAPON_COMMAND, "전사 1090 1100", "전사 무기", "서리 1회 구매 → 1100"),
            (ARMOR_COMMAND, "중갑 투구 542 550", "중갑 투구", "서리 1회 구매 → 550"),
        ):
            with self.subTest(command=command):
                handle_mado_command(chat, command, param, self.connect, self.lock)
                reply = chat.reply.call_args.args[0]
                self.assertIn(f"{title} 마저", reply)
                self.assertIn(route, reply)
                self.assertIn("대성공 기대 제작·구매", reply)
                self.assertIn("[개당 비용 근거 · 데카]", reply)
                self.assertNotIn("고정 순서", reply)


if __name__ == "__main__":
    unittest.main()
