"""裁判签报委托：主裁离开裁判席时把未完成的签报按场次和比赛组转交替岗人。

签报回执是一份不可改写的凭证：原裁判、替岗人、场次、比赛组都在签发那一刻固定，
换班只能新增委托，不能回写旧回执上的裁判。成绩确认前必须先核验回执，确保
同一组成绩只有一位有资格的裁判完成签报并计入正式成绩。
"""
from __future__ import annotations

from typing import Any

from app.store import store


DELEGATIONS = "referee_delegation"
DEFAULT_GROUP = "默认组"


def text(value: Any) -> str:
    return str(value or "").strip()


def group_of(value: Any) -> str:
    """比赛组缺省时归入默认组，让只登记场次的旧数据也能和委托对上。"""
    return text(value) or DEFAULT_GROUP


def same_session(left: Any, right: Any) -> bool:
    """场次既可能写成赛项名称，也可能写成场次编号；同一个场次都算匹配。"""
    a, b = text(left), text(right)
    if not a or not b:
        return False
    if a == b:
        return True
    slots = store.cross_read("match_slot")

    def resolve(value: str) -> Any:
        found = next(
            (m for m in slots
             if (m.get("所属赛项") or "").strip() == value or str(m.get("id", "")) == value),
            None,
        )
        return found.get("id") if found else None

    a_id, b_id = resolve(a), resolve(b)
    return a_id is not None and a_id == b_id


def _new_id(records: list[dict[str, Any]]) -> int:
    return max((int(row.get("id", 0)) for row in records), default=0) + 1


