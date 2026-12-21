import csv
import io
import sqlite3
import threading
import unittest
from contextlib import closing
from email.message import Message
from unittest.mock import Mock, patch

from bots import rune_info, rune_sync as sync


class RuneSyncTests(unittest.TestCase):
    def setUp(self):
        self.uri = "file:rune_sync_test?mode=memory&cache=shared"
        self.db = self.connect()
        self.addCleanup(self.db.close)
        cur = self.db.cursor()
        rune_info.create_rune_tables(cur)
        rune_info.seed_rune_data(cur)
        self.db.commit()
        self.old = sync.current(cur)
        self.lock = threading.Lock()
        self.tabs = {tab: [sync.HEADER.copy()] for tab in sync.CATEGORIES}
        self.tabs["설정"] = [[], ["시즌", "시즌 5"], ["버전", "1.1"], ["배포 상태", "READY"]]
        for r in self.old["runes"]:
            self.tabs[r["category"]].append([r["grade"], r["tag"], r["name"], r["effect"], "TRUE"])
        self.tabs["장신구"] = [
            sync.ACCESSORY_HEADER.copy(),
            ["전사", "신규", "맹위", "연속 베기", "연속 베기 강화", "전설 ★10", "1307", "300", "TRUE"],
            ["전사", "원형", "맹위", "연속 베기", "연속 베기 강화", "전설 ★10", "1559", "390", "TRUE"],
            ["대검전사", "신규", "대지 파괴자", "가르기", "가르기 강화", "전설 ★10", "1307", "300", "TRUE"],
        ]
        mock = patch.object(sync, "urlopen", side_effect=self.response)
        self.fetch = mock.start()
        self.addCleanup(mock.stop)

    def connect(self):
        conn = sqlite3.connect(self.uri, uri=True)
        conn.row_factory = sqlite3.Row
        return conn

    def response(self, url, timeout):
        tab = next(k for k, gid in sync.TABS.items() if url.endswith(f"gid={gid}"))
        content = io.StringIO(newline="")
        csv.writer(content).writerows(self.tabs[tab])
        response = io.BytesIO(content.getvalue().encode("utf-8-sig"))
        response.headers = Message()
        response.headers["Content-Type"] = "text/csv; charset=utf-8"
        return response

    def command(self, action, admin=True):
        chat = Mock()
        chat.message.command = "/룬DB" + action
        chat.sender.id = 123
        self.assertTrue(sync.handle_rune_sync(chat, self.connect, self.lock, lambda uid: admin))
        return chat.reply.call_args.args[0]

    def test_permissions_and_lock(self):
        for action in ("비교", "상태", "복구", "로그"):
            with self.subTest(action=action):
                self.assertIn("관리자", self.command(action, False))
        with sync.SYNC_LOCK:
            self.assertIn("진행 중", self.command("업데이트", False))
        self.fetch.assert_not_called()

    def test_regular_user_can_apply_only_ready_sheet(self):
        self.tabs["무기"][1][3] = "일반 유저 반영 테스트"
        self.tabs["설정"][3][1] = "DRAFT"
        self.assertIn("DRAFT", self.command("업데이트", False))
        self.assertEqual(sync.current(self.db.cursor()), self.old)
        self.tabs["설정"][3][1] = "READY"
        self.assertIn("업데이트 완료", self.command("업데이트", False))
        self.assertIn("일반 유저 반영 테스트", rune_info.search_rune_info(
            self.db.cursor(), self.tabs["무기"][1][2]))
        self.assertIn("123", self.command("로그"))
        self.assertIn("관리자", self.command("복구", False))
        self.assertIn("복구 완료", self.command("복구"))

    def test_lifecycle(self):
        self.assertIn("업데이트 완료", self.command("업데이트"))
        self.old = sync.current(self.db.cursor())
        self.assertIn("룬 변경 없음", self.command("비교"))
        removed = self.tabs["무기"][1]
        removed[-1] = "FALSE"
        self.tabs["방어구"][1][3] = "변경된 효과"
        self.tabs["무기"].append(["신화", "빛", "테스트룬", "줄1,\n줄2", "TRUE"])
        self.tabs["설정"][3][1] = "DRAFT"
        self.assertIn("DRAFT", self.command("업데이트"))
        self.assertIn("제외 1개", self.command("비교"))
        self.assertEqual(sync.current(self.db.cursor()), self.old)
        self.tabs["설정"][3][1] = "READY"
        self.assertIn("수정 1개", self.command("업데이트"))
        self.assertIn("이미 최신", self.command("업데이트"))
        with closing(self.connect()) as conn:
            cur = conn.cursor()
            rune_info.seed_rune_data(cur)
            self.assertIn("줄2", rune_info.search_rune_info(cur, "테스트룬"))
            self.assertFalse(cur.execute("SELECT 1 FROM rune_entries WHERE name=?", (removed[2],)).fetchone())
        self.assertIn("시즌 5", self.command("상태"))
        self.assertIn("123", self.command("로그"))
        self.assertIn("복구 완료", self.command("복구"))
        self.assertEqual(sync.current(self.db.cursor()), self.old)
        self.assertIn("없습니다", self.command("복구"))

    def test_accessory_search_and_rollback(self):
        self.assertIn("업데이트 완료", self.command("업데이트"))
        self.assertIn("장신구 3개", self.command("상태"))
        cur = self.db.cursor()
        result = rune_info.search_rune_info(cur, "악세 전사")
        self.assertIn("검색 결과: 2건", result)
        self.assertIn("[원형] 맹위", result)
        self.assertIn("마도 저항 +390", result)
        self.assertNotIn("대검전사", result)
        result = rune_info.search_rune_info(cur, "장신구 연속베기 신규")
        self.assertIn("[신규] 맹위", result)
        self.assertNotIn("[원형]", result)
        chat = Mock()
        chat.message.command = "/룬전체"
        chat.message.param = "악세 전사 신규"
        self.assertTrue(rune_info.handle_rune_commands(chat, self.connect, self.lock))
        self.assertIn("검색 결과: 1건", chat.reply.call_args.args[0])
        self.assertIn("[신규] 맹위", chat.reply.call_args.args[0])
        self.assertIn("복구 완료", self.command("복구"))
        self.assertEqual(sync.current(cur), self.old)

    def test_invalid_accessory_blocks_update(self):
        row = self.tabs["장신구"][1]
        for col, invalid in enumerate(["오타", "기타", "", "#REF!", "", "전설", "-1", "1.5", ""]):
            original = row[col]
            row[col] = invalid
            self.assertIn("[장신구] 2행", self.command("업데이트"))
            row[col] = original
        self.assertEqual(sync.current(self.db.cursor()), self.old)
        row[-1] = "FALSE"
        self.assertIn("업데이트 완료", self.command("업데이트"))
        self.assertIn("장신구 2개", self.command("상태"))

    def test_errors_leave_db_intact(self):
        self.fetch.side_effect = TimeoutError()
        self.assertIn("읽기 실패", self.command("업데이트"))
        self.fetch.side_effect = self.response
        self.tabs["방어구"][1][2] = self.tabs["무기"][1][2]
        self.assertIn("중복", self.command("업데이트"))
        self.tabs["방어구"][1][2] = ""
        self.assertIn("2행", self.command("업데이트"))
        self.tabs["방어구"] = [sync.HEADER]
        self.assertIn("활성 룬", self.command("업데이트"))
        self.assertEqual(sync.current(self.db.cursor()), self.old)

    def test_failed_insert_rolls_back_delete(self):
        self.db.execute("""CREATE TRIGGER fail BEFORE INSERT ON rune_entries
                           BEGIN SELECT RAISE(ABORT, 'fail'); END""")
        with self.assertLogs(level="ERROR"):
            self.assertIn("실패", self.command("업데이트"))
        self.assertEqual(sync.current(self.db.cursor()), self.old)

    def test_changed_settings(self):
        with patch.object(sync, "settings", side_effect=[("5", "1", "READY"), ("5", "2", "READY")]):
            self.assertIn("변경", self.command("업데이트"))
        self.assertEqual(sync.current(self.db.cursor()), self.old)
