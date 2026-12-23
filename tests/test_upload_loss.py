# -*- coding: utf-8 -*-
"""올라가지 않았는데 올린 것으로 치거나 원본·녹화를 잃던 것들 (2.5.8)"""
import asyncio
import os
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
TMP = tempfile.mkdtemp(prefix="loss-test-")
os.environ.setdefault("TGUP_ENV_FILE", os.path.join(TMP, ".env"))
os.environ.setdefault("DATA_DIR", os.path.join(TMP, "data"))

try:
    import aiohttp  # noqa: F401
    HAVE_AIOHTTP = True
except ImportError:
    HAVE_AIOHTTP = False

SHOW = "라디오스타/라디오스타.E990.261118.1080p-ST.mp4"


class Acc:
    def __init__(self, client=None):
        self.client = client

    async def authorized_client(self):
        return self.client

    async def peer(self, ch):
        return ch


@unittest.skipUnless(HAVE_AIOHTTP, "aiohttp 없음")
class LossTest(unittest.TestCase):
    def setUp(self):
        from tgup import compat, plex_to_tg as m, tgaccount
        from tgup.p2t import common
        self.m, self.common, self.tga = m, common, tgaccount
        p = mock.patch.object(compat, "DATA_DIR", tempfile.mkdtemp(prefix="loss-data-"))
        p.start()
        self.addCleanup(p.stop)
        for cache in (tgaccount._INDEX, tgaccount._NAME_CACHE, tgaccount._EP_CACHE, tgaccount._MOVIE_CACHE):
            cache.clear()
        self.folder = tempfile.mkdtemp(prefix="loss-src-")

    def rule(self, **k):
        return {"id": "r1", "enabled": True, "kind": "folder", "media": "video", "folder": self.folder, "tg": "A", "channel": "-1",
                "channel_title": "c", "wait_subs": False, "burn_subs": False, "height": 720, **k}

    def settings(self, *rules):
        st = self.common.clean_settings({"rules": list(rules)})
        p = mock.patch.object(self.common, "load_settings", lambda: st)
        p.start()
        self.addCleanup(p.stop)
        return st

    def mirror(self, client=None):
        mir = self.m.Mirror(None, None, lambda tg: Acc(client), None)
        mir._route = lambda tg: "direct"
        return mir

    def index(self, items):
        import time
        self.tga._INDEX[1] = {"last": 99, "at": time.time(), "items": items}

    def cut_state(self, **rs):
        self.m.save_state({"retry_v": 1, "history": [], "rules": {"r1": {
            "done": [], "fails": {SHOW: 99}, "baseline": 1, "known": [], "sigs": [], "sending": {SHOW: [5]},
            "sending_parts": {SHOW: {"n": 2, "done": 1, "vids": [5], "cur": []}},
            "skipped": {SHOW: {"title": "라디오스타 E990", "at": 1, "note": "건너뜀: 중복 - 같은 파일 이름이 이미 채널에 있음", "sig": "x|1"}}, **rs}}})

    # ----- 1) 나눠 올리다 멈춘 것 -----
    def test_resume_is_not_a_duplicate_of_its_own_first_part(self):
        self.settings(self.rule())
        self.index({"5": ["라디오스타 E990", "라디오스타.E990.261118.1080p-ST_0000.mp4"]})
        mir = self.mirror()
        fields = {"show": "라디오스타", "season": "", "episode": 990, "name": "라디오스타 E990", "title": "라디오스타"}
        dup = lambda: asyncio.run(mir._duplicate(self.rule(), fields, os.path.basename(SHOW)))  # noqa: E731
        self.assertIn("이미 채널에 있음", dup())      # 처음 올리는 것이면 중복
        mir._resume = {"n": 2, "done": 1}
        self.assertEqual(dup(), "")                  # 이어 올리는 것이면 아님
        self.assertEqual(mir._cur_ep, self.m.episode_key(fields))   # 회차는 그대로 기억

    def test_cut_items_are_queued_again_only_with_source(self):
        st = self.settings(self.rule())
        self.cut_state()
        mir = self.mirror()
        asyncio.run(mir.check_all(st))
        self.assertEqual(mir.queue, [])               # 원본이 없으면 그대로
        os.makedirs(os.path.join(self.folder, os.path.dirname(SHOW)))
        with open(os.path.join(self.folder, SHOW), "w") as f:
            f.write("x")
        asyncio.run(mir.check_all(st))
        self.assertEqual([(j["key"], j["sig"]) for j in mir.queue], [(SHOW, "x|1")])
        self.assertEqual(mir._resumable(st["rules"][0], SHOW)["done"], 1)   # 2번째 조각부터
        asyncio.run(mir.check_all(st))
        self.assertEqual(len(mir.queue), 1)

    def test_other_skips_stay_skipped(self):
        st = self.settings(self.rule())
        self.cut_state(skipped={SHOW: {"title": "t", "at": 1, "note": "건너뜀: 직접 취소"}})
        os.makedirs(os.path.join(self.folder, os.path.dirname(SHOW)))
        with open(os.path.join(self.folder, SHOW), "w") as f:
            f.write("x")
        mir = self.mirror()
        asyncio.run(mir.check_all(st))
        self.assertEqual(mir.queue, [])

    def test_deleted_partial_leaves_the_channel_index(self):
        class C:
            async def delete_messages(self, peer, ids):
                pass
        self.settings(self.rule())
        self.index({"5": ["t", "a_0000.mp4"], "6": ["t", "b.mp4"]})
        self.assertTrue(self.tga.channel_file("A", -1, "a.mp4"))
        self.m.save_state({"retry_v": 1, "history": [], "rules": {"r1": {"done": [], "fails": {}, "sending": {"a.mp4": [5]}}}})
        asyncio.run(self.mirror(C())._drop_partial(self.rule(), "a.mp4"))
        self.assertEqual(self.tga.channel_file("A", -1, "a.mp4"), "")
        self.assertTrue(self.tga.channel_file("A", -1, "b.mp4"))

    # ----- 2) 원격 mp4 -----
    def test_remote_mp4_is_not_encoded_onto_itself(self):
        from tgup import compat, folder_watch as fw
        rule = self.rule(folder="g:a")
        self.settings(rule)
        mir, seen = self.mirror(), {}
        info = {"streams": [{"codec_type": "video", "codec_name": "hevc", "height": 1080, "index": 0}], "format": {"duration": "9"}}

        def ret(v):
            async def f(*a, **k):
                return v
            return f

        async def enc(on_mount, local, make, out, *a):
            seen.update(local=local, out=out)
            raise RuntimeError("그만")
        mir._encode_burn_mount, mir._duplicate = enc, ret("")
        with mock.patch.multiple(fw, fetch=ret(None), remote_subs=ret([]), probe=ret(info), remote_size=ret(1), fetch_head=ret(True)), \
                mock.patch.object(compat, "ffmpeg_path", lambda: "ffmpeg"), self.assertRaisesRegex(RuntimeError, "그만"):
            asyncio.run(mir.upload_file({**rule, "section_title": "s"}, "x.mp4", 2))
        self.assertNotEqual(seen["local"], seen["out"])

    # ----- 3) 인코더 -----
    def test_one_bad_file_does_not_turn_off_hardware_encoder(self):
        from tgup import folder_watch as fw
        self.settings(self.rule())
        mir = self.mirror()
        mir._job = {}

        async def pick(*a):
            return {"name": "qsv"}

        async def bad(*a, **k):
            raise RuntimeError("깨진 원본")
        mir._encode = bad
        with mock.patch.object(fw, "pick_encoder", pick), mock.patch.dict(fw._HW_OK, {"qsv": True}, clear=True):
            with self.assertRaises(RuntimeError):
                asyncio.run(mir._encode_plan("in", lambda e: fw.Plan([], [], (), e["name"]), "out", 1, "t", TMP))
            self.assertNotEqual(fw._HW_OK.get("qsv"), False)   # 다음에 hw_works가 다시 확인

    # ----- 4) 녹화·직접 고른 표시 -----
    def test_skipped_recording_is_kept_and_uploaded_one_removed(self):
        self.settings(self.rule())
        mir = self.mirror()
        rec = os.path.join(self.folder, "n.ts")
        for note, left in (("건너뜀: 제외 - 제외 정규식 'S101'에 맞음", True), ("올림", False)):
            with open(rec, "w") as f:
                f.write("x")

            async def up(*a, **k):
                return note
            mir.upload_file = up
            asyncio.run(mir.upload_tv(self.rule(media="tv"), "n.ts", 2))
            self.assertEqual(os.path.exists(rec), left, note)

    def test_retry_and_restart_keep_job_marks(self):
        st = self.settings(self.rule())
        mir = self.mirror()

        async def bad(*a, **k):
            raise RuntimeError("일시 오류")
        mir.upload = bad
        marks = {"sig": "k.mp4|5", "manual": True}
        mir.queue = [{"rule": "r1", "key": "k.mp4", "title": "k", **marks}]
        mir._queue_changed()
        self.assertEqual(self.common.job_keep(self.m.load_queue()[0]), marks)   # 서버를 다시 켜도
        asyncio.run(mir.run_queue(st))
        s = self.m.load_state()
        s["rules"]["r1"]["retry"]["k.mp4"]["at"], s["rules"]["r1"]["baseline"] = 0, 1
        self.m.save_state(s)
        asyncio.run(mir.check_all(st))
        self.assertEqual(self.common.job_keep(mir.queue[0]), marks)             # 다시 시도에서도

    # ----- 5) 임시 채널 -----
    def relay(self, forwarded, msg_id=7):
        class C:
            async def forward_messages(self, *a, **k):
                return forwarded
        self.settings(self.rule())
        mir = self.mirror(C())
        lane = self.m.Lane("A")
        lane.relay, lane.rule, lane.current_job = {"to": "-1", "via": "-2"}, self.rule(), {"rule": "r1", "key": "k"}
        mir._main = lane
        dropped = []

        async def pieces(client, peer, *args):
            args[-1].append(msg_id)
            if msg_id:
                lane.relay_ids.append(msg_id)
            return 0

        async def drop(client, peer, ids):
            dropped.extend(ids)
        mir._send_pieces_now, mir._relay_drop = pieces, drop
        msgs = []
        asyncio.run(mir._relay_pieces(lane, "A", C(), "-2", (msgs,)))
        return msgs

    def test_relay_must_really_move(self):
        self.assertEqual(self.relay([mock.Mock(id=50)]), [50])
        with self.assertRaisesRegex(RuntimeError, "옮기지 못한"):
            self.relay([None])
        with self.assertRaisesRegex(RuntimeError, "번호를 알 수 없어"):
            self.relay([], msg_id=None)


if __name__ == "__main__":
    unittest.main()
