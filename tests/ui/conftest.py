# -*- coding: utf-8 -*-
# tests/ui/conftest.py — webui 视觉校验夹具:沙箱 uvicorn 服务(随机端口) + Playwright chromium 页面
import shutil
import socket
import threading
import time
from pathlib import Path

import pytest
import uvicorn

import server

ROOT = Path(__file__).resolve().parents[2]


def _free_port():
    """取一个本地空闲端口,避免与常驻 8003 端口冲突"""
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


@pytest.fixture
def live_server(tmp_path, monkeypatch):
    """沙箱 server:ROOT 指向临时目录(仅拷入 index.html 与 default_config),后台线程起 uvicorn"""
    (tmp_path / "runs").mkdir(parents=True)
    (tmp_path / "config").mkdir()
    shutil.copyfile(ROOT / "config" / "default_config.json", tmp_path / "config" / "default_config.json")
    (tmp_path / "webui").mkdir()
    shutil.copyfile(ROOT / "webui" / "index.html", tmp_path / "webui" / "index.html")
    monkeypatch.setattr(server, "ROOT", tmp_path)
    monkeypatch.setattr(server, "QUICK_REPLIES_PATH", tmp_path / "workspace" / "quick_replies.json")
    monkeypatch.chdir(tmp_path)
    port = _free_port()
    srv = uvicorn.Server(uvicorn.Config(server.app, host="127.0.0.1", port=port, log_level="error"))
    th = threading.Thread(target=srv.run, daemon=True)
    th.start()
    deadline = time.time() + 10
    while not srv.started:
        if time.time() > deadline:
            raise RuntimeError("uvicorn 启动超时")
        time.sleep(0.02)
    yield f"http://127.0.0.1:{port}"
    srv.should_exit = True
    th.join(timeout=5)


@pytest.fixture(scope="session")
def browser():
    """Playwright chromium(自带浏览器二进制,无需系统 Chrome/驱动/扩展)"""
    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        b = pw.chromium.launch(headless=True)
        yield b
        b.close()


@pytest.fixture
def page(browser):
    """单测页面:1440x900 视口、zh-CN;console/page 错误由用例自行收集"""
    ctx = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN")
    pg = ctx.new_page()
    yield pg
    ctx.close()
