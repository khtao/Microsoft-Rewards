# -*- coding: utf-8 -*-
"""账号体系：根目录直接是账号、旧布局迁移、自动登录、QQ 风格登录页。

覆盖硬要求：

* 数据根目录下**直接**是若干账号名称，没有 ``instances/`` 中间层，
  也没有共享指针文件；默认标记存各账号 ``instance.json``；
* 默认账号也能整体删除；
* 自动登录可在设置页逐个取消 / 勾选，登录页里每个账号名称下面各有一个
  独立复选框；多个账号都勾了就各起一个进程，多个主界面同时打开；
* 头像为圆形；登录页上方仍是现有的 5 帧登录流程动画；
* 再点应用图标：无账号运行 → 登录页或自动完成登录；已有账号运行 →
  起一个不绑定账号的登录页。
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from rewards_assistant import bootstrap, config, instances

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


@pytest.fixture
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def _src(rel: str) -> str:
    return (ROOT / rel).read_text("utf-8")


# ---------------------------------------------------------------- 目录布局

def test_root_contains_only_account_directories():
    """包括 default：根目录下直接是若干账号名称，没有中间层 / 共享文件。"""
    root = config.base_data_dir()
    for ident in ("default", "acct-2", "work"):
        assert config.instance_home(ident) == root / ident
    assert config.data_dir() == root / "default"
    assert config.db_path().parent == config.data_dir()
    assert config.profile_dir().parent == config.data_dir()
    names = {p.name for p in root.iterdir()}
    assert names == {"default", "acct-2", "work"}, names
    assert all(p.is_dir() for p in root.iterdir()), "根目录不该有散落文件"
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
    # 合法英文名称直接当目录名；中文昵称仍存在自己的 instance.json 里
    assert b["id"] == "work" and (config.instance_home("work")).is_dir()
    assert a["id"] == "acct-2"


def test_no_account_is_privileged_in_list():
    instances.ensure_current_meta()
    instances.create_instance("工作账号", "zh")
    root = config.base_data_dir()
    entries = {e["id"]: e for e in instances.list_instances()}
    for entry in entries.values():
        assert entry["can_delete"] == bool(entry["current"])
        assert entry["home"].parent == root
    assert entries["default"]["is_builtin_default"] is True
    assert entries["default"]["can_delete"] is True


# ---------------------------------------------------------------- 旧布局迁移

def test_migrate_layout_moves_old_root_files_into_default(tmp_path):
    """2.3 之前：根目录就是 default 数据 + instances/<其它账号>/。"""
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


def test_migrate_23_layout_lifts_instances_one_level(tmp_path):
    """2.3：instances/<id>/（含 default）+ 根目录默认指针。"""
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
    assert meta["is_default"] is True and meta["auto_login"] is True
    assert config.DEFAULT_META_FLAG in meta
    assert bootstrap.read_accounts()[0]["id"] == "acct-2"


def test_migrate_layout_is_noop_on_fresh_or_empty_root(tmp_path):
    assert bootstrap.migrate_layout() == "none"
    root = tmp_path / "data"
    (root / "instances").mkdir(parents=True)
    assert bootstrap.migrate_layout() == "none"
    assert not (root / "default" / "instance.json").exists()


# ---------------------------------------------------------------- 自动登录

def test_auto_login_flag_is_per_account():
    instances.ensure_current_meta()
    a = instances.create_instance("小毛桃", "zh")
    b = instances.create_instance("工作账号", "zh")
    instances.set_auto_login(a["id"], True)
    assert instances.auto_login_enabled(a["id"]) is True
    assert instances.auto_login_enabled(b["id"]) is False
    assert instances.auto_login_enabled("default") is False
    meta = json.loads((a["home"] / config.INSTANCE_META).read_text("utf-8"))
    assert meta["auto_login"] is True and meta["label"] == "小毛桃"
    instances.set_auto_login(a["id"], False)
    assert instances.auto_login_enabled(a["id"]) is False


def test_plan_launches_all_auto_login_accounts_concurrently(monkeypatch):
    instances.ensure_current_meta()
    a = instances.create_instance("小毛桃", "zh")
    b = instances.create_instance("工作账号", "zh")
    instances.set_auto_login("default", True)
    instances.set_auto_login(a["id"], True)
    instances.set_auto_login(b["id"], False)
    plan = bootstrap.plan(None, running=False)
    assert set(plan["spawn"]) == {("default", "auto"), (a["id"], "auto")}
    assert (b["id"], "auto") not in plan["spawn"]


def test_plan_shows_login_page_when_no_auto_account(monkeypatch):
    instances.ensure_current_meta()
    instances.create_instance("工作账号", "zh")
    plan = bootstrap.plan(None, running=False)
    assert plan["spawn"] == [("default", "login")]


def test_plan_respects_explicit_instance():
    plan = bootstrap.plan("acct-2")
    assert plan == {"mode": "instance", "id": "acct-2", "spawn": []}


# ---------------------------------------------------------------- 再点图标

def test_any_account_running_reads_pid_marker():
    instances.ensure_current_meta()
    a = instances.create_instance("工作账号", "zh")
    assert bootstrap.any_account_running() is False
    instances.mark_running("default", pid=os.getpid())
    assert bootstrap.any_account_running() is True
    instances.clear_running("default")
    assert bootstrap.any_account_running() is False
    # 崩溃残留：pid 已不存在 → 不算运行
    import json as _json
    meta_path = a["home"] / config.INSTANCE_META
    meta = _json.loads(meta_path.read_text("utf-8"))
    meta["running_pid"] = 99999999
    meta_path.write_text(_json.dumps(meta), "utf-8")
    assert bootstrap.any_account_running() is False


def test_plan_opens_picker_when_an_account_is_running():
    instances.ensure_current_meta()
    instances.mark_running("default", pid=os.getpid())
    plan = bootstrap.plan(None)
    assert plan["spawn"] == [("", "picker")]


def test_spawn_picker_has_no_instance_flag(monkeypatch):
    calls = []
    monkeypatch.setattr(bootstrap.subprocess, "Popen",
                        lambda cmd, **kw: calls.append(cmd) or object())
    assert bootstrap.spawn("", "picker") is True
    assert "--picker" in calls[0]
    assert "--instance" not in calls[0] and "--auto-login" not in calls[0]
    assert bootstrap.spawn("acct-2", "auto") is True
    assert "--instance" in calls[1] and "--auto-login" in calls[1]


def test_app_writes_and_clears_running_marker():
    src = _src("rewards_assistant/app.py")
    assert "_instances.mark_running()" in src
    assert "_instances.clear_running()" in src
    assert "_account_gate()" in src


def test_login_page_module_is_account_free():
    src = _src("rewards_assistant/ui/login_page.py")
    assert "AccountPickerDialog" in src
    assert "Store()" not in src and "state.ensure" not in src
    assert "Application(argv)" not in src
    assert "launch_instance(ident" in src


# ---------------------------------------------------------------- 登录页 UI

def test_picker_reuses_login_guide_animation_and_qq_layout():
    src = _src("rewards_assistant/ui/account_picker.py")
    for needle in ("LoginGuideWidget()", "setToolButtonStyle", "QCheckBox",
                   "loginPrimary", "_plus_pixmap", "_avatar_pixmap",
                   "account_chosen", "create_instance", "_checks",
                   "_persist_all_auto"):
        assert needle in src, needle
    assert "QInputDialog" in src
    assert "sync_now" not in src and "SyncWorker" not in src
    # 没有全局复选框，每个账号自己一个
    assert "self.auto" not in src
    assert "setClipPath" in src, "头像是圆形裁剪"


def test_avatar_is_circular(qapp):
    from PySide6.QtGui import QImage
    from rewards_assistant.ui.account_picker import _avatar_pixmap, guide_palette
    pm = _avatar_pixmap("default", guide_palette(), 76)
    img = pm.toImage().convertToFormat(QImage.Format.Format_ARGB32)
    # 四角必须透明，圆心必须不透明
    for x, y in ((0, 0), (75, 0), (0, 75), (75, 75)):
        assert img.pixelColor(x, y).alpha() == 0, (x, y)
    assert img.pixelColor(38, 38).alpha() == 255


def test_picker_creation_goes_straight_to_main_window():
    src = _src("rewards_assistant/ui/account_picker.py")
    add = src.index("    def _on_add(self)")
    login = src.index("    def _on_login(self)", add)
    assert "self.accept()" in src[add:login]
    assert "set_auto_login(self._created, False)" in src[add:login]


def test_picker_per_account_checkbox_writes_only_that_account(qapp):
    from PySide6.QtWidgets import QCheckBox
    from rewards_assistant.ui.account_picker import AccountPickerDialog

    instances.ensure_current_meta()
    made = instances.create_instance("工作账号", "zh")
    dlg = AccountPickerDialog(current_id="default")
    boxes = dlg.findChildren(QCheckBox)
    assert len(boxes) == len(dlg._accounts) == 2
    assert {b.property("ident") for b in boxes} == {"default", made["id"]}
    boxes = {b.property("ident"): b for b in boxes}
    boxes[str(made["id"])].setChecked(True)
    assert instances.auto_login_enabled(str(made["id"])) is True
    assert instances.auto_login_enabled("default") is False
    dlg.close()


def test_picker_widget_smoke(qapp):
    from PySide6.QtWidgets import QCheckBox, QPushButton
    from rewards_assistant.ui.account_picker import AccountPickerDialog

    instances.ensure_current_meta()
    instances.create_instance("小毛桃", "zh")
    dlg = AccountPickerDialog(current_id="default")
    assert dlg.guide is not None
    assert len(dlg.findChildren(QCheckBox)) == 2
    primary = dlg.findChild(QPushButton, "loginPrimary")
    assert primary is not None and primary.isEnabled()
    assert dlg.choice()[0] == "default"
    dlg.close()


def test_picker_selecting_other_account_yields_its_id(qapp):
    from rewards_assistant.ui.account_picker import AccountPickerDialog

    instances.ensure_current_meta()
    made = instances.create_instance("工作账号", "zh")
    dlg = AccountPickerDialog(current_id="default")
    dlg._select(str(made["id"]))
    assert dlg.choice()[0] == made["id"]
    dlg.close()


# ---------------------------------------------------------------- 设置页

def test_settings_page_has_per_account_auto_login_checkbox():
    src = _src("rewards_assistant/ui/modern/main_window.py")
    start = src.index("    def refresh_instances(")
    end = src.index("    def current_search_rounds(", start)
    body = src[start:end]
    assert 'QCheckBox(tr(lang, "instance_auto_login"))' in body
    assert "entry[\"auto_login\"]" in body
    assert "self.app.set_instance_auto_login(i, checked)" in body
    assert "outer.addLayout(row)" in body
    assert "def set_instance_auto_login" in src
    assert "instances.set_auto_login(ident" in src


def test_settings_auto_login_toggle_is_wired(qapp):
    from PySide6.QtWidgets import QCheckBox
    from rewards_assistant.config import Settings
    from rewards_assistant.storage import Store
    from rewards_assistant.ui.modern.main_window import ModernMainWindow

    instances.ensure_current_meta()
    made = instances.create_instance("工作账号", "zh")
    win = ModernMainWindow(settings=Settings(), store=Store())
    boxes = win.settings_page.findChildren(QCheckBox)
    assert len(boxes) == 2
    # 直接调用动作，验证只写对应账号的 meta
    win.set_instance_auto_login(str(made["id"]), True)
    assert instances.auto_login_enabled(str(made["id"])) is True
    assert instances.auto_login_enabled("default") is False
    win.close()


# ---------------------------------------------------------------- 交付链

def test_manual_instance_defaults_to_auto_gate(monkeypatch):
    """用户手动 --instance 指定账号：账号存在即进主界面，不弹选择页。"""
    import rewards_assistant.app as app_mod
    from rewards_assistant import __main__ as entry

    seen = {}
    monkeypatch.setattr(app_mod, "main", lambda argv: seen.update(
        gate=os.environ.get("MS_REWARDS_LOGIN_GATE"),
        ident=os.environ.get(config.ENV_INSTANCE)) or 0)
    assert entry.main(["prog", "--instance", "acct-2"]) == 0
    assert seen["gate"] == "auto" and seen["ident"] == "acct-2"
    # 启动器显式 --show-login 仍要显示选择页
    assert entry.main(["prog", "--instance", "acct-2", "--show-login"]) == 0
    assert seen["gate"] == "login"


def test_launcher_quit_never_spawns_accounts(monkeypatch):
    """--quit 是给已运行实例用的；启动器不能反过来把应用打开。"""
    from rewards_assistant import __main__ as entry

    calls = []
    monkeypatch.setattr(bootstrap, "spawn", lambda *a, **k: calls.append(a) or True)
    assert entry.main(["prog", "--quit"]) == 0
    assert calls == []


def test_spec_registers_launcher_and_picker_modules():
    spec = _src("MSRewardsAssistant.spec")
    for name in ("rewards_assistant.bootstrap",
                 "rewards_assistant.ui.account_picker",
                 "rewards_assistant.ui.login_page"):
        assert f"'{name}'" in spec, name


def test_docs_describe_flat_account_layout():
    readme = _src("README.md")
    arch = _src("docs/ARCHITECTURE.md")
    assert "没有中间层也没有指针文件" in readme
    assert "按名称平铺、完全独立" in arch
    assert "running_pid" in arch and "is_default" in arch
    assert "`--picker`" in arch and "不把同步成功当作放行条件" in arch


def test_blogs_show_the_picker_preview():
    """博客图文包与源码包是两个独立交付物；源码包里没有博客时跳过。"""
    root = ROOT.parent
    pairs = (("积分活动管理助手-博客", "积分活动管理助手-博客.md"),
             ("积分活动管理助手-开发者博客", "积分活动管理助手-开发者设计笔记.md"))
    present = [(root / folder, doc) for folder, doc in pairs
               if (root / folder).is_dir()]
    if not present:
        pytest.skip("博客图文包不在源码包内")
    for base, doc in present:
        assert (base / "images" / "account_picker.png").is_file(), base.name
        text = (base / doc).read_text("utf-8")
        assert "images/account_picker.png" in text, doc
        assert "2.0" not in text, doc


def test_concurrent_account_dir_without_meta_is_never_moved(tmp_path, monkeypatch):
    """多账号并发启动：某账号刚 mkdir、还没写 instance.json，不能被当成
    旧 default 的散落数据搬进 default/，也不能凭空补出幽灵 default 账号。"""
    root = tmp_path / "data"
    root.mkdir(parents=True)
    (root / "acct-2").mkdir()                 # 刚建、无 meta
    (root / "acct-2" / "cache").mkdir()      # __main__ 会建的 XDG 缓存
    assert bootstrap.migrate_layout() == "already" or \
        bootstrap.migrate_layout() == "none"
    assert (root / "acct-2" / "cache").is_dir(), "当前账号目录必须原样保留"
    assert not (root / "default").exists(), "不能凭空造出幽灵 default 账号"
    assert not (root / "default" / "acct-2").exists()


def test_entry_runs_migration_before_any_instance_home(monkeypatch):
    """入口必须先在纯标准库层完成迁移，再 import config / mkdir 账号目录。"""
    src = _src("rewards_assistant/__main__.py")
    i_migrate = src.index("    bootstrap.migrate_layout()")
    i_config = src.index("    from rewards_assistant.config import instance_home")
    i_home = src.index("cache = instance_home()")
    assert i_migrate < i_config < i_home


def test_legacy_default_items_are_whitelisted():
    """白名单覆盖旧 default 的全部已知数据，但不包含任意账号目录名。"""
    from rewards_assistant.bootstrap import _is_legacy_default_item
    for name in ("rewards.db", "debug.log", "settings.json",
                 "session_cookies.bin", "browser_profile", "cache",
                 "automation_edge_profile_123_456_abcd"):
        p = config.base_data_dir() / name
        assert _is_legacy_default_item(p), name
    for name in ("acct-2", "work", "default"):
        assert not _is_legacy_default_item(config.base_data_dir() / name), name


def test_picker_auto_login_checkboxes_are_fully_visible(qapp):
    """每个账号下方的「自动登录」不能被关掉滚动条的 QScrollArea 裁掉。"""
    from PySide6.QtWidgets import QCheckBox, QScrollArea
    from rewards_assistant.ui.account_picker import AccountPickerDialog

    instances.ensure_current_meta()
    made = instances.create_instance("小毛桃", "zh")
    dlg = AccountPickerDialog(current_id="default")
    dlg.show(); qapp.processEvents(); qapp.processEvents()
    scroller = dlg.findChild(QScrollArea)
    checks = [c for c in dlg.findChildren(QCheckBox)
              if c.property("ident")]
    assert len(checks) == len(dlg._accounts) == 2
    for c in checks:
        assert c.isVisible(), c.property("ident")
        # 复选框整体必须落在滚动区可视高度内（widget 坐标 → 对话框坐标）
        top_left = c.mapTo(dlg, c.rect().topLeft())
        bottom_right = c.mapTo(dlg, c.rect().bottomRight())
        assert top_left.y() >= scroller.geometry().top()
        assert bottom_right.y() <= scroller.geometry().bottom() + 2, (
            c.property("ident"), top_left.y(), bottom_right.y(),
            scroller.geometry().getRect())
    assert set(c.property("ident") for c in checks) == {"default", made["id"]}
    dlg.close()


def test_opening_picker_does_not_rewrite_auto_login_flags(qapp):
    """只是打开选择页看一眼，不该改写任何账号的 auto_login。"""
    from rewards_assistant.ui.account_picker import AccountPickerDialog

    instances.ensure_current_meta()
    made = instances.create_instance("工作账号", "zh")
    instances.set_auto_login("default", True)
    instances.set_auto_login(made["id"], False)
    before = {a["id"]: a["auto_login"] for a in instances.list_instances()}
    dlg = AccountPickerDialog(current_id="default")
    assert {a["id"]: a["auto_login"] for a in instances.list_instances()} == before
    dlg.close()
