import io
import json
import unittest
from unittest.mock import Mock, MagicMock, patch

from core import ops_service
from tools.install_quest_bridge import integrate_bridge, _is_current_deployment, _backup_file, _assert_remote_unchanged, ANCHOR, RELOAD_ANCHOR, MARKER


class QuestBridgeTransportTests(unittest.TestCase):
    def test_wire_id_survives_legacy_lua_fourteen_digit_json_encoder(self):
        request = {}
        writer = MagicMock()
        writer.__enter__.return_value = writer
        writer.write.side_effect = lambda raw: request.update(json.loads(raw))
        sftp = Mock()

        def open_file(path, mode):
            if mode == 'w':
                return writer
            legacy_id = float(format(request['id'], '.14g'))
            return io.BytesIO(json.dumps({'id': legacy_id, 'ok': True}).encode())

        sftp.open.side_effect = open_file
        with patch.object(ops_service, '_get_persistent_sftp', return_value=sftp), patch.object(ops_service.uuid, 'uuid4', return_value=Mock(int=(1 << 90)-1)):
            result = ops_service.call_dp2_bridge({'action': 'studio_capabilities', 'id': -9})
        self.assertTrue(result['ok'])
        self.assertGreaterEqual(request['id'], 0)
        self.assertLess(request['id'], 1 << 31)

    def test_mutations_are_never_retried_after_connection_failure(self):
        for action in ('quest_step_complete', 'quest_ready', 'quest_skip', 'quest_restore'):
            with self.subTest(action=action), patch.object(ops_service, '_get_persistent_sftp', side_effect=OSError('lost')) as connect, patch.object(ops_service, '_close_persistent_ssh'):
                self.assertIsNone(ops_service.call_dp2_bridge({'action': action}))
                self.assertEqual(connect.call_count, 1)

    def test_read_retry_can_be_disabled(self):
        for retry, count in ((True, 2), (False, 1)):
            with self.subTest(retry=retry), patch.object(ops_service, '_get_persistent_sftp', side_effect=OSError('lost')) as connect, patch.object(ops_service, '_close_persistent_ssh'):
                self.assertIsNone(ops_service.call_dp2_bridge({'action': 'quest_list'}, retry=retry))
                self.assertEqual(connect.call_count, count)


class QuestBridgeInstallerTests(unittest.TestCase):
    def test_backup_write_failure_cannot_be_mistaken_for_missing_original(self):
        sftp = Mock()
        sftp.open.side_effect = [io.BytesIO(b'original script'), FileNotFoundError('backup directory missing')]
        with self.assertRaises(FileNotFoundError):
            _backup_file(sftp, '/original', '/backup/original')
        self.assertEqual(sftp.open.call_count, 2)

    def test_missing_original_does_not_create_a_fake_backup(self):
        sftp = Mock()
        sftp.open.side_effect = FileNotFoundError('original missing')
        self.assertIsNone(_backup_file(sftp, '/original', '/backup/original'))
        self.assertEqual(sftp.open.call_count, 1)

    def test_concurrent_remote_edit_refuses_replacement(self):
        sftp = Mock()
        sftp.open.return_value = io.BytesIO(b'user edit')
        with self.assertRaises(RuntimeError):
            _assert_remote_unchanged(sftp, {'/bridge': b'old snapshot'})

    def test_old_bridge_response_cannot_confirm_a_new_hot_reload(self):
        expected = 'current-installation'
        for value in (None, {}, {'ok': True, 'protocol': 1, 'quest_step': True},
                      {'ok': True, 'protocol': 1, 'deployment_id': 'previous-installation'},
                      {'ok': False, 'protocol': 1, 'deployment_id': expected}):
            self.assertFalse(_is_current_deployment(value, expected))
        self.assertTrue(_is_current_deployment({'ok': True, 'protocol': 1, 'deployment_id': expected}, expected))

    def test_preserves_encoding_and_other_code_and_installs_once(self):
        for encoding in ('utf-8', 'gb18030'):
            text = '-- 原脚本\r\n' + RELOAD_ANCHOR + '\r\n' + ANCHOR + '\r\n-- tail\r\n'
            result = integrate_bridge(text.encode(encoding))
            decoded = result.decode(encoding)
            self.assertIn('-- 原脚本\r\n', decoded)
            self.assertTrue(decoded.endswith('-- tail\r\n'))
            self.assertEqual(decoded.count(MARKER), 1)
            self.assertIn('package.loaded["desktop_studio.quest_step"] = nil', decoded)
            self.assertEqual(result, integrate_bridge(result))

    def test_unknown_or_ambiguous_source_is_rejected(self):
        for text in ('nothing', ANCHOR, RELOAD_ANCHOR + '\n' + ANCHOR * 2):
            with self.subTest(text=text), self.assertRaises(RuntimeError):
                integrate_bridge(text.encode())


if __name__ == '__main__':
    unittest.main()
