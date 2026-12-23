# -*- coding: utf-8 -*-
"""시험이 도는 컴퓨터의 마을 경보 단계(/run/village/stage)에 결과가 흔들리지 않게"""
import os

os.environ["TGUP_VILLAGE_STAGE_FILE"] = os.path.join(os.sep, "nonexistent", "stage")
