# -*- coding: utf-8 -*-
# tests/ui/test_webui_visual.py — webui 首页视觉校验:加载/三栏布局/关键控件/无报错/截图留档
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SHOT_DIR = ROOT / ".screenshots"  # 截图留档目录(gitignored),目视复核用


def _open(page, live_server):
    """打开首页并收集 console.error / pageerror / 失败请求;返回错误清单"""
    errors = []
    page.on("console", lambda m: errors.append(f"console.error: {m.text}") if m.type == "error" else None)
    page.on("pageerror", lambda e: errors.append(f"pageerror: {e}"))
    page.on("requestfailed", lambda r: errors.append(f"requestfailed: {r.url} {r.failure}"))
    page.goto(live_server + "/", wait_until="networkidle")
    return errors


def _box(page, sel):
    box = page.locator(sel).bounding_box()
    assert box, f"{sel} 不可见"
    return box


def _shot(page, name):
    SHOT_DIR.mkdir(parents=True, exist_ok=True)
    path = SHOT_DIR / name
    page.screenshot(path=str(path))
    return path


def test_home_layout_and_key_elements(page, live_server):
    """首页加载:三栏几何关系、关键控件、占位文案、目录树渲染、零控制台报错"""
    errors = _open(page, live_server)
    assert page.title() == "风控建模 AGENT"

    # 三栏自左至右:对话 / 预览 / 资源,互不重叠且满足 CSS 最小宽度(320/480/160),顶部对齐
    chat, preview, explorer = _box(page, "#chat"), _box(page, "#preview"), _box(page, "#explorer")
    assert chat["x"] + chat["width"] <= preview["x"]
    assert preview["x"] + preview["width"] <= explorer["x"]
    assert chat["width"] >= 320 and preview["width"] >= 480 and explorer["width"] >= 160
    assert chat["y"] == preview["y"] == explorer["y"] == 0

    # 关键控件可见
    for sel in ("#run-select", "#run-new", "#run-rollback", "#run-delete", "#chat-input", "#chat-send",
                "#qr-manage", "#tree-refresh", "#explorer-hide"):
        assert page.locator(sel).is_visible(), f"{sel} 不可见"
    assert page.locator("#preview-tabs button").all_text_contents() == \
        ["文件预览", "确认卡", "任务列表", "详情", "画布", "LLM"]
    assert page.locator("#preview-tabs button.active").inner_text() == "文件预览"

    # 未选 run:输入/发送/回退/删除禁用,消息区与预览区占位文案
    for sel in ("#chat-input", "#chat-send", "#run-rollback", "#run-delete"):
        assert page.locator(sel).is_disabled(), f"{sel} 应禁用"
    assert page.locator("#chat-messages .placeholder").inner_text() == "选择或新建 run 开始对话"
    assert page.locator("#file-preview-body .placeholder").inner_text() == "单击右侧资源管理器中的文件预览"
    assert page.locator("#confirm-cards .placeholder").inner_text() == "暂无确认卡"

    # 目录树异步渲染完成(沙箱根下至少 config / webui 两行)
    page.wait_for_selector("#fs-tree .tree-row")
    assert page.locator("#fs-tree .tree-row").count() >= 2

    shot = _shot(page, "webui_home.png")
    assert shot.exists() and shot.stat().st_size > 0
    assert errors == [], errors


def test_new_run_enables_chat(page, live_server):
    """点击新建:run 生效、对话控件启用、开场白消息渲染,截图留档"""
    errors = _open(page, live_server)
    page.click("#run-new")
    page.wait_for_function("document.querySelector('#run-select').value !== ''")
    rid = page.input_value("#run-select")
    assert re.match(r"^\d{8}_\d{6}$", rid), rid
    page.wait_for_selector("#chat-messages .msg-assistant")
    assert f"新 run 已启动,run_id:{rid}" in page.locator("#chat-messages .msg-assistant").first.inner_text()
    sys_texts = page.locator("#chat-messages .msg-system").all_inner_texts()
    assert any(f"已起新 run:{rid}" in t for t in sys_texts)
    # 文件勾选卡入预览列【确认卡】视图:起 run 自动切页,卡带「待确认」徽标
    page.wait_for_selector('#confirm-cards .confirm-card[data-step="data_peek"]')
    assert page.locator("#preview-tabs button.active").inner_text() == "确认卡"
    card = page.locator('#confirm-cards .confirm-card[data-step="data_peek"]')
    assert card.locator(".cc-badge").inner_text() == "待确认"
    for sel in ("#chat-input", "#chat-send", "#run-rollback", "#run-delete"):
        assert page.locator(sel).is_enabled(), f"{sel} 应启用"

    shot = _shot(page, "webui_new_run.png")
    assert shot.exists() and shot.stat().st_size > 0
    assert errors == [], errors
