# -*- coding: utf-8 -*-
# tests/test_server.py — webui server 层单测(沙箱:server.ROOT 与 cwd 均指向临时目录,仓库零污染)
import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import server

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def client(tmp_path, monkeypatch):
    """沙箱 client:config/artifacts/errors 全落临时目录;default_config 复制入沙箱"""
    (tmp_path / "config" / "runs").mkdir(parents=True)
    shutil.copyfile(ROOT / "config" / "default_config.json", tmp_path / "config" / "default_config.json")
    monkeypatch.setattr(server, "ROOT", tmp_path)
    monkeypatch.chdir(tmp_path)
    return TestClient(server.app)


def test_new_run_visible_before_first_envelope(client):
    """重现:起 run 后、首轮对话(信封落库)前,run 列表必须已含该 run_id。
    根因:_scan_run_ids 只扫 artifacts/errors 信封,新 run 仅有 run 级 config → 列表缺失"""
    rid = client.post("/api/runs").json()["run_id"]
    runs = client.get("/api/runs").json()["runs"]
    assert rid in [r["run_id"] for r in runs], "新起 run 未出现在 /api/runs(信封落库前)"