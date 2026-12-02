# -*- coding: utf-8 -*-
"""BOA -> tgup 옮기기 (tools/migrate_from_boa.py): 미리 보기, TGUP_ENABLED가 켜져 있으면 막기, 데이터·.env·계정 복사"""
import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))


class MigrateTest(unittest.TestCase):
    def test_migrate(self):
        from core import config
        import migrate_from_boa as mig
        boa = tempfile.mkdtemp(prefix="boa-")
        me = tempfile.mkdtemp(prefix="tgup-")
        os.makedirs(os.path.join(boa, "data", "tgup", "sessions"))
        os.makedirs(os.path.join(boa, "data", "tgup", "plex_to_tg_tmp", "x"))
        with open(os.path.join(boa, "data", "tgup", "settings.json"), "w") as f:
            f.write('{"plex_to_tg": {"rules": []}}')
        with open(os.path.join(boa, "data", "tgup", "sessions", "tg.session"), "w") as f:
            f.write("S")
        with open(os.path.join(boa, "data", "users.json"), "w") as f:
            f.write("[]")
        with open(os.path.join(boa, ".env"), "w") as f:
            f.write("TGUP_ENABLED=true\nTGUP_API_ID=123\nTGUP_API_HASH=abc\nPLEX_URL=http://plex:32400\nWTM_ENABLED=true\n")
        old = (config.ENV_PATH, os.environ.get("DATA_DIR"))
        config.ENV_PATH = os.path.join(me, ".env")
        with open(config.ENV_PATH, "w") as f:
            f.write("PLEX_URL=http://mine\n")
        os.environ["DATA_DIR"] = os.path.join(me, "data")
        try:
            self.assertEqual(mig.main([boa]), 0)                       # 미리 보기: 아무것도 안 바꿈
            self.assertFalse(os.path.exists(os.path.join(me, "data", "tgup")))
            self.assertEqual(mig.main([boa, "--apply"]), 1)            # BOA에서 아직 켜져 있음
            with open(os.path.join(boa, ".env"), "a") as f:
                f.write("TGUP_ENABLED=false\n")
            self.assertEqual(mig.main([boa, "--apply", "--users"]), 0)
            dst = os.path.join(me, "data", "tgup")
            self.assertTrue(os.path.isfile(os.path.join(dst, "sessions", "tg.session")))
            self.assertFalse(os.path.exists(os.path.join(dst, "plex_to_tg_tmp")))   # 작업 폴더는 안 옮김
            env = config.read_env_file(config.ENV_PATH)
            self.assertEqual((env["TGUP_API_ID"], env["TGUP_API_HASH"], env["PLEX_URL"]), ("123", "abc", "http://mine"))   # 이미 있던 값은 그대로
            self.assertNotIn("WTM_ENABLED", env)
            self.assertTrue(os.path.isfile(os.path.join(me, "data", "users.json")))
            self.assertEqual(mig.main([boa, "--apply"]), 1)            # 이미 옮김 (비어 있지 않음)
        finally:
            config.ENV_PATH = old[0]
            if old[1] is None:
                os.environ.pop("DATA_DIR", None)
            else:
                os.environ["DATA_DIR"] = old[1]
            for k in ("TGUP_API_ID", "TGUP_API_HASH"):
                os.environ.pop(k, None)


if __name__ == "__main__":
    unittest.main()
