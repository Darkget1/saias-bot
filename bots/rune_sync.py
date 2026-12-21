"""채팅 명령으로 지정된 Google Sheets CSV를 SQLite에 반영한다."""
import csv
import io
import json
import logging
import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from http.client import HTTPException
from urllib.request import urlopen

from bots.rune_info import ACCESSORY_JOBS, RUNE_FILTER_VALUES, _message_attr_text, replace_rune_data, split_rune_reply

SHEET_ID = "1rX5lNwbwDwykmcpbSTED8XnsjYBtRuA1e-bWSMmGFmE"
TABS = {"설정": 208803312, "무기": 75287762, "방어구": 2077245683, "엠블럼": 73663759,
        "장신구": 312231021}
CATEGORIES = ("무기", "방어구", "엠블럼", "장신구")
HEADER = ["등급", "계열", "룬 이름", "효과", "사용 여부"]
ACCESSORY_HEADER = ["직업", "구분", "룬 이름", "적용 스킬", "효과", "등급", "추가 체력", "마도 저항", "사용 여부"]
COMMANDS = {"/룬db" + action for action in ("비교", "업데이트", "상태", "복구", "로그")}
SYNC_LOCK = threading.Lock()


def fetch_csv(tab):
    url = f"https://docs.google.com/spreadsheets/d/{SHEET_ID}/export?format=csv&gid={TABS[tab]}"
    try:
        with urlopen(url, timeout=10) as response:
            if response.headers.get_content_type() != "text/csv":
                raise ValueError(f"[{tab}] CSV 접근 불가. 시트의 링크 보기 및 다운로드 권한을 확인하세요.")
            raw = response.read(2_000_001)
        if len(raw) > 2_000_000:
            raise ValueError(f"[{tab}] CSV 용량 초과")
        return list(csv.reader(io.StringIO(raw.decode("utf-8-sig"), newline=""), strict=True))
    except (HTTPException, OSError, UnicodeError, csv.Error) as exc:
        raise ValueError(f"[{tab}] CSV 읽기 실패. 시트 공유 권한과 네트워크를 확인하세요.") from exc


def settings():
    rows = fetch_csv("설정")
    if len(rows) < 4 or [r[0].strip() if len(r) >= 2 else "" for r in rows[1:4]] != ["시즌", "버전", "배포 상태"]:
        raise ValueError("설정 탭의 A2:B4를 확인하세요.")
    values = tuple(r[1].strip() for r in rows[1:4])
    if not all(values) or values[2] not in ("DRAFT", "READY"):
        raise ValueError("시즌, 버전, 배포 상태를 확인하세요.")
    return values


def parse_accessory(fields, where):
    job, kind, name, skill, effect, rarity, hp, resist, _ = fields
    if not all(fields) or any(v.startswith("#") for v in fields):
        raise ValueError(f"{where} 장신구의 빈 값 또는 셀 오류를 확인하세요.")
    if job not in ACCESSORY_JOBS or kind not in ("신규", "원형") or rarity != "전설 ★10":
        raise ValueError(f"{where} 직업, 구분 또는 등급을 확인하세요.")
    if not hp.isdecimal() or not resist.isdecimal():
        raise ValueError(f"{where} 추가 체력과 마도 저항을 정수로 입력하세요.")
    # 같은 이름의 신규/원형은 기본 능력치가 다르므로 별개로 저장한다.
    detail = f"{rarity} · {skill}\n추가 체력 +{hp} · 마도 저항 +{resist}\n{effect}"
    return "전설", job, f"[{kind}] {name}", detail


def read_sheet(preview):
    season, version, state = settings()
    if not preview and state != "READY":
        raise ValueError("편집 중(DRAFT)입니다. 검토 후 설정 탭을 READY로 변경하세요.")
    runes, seen = [], {}
    with ThreadPoolExecutor(max_workers=len(CATEGORIES)) as pool:
        for tab, rows in zip(CATEGORIES, pool.map(fetch_csv, CATEGORIES)):
            header = ACCESSORY_HEADER if tab == "장신구" else HEADER
            if not rows or rows[0][:len(header)] != header:
                raise ValueError(f"[{tab}] 첫 행 제목을 확인하세요.")
            before = len(runes)
            for number, row in enumerate(rows[1:], 2):
                fields = [x.strip() for x in (row + [""] * len(header))[:len(header)]]
                where = f"[{tab}] {number}행"
                enabled = fields[-1].upper()
                if enabled == "FALSE" or not any(fields):
                    continue
                if enabled != "TRUE":
                    raise ValueError(f"{where} 사용 여부 체크박스를 확인하세요.")
                if tab == "장신구":
                    grade, tag, name, effect = parse_accessory(fields, where)
                else:
                    grade, tag, name, effect = fields[:-1]
                    if grade not in RUNE_FILTER_VALUES["grade"] or tag not in RUNE_FILTER_VALUES["tag"]:
                        raise ValueError(f"{where} 등급 또는 계열을 확인하세요.")
                if not name or not effect or effect.startswith(("#REF!", "#N/A", "#VALUE!", "#ERROR!")):
                    raise ValueError(f"{where} 룬 이름 또는 효과를 확인하세요.")
                if name in seen:
                    raise ValueError(f"{where} {name} 중복 ({seen[name]})")
                seen[name] = where
                runes.append(dict(grade=grade, tag=tag, category=tab, name=name,
                                  effect=effect.replace("\r\n", "\n").replace("\r", "\n"), source_row=number))
            if len(runes) == before:
                raise ValueError(f"[{tab}] 활성 룬이 없습니다.")
    if settings() != (season, version, state):
        raise ValueError("읽는 동안 설정이 변경됐습니다. 다시 시도하세요.")
    return {"season": season, "version": version, "runes": runes}, state


