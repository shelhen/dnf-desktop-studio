"""Backup credential handling and failure tests; SSH is always mocked."""
from __future__ import annotations

import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from core import ops_service


class BackupConfigTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix="dnf-backup-test-")
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        # Synthetic fixture only, never read the user's actual configuration.
        self.server = {"host": "database.example.invalid", "mysql_port": 3333,
                       "mysql_user": "fixture_user", "mysql_password": "fixture_password"}
        self.config = {"server": self.server}
        for target, value in (("BACKUP_DIR", self.root), ("load_config", Mock(return_value=self.config))):
            patcher = patch.object(ops_service, target, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def ssh(self, payload=b"-- MySQL dump\nSELECT 1;\n", errors=b"", exit_code=0):
        channel = Mock()
        channel.recv_exit_status.return_value = exit_code
        stdin = Mock()
        stdin.channel = channel
        stdout, stderr = io.BytesIO(payload), io.BytesIO(errors)
        stdout.channel = channel
        stderr.channel = channel
        client = Mock()
        client.exec_command.return_value = (stdin, stdout, stderr)
        return client, channel, stdin, stdout, stderr

    def test_credentials_go_to_stdin_only_and_sql_bytes_are_preserved(self):
        password = 'dummy "quote" \\path # ; $(not-a-command)\n[next-group]\tend\r'
        self.server["mysql_password"] = password
        sql = b"-- MySQL dump\nINSERT INTO sample VALUES ('\xff\x80');\n"
        client, channel, stdin, stdout, stderr = self.ssh(sql)
        with patch.object(ops_service, "_get_persistent_ssh", return_value=client), patch.object(ops_service, "_ssh_exec") as generic_exec:
            result = ops_service.create_backup("mysql")
        command = client.exec_command.call_args.args[0]
        for value in (password, self.server["mysql_user"], self.server["host"]):
            self.assertNotIn(value, command)
        self.assertIn("umask 077", command)
        self.assertIn('chmod 600 "$defaults_file"', command)
        self.assertIn("trap", command)
        self.assertIn('mysqldump --defaults-file="$defaults_file"', command)
        self.assertIn("--default-character-set=latin1", command)
        sent = stdin.write.call_args.args[0].decode("utf-8")
        self.assertEqual(len(sent.splitlines()), 5)
        self.assertIn('host="database.example.invalid"', sent)
        self.assertIn('port="3333"', sent)
        self.assertIn('user="fixture_user"', sent)
        self.assertIn('password="dummy \\"quote\\" \\\\path # ; $(not-a-command)\\n[next-group]\\tend\\r"', sent)
        self.assertEqual((self.root / result["file"]).read_bytes(), sql)
        self.assertEqual(result["exit_code"], 0)
        self.assertFalse(result["has_warnings"])
        self.assertFalse(list(self.root.glob("*.tmp")))
        channel.shutdown_write.assert_called_once()
        channel.recv_exit_status.assert_called_once()
        stdin.close.assert_called_once()
        self.assertTrue(stdout.closed and stderr.closed)
        generic_exec.assert_not_called()

    def test_nonzero_or_missing_exit_status_never_publishes_partial_sql(self):
        for status in (1, 127, -1):
            with self.subTest(status=status):
                client, channel, stdin, stdout, stderr = self.ssh(b"partial sql", b"remote diagnostic fixture_password", status)
                with patch.object(ops_service, "_get_persistent_ssh", return_value=client), self.assertRaises(RuntimeError) as failure:
                    ops_service.create_backup("mysql")
                self.assertIn(str(status), str(failure.exception))
                self.assertNotIn(self.server["mysql_password"], str(failure.exception))
                self.assertNotIn("remote diagnostic", str(failure.exception))
                self.assertEqual(list(self.root.iterdir()), [])
                channel.recv_exit_status.assert_called_once()

    def test_empty_success_is_rejected(self):
        client, *_ = self.ssh(b"", b"", 0)
        with patch.object(ops_service, "_get_persistent_ssh", return_value=client), self.assertRaisesRegex(RuntimeError, "空内容"):
            ops_service.create_backup("mysql")
        self.assertEqual(list(self.root.iterdir()), [])

    def test_remote_warning_is_not_mixed_into_sql_or_returned(self):
        client, *_ = self.ssh(b"-- MySQL dump\nSELECT 1;\n", b"warning contains fixture_password", 0)
        with patch.object(ops_service, "_get_persistent_ssh", return_value=client):
            result = ops_service.create_backup("mysql")
        self.assertTrue(result["has_warnings"])
        self.assertNotIn("fixture_password", repr(result))
        self.assertNotIn(b"warning", (self.root / result["file"]).read_bytes())

    def test_connection_exception_is_redacted_and_not_retried(self):
        with patch.object(ops_service, "_get_persistent_ssh", side_effect=RuntimeError("diagnostic fixture_password")) as connect, self.assertRaises(RuntimeError) as failure:
            ops_service.create_backup("mysql")
        self.assertNotIn("fixture_password", str(failure.exception))
        self.assertNotIn("diagnostic", str(failure.exception))
        connect.assert_called_once()
        self.assertEqual(list(self.root.iterdir()), [])

    def test_stream_failure_closes_channel_and_discards_partial_output(self):
        client, channel, stdin, stdout, stderr = self.ssh()
        failing_stdout = Mock()
        failing_stdout.channel = channel
        failing_stdout.read.side_effect = OSError("stream diagnostic fixture_password")
        client.exec_command.return_value = (stdin, failing_stdout, stderr)
        with patch.object(ops_service, "_get_persistent_ssh", return_value=client), self.assertRaises(RuntimeError) as failure:
            ops_service.create_backup("mysql")
        self.assertNotIn("fixture_password", str(failure.exception))
        self.assertTrue(channel.close.called)
        failing_stdout.close.assert_called_once()
        self.assertEqual(list(self.root.iterdir()), [])

    def test_invalid_configuration_is_rejected_before_ssh(self):
        for updates in ({"mysql_user": ""}, {"host": ""}, {"mysql_port": 0},
                        {"mysql_port": 65536}, {"mysql_port": "invalid"}, {"mysql_password": "dummy\x00value"}):
            with self.subTest(keys=list(updates)), patch.dict(self.server, updates), patch.object(ops_service, "_get_persistent_ssh") as connect:
                with self.assertRaises(ValueError):
                    ops_service.create_backup("mysql")
                connect.assert_not_called()
        self.assertEqual(list(self.root.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
