"""签报委托领域服务：把签报委托作为独立模块登记、交席、接岗，并供成绩确认核验回执。"""
from __future__ import annotations

from typing import Any

from app.services import referee_delegation as delegation_book
from app.services.base import BaseModuleService
from app.store import store


class RefereeDelegationService(BaseModuleService):
    MODULE = delegation_book.DELEGATIONS
    ENTITY = "签报委托"
    OPERATION_TERM = "签发委托"
    ACTION_HOLD = None
    LIST_FIELDS = [
        "签报编号", "原裁判", "替岗人", "场次", "比赛组", "原裁判已离席",
        "替岗人已上岗", "离席登记", "上岗登记", "委托时间",
        "登记编号", "负责人", "生效版本", "备注说明",
    ]
    REQUIRED_FIELDS = ["签报编号", "原裁判", "替岗人", "场次", "比赛组"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {
        "签发委托": "已确认", "签报委托": "已确认",
        "交席": "已确认", "接岗": "已确认", "提交确认": "待确认", "撤回记录": "已撤回",
    }
    NEGATIVE_ACTIONS = ["撤回记录"]

    # ---- 登记 -------------------------------------------------------------

    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        missing = [
            field for field in self.REQUIRED_FIELDS
            if not str(values.get(field) or "").strip()
        ]
        if missing:
            return None, missing
        cross_error = self._cross_create_validate(values)
        if cross_error:
            return None, [cross_error]
        entry, message = delegation_book.add_delegation(store.rows(self.MODULE), values)
        return (entry, []) if entry else (None, [message])

    def _cross_create_validate(self, values: dict[str, Any]) -> str | None:
        session = (values.get("场次") or "").strip()
        original = (values.get("原裁判") or "").strip()
        signer = (values.get("替岗人") or "").strip()
        if signer and signer == original:
            return f"替岗人「{signer}」与委托人相同，签报委托需要另一位裁判接替"

        match_slots = store.cross_read("match_slot")
        match = next(
            (m for m in match_slots
             if (m.get("所属赛项") or "").strip() == session
             or str(m.get("id", "")) == session),
            None,
        )
        if match is None:
            return f"场次「{session}」不存在于场次编排中"

        for role, name in (("原裁判", original), ("替岗人", signer)):
            if not name:
                continue
            referees = store.cross_read("referee")
            referee = next((r for r in referees if (r.get("裁判姓名") or "").strip() == name), None)
            if referee is None:
                return f"「{name}」不是已登记的裁判，不能作为{role}"
            if referee.get("status") != "已确认":
                return f"裁判「{name}」尚未确认，不能作为{role}"
            project = (referee.get("执裁项目") or "").strip()
            if project and project != session:
                return f"裁判「{name}」的执裁项目为「{project}」，不匹配场次「{session}」"
        return None

    # ---- 动作：签发 / 交席 / 接岗 / 撤回 -----------------------------------

    def _run_action(self, entry_id: int, action: str,
                    values: dict[str, Any] | None = None) -> tuple[dict[str, Any] | None, str]:
        values = values or {}
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"

        if action in ("交席", "接岗"):
            if entry.get("status") == "已撤回":
                return None, f"签报委托「{entry.get('签报编号')}」已撤回，不能{action}"
            rows = store.rows(self.MODULE)
            identity = {
                "签报编号": entry.get("签报编号"),
                "场次": entry.get("场次"),
                "比赛组": entry.get("比赛组"),
                "原裁判": entry.get("原裁判"),
                "替岗人": entry.get("替岗人"),
            }
            if action == "交席":
                return delegation_book.apply_hand_over(rows, {**identity, **values})
            return delegation_book.apply_take_over(rows, {**identity, **values})

        if action == "撤回记录":
            entry["status"] = "已撤回"
            entry["pending"] = False
            entry["abnormal"] = True
            entry["备注说明"] = "签报委托已撤回，替岗人不能再据此签报"
            return entry, "签报委托已撤回，替岗人不能再据此签报"

        return super()._run_action(entry_id, action)

    def get_entry(self, entry_id: int) -> dict[str, Any] | None:
        return store.find(self.MODULE, entry_id)

    def domain_snapshot(self) -> dict[str, Any]:
        snapshot = super().domain_snapshot()
        rows = store.cross_read(self.MODULE)
        snapshot["artifacts"] = [
            {
                "签报编号": row.get("签报编号"),
                "原裁判": row.get("原裁判"),
                "替岗人": row.get("替岗人"),
                "场次": row.get("场次"),
                "比赛组": row.get("比赛组"),
            }
            for row in rows
        ]
        return snapshot
