"""모비라이프 거래소 최저가를 하루 한 번 봇 DB에 저장한다."""

import json
import logging
import os
import sqlite3
import threading
import time
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from http.client import HTTPException
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


MARKET_URL = "https://open.mabimobi.life/v1/market/prices"
KST = timezone(timedelta(hours=9), "KST")
REFRESH_HOUR = 4
PAGE_SIZE = 100
MAX_PAGES = 2
LOGGER = logging.getLogger(__name__)


class MarketError(Exception):
    pass


@dataclass(frozen=True)
class MarketSnapshot:
    fetched_at: datetime
    prices: dict[str, int | None]


def create_mado_market_table(cur):
    cur.execute("""
        CREATE TABLE IF NOT EXISTS mado_market_snapshot (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            fetched_at TEXT NOT NULL,
            prices_json TEXT NOT NULL
        )
    """)


def load_snapshot(get_db_conn, db_lock):
    with db_lock, closing(get_db_conn()) as conn:
        row = conn.execute("SELECT fetched_at, prices_json FROM mado_market_snapshot WHERE id = 1").fetchone()
    if row is None:
        return None
    return MarketSnapshot(datetime.fromisoformat(row[0]), json.loads(row[1]))


def _request_prices(api_key, keyword, offset):
    params = urlencode({"search": keyword, "limit": PAGE_SIZE, "offset": offset})
    request = Request(f"{MARKET_URL}?{params}", headers={"Authorization": f"Bearer {api_key}"})
    try:
        with urlopen(request, timeout=12) as response:
            payload = response.read(1_000_001)
        if len(payload) > 1_000_000:
            raise MarketError("시세 응답이 허용 크기를 초과했습니다.")
        return json.loads(payload)
    except HTTPError as exc:
        exc.close()
        raise MarketError(f"모비라이프 OpenAPI 응답 HTTP {exc.code}") from None
    except (OSError, HTTPException, ValueError):
        raise MarketError("모비라이프 OpenAPI 응답을 읽지 못했습니다.") from None


def fetch_search_prices(api_key, keyword, item_names):
    prices = dict.fromkeys(item_names)
    offset = 0
    for _ in range(MAX_PAGES):
        payload = _request_prices(api_key, keyword, offset)
        rows = payload.get("data") if isinstance(payload, dict) else None
        page = payload.get("pagination") if isinstance(payload, dict) else None
        if (not isinstance(rows, list) or not isinstance(page, dict)
                or page.get("count") != len(rows) or page.get("offset") != offset
                or type(page.get("limit")) is not int or not 0 < page["limit"] <= PAGE_SIZE
                or len(rows) > page["limit"]):
            raise MarketError("모비라이프 OpenAPI 시세 목록 형식이 올바르지 않습니다.")
        for row in rows:
            if not isinstance(row, dict) or not isinstance(row.get("name"), str):
                raise MarketError("모비라이프 OpenAPI 시세 항목 형식이 올바르지 않습니다.")
            name = row["name"].strip()
            if name not in prices:
                continue
            price, count, sold_out = row.get("min_price"), row.get("total_count"), row.get("is_sold_out")
            if type(price) is not int or type(count) is not int or type(sold_out) is not bool:
                raise MarketError("모비라이프 OpenAPI의 가격 또는 매물 수량 형식이 올바르지 않습니다.")
            if price > 0 and count > 0 and not sold_out and (prices[name] is None or price < prices[name]):
                prices[name] = price
        if len(rows) < page["limit"]:
            return prices
        offset += len(rows)
    raise MarketError(f"모비라이프 OpenAPI 검색 결과가 조회 범위를 초과했습니다 ({keyword}).")


def refresh_if_due(api_key, search_groups, get_db_conn, db_lock, now):
    """필요할 때만 시세를 조회하고 이번 조회가 모두 끝나면 저장한다."""
    now = now.astimezone(KST)
    scheduled = now.replace(hour=REFRESH_HOUR, minute=0, second=0, microsecond=0)
    if now < scheduled:
        scheduled -= timedelta(days=1)
    item_names = set().union(*search_groups.values())
    previous = load_snapshot(get_db_conn, db_lock)
    if previous and previous.fetched_at >= scheduled and previous.prices.keys() == item_names:
        return False

    prices = {}
    for keyword, names in search_groups.items():
        prices.update(fetch_search_prices(api_key, keyword, names))
    if all(price is None for price in prices.values()):
        raise MarketError("조회 대상 전체에서 판매 중인 시세를 확인하지 못했습니다.")

    with db_lock, closing(get_db_conn()) as conn, conn:
        conn.execute("""
            INSERT INTO mado_market_snapshot (id, fetched_at, prices_json) VALUES (1, ?, ?)
            ON CONFLICT(id) DO UPDATE SET fetched_at = excluded.fetched_at, prices_json = excluded.prices_json
            WHERE excluded.fetched_at > mado_market_snapshot.fetched_at
        """, (now.isoformat(), json.dumps(prices, ensure_ascii=False)))
    return True


def start_mado_market_scheduler(search_groups, get_db_conn, db_lock):
    api_key = os.getenv("MOBILIFE_API_KEY", "").strip()
    if not api_key:
        LOGGER.info("마도 저항 장비 시세 갱신을 시작하려면 MOBILIFE_API_KEY가 필요합니다.")
        return

    def run():
        while True:
            try:
                if refresh_if_due(api_key, search_groups, get_db_conn, db_lock, datetime.now(KST)):
                    LOGGER.info("마도 저항 장비 거래소 시세 갱신 완료")
            except (MarketError, sqlite3.Error) as exc:
                LOGGER.warning("마도 저항 장비 시세 갱신 실패 (%s)", exc)
                time.sleep(15 * 60)
            else:
                time.sleep(60)

    threading.Thread(target=run, name="mado-market", daemon=True).start()
