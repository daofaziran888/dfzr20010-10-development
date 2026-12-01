"""签报委托测试：按场次/比赛组生效、双待办、交席接岗、单人签报与回执溯源。"""
from __future__ import annotations

import importlib
import os
import sys
from unittest.mock import patch

import pytest


@pytest.fixture
def fresh_store(tmp_path):
    db_path = str(tmp_path / "test.sqlite3")

    for key in list(sys.modules):
        if key.startswith("app.") or key == "app":
            del sys.modules[key]

    with patch.dict(os.environ, {"WORKBENCH_DB": db_path}):
        import app.store as mod_store
        mod_store.store = mod_store.Store()

        names = [
            "athlete", "award", "certificate", "contingency", "equipment",
            "legacy", "match_slot", "media_broadcast", "protest", "ranking",
            "referee", "referee_delegation", "referee_delegation_service",
            "score_entry", "sport_event", "summary", "team_roster",
            "timeline", "venue_plan", "volunteer",
        ]
        for name in names:
            importlib.import_module(f"app.services.{name}")
        importlib.reload(importlib.import_module("app.services"))

        yield mod_store.store


def _published_slot(store, opponent="甲组 vs 乙组"):
    from app.services.match_slot import MatchSlotService

    service = MatchSlotService()
    slot, missing = service.create_entry({
        "所属赛项": "男子100米",
        "比赛时间": "2026-09-01",
        "对阵双方": opponent,
        "场地名称": "主体育场",
        "裁判安排": "周裁判",
    })
    assert slot is not None, missing
    result, message = service.run_action(slot["id"], "发布赛程")
    assert result is not None, message
    return slot


def _score(store, group="甲组 vs 乙组", participant="王飞人", score="9.84", owner="周裁判"):
    from app.services.score_entry import ScoreEntryService

    service = ScoreEntryService()
    entry, missing = service.create_entry({
        "对应场次": "男子100米",
        "比赛组": group,
        "参赛方": participant,
        "得分": score,
        "负责人": owner,
    })
    assert entry is not None, missing
    return entry


def _delegation(store, ticket="SIG-100", original="周裁判", substitute="孙裁判",
                session="男子100米", group="甲组 vs 乙组"):
    from app.services.referee_delegation_service import RefereeDelegationService

    service = RefereeDelegationService()
    entry, missing = service.create_entry({
        "签报编号": ticket,
        "原裁判": original,
        "替岗人": substitute,
        "场次": session,
        "比赛组": group,
    })
    assert entry is not None, missing
    return entry


def _referee(store, name, project="男子100米"):
    from app.services.referee import RefereeService

    service = RefereeService()
    entry, missing = service.create_entry({
        "裁判姓名": name,
        "执裁项目": project,
        "资格等级": "国家级",
        "可执裁时段": "2026-09-01",
    })
    assert entry is not None, missing
    result, message = service.run_action(entry["id"], "安排执裁")
    assert result is not None, message
    return entry


