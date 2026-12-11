"""One accepted quest at a time through the verified DP2 bridge contract.

These calls never alter PVF or fall back to SQL. Completing a quest grants no
reward, and a successful server acknowledgement does not imply that the game
client has refreshed its task display.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID, uuid4

from . import ops_service


_REASONS = {
    "verified_plain_dialogue": "已验证为无材料的普通对话任务；只完成当前一步，不发放奖励。",
    "materials_or_conditions_unverified": "任务包含材料或尚未确认的条件，暂不支持快速完成。",
    "invalid_target": "账号、角色或任务编号无效，请刷新后重新选择。",
    "character_offline": "所选角色当前不在线，请进入目标角色后刷新任务。",
    "character_changed": "在线角色已变化，请切换到目标角色后重新预检。",
    "invalid_request_id": "任务请求编号无效，请刷新后重新操作。",
    "receipt_unreadable": "无法读取任务执行记录，请先刷新任务状态。",
    "request_id_conflict": "该请求编号已用于其他任务，已停止操作。",
    "result_unknown_refresh_first": "尚不能确认这次任务操作的结果。",
    "quest_not_current": "该任务未接取、已完成或状态已变化，请刷新后重新选择。",
    "preview_expired": "任务预检已过期或规则已变化，请重新检查。",
    "receipt_write_failed": "无法保存执行记录，任务尚未执行，请检查服务端存储。",
    "clear_failed_refresh_first": "服务端未确认任务完成，请先刷新核对当前状态。",
    "quest_interface_error_refresh_first": "任务接口执行异常，请先刷新核对当前状态。",
    "policy_unavailable": "无材料任务规则尚未安装或无法读取。",
    "policy_invalid": "无材料任务规则无效，请重新安装已验证的规则。",
    "pvf_changed_reinstall_policy": "服务端 PVF 已变化，请重新生成并安装无材料任务规则。",
    "invalid_json": "任务接口响应格式无效，请检查 DP2 接口版本。",
}
_UNKNOWN_OUTCOMES = {
    "result_unknown_refresh_first", "clear_failed_refresh_first", "quest_interface_error_refresh_first",
}


def _reason_text(value: Any) -> str:
    if isinstance(value, str):
        if value in _REASONS:
            return _REASONS[value]
        if any("\u4e00" <= character <= "\u9fff" for character in value):
            return value[:500]
    return "服务端返回了未识别的任务状态，请刷新并检查接口版本。"


class QuestResultUnknownError(RuntimeError):
    """The caller must refresh state before deciding on any further action."""

    def __init__(self, message: str, request_id: str):
        super().__init__(message)
        self.request_id = request_id


def _target(charac_no: int, uid: int, quest_id: int) -> dict[str, int]:
    values = {"charac_no": charac_no, "uid": uid, "quest_id": quest_id}
    for name, value in values.items():
        if type(value) is not int or not 1 <= value <= 2147483647:
            raise ValueError(f"{name} 必须是 1 到 2147483647 之间的整数。")
    return values


def _request_uuid(request_id: str | None) -> str:
    if request_id is None:
        return str(uuid4())
    if not isinstance(request_id, str):
        raise ValueError("request_id 必须是 UUID 字符串。")
    try:
        parsed = UUID(request_id)
    except (ValueError, AttributeError) as exc:
        raise ValueError("request_id 必须是 UUID 字符串。") from exc
    if str(parsed) != request_id:
        raise ValueError("request_id 必须采用小写、带连字符的标准 UUID 格式。")
    return request_id


def _validate_response(response: Any, target: dict[str, int]) -> dict[str, Any]:
    if not isinstance(response, dict):
        raise RuntimeError("DP2 返回了无效的任务响应。")
    if response.get("ok") is not True:
        reason = response.get("error") or response.get("reason")
        detail = _reason_text(reason)
        raise RuntimeError(f"单步任务操作被拒绝：{detail}")
    if response.get("online") is not True:
        raise RuntimeError("所选角色当前不在线，请进入目标角色后刷新任务。")
    for key in ("charac_no", "quest_id"):
        actual = response.get(key)
        if type(actual) is not int or actual != target[key]:
            raise RuntimeError("任务响应与所选角色或任务不一致，请刷新后重新选择。")
    # The bridge may include UID as additional evidence; do not accept a
    # conflicting value even though older protocol responses omit this field.
    if "uid" in response and (type(response["uid"]) is not int or response["uid"] != target["uid"]):
        raise RuntimeError("任务响应与所选账号不一致，请刷新后重新选择。")
    return response


def preview_one(charac_no: int, uid: int, quest_id: int) -> dict[str, Any]:
    """Ask the server whether one accepted quest is eligible; never complete it."""
    target = _target(charac_no, uid, quest_id)
    try:
        response = ops_service.call_dp2_bridge(
            {"action": "quest_step_preview", **target}, timeout=4.0, retry=False
        )
    except Exception as exc:
        raise RuntimeError("任务预检失败，请检查 DP2 连接后重新刷新；尚未发送完成请求。") from exc
    if response is None:
        raise RuntimeError("任务预检超时，请刷新后重新检查；尚未发送完成请求。")
    result = _validate_response(response, target)
    if type(result.get("allowed")) is not bool or not isinstance(result.get("reason"), str):
        raise RuntimeError("DP2 未返回有效的任务资格说明，已停止操作。")
    if result["allowed"] and (not isinstance(result.get("step_token"), str) or not result["step_token"].strip()):
        raise RuntimeError("DP2 未返回有效的单步预检凭证，已停止操作。")
    return {**result, "reason_code": result["reason"], "reason": _reason_text(result["reason"])}


def complete_one(
    charac_no: int,
    uid: int,
    quest_id: int,
    step_token: str,
    request_id: str | None = None,
) -> dict[str, Any]:
    """Complete exactly one previewed quest, with no rewards or automatic retry.

    A caller explicitly reconciling an existing operation must retain its UUID.
    A timeout is not proof of failure; read the current quest state first.
    """
    target = _target(charac_no, uid, quest_id)
    if not isinstance(step_token, str) or not step_token.strip():
        raise ValueError("请先完成任务预检，取得有效的 step_token。")
    operation_id = _request_uuid(request_id)
    unknown = "任务执行结果未知。请先刷新任务状态，不要重复点击或自动重试。"
    try:
        response = ops_service.call_dp2_bridge(
            {"action": "quest_step_complete", **target, "step_token": step_token, "request_id": operation_id},
            timeout=4.0,
            retry=False,
        )
    except Exception as exc:
        raise QuestResultUnknownError(unknown, operation_id) from exc
    if response is None:
        raise QuestResultUnknownError(f"任务请求超时，{unknown}", operation_id)
    # Explicit refusals are actionable. A malformed success cannot prove that
    # execution failed, so preserve the operation UUID for reconciliation.
    if isinstance(response, dict) and response.get("ok") is False:
        code = response.get("error") or response.get("reason")
        if isinstance(code, str) and code in _UNKNOWN_OUTCOMES:
            raise QuestResultUnknownError(f"{_reason_text(code)} {unknown}", operation_id)
        _validate_response(response, target)
    try:
        result = _validate_response(response, target)
        if result.get("request_id") != operation_id:
            raise RuntimeError("服务端未回显本次请求编号。")
        if type(result.get("changed_count")) is not int or result["changed_count"] != 1:
            raise RuntimeError("服务端未确认仅完成一个任务。")
        if result.get("cleared") is not True or result.get("reward_granted") is not False:
            raise RuntimeError("服务端未确认无奖励完成状态。")
    except RuntimeError as exc:
        raise QuestResultUnknownError(f"{exc} {unknown}", operation_id) from exc
    return dict(result)
