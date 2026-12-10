# -*- coding: utf-8 -*-
"""도커 이미지 설정: rclone 버전 고정(설치 스크립트를 그때그때 받아 실행하지 않음), root가 아닌 사용자로 실행, 비밀이 이미지에 안 들어감"""
import os
import re
import shutil
import subprocess
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _read(name):
    with open(os.path.join(ROOT, name), encoding="utf-8") as f:
        return f.read()


class DockerfileTest(unittest.TestCase):
    def test_rclone_pinned_without_pipe_to_shell(self):
        d = _read("Dockerfile")
        self.assertNotRegex(d, r"\|\s*(ba)?sh\b")
        self.assertRegex(d, r"ARG RCLONE_IMAGE=rclone/rclone:\d+\.\d+\.\d+@sha256:[0-9a-f]{64}\n")
        self.assertIn("COPY --from=rclone ", d)

    def test_runs_through_entrypoint_as_non_root(self):
        d = _read("Dockerfile")
        self.assertIn('ENTRYPOINT ["/app/deploy/docker-entrypoint.sh"]', d)
        self.assertRegex(d, r"PUID=1000 PGID=1000")
        e = _read("deploy/docker-entrypoint.sh")
        self.assertIn("setpriv --reuid=\"$PUID\" --regid=\"$PGID\"", e)
        self.assertIn("--no-new-privs", e)

    @unittest.skipUnless(shutil.which("sh"), "sh 없음")
    def test_entrypoint_syntax(self):
        subprocess.run(["sh", "-n", os.path.join(ROOT, "deploy", "docker-entrypoint.sh")], check=True)

    def test_entrypoint_non_root_passthrough(self):
        """root가 아니면(또는 PUID=0이면) 아무것도 바꾸지 않고 그대로 실행"""
        if not shutil.which("sh") or os.name == "nt" or os.geteuid() == 0:
            self.skipTest("root가 아닌 유닉스에서만")
        out = subprocess.run(["sh", os.path.join(ROOT, "deploy", "docker-entrypoint.sh"), "echo", "ok"],
                             capture_output=True, text=True, check=True).stdout
        self.assertEqual(out.strip(), "ok")

    def test_secrets_not_copied_into_image(self):
        ignore = [ln.strip() for ln in _read(".dockerignore").splitlines()]
        for name in (".env", "data", ".git"):
            self.assertIn(name, ignore)
        self.assertIn("!env.example", ignore)
        self.assertFalse(any(re.fullmatch(r"\*|\*\*", ln) for ln in ignore))


if __name__ == "__main__":
    unittest.main()
