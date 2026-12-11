"""Shared icon queue tests with controlled completion and no external resources."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from PIL import Image
from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtWidgets import QApplication, QWidget

from ui.components.icon_loader import IconLoader


class IconLoaderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.png = Path(self.temp.name) / "icon.png"
        Image.new("RGBA", (2, 2), (255, 0, 0, 255)).save(self.png)
        self.loader = IconLoader(capacity=2)
        self.owners = [QWidget(), QWidget()]
        self.requests = []
        patcher = patch("ui.components.icon_loader.run_async", side_effect=lambda fn, **kwargs: self.requests.append((fn, kwargs)))
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self):
        for obj in self.owners + [self.loader]:
            obj.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)

    def finish(self):
        paths = {key: (str(self.png), key[0].cache_revision) for key in self.loader._pending}
        self.requests[-1][1]["on_done"](paths)

    def test_shared_request_deduplicates_and_reads_one_sqlite_batch(self):
        received = []
        self.loader.request_many(self.owners[0], [1, 2], lambda i, pm: received.append((0, i)))
        self.loader.request_many(self.owners[1], [2, 3], lambda i, pm: received.append((1, i)))
        self.loader._drain()
        self.assertEqual(len(self.requests), 1)
        self.assertEqual(len(self.loader._pending), 3)
        connection = MagicMock()
        connection.__enter__.return_value = connection
        connection.execute.return_value.fetchall.return_value = [
            {"item_id": i, "icon_path": f"item/{i}.img", "frame_no": 0} for i in (1, 2, 3)
        ]
        with patch("ui.components.icon_loader.db_local.get_conn", return_value=connection) as connect, patch("ui.components.icon_loader.studio_service.icon_resolver.get_icon_png", return_value=self.png) as resolve:
            paths = self.requests[0][0]()
            connect.assert_called_once()
            connection.execute.assert_called_once()
            self.assertEqual(connection.execute.call_args.args[1], [1, 2, 3])
            self.assertEqual(resolve.call_count, 3)
        self.requests[0][1]["on_done"](paths)
        self.assertEqual(received, [(0, 1), (0, 2), (1, 2), (1, 3)])

    def test_lru_keeps_recently_read_icon(self):
        self.loader.request_many(self.owners[0], [1, 2], lambda *_: None)
        self.loader._drain()
        self.finish()
        self.assertIsNotNone(self.loader.get(1))
        self.loader.request_many(self.owners[0], [3], lambda *_: None)
        self.loader._drain()
        self.finish()
        self.assertEqual(len(self.loader._cache), 2)
        self.assertIsNotNone(self.loader.get(1))
        self.assertIsNone(self.loader.get(2))

    def test_closed_owner_and_obsolete_generation_are_not_called(self):
        received = []
        active = True
        self.loader.request_many(self.owners[0], [1], lambda *_: received.append("closed"))
        self.loader.request_many(self.owners[1], [1], lambda *_: received.append("stale"), valid=lambda: active)
        self.loader._drain()
        self.owners[0]._requests_closed = True
        active = False
        self.finish()
        self.assertEqual(received, [])

    def test_old_resource_revision_is_not_relabelled_or_delivered(self):
        # A small identity-hashable resolver stand-in makes the revision race explicit.
        class Resolver:
            cache_revision = "first"
        resolver = Resolver()
        received = []
        with patch("ui.components.icon_loader.studio_service.icon_resolver", resolver):
            self.loader.request_many(self.owners[0], [1], lambda *_: received.append(True))
            self.loader._drain()
            paths = {key: (str(self.png), "first") for key in self.loader._pending}
            resolver.cache_revision = "second"
            self.requests[0][1]["on_done"](paths)
            self.assertEqual(received, [])
            self.assertIsNone(self.loader.get(1))
            self.assertFalse(self.loader._pending)

    def test_consumer_exception_does_not_strand_queue_or_other_waiters(self):
        received = []
        def broken(*_):
            raise RuntimeError("intentional test callback")
        self.loader.request_many(self.owners[0], range(1, 26), broken)
        self.loader.request_many(self.owners[1], [1], lambda i, _pm: received.append(i))
        self.loader._drain()
        self.assertEqual(len(self.requests), 2)
        paths = {key: (str(self.png), key[0].cache_revision) for key in self.loader._pending}
        with patch("ui.components.icon_loader.sys.excepthook") as report:
            self.requests[0][1]["on_done"](paths)
            self.assertEqual(report.call_count, 12)
        self.assertEqual(received, [1])
        self.assertEqual(len(self.requests), 3)
        self.assertEqual(len(self.loader._pending), 13)


if __name__ == "__main__":
    unittest.main()