class TestRefereeSignoffDelegation:

    def test_01_delegation_binds_session_and_group(self, fresh_store):
        """委托只按场次和比赛组生效，其他组不能拿这份委托签。"""
        from app.services.referee_delegation_service import RefereeDelegationService
        from app.services.score_entry import ScoreEntryService

        _published_slot(fresh_store)
        _score(fresh_store)
        other_group = _score(fresh_store, group="丙组 vs 丁组")
        deleg = _delegation(fresh_store)
        svc = RefereeDelegationService()
        result, message = svc.run_action(deleg["id"], "接岗", {})
        assert result is not None, message

        _, denied = ScoreEntryService().run_action(
            other_group["id"], "签报确认",
            {"签报人": "孙裁判", "委托签报": "SIG-100"},
        )
        assert "比赛组" in denied

    def test_02_same_score_appears_in_both_todos(self, fresh_store):
        """同组成绩同时出现在原裁判和委托替岗人的待办里。"""
        from app.services.score_entry import ScoreEntryService

        _published_slot(fresh_store)
        entry = _score(fresh_store)
        _delegation(fresh_store)

        todos_original = ScoreEntryService().todos_for("周裁判")
        todos_substitute = ScoreEntryService().todos_for("孙裁判")
        assert any(t["id"] == entry["id"] for t in todos_original)
        assert any(t["id"] == entry["id"] for t in todos_substitute)

    def test_03_handover_then_substitute_can_continue(self, fresh_store):
        """甲交席后乙接续；甲对未完成签报再提交被拒，以成绩结果核对归属。"""
        from app.services.referee_delegation_service import RefereeDelegationService
        from app.services.score_entry import ScoreEntryService

        _published_slot(fresh_store)
        entry = _score(fresh_store)
        deleg = _delegation(fresh_store)
        delegation_svc = RefereeDelegationService()
        score_svc = ScoreEntryService()

        # 交席前：原裁判可签，替岗人不可签
        result, message = score_svc.run_action(
            entry["id"], "签报确认", {"签报人": "周裁判"})
        assert result is not None, message
        # 复原为未签，继续演练换班
        with fresh_store.edit("score_entry"):
            for row in fresh_store.rows("score_entry"):
                if row["id"] == entry["id"]:
                    row["status"] = "待确认"
                    for key in ("签报回执", "签报人", "签报委托"):
                        row.pop(key, None)

        _, denied = score_svc.run_action(
            entry["id"], "签报确认", {"签报人": "孙裁判"})
        assert "尚未交出裁判席" in denied

        hand, message = delegation_svc.run_action(deleg["id"], "交席", {})
        assert hand is not None, message
        assert hand["原裁判已离席"] == "是"

        taken, message = delegation_svc.run_action(deleg["id"], "接岗", {})
        assert taken is not None, message

        # 甲已交席，仍对尚未完成的签报再提交一次：必须被拒
        rejected, denied = score_svc.run_action(
            entry["id"], "签报确认", {"签报人": "周裁判"})
        assert rejected is None
        assert "已交出裁判席" in denied

        # 乙接续完成，成绩计入正式结果
        signed, message = score_svc.run_action(
            entry["id"], "签报确认",
            {"签报人": "孙裁判", "委托签报": "SIG-100"},
        )
        assert signed is not None, message
        assert signed["status"] == "已确认"
        assert signed["签报人"] == "孙裁判"

        receipt = score_svc.signoff_of(entry["id"])
        assert receipt["原裁判"] == "周裁判"
        assert receipt["签报人"] == "孙裁判"
        assert receipt["签报回执"]["委托签报"] == "SIG-100"

    def test_04_only_one_qualified_signer(self, fresh_store):
        """同一成绩只允许一人完成签报，另一位再来都被拒。"""
        from app.services.score_entry import ScoreEntryService

        _published_slot(fresh_store)
        entry = _score(fresh_store)
        deleg = _delegation(fresh_store)
        from app.services.referee_delegation_service import RefereeDelegationService
        svc = RefereeDelegationService()
        svc.run_action(deleg["id"], "交席", {})
        svc.run_action(deleg["id"], "接岗", {})

        score_svc = ScoreEntryService()
        result, message = score_svc.run_action(
            entry["id"], "签报确认", {"签报人": "孙裁判"})
        assert result is not None, message

        for who in ("周裁判", "孙裁判"):
            rejected, denied = score_svc.run_action(
                entry["id"], "签报确认", {"签报人": who})
            assert rejected is None
            assert "同一成绩只允许一人签报" in denied

    def test_05_confirmed_score_keeps_original_referee(self, fresh_store):
        """已确认成绩能查回原签报人，换班不能改写当时裁判。"""
        from app.services.referee_delegation_service import RefereeDelegationService
        from app.services.score_entry import ScoreEntryService

        _published_slot(fresh_store)
        entry = _score(fresh_store)
        _referee(fresh_store, "孙裁判")
        first = _delegation(fresh_store, ticket="SIG-100")
        svc = RefereeDelegationService()
        svc.run_action(first["id"], "交席", {})
        score_svc = ScoreEntryService()
        signed, message = score_svc.run_action(
            entry["id"], "签报确认", {"签报人": "孙裁判"})
        assert signed is not None, message

        # 新的换班委托不能改写已经确认的回执
        _referee(fresh_store, "钱裁判")
        second = _delegation(fresh_store, ticket="SIG-101", substitute="钱裁判")
        assert second is not None
        receipt = score_svc.signoff_of(entry["id"])
        assert receipt["原裁判"] == "周裁判"
        assert receipt["签报人"] == "孙裁判"
        assert receipt["签报委托"] == "SIG-100"

    def test_06_foreign_delegation_cannot_sign(self, fresh_store):
        """其他人的签报、或其他场次的委托，不能给这条成绩签报。"""
        from app.services.score_entry import ScoreEntryService

        _published_slot(fresh_store)
        entry = _score(fresh_store)
        _referee(fresh_store, "吴裁判", project="女子跳远")
        _referee(fresh_store, "吴裁判二", project="女子跳远")
        _delegation(fresh_store, ticket="SIG-200", original="吴裁判",
                    substitute="吴裁判二", session="女子跳远")

        _, denied = ScoreEntryService().run_action(
            entry["id"], "签报确认",
            {"签报人": "吴裁判二", "委托签报": "SIG-200"},
        )
        assert "原裁判" in denied
