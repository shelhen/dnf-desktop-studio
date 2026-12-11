"""Single quest bridge contracts; all transport calls are mocked."""

from __future__ import annotations

import unittest
from unittest.mock import patch
from uuid import UUID

from core import quest_service


class QuestServiceTests(unittest.TestCase):
    target = {"charac_no": 91, "uid": 7, "quest_id": 123}
    request_id = "d86f4ea1-4569-4321-8cd6-9e8c40d4aca0"

    def preview(self, **changes):
        return {"ok": True, "online": True, **self.target, "allowed": True,
                "reason": "仅完成当前已接取任务，无奖励", "step_token": "fixture-step", **changes}

    def completed(self, **changes):
        return {"ok": True, "online": True, **self.target, "request_id": self.request_id,
                "changed_count": 1, "cleared": True, "reward_granted": False, **changes}

    def complete(self, **changes):
        args = {**self.target, "step_token": "fixture-step", "request_id": self.request_id, **changes}
        return quest_service.complete_one(**args)

    def test_preview_sends_one_read_only_request_with_exact_target(self):
        with patch.object(quest_service.ops_service, "call_dp2_bridge", return_value=self.preview()) as bridge:
            result = quest_service.preview_one(**self.target)
        self.assertTrue(result["allowed"])
        self.assertEqual(result["step_token"], "fixture-step")
        bridge.assert_called_once_with({"action": "quest_step_preview", **self.target}, timeout=4.0, retry=False)

    def test_preview_denial_preserves_reason_without_sending_completion(self):
        response = self.preview(allowed=False, reason="材料条件未确认")
        del response["step_token"]
        with patch.object(quest_service.ops_service, "call_dp2_bridge", return_value=response) as bridge:
            result = quest_service.preview_one(**self.target)
        self.assertFalse(result["allowed"])
        self.assertEqual(result["reason"], "材料条件未确认")
        self.assertEqual(bridge.call_count, 1)

    def test_preview_protocol_reason_codes_have_chinese_explanations(self):
        for code, allowed, expected in (
            ("verified_plain_dialogue", True, "无材料"),
            ("materials_or_conditions_unverified", False, "暂不支持"),
        ):
            with self.subTest(code=code), patch.object(quest_service.ops_service, "call_dp2_bridge", return_value=self.preview(allowed=allowed, reason=code)):
                result = quest_service.preview_one(**self.target)
            self.assertEqual(result["reason_code"], code)
            self.assertIn(expected, result["reason"])
            self.assertNotIn(code, result["reason"])

    def test_preview_requires_explicit_permission_reason_and_token(self):
        for changes in ({"allowed": 1}, {"allowed": "true"}, {"reason": None},
                        {"step_token": None}, {"step_token": " "}, {"step_token": True}):
            with self.subTest(changes=changes), patch.object(quest_service.ops_service, "call_dp2_bridge", return_value=self.preview(**changes)):
                with self.assertRaises(RuntimeError):
                    quest_service.preview_one(**self.target)

    def test_preview_rejects_error_offline_malformed_and_changed_target(self):
        responses = [[], {}, self.preview(ok=False, error="denied"), self.preview(ok=1),
                     self.preview(online=False), self.preview(charac_no=92), self.preview(quest_id=124),
                     self.preview(charac_no="91"), self.preview(quest_id=True), self.preview(uid=8)]
        for response in responses:
            with self.subTest(response=response), patch.object(quest_service.ops_service, "call_dp2_bridge", return_value=response):
                with self.assertRaises(RuntimeError):
                    quest_service.preview_one(**self.target)

    def test_targets_require_strict_positive_integers_before_transport(self):
        for name in self.target:
            for value in (True, False, 0, -1, 1.5, "7", None, 2147483648):
                target = {**self.target, name: value}
                with self.subTest(name=name, value=value), patch.object(quest_service.ops_service, "call_dp2_bridge") as bridge:
                    with self.assertRaises(ValueError):
                        quest_service.preview_one(**target)
                    with self.assertRaises(ValueError):
                        quest_service.complete_one(**target, step_token="fixture-step")
                    bridge.assert_not_called()

    def test_completion_requires_token_and_uuid_before_transport(self):
        for changes in ({"step_token": ""}, {"step_token": " "}, {"step_token": True},
                        {"request_id": "not-a-uuid"}, {"request_id": True}, {"request_id": ""}):
            with self.subTest(changes=changes), patch.object(quest_service.ops_service, "call_dp2_bridge") as bridge:
                with self.assertRaises(ValueError):
                    self.complete(**changes)
                bridge.assert_not_called()

    def test_completion_sends_only_one_exact_command_and_keeps_acknowledgement(self):
        response = self.completed(message="已完成当前一步")
        with patch.object(quest_service.ops_service, "call_dp2_bridge", return_value=response) as bridge:
            result = self.complete()
        self.assertEqual(result, response)
        bridge.assert_called_once_with(
            {"action": "quest_step_complete", **self.target, "step_token": "fixture-step", "request_id": self.request_id},
            timeout=4.0, retry=False,
        )

    def test_generated_request_id_is_uuid_and_matches_response(self):
        def acknowledge(payload, **kwargs):
            UUID(payload["request_id"])
            return self.completed(request_id=payload["request_id"])
        with patch.object(quest_service.ops_service, "call_dp2_bridge", side_effect=acknowledge) as bridge:
            result = self.complete(request_id=None)
        self.assertEqual(result["request_id"], bridge.call_args.args[0]["request_id"])
        self.assertEqual(bridge.call_count, 1)

    def test_explicit_replay_preserves_uuid_and_accepts_cached_success(self):
        with patch.object(quest_service.ops_service, "call_dp2_bridge", return_value=self.completed(replayed=True)) as bridge:
            first = self.complete()
            second = self.complete()
        self.assertTrue(first["replayed"])
        self.assertTrue(second["replayed"])
        self.assertEqual([c.args[0]["request_id"] for c in bridge.call_args_list], [self.request_id, self.request_id])
        self.assertTrue(all(c.kwargs["retry"] is False for c in bridge.call_args_list))

    def test_completion_rejects_unverified_or_multiple_changes_as_unknown(self):
        changes = ({"charac_no": 92}, {"quest_id": 124}, {"online": False},
                   {"request_id": "different"}, {"changed_count": 0}, {"changed_count": 2},
                   {"changed_count": True}, {"changed_count": "1"}, {"cleared": False},
                   {"cleared": 1}, {"reward_granted": True}, {"reward_granted": 0})
        for change in changes:
            with self.subTest(change=change), patch.object(quest_service.ops_service, "call_dp2_bridge", return_value=self.completed(**change)) as bridge:
                with self.assertRaises(quest_service.QuestResultUnknownError) as caught:
                    self.complete()
                self.assertEqual(caught.exception.request_id, self.request_id)
                self.assertIn("先刷新", str(caught.exception))
                self.assertEqual(bridge.call_count, 1)

    def test_missing_success_fields_are_not_silently_defaulted(self):
        for key in ("charac_no", "quest_id", "request_id", "changed_count", "cleared", "reward_granted", "ok", "online"):
            response = self.completed()
            del response[key]
            with self.subTest(key=key), patch.object(quest_service.ops_service, "call_dp2_bridge", return_value=response):
                with self.assertRaises(quest_service.QuestResultUnknownError):
                    self.complete()

    def test_explicit_server_refusal_is_not_reported_as_success(self):
        with patch.object(quest_service.ops_service, "call_dp2_bridge", return_value={"ok": False, "error": "材料条件发生变化"}) as bridge:
            with self.assertRaisesRegex(RuntimeError, "材料条件发生变化"):
                self.complete()
        self.assertEqual(bridge.call_count, 1)

    def test_explicit_unknown_result_codes_keep_uuid_and_never_retry(self):
        for code in ("result_unknown_refresh_first", "clear_failed_refresh_first", "quest_interface_error_refresh_first"):
            with self.subTest(code=code), patch.object(quest_service.ops_service, "call_dp2_bridge", return_value={"ok": False, "error": code}) as bridge:
                with self.assertRaises(quest_service.QuestResultUnknownError) as caught:
                    self.complete()
                self.assertEqual(caught.exception.request_id, self.request_id)
                self.assertIn("结果未知", str(caught.exception))
                self.assertNotIn(code, str(caught.exception))
                self.assertEqual(bridge.call_count, 1)

    def test_known_refusal_codes_are_translated_to_chinese(self):
        for code, expected in (("preview_expired", "预检已过期"), ("request_id_conflict", "其他任务"),
                               ("policy_unavailable", "规则尚未安装"), ("receipt_write_failed", "尚未执行")):
            with self.subTest(code=code), patch.object(quest_service.ops_service, "call_dp2_bridge", return_value={"ok": False, "error": code}):
                with self.assertRaises(RuntimeError) as caught:
                    self.complete()
                self.assertNotIsInstance(caught.exception, quest_service.QuestResultUnknownError)
                self.assertIn(expected, str(caught.exception))
                self.assertNotIn(code, str(caught.exception))

    def test_completion_timeout_and_transport_failure_never_retry(self):
        for kwargs in ({"return_value": None}, {"side_effect": TimeoutError("fixture")}, {"return_value": []}):
            with self.subTest(kwargs=kwargs), patch.object(quest_service.ops_service, "call_dp2_bridge", **kwargs) as bridge:
                with self.assertRaises(quest_service.QuestResultUnknownError) as caught:
                    self.complete()
                self.assertEqual(caught.exception.request_id, self.request_id)
                self.assertIn("结果未知", str(caught.exception))
                self.assertIn("不要重复点击或自动重试", str(caught.exception))
                self.assertEqual(bridge.call_count, 1)
                self.assertFalse(bridge.call_args.kwargs["retry"])

    def test_preview_timeout_never_sends_a_completion(self):
        for kwargs in ({"return_value": None}, {"side_effect": TimeoutError("fixture")}):
            with self.subTest(kwargs=kwargs), patch.object(quest_service.ops_service, "call_dp2_bridge", **kwargs) as bridge:
                with self.assertRaisesRegex(RuntimeError, "尚未发送完成请求"):
                    quest_service.preview_one(**self.target)
                self.assertEqual(bridge.call_count, 1)
                self.assertEqual(bridge.call_args.args[0]["action"], "quest_step_preview")


if __name__ == "__main__":
    unittest.main()
