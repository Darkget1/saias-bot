import sqlite3
import tempfile
import threading
import unittest
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import Mock, patch

from bots.mado_market import KST, MarketError, create_mado_market_table, fetch_item_price, load_snapshot, refresh_if_due
from bots.mado_resistance import (
    COST_UNIT,
    MANA_STONE,
    RING_MARKET_ITEMS,
    TIERS,
    cheapest_options,
    handle_mado_ring_command,
    parse_goal,
    plan_appraisals,
)


class RingRouteTests(unittest.TestCase):
    def test_two_rings_can_finish_with_a_lower_tier_at_its_cap(self):
        goal = parse_goal("0+0 1100")
        prices = {tier.item: price for tier, price in zip(TIERS, (200, 500, 2700, 4300))}
        options = cheapest_options(prices)
        route = plan_appraisals(goal, options)
        fixed = plan_appraisals(goal, options, fixed=True)

        self.assertEqual([(step.option.tier.name, step.resistance) for step in route], [("혹한", 550), ("서리", 1100)])
        self.assertEqual(sum(step.option.cost for step in route) // COST_UNIT, 4800)
        self.assertEqual(sum(step.option.cost for step in fixed) // COST_UNIT, 6700)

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
        prices = {name: 10 for name, _ in tier.ingredients if name != MANA_STONE}
        prices[tier.item] = 3900

        normal = cheapest_options(prices)[-1]
        expected = cheapest_options(prices, expected=True)[-1]
        self.assertEqual((normal.method, expected.method, expected.cost), ("구매", "제작", 39900))
        prices[MANA_STONE] = 100
        self.assertEqual(cheapest_options(prices)[-1].cost, 2390 * COST_UNIT)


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
        self.assertEqual(fetch_item_price("test-key", name), 250)
        self.assertEqual([call.args[-1] for call in request.call_args_list], [0, 2])

    @patch("bots.mado_market.fetch_item_price", return_value=250)
    def test_startup_refreshes_once_and_partial_failure_keeps_complete_snapshot(self, fetch):
        now = datetime(2026, 12, 28, 3, 59, tzinfo=KST)
        args = ("test-key", RING_MARKET_ITEMS, self.connect, self.lock)
        self.assertTrue(refresh_if_due(*args, now))
        before = load_snapshot(self.connect, self.lock)
        self.assertEqual(fetch.call_count, len(RING_MARKET_ITEMS))
        self.assertFalse(refresh_if_due(*args, now))

        fetch.side_effect = [500, MarketError("일시 장애")]
        with self.assertRaises(MarketError):
            refresh_if_due(*args, now + timedelta(minutes=1))
        self.assertEqual(load_snapshot(self.connect, self.lock), before)

        fetch.side_effect = None
        fetch.return_value = 500
        self.assertTrue(refresh_if_due(*args, now + timedelta(minutes=16)))
        self.assertFalse(refresh_if_due(*args, now + timedelta(hours=8)))
        self.assertEqual(set(load_snapshot(self.connect, self.lock).prices.values()), {500})

        chat = Mock()
        handle_mado_ring_command(chat, "542 550", self.connect, self.lock)
        reply = chat.reply.call_args.args[0]
        self.assertIn("서리 1회 구매 → 550", reply)
        self.assertIn("대성공 기대 제작·구매", reply)


if __name__ == "__main__":
    unittest.main()
