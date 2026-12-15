# -*- coding: utf-8 -*-
"""账号体系：扁平目录、旧布局迁移、合并式账户选择页、启动器行为。

覆盖硬要求：

* 数据根目录下**直接**是若干账号目录，没有 ``instances/`` 中间层，
  也没有共享指针文件；默认标记存各账号 ``instance.json``；
* 默认账号也能整体删除，任何账号都能从账户页删除；
* 独立登录页（account_picker / login_page）不再存在；自动登录按账户存 meta；
* 账户选择 / 创建页与主页、设置页同属主窗口页面栈；
* 启动器：已有账号运行 → 唤醒它；否则启动默认账号；``--quit`` 不反向拉起。
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from rewards_assistant.runtime import bootstrap; from rewards_assistant.core import config, instances

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def _isolated_home(tmp_path, monkeypatch):
    monkeypatch.setenv("MS_REWARDS_HOME", str(tmp_path / "data"))
    monkeypatch.setenv(config.ENV_INSTANCE, "default")
    monkeypatch.delenv("MS_REWARDS_LOGIN_GATE", raising=False)
    config.clear_path_cache()
    config._preferred_default_for.cache_clear()
    yield
    config._preferred_default_for.cache_clear()


def _src(rel: str) -> str:
    return (ROOT / rel).read_text("utf-8")


# ---------------------------------------------------------------- 目录布局

def test_root_contains_only_account_directories():
    root = config.base_data_dir()
    for ident in ("default", "acct-2", "work"):
        assert config.instance_home(ident) == root / ident
    assert config.data_dir() == root / "default"
    assert config.db_path().parent == config.data_dir()
    names = {p.name for p in root.iterdir()}
    assert names == {"default", "acct-2", "work"}, names
    assert all(p.is_dir() for p in root.iterdir())
    assert not (root / "instances").exists()
    assert not (root / "default_instance.json").exists()


def test_account_names_are_independent_metadata():
    instances.ensure_current_meta()
    a = instances.create_instance("小毛桃", "zh")
    b = instances.create_instance("work", "zh")
    assert a["id"] != b["id"]
    assert config.instance_label(a["id"]) == "小毛桃"
    assert config.instance_label(b["id"]) == "work"
    assert config.instance_label("default") == "默认环境"
    assert b["id"] == "work" and config.instance_home("work").is_dir()
    assert a["id"] == "acct-2"


def test_no_account_is_privileged_in_list():
    instances.ensure_current_meta()
    instances.create_instance("工作账号", "zh")
    root = config.base_data_dir()
    entries = {e["id"]: e for e in instances.list_instances()}
    for entry in entries.values():
        assert entry["home"].parent == root
    assert entries["default"]["is_builtin_default"] is True
    assert entries["default"]["can_delete"] is True


# ---------------------------------------------------------------- 旧布局迁移

def test_migrate_layout_moves_old_root_files_into_default(tmp_path):
    root = tmp_path / "data"
    root.mkdir(parents=True)
    (root / "rewards.db").write_bytes(b"OLD-DB")
    (root / "debug.log").write_text("old log\n", encoding="utf-8")
    (root / "browser_profile").mkdir()
    (root / "browser_profile" / "Preferences").write_text("{}", "utf-8")
    (root / "instances").mkdir()
    (root / "instances" / "acct-2").mkdir()
    (root / "instances" / "acct-2" / "instance.json").write_text(
        json.dumps({"id": "acct-2", "label": "工作账号"}), "utf-8")
    assert bootstrap.migrate_layout() == "migrated"
    target = root / "default"
    assert (target / "rewards.db").read_bytes() == b"OLD-DB"
    assert (target / "debug.log").read_text("utf-8") == "old log\n"
    assert (target / "browser_profile" / "Preferences").is_file()
    assert (target / "instance.json").is_file()
    assert (root / "acct-2" / "instance.json").is_file()
    assert not (root / "rewards.db").exists()
    assert not (root / "instances").exists()
    assert bootstrap.migrate_layout() == "already"


def test_migrate_old_layout_lifts_instances_one_level(tmp_path):
    root = tmp_path / "data"
    root.mkdir(parents=True)
    for ident, label in (("default", "默认环境"), ("acct-2", "工作账号")):
        d = root / "instances" / ident
        d.mkdir(parents=True)
        (d / "instance.json").write_text(
            json.dumps({"id": ident, "label": label,
                        "auto_login": ident == "acct-2"}), "utf-8")
        (d / "rewards.db").write_bytes(ident.encode())
    (root / "default_instance.json").write_text(
        json.dumps({"id": "acct-2"}), "utf-8")
    assert bootstrap.migrate_layout() == "migrated"
    assert (root / "default" / "rewards.db").read_bytes() == b"default"
    assert (root / "acct-2" / "rewards.db").read_bytes() == b"acct-2"
    assert not (root / "instances").exists()
    assert not (root / "default_instance.json").exists()
    meta = json.loads((root / "acct-2" / "instance.json").read_text("utf-8"))
    # 旧版勾过自动登录的账号，升级后标记要原样保留、直接生效
    assert meta["is_default"] is True and meta["auto_login"] is True
    assert bootstrap.read_accounts()[0]["id"] == "acct-2"
    assert bootstrap.read_accounts()[0]["auto_login"] is True


def test_migrate_layout_is_noop_on_fresh_or_empty_root(tmp_path):
    assert bootstrap.migrate_layout() == "none"
    root = tmp_path / "data"
    (root / "instances").mkdir(parents=True)
    assert bootstrap.migrate_layout() == "none"
    assert not (root / "default" / "instance.json").exists()


def test_concurrent_account_dir_without_meta_is_never_moved(tmp_path, monkeypatch):
    root = tmp_path / "data"
    root.mkdir(parents=True)
    (root / "acct-2").mkdir()
    (root / "acct-2" / "cache").mkdir()
    assert bootstrap.migrate_layout() == "none"
    assert (root / "acct-2" / "cache").is_dir()
    assert not (root / "default").exists()
    assert not (root / "default" / "acct-2").exists()


def test_entry_runs_migration_before_any_instance_home(monkeypatch):
    src = _src("rewards_assistant/__main__.py")
    i_migrate = src.index("    bootstrap.migrate_layout()")
    i_config = src.index("    from rewards_assistant.core.config import instance_home")
    i_home = src.index("cache = instance_home()")
    assert i_migrate < i_config < i_home


def test_legacy_default_items_are_whitelisted():
    from rewards_assistant.runtime.bootstrap import _is_legacy_default_item
    for name in ("rewards.db", "debug.log", "settings.json",
                 "session_cookies.bin", "browser_profile", "cache",
                 "automation_edge_profile_123_456_abcd"):
        p = config.base_data_dir() / name
        assert _is_legacy_default_item(p), name
    for name in ("acct-2", "work", "default"):
        assert not _is_legacy_default_item(config.base_data_dir() / name), name


# ---------------------------------------------------------------- 启动器

def test_plan_starts_default_account_when_nothing_is_running():
    instances.ensure_current_meta()
    instances.create_instance("工作账号", "zh")
    plan = bootstrap.plan(None, running=False)
    assert plan["mode"] == "launcher"
    assert plan["spawn"] == ["default"]


def test_plan_wakes_the_running_account(monkeypatch):
    instances.ensure_current_meta()
    made = instances.create_instance("工作账号", "zh")
    instances.mark_running(str(made["id"]), pid=os.getpid())
    assert bootstrap.running_account_id() == made["id"]
    plan = bootstrap.plan(None, running=True)
    assert plan["spawn"] == [made["id"]]


def test_plan_respects_explicit_instance():
    assert bootstrap.plan("acct-2") == {
        "mode": "instance", "id": "acct-2", "spawn": []}


def test_launcher_quit_never_spawns_accounts(monkeypatch):
    from rewards_assistant import __main__ as entry
    calls = []
    monkeypatch.setattr(bootstrap, "spawn", lambda i: calls.append(i) or True)
    assert entry.main(["prog", "--quit"]) == 0
    assert calls == []


def test_spawn_only_carries_instance_flag(monkeypatch):
    calls = []
    monkeypatch.setattr(bootstrap.subprocess, "Popen",
                        lambda cmd, **kw: calls.append(cmd) or object())
    assert bootstrap.spawn("acct-2") is True
    cmd = calls[0]
    assert cmd[-2:] == ["--instance", "acct-2"]
    assert not any(x in cmd for x in ("--picker", "--auto-login",
                                      "--show-login"))
    # 自动登录账号：同一个启动器进程额外带 --enter，直接进主页
    assert bootstrap.spawn("acct-2", enter=True) is True
    assert calls[1][-3:] == ["--instance", "acct-2", "--enter"]


def test_manual_instance_ignores_legacy_gate_flags(monkeypatch):
    from rewards_assistant import __main__ as entry
    import rewards_assistant.runtime.app as app_mod
    seen = {}
    monkeypatch.setattr(app_mod, "main", lambda argv: seen.update(
        env=os.environ.get(config.ENV_INSTANCE)) or 0)
    assert entry.main(["prog", "--instance", "acct-2", "--auto-login"]) == 0
    assert seen["env"] == "acct-2"
    assert "MS_REWARDS_LOGIN_GATE" not in os.environ


def test_auto_login_is_a_per_account_mark_not_a_login_gate():
    """自动登录按账号存 meta；不复活旧的独立登录页 / 登录门进程。"""
    inst = _src("rewards_assistant/core/instances.py")
    for token in ("def auto_login_enabled(", "def set_auto_login(",
                  "def auto_login_ids(", '"auto_login": bool('):
        assert token in inst, token
    boot = _src("rewards_assistant/runtime/bootstrap.py")
    assert 'obj.pop("auto_login", None)' not in boot, "旧字段不再被清掉"
    assert '"auto_login": bool(obj.get' in boot
    assert _src("rewards_assistant/__main__.py").count("outcome.get(\"enter\"") == 1
    assert "auto_login_sw" in _src("rewards_assistant/ui/account_page.py")
    assert "auto_login_sw" in _src("rewards_assistant/ui/main_window.py")
    assert "AccountPickerDialog" not in _src("rewards_assistant/runtime/app.py")
    assert not (ROOT / "rewards_assistant/ui/account_picker.py").exists()
    assert not (ROOT / "rewards_assistant/ui/login_page.py").exists()


# ---------------------------------------------------------------- 账户页

def test_account_page_is_in_main_window_stack():
    win = _src("rewards_assistant/ui/main_window.py")
    assert "self.account_page = AccountPage(self)" in win
    assert "self.stack.addWidget(self.account_page)" in win
    assert "def show_accounts(self)" in win
    assert "def enter_account(self" in win
    assert "def on_account_created(self" in win
    assert "account_delete_requested.connect" in win
    page = _src("rewards_assistant/ui/account_page.py")
    for needle in ("‹  返回", "back_requested", "acctAdd", "运行中", "未运行",
                   "已登录", "未登录", "进入账户", "删除账户",
                   "APPEARANCES", "DRAG_MIME", "move_account_to",
                   "InlineAccountEditor", "acctCardBtn", "manage_requested",
                   "delete_requested", "_edit_ident", "管理账户", "删除账户"):
        assert needle in page, needle
    for gone in ("acctTab", "tab_choose", "tab_create", "QStackedWidget",
                 "_show_page", "LoginGuideWidget", "积分管理助手",
                 "选择一个账户继续使用", "brand_pixmap", "账户排序",
                 "CreateAccountDialog", "QInputDialog", "acctMove", "_reorder",
                 "_RadioDot", "acctTool", "_on_tool", "self.dot"):
        assert gone not in page, f"旧分页 / 品牌区 / 弹窗 / 圆点 / 旧工具卡残留：{gone}"
    assert "back_requested.connect(self._back_from_accounts)" in win
    assert "def _back_from_accounts(self)" in win
    assert 'tr(lang, "account_settings")' in win


def test_account_page_smoke(qapp):
    from rewards_assistant.ui.account_page import AccountPage
    from rewards_assistant.ui import theme
    theme.set_scheme("light")
    instances.ensure_current_meta()
    made = instances.create_instance("工作账号", "zh", icon="leaf", color="green")
    page = AccountPage()
    page.refresh()
    assert len(page._cards) == 2
    assert page._selected in ("default", made["id"])
    page._select(str(made["id"]))
    assert page._selected == made["id"]
    entered = []
    page.account_entered.connect(entered.append)
    page._on_enter()
    assert entered == [made["id"]]
    assert page.add_btn.text() == "+"
    assert page.editor.isHidden(), "内联编辑区默认收起，不弹新窗口"
    page.close()


def test_account_page_create_emits_new_id(qapp):
    from rewards_assistant.ui.account_page import AccountPage
    instances.ensure_current_meta()
    page = AccountPage()
    page.refresh()
    created = []
    page.account_created.connect(created.append)
    assert page.add_btn.text() == "+" and page.add_btn.objectName() == "acctAdd"
    page._create_account("旅行", "heart", "red")
    assert len(created) == 1 and created[0] in [
        str(e["id"]) for e in instances.list_instances()]
    entry = next(e for e in instances.list_instances()
                 if str(e["id"]) == created[0])
    assert entry["label"] == "旅行" and entry["icon"] == "heart"
    assert len(page._cards) == 2
    assert page.cards_lay.itemAt(2).widget() is page.add_btn, \
        "「+」必须紧跟在已有账户卡下面"
    page.close()


def test_account_summaries_include_points_without_touching_other_dbs():
    from rewards_assistant.core.storage import Store
    instances.ensure_current_meta()
    made = instances.create_instance("工作账号", "zh")
    Store()                                     # 当前账号建表
    rows = instances.account_summaries()
    assert {r["id"] for r in rows} == {"default", made["id"]}
    for r in rows:
        assert "available" in r and "today" in r
        assert r["icon"] in instances.ICONS and r["color"] in instances.COLORS


def test_rename_appearance_and_reorder():
    instances.ensure_current_meta()
    a = instances.create_instance("甲", "zh")
    b = instances.create_instance("乙", "zh")
    instances.rename_instance(a["id"], "新名字")
    assert config.instance_label(a["id"]) == "新名字"
    e = instances.set_account_appearance(b["id"], "star", "orange")
    assert e["icon"] == "star" and e["color"] == "orange"
    assert instances.move_account_to(b["id"], 1) is True
    ids = [x["id"] for x in instances.list_instances()]
    assert ids[0] == "default" and ids[1] == b["id"], ids
    assert instances.move_account_to("default", 0) is False  # 顺序没变不写盘
    assert instances.move_account_to("missing", 0) is False


def test_delete_non_current_account_from_page():
    instances.ensure_current_meta()
    made = instances.create_instance("临时", "zh")
    result = instances.delete_instance(str(made["id"]))
    assert result["deleted"] and result["is_current"] is False
    assert [e["id"] for e in instances.list_instances()] == ["default"]


def test_delete_current_account_still_clears_and_transfers_default():
    instances.ensure_current_meta()
    made = instances.create_instance("临时", "zh")
    config.set_preferred_default("default")
    result = instances.delete_instance("default")
    assert result["deleted"] and result["is_current"] is True
    assert config.preferred_default_id() == made["id"]


# ---------------------------------------------------------------- 交付链

def test_entrypoint_pins_instance_and_has_private_cache():
    src = _src("rewards_assistant/__main__.py")
    assert "bootstrap.plan(None)" in src and "bootstrap.migrate_layout()" in src
    assert "set_instance_id(instance)" in src
    assert "XDG_CACHE_HOME" in src
    assert "GATE_ENV" not in src
    assert "if instance is None:" in src
    assert "for ident in outcome.get(\"spawn\", [])" in src


def test_spec_registers_account_page_not_login_pages():
    src = _src("MSRewardsAssistant.spec")
    assert "rewards_assistant.ui.account_page" in src
    assert "rewards_assistant.ui.account_picker" not in src
    assert "rewards_assistant.ui.login_page" not in src


def test_blogs_show_the_account_page_preview():
    import re
    root = ROOT.parent
    pairs = (("积分活动管理助手-博客", "积分活动管理助手-博客.md"),
             ("积分活动管理助手-开发者博客", "积分活动管理助手-开发者设计笔记.md"))
    present = [(root / folder, doc) for folder, doc in pairs
               if (root / folder).is_dir()]
    if not present:
        pytest.skip("博客图文包不在源码包内")
    stale = re.compile(r"(?<![0-9A-Za-z_.])2\.[0123](?![0-9A-Za-z_.])")
    for base, doc in present:
        assert (base / "images" / "account_page.png").is_file(), base.name
        text = (base / doc).read_text("utf-8")
        assert "images/account_page.png" in text, doc
        assert not stale.search(text), f"{doc}: 残留旧版本号"
        assert "2.4" in text, doc
        extra = base / "自动完成任务与拟人搜索.md"
        if extra.is_file():
            t = extra.read_text("utf-8")
            assert not stale.search(t), extra.name
            assert "2.4" in t, extra.name


def test_main_window_starts_on_account_page_and_can_enter(qapp):
    """主窗口首屏就是账户选择页；进入当前账号切主页，设置里能切回来。"""
    from rewards_assistant.core.config import Settings
    from rewards_assistant.core.storage import Store
    from rewards_assistant.ui import theme
    from rewards_assistant.ui.main_window import ModernMainWindow

    theme.set_scheme("light")
    instances.ensure_current_meta()
    win = ModernMainWindow(settings=Settings(), store=Store())
    assert win.stack.currentWidget() is win.account_page
    assert win.stack.count() == 3
    win.enter_account(config.instance_id())
    assert win.stack.currentWidget() is win.home
    win.show_accounts()
    assert win.stack.currentWidget() is win.account_page
    win.show_settings()
    assert win.stack.currentWidget() is win.settings_page
    win.close()


def test_calendar_nav_is_wired_to_window_signals(qapp):
    """日历导航按钮接到主窗口的月份切换，边界由月份集合决定。"""
    from rewards_assistant.core.config import Settings
    from rewards_assistant.core.storage import Store
    from rewards_assistant.ui.main_window import ModernMainWindow

    instances.ensure_current_meta()
    win = ModernMainWindow(settings=Settings(), store=Store())
    nav = win.settings_page.cal_nav
    calls: list[int] = []
    win.step_calendar_month = lambda d: calls.append(d)
    # 空数据时导航两端本来就是禁用的；这里只验证信号链，先强制可点。
    nav.prev_btn.setEnabled(True)
    nav.next_btn.setEnabled(True)
    nav.prev_btn.click()
    nav.next_btn.click()
    assert calls == [-1, 1]
    assert "step_calendar_month" in _src(
        "rewards_assistant/ui/main_window.py")
    win.close()