def current(cur):
    meta = cur.execute("SELECT value FROM rune_meta WHERE key='active_release'").fetchone()
    release = json.loads(meta[0]) if meta else {"season": "기본 데이터", "version": "JSON"}
    release["runes"] = [dict(row) for row in cur.execute(
        "SELECT grade,category,tag,name,effect,source_row FROM rune_entries ORDER BY rune_id")]
    return release


def label(data):
    return f"{data['season']} · {data['version']} · {len(data['runes'])}개"


def changes(old, new):
    def index(data):
        return {r["name"]: (r["grade"], r["category"], r["tag"], r["effect"]) for r in data["runes"]}
    a, b = index(old), index(new)
    groups = [("추가", b.keys() - a.keys()), ("수정", {k for k in a.keys() & b.keys() if a[k] != b[k]}),
              ("제외", a.keys() - b.keys())]
    lines = []
    for title, names in groups:
        if names:
            sample = ", ".join(sorted(names)[:8]) + (" …" if len(names) > 8 else "")
            lines.append(f"{title} {len(names)}개 · {sample}")
    return "\n".join(lines)


def run(action, actor, get_db_conn, db_lock):
    # 네트워크 대기 중에는 다른 명령의 DB 접근을 막지 않는다.
    if action in ("비교", "업데이트"):
        new, state = read_sheet(action == "비교")
    with db_lock, closing(get_db_conn()) as conn, conn:
        cur = conn.cursor()
        if action in ("업데이트", "복구"):
            cur.execute("BEGIN IMMEDIATE")
        old = current(cur)
        if action == "상태":
            counts = [f"{tab} {sum(r['category'] == tab for r in old['runes'])}개" for tab in CATEGORIES]
            return f"적용 중 · {label(old)}\n" + " / ".join(counts)
        if action == "비교":
            return f"룬 DB 비교 ({state})\n{label(old)} → {label(new)}\n{changes(old, new) or '룬 변경 없음'}"
        cur.execute("""CREATE TABLE IF NOT EXISTS rune_history (
            id INTEGER PRIMARY KEY, created TEXT DEFAULT (datetime('now','+9 hours')),
            actor TEXT NOT NULL, action TEXT NOT NULL, summary TEXT NOT NULL, backup TEXT
        )""")
        if action == "로그":
            rows = cur.execute("SELECT created, actor, action, summary FROM rune_history ORDER BY id DESC LIMIT 10")
            return "\n\n".join(f"{t} · {who} · {what}\n{info}" for t, who, what, info in rows) or "룬 DB 변경 기록이 없습니다."
        if action == "복구":
            last = cur.execute("SELECT backup FROM rune_history ORDER BY id DESC LIMIT 1").fetchone()
            if not last or not last[0]:
                return "복구할 직전 업데이트가 없습니다."
            new = json.loads(last[0])
        diff = changes(old, new)
        if not diff and all(old[k] == new[k] for k in ("season", "version")):
            return f"이미 최신 상태입니다.\n{label(old)}"
        summary = f"{label(old)} → {label(new)}\n{diff or '룬 변경 없음'}"
        replace_rune_data(cur, new["runes"])
        meta = {k: new[k] for k in ("season", "version")}
        cur.execute("INSERT OR REPLACE INTO rune_meta(key,value) VALUES('active_release',?)", (json.dumps(meta),))
        cur.execute("UPDATE rune_history SET backup=NULL WHERE backup IS NOT NULL")
        backup = json.dumps(old, ensure_ascii=False) if action == "업데이트" else None
        cur.execute("INSERT INTO rune_history(actor,action,summary,backup) VALUES(?,?,?,?)",
                    (str(actor), action, summary, backup))
        return f"✅ 룬 DB {action} 완료\n{summary}"


def handle_rune_sync(chat, get_db_conn, db_lock, is_admin):
    raw = getattr(chat.message, "command", None) or _message_attr_text(chat.message)
    cmd = (str(raw).strip().lower().split() or [""])[0]
    if cmd not in COMMANDS:
        return False
    if cmd != "/룬db업데이트" and not is_admin(chat.sender.id):
        chat.reply("관리자만 사용할 수 있습니다.")
        return True
    if not SYNC_LOCK.acquire(blocking=False):
        chat.reply("룬 DB 작업이 진행 중입니다. 잠시 후 다시 시도하세요.")
        return True
    try:
        reply = run(cmd.removeprefix("/룬db"), chat.sender.id, get_db_conn, db_lock)
    except ValueError as exc:
        reply = f"❌ {exc}\n기존 DB를 유지합니다."
    except sqlite3.Error:
        logging.exception("룬 DB 작업 실패")
        reply = "❌ 룬 DB 작업 실패. 서버 로그를 확인하세요."
    finally:
        SYNC_LOCK.release()
    for chunk in split_rune_reply(reply):
        chat.reply(chunk)
    return True