def add_delegation(records: list[dict[str, Any]], values: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
    """在给定的记录列表上签发委托；调用方负责持久化这份列表。"""
    required = ["签报编号", "原裁判", "替岗人", "场次"]
    missing = [field for field in required if not text(values.get(field))]
    if missing:
        return None, f"签报委托缺少必填字段：{'、'.join(missing)}"
    if not text(values.get("比赛组")):
        return None, "签报委托必须指明生效的比赛组"

    ticket_no = text(values.get("签报编号"))
    duplicate = next(
        (
            row for row in records
            if text(row.get("签报编号")) == ticket_no and row.get("status") == "已确认"
        ),
        None,
    )
    if duplicate is not None:
        return None, f"签报编号「{ticket_no}」已有生效中的委托"

    entry = {
        "id": _new_id(records),
        "status": "已确认",
        "pending": False,
        "abnormal": False,
        "签报编号": ticket_no,
        "原裁判": text(values.get("原裁判")),
        "替岗人": text(values.get("替岗人")),
        "场次": text(values.get("场次")),
        "比赛组": group_of(values.get("比赛组")),
        # 签发委托即意味着替岗人已在该场登记上岗；原裁判是否已交出裁判席
        # 要由交席动作单独确认，交席前签报仍归原裁判。
        "原裁判已离席": text(values.get("原裁判已离席")) or "否",
        "替岗人已上岗": values.get("替岗人已上岗") is not False,
        "离席登记": text(values.get("离席登记")),
        "上岗登记": text(values.get("上岗登记"))
        or f"{text(values.get('上岗时间')) or '2026-09-01'} {text(values.get('场次'))}/"
        f"{group_of(values.get('比赛组'))} 登记上岗",
        "委托时间": text(values.get("委托时间")) or "2026-09-01",
        "登记编号": text(values.get("登记编号")) or f"DELE-{ticket_no}",
        "负责人": text(values.get("负责人")) or text(values.get("原裁判")),
        "生效版本": text(values.get("生效版本")) or "v1.0",
        "备注说明": text(values.get("备注说明")) or "主裁离席，签报转由替岗人继续办理",
    }
    records.append(entry)
    return entry, f"签报委托 {ticket_no} 已签发"


def create_delegation(values: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
    """独立签发入口：单独开启签报委托模块的事务。"""
    with store.edit(DELEGATIONS):
        return add_delegation(store.rows(DELEGATIONS), values)


def _find(records: list[dict[str, Any]], ticket_no: str) -> dict[str, Any] | None:
    return next(
        (row for row in records if text(row.get("签报编号")) == text(ticket_no)),
        None,
    )


def apply_take_over(records: list[dict[str, Any]], values: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
    ticket_no = text(values.get("委托签报")) or text(values.get("签报编号"))
    signer = text(values.get("替岗人")) or text(values.get("签报人"))
    session = text(values.get("场次"))
    group = group_of(values.get("比赛组"))
    if not ticket_no or not signer or not session or not text(values.get("比赛组")):
        return None, "接岗需要委托编号、替岗人、场次和比赛组"

    delegation = _find(records, ticket_no)
    if delegation is None:
        return None, f"签报委托「{ticket_no}」不存在"
    if delegation.get("status") != "已确认":
        return None, f"签报委托「{ticket_no}」当前状态为「{delegation.get('status')}」，不能接岗"
    if text(delegation.get("替岗人")) != signer:
        return None, f"「{signer}」不是委托「{ticket_no}」指定的替岗人"
    if not same_session(delegation.get("场次"), session) or group_of(delegation.get("比赛组")) != group:
        return None, (
            f"委托「{ticket_no}」覆盖场次「{text(delegation.get('场次'))}」"
            f"比赛组「{group_of(delegation.get('比赛组'))}」，与接岗登记不符"
        )
    if delegation.get("替岗人已上岗") is True and text(values.get("上岗时间")):
        return delegation, f"替岗人「{signer}」已在同一场登记上岗"

    delegation["替岗人已上岗"] = True
    delegation["上岗登记"] = (
        f"{text(values.get('上岗时间')) or '2026-09-01'} {session}/{group} 登记上岗"
    )
    return delegation, f"替岗人「{signer}」已在「{session}/{group}」登记上岗"


def apply_hand_over(records: list[dict[str, Any]], values: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
    ticket_no = text(values.get("委托签报")) or text(values.get("签报编号"))
    original = text(values.get("原裁判"))
    session = text(values.get("场次"))
    group = group_of(values.get("比赛组"))
    if not ticket_no or not original or not session or not text(values.get("比赛组")):
        return None, "交席需要委托编号、原裁判、场次和比赛组"

    delegation = _find(records, ticket_no)
    if delegation is None:
        return None, f"签报委托「{ticket_no}」不存在"
    if delegation.get("status") != "已确认":
        return None, f"签报委托「{ticket_no}」当前状态为「{delegation.get('status')}」，不能交席"
    if text(delegation.get("原裁判")) != original:
        return None, f"「{original}」不是委托「{ticket_no}」上的原裁判"
    if not same_session(delegation.get("场次"), session) or group_of(delegation.get("比赛组")) != group:
        return None, f"交席登记与委托「{ticket_no}」的场次或比赛组不符"
    if delegation.get("原裁判已离席") == "是" and text(values.get("离席时间")):
        return delegation, f"原裁判「{original}」已交出裁判席"

    delegation["原裁判已离席"] = "是"
    delegation["离席登记"] = (
        f"{text(values.get('离席时间')) or '2026-09-01'} {session}/{group} 交出裁判席，"
        f"由「{text(delegation.get('替岗人'))}」接替"
    )
    return delegation, (
        f"原裁判「{original}」已交出裁判席，由「{text(delegation.get('替岗人'))}」接替"
    )


def active_delegation(original: str, session: str, group: str) -> dict[str, Any] | None:
    """查找覆盖该场次和比赛组的生效委托；场次或比赛组不符一律不认。"""
    rows = store.cross_read(DELEGATIONS)
    return next(
        (
            row for row in rows
            if row.get("status") == "已确认"
            and text(row.get("原裁判")) == text(original)
            and same_session(row.get("场次"), session)
            and group_of(row.get("比赛组")) == group_of(group)
        ),
        None,
    )


def find_delegation(ticket_no: str) -> dict[str, Any] | None:
    return _find(store.cross_read(DELEGATIONS), ticket_no)


def authorization(
    entry: dict[str, Any],
    signer: str,
    delegation: dict[str, Any] | None,
) -> tuple[bool, str]:
    """校验签到人是否有权签署这条成绩；返回 (是否放行, 原因)。

    只有原裁判本人、或覆盖本场次本比赛组的委托里的替岗人，才算有资格。
    其他人的委托、其他场次、其他比赛组都不能拿来签这一组成绩。
    """
    original = text(entry.get("原裁判"))
    session = text(entry.get("对应场次"))
    group = group_of(entry.get("比赛组"))
    signer = text(signer)

    if not signer:
        return False, "缺少签报人"
    if not original:
        if delegation is not None:
            return False, "成绩未登记原裁判，不能套用别人的签报委托"
        # 没有主裁、也没有委托的成绩，由登记人自己按原录入完成签报。
        return True, "按原录入完成签报"
    if signer == original:
        if delegation is not None and delegation.get("原裁判已离席") == "是":
            return False, (
                f"原裁判「{original}」已交出裁判席，该签报应由替岗人"
                f"「{text(delegation.get('替岗人'))}」续办"
            )
        return True, "原裁判本人签署"
    if delegation is None:
        return False, f"「{signer}」不是原裁判「{original}」，且该成绩没有生效中的签报委托"

    if text(delegation.get("原裁判")) != original:
        return False, (
            f"委托的原裁判为「{text(delegation.get('原裁判'))}」，"
            f"与成绩原裁判「{original}」不符"
        )
    if text(delegation.get("替岗人")) != signer:
        return False, f"「{signer}」不是委托指定的替岗人「{text(delegation.get('替岗人'))}」"
    if not same_session(delegation.get("场次"), session):
        return False, (
            f"委托只覆盖场次「{text(delegation.get('场次'))}」，不能签场次「{session}」"
        )
    if group_of(delegation.get("比赛组")) != group:
        return False, (
            f"委托只覆盖比赛组「{group_of(delegation.get('比赛组'))}」，不能签比赛组「{group}」"
        )
    if delegation.get("替岗人已上岗") is not True:
        return False, f"替岗人「{signer}」尚未在同一场登记上岗"
    if delegation.get("原裁判已离席") != "是":
        return False, f"原裁判「{original}」尚未交出裁判席"

    return True, f"替岗人「{signer}」按委托 {text(delegation.get('签报编号'))} 代为签报"
