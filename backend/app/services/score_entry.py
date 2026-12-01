"""成绩录入领域服务：录入成绩后自动触发排名重算。

成绩确认即签报：确认时必须带上签报回执，按回执上的原裁判/替岗人判定谁有资格签。
签报一旦完成就固定当时的原裁判与签报人，之后的换班只能新增委托，不能改写这条成绩。
"""
from __future__ import annotations

from typing import Any

from app.services import referee_delegation as delegation_book
from app.services.base import BaseModuleService
from app.store import store


CONFIRM_ACTIONS = ("录入成绩", "签报确认", "确认签报")


class ScoreEntryService(BaseModuleService):
    MODULE = "score_entry"
    ENTITY = "成绩记录"
    OPERATION_TERM = "录入成绩"
    ACTION_HOLD = None
    LIST_FIELDS = [
        "对应场次", "比赛组", "参赛方", "得分", "排名",
        "原裁判", "签报人", "签报委托",
        "登记编号", "负责人", "生效版本", "备注说明",
    ]
    REQUIRED_FIELDS = ["对应场次", "参赛方", "得分"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {
        "录入成绩": "已确认", "签报确认": "已确认", "确认签报": "已确认",
        "提交确认": "待确认", "撤回记录": "已撤回",
    }
    NEGATIVE_ACTIONS = ["撤回记录"]

    # ---- 登记 -------------------------------------------------------------

    def _cross_create_post(self, entry: dict[str, Any], values: dict[str, Any]) -> None:
        """登记时把原裁判和比赛组写死在成绩上，之后的换班不得改写。"""
        entry["比赛组"] = delegation_book.group_of(entry.get("比赛组"))
        if not delegation_book.text(entry.get("原裁判")):
            entry["原裁判"] = delegation_book.text(entry.get("负责人"))

    def _cross_create_validate(self, values: dict[str, Any]) -> str | None:
        match_name = (values.get("对应场次") or "").strip()
        if match_name:
            match_slots = store.cross_read("match_slot")
            match = next((m for m in match_slots if str(m.get("id", "")) == match_name
                         or m.get("所属赛项") == match_name), None)
            if match is None:
                return f"对应场次「{match_name}」不存在"

        # 校验参赛方是否有合法运动员
        participant = (values.get("参赛方") or "").strip()
        if participant:
            athletes = store.cross_read("athlete")
            athlete_match = next(
                (a for a in athletes
                 if (a.get("姓名") or "").strip() == participant
                 and a.get("status") == "已确认"),
                None
            )
            if athlete_match is None:
                return f"参赛方「{participant}」不存在或尚未确认"

        # 校验得分是否为有效数字
        score = (values.get("得分") or "").strip()
        if score:
            try:
                float(score)
            except ValueError:
                return f"得分「{score}」不是有效数字"

        return None

    # ---- 动作 -------------------------------------------------------------

    def run_action(self, entry_id: int, action: str,
                   values: dict[str, Any] | None = None) -> tuple[dict[str, Any] | None, str]:
        if action in CONFIRM_ACTIONS:
            return self._confirm(entry_id, values or {})
        return super().run_action(entry_id, action, values)

    def _confirm(self, entry_id: int, values: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
        values = values or {}
        with store.edit(self.MODULE):
            entry = store.find(self.MODULE, entry_id)
            if entry is None:
                return None, f"{self.ENTITY} {entry_id} 不存在或已归档"

            signer = self._requested_signer(entry, values)
            receipt = entry.get("签报回执")
            if entry.get("status") == "已确认" and receipt:
                signed_by = delegation_book.text(receipt.get("签报人")) or entry.get("签报人")
                return None, (
                    f"该组成绩已由「{signed_by}」完成签报并计入正式成绩，"
                    f"同一成绩只允许一人签报，「{signer}」不能重复签署"
                )

            error = self._cross_action_validate(entry_id, "录入成绩", entry)
            if error:
                return None, f"签报被拒：{error}"

            delegation = self._linked_delegation(entry, signer, values)
            ok, reason = delegation_book.authorization(entry, signer, delegation)
            if not ok:
                return None, f"签报被拒：{reason}"

            # 签报回执固定在这次确认时的裁判身份，后续换班不得改写。
            entry["status"] = "已确认"
            entry["pending"] = False
            entry["abnormal"] = False
            entry["原裁判"] = delegation_book.text(entry.get("原裁判"))
            entry["签报人"] = signer
            entry["比赛组"] = delegation_book.group_of(entry.get("比赛组"))
            ticket_no = delegation_book.text(delegation.get("签报编号")) if delegation else ""
            entry["签报委托"] = ticket_no
            entry["签报时间"] = delegation_book.text(values.get("签报时间")) or "2026-09-01"
            entry["签报回执"] = {
                "回执编号": f"SIGN-{entry_id:04d}",
                "场次": delegation_book.text(entry.get("对应场次")),
                "比赛组": entry["比赛组"],
                "原裁判": entry["原裁判"],
                "签报人": signer,
                "身份": "原裁判" if signer == entry["原裁判"] or not entry["原裁判"] else "替岗人",
                "委托签报": ticket_no,
                "签报时间": entry["签报时间"],
                "签报依据": reason,
            }

            self._cross_action_post(entry_id, "录入成绩", entry, entry.get("status"))
            return entry, (
                f"「{signer}」已完成签报（{reason}），"
                f"场次「{entry.get('对应场次')}」比赛组「{entry['比赛组']}」成绩计入正式结果"
            )

    @staticmethod
    def _requested_signer(entry: dict[str, Any], values: dict[str, Any]) -> str:
        for key in ("签报人", "签报裁判", "签字裁判", "确认人", "负责人"):
            value = delegation_book.text(values.get(key))
            if value:
                return value
        for key in ("原裁判", "负责人"):
            value = delegation_book.text(entry.get(key))
            if value:
                return value
        return "登记人"

    def _linked_delegation(self, entry: dict[str, Any], signer: str,
                           values: dict[str, Any]) -> dict[str, Any] | None:
        """确认接口按签报回执找委托：显式传委托编号优先，否则按场次+比赛组匹配。"""
        for key in ("委托签报", "签报委托", "委托编号", "签报编号"):
            ticket_no = delegation_book.text(values.get(key))
            if ticket_no:
                return delegation_book.find_delegation(ticket_no)
        return delegation_book.active_delegation(
            entry.get("原裁判"), entry.get("对应场次"), entry.get("比赛组")
        )

    def _cross_action_validate(self, entry_id: int, action: str, entry: dict[str, Any]) -> str | None:
        if action in CONFIRM_ACTIONS:
            # Check if entry has been frozen by protest action
            if entry.get("frozen_by_protest"):
                return f"成绩记录已被申诉「{entry.get('frozen_by_protest')}」冻结，无法修改"

            match_name = (entry.get("对应场次") or "").strip()
            if match_name:
                match_slots = store.cross_read("match_slot")
                confirmed_matches = [m for m in match_slots
                                    if m.get("status") == "已确认"
                                    and (m.get("所属赛项") == match_name
                                         or str(m.get("id")) == match_name
                                         or m.get("对阵双方") == match_name)]
                if not confirmed_matches:
                    any_matches = [m for m in match_slots
                                  if m.get("所属赛项") == match_name]
                    if not any_matches:
                        return f"对应场次「{match_name}」不存在"
                    else:
                        return f"对应场次「{match_name}」尚未发布赛程"

            # 校验选手是否属于该赛项
            if match_name:
                participant = (entry.get("参赛方") or "").strip()
                if participant:
                    athletes = store.cross_read("athlete")
                    athlete = next(
                        (a for a in athletes
                         if (a.get("姓名") or "").strip() == participant),
                        None
                    )
                    if athlete:
                        athlete_event = (athlete.get("报名项目") or "").strip()
                        if athlete_event and athlete_event != match_name:
                            return f"运动员「{participant}」报名项目为「{athlete_event}」，与场次「{match_name}」不匹配"

        return None

    def _cross_action_post(self, entry_id: int, action: str, entry: dict[str, Any],
                           old_status: str) -> None:
        """成绩确认后自动触发排名重算。"""
        if action in CONFIRM_ACTIONS:
            match_name = (entry.get("对应场次") or "").strip()
            if match_name:
                self._trigger_ranking_recalc(match_name)

    def _trigger_ranking_recalc(self, event_name: str) -> None:
        """根据当前确认成绩重新计算并更新排名记录。"""
        score_entries = [
            s for s in store.rows("score_entry")
            if s.get("status") == "已确认"
            and (s.get("对应场次") or "").strip() == event_name.strip()
        ]
        if not score_entries:
            return

        # 查找赛项类型决定排序方式
        events = store.cross_read("sport_event")
        event = next((e for e in events if e.get("项目名称") == event_name), None)
        sport_type = (event.get("组别分类") or "") if event else ""
        reverse = not any(kw in event_name for kw in ["跑", "接力", "游泳", "跳水"])

        ranked = sorted(
            score_entries,
            key=lambda x: float(str(x.get("得分", "0")).strip() or "0"),
            reverse=reverse,
        )

        # Persist ranking changes in a separate transaction
        with store.edit("ranking"):
            rankings = store.rows("ranking")
            # Remove old rankings for this event
            rankings[:] = [r for r in rankings
                           if (r.get("计算依据") or "").strip() != event_name.strip()]

            # Upsert new rankings
            for idx, se in enumerate(ranked):
                participant = (se.get("参赛方") or "").strip()
                score = (se.get("得分") or "").strip()
                existing = next(
                    (r for r in rankings
                     if (r.get("计算依据") or "").strip() == event_name.strip()
                     and (r.get("排名规则") or "").strip() == participant.strip()),
                    None
                )
                if existing:
                    existing["当前排名"] = str(idx + 1)
                    existing["status"] = "已确认"
                    existing["pending"] = False
                else:
                    new_id = max((int(r.get("id", 0)) for r in rankings), default=0) + 1
                    rankings.append({
                        "id": new_id,
                        "status": "已确认",
                        "pending": False,
                        "abnormal": False,
                        "计算依据": event_name,
                        "排名规则": participant,
                        "当前排名": str(idx + 1),
                        "计算时间": "自动触发",
                        "登记编号": f"RANK-{new_id:04d}",
                        "负责人": "系统自动",
                        "生效版本": "v1.0",
                        "备注说明": f"成绩录入后自动计算，得分={score}",
                    })

        # Update score entry rankings too
        for idx, se in enumerate(ranked):
            se["排名"] = str(idx + 1)

    # ---- 签报查询 ---------------------------------------------------------

    def get_entry(self, entry_id: int) -> dict[str, Any] | None:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None
        return self._with_signoff_view(entry)

    @staticmethod
    def _with_signoff_view(entry: dict[str, Any]) -> dict[str, Any]:
        """历史成绩也能查回当时签报人：没有回执时按登记时的原裁判回填视图。"""
        view = dict(entry)
        view["比赛组"] = delegation_book.group_of(view.get("比赛组"))
        view["原裁判"] = delegation_book.text(view.get("原裁判")) or delegation_book.text(
            view.get("负责人")
        )
        if view.get("status") == "已确认":
            view["签报人"] = delegation_book.text(view.get("签报人")) or view["原裁判"]
        return view

    def signoff_of(self, entry_id: int) -> dict[str, Any] | None:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None
        view = self._with_signoff_view(entry)
        return {
            "成绩记录": view.get("id"),
            "场次": view.get("对应场次"),
            "比赛组": view.get("比赛组"),
            "状态": view.get("status"),
            "原裁判": view.get("原裁判"),
            "签报人": view.get("签报人"),
            "签报委托": view.get("签报委托"),
            "签报回执": view.get("签报回执"),
        }

    def todos_for(self, referee: str) -> list[dict[str, Any]]:
        """待办：同组成绩同时出现在原裁判与委托替岗人的待办里。"""
        referee = delegation_book.text(referee)
        entries = store.cross_read("score_entry")
        delegations = store.cross_read(delegation_book.DELEGATIONS)
        todos: list[dict[str, Any]] = []
        for entry in entries:
            view = self._with_signoff_view(entry)
            if view.get("status") == "已确认" or view.get("frozen_by_protest"):
                continue
            owner = view["原裁判"]
            covering = next(
                (
                    row for row in delegations
                    if row.get("status") == "已确认"
                    and delegation_book.text(row.get("原裁判")) == owner
                    and delegation_book.same_session(row.get("场次"), view.get("对应场次"))
                    and delegation_book.group_of(row.get("比赛组")) == view["比赛组"]
                    and delegation_book.text(row.get("替岗人")) == referee
                ),
                None,
            )
            is_owner = owner == referee
            if not is_owner and covering is None:
                continue
            ok, reason = delegation_book.authorization(view, referee, covering)
            todos.append({
                **view,
                "待办归属": "原裁判" if is_owner else "替岗人",
                "可签": ok,
                "签报依据": reason,
                "可接续": is_owner or bool(covering),
                "委托签报": delegation_book.text(covering.get("签报编号")) if covering else "",
                "原录入": view.get("id"),
            })
        return todos
