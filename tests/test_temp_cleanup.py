# -*- coding: utf-8 -*-
"""작업 파일 정리: 텔레그램 자동 올리기 임시 폴더, 메모리 돌려주기"""
import os
import sys
import time
import unittest
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


class TgupTmpTest(unittest.TestCase):
    def test_sweep_tmp(self):
        from tgup import compat, service
        d = tempfile.mkdtemp()
        orig = compat.DATA_DIR
        compat.DATA_DIR = d
        try:
            os.makedirs(os.path.join(d, "plex_to_tg_tmp", "abc"))
            self.assertEqual(service._sweep_tmp(), 1)
            self.assertFalse(os.path.exists(os.path.join(d, "plex_to_tg_tmp")))
        finally:
            compat.DATA_DIR = orig


class MemtrimTest(unittest.TestCase):
    def test_release_and_loop(self):
        import threading
        from core import memtrim
        self.assertIn(memtrim.release(), (True, False))
        ev = threading.Event()
        t = memtrim.start_loop(ev, every=0.01)
        time.sleep(0.05)
        ev.set()
        t.join(1)
        self.assertFalse(t.is_alive())


if __name__ == "__main__":
    unittest.main()
