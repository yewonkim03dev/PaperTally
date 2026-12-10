import json
import os
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from PySide6.QtCore import QSettings
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialogButtonBox

from questionnaire.handwriting import MODEL, Handwriting, HandwritingError, read_server_config, save_local_only
from questionnaire.window import OllamaSettings


class HandwritingTest(unittest.TestCase):
    def test_local_only_preserves_existing_config_and_leaves_invalid_files_intact(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / ".ollama" / "server.json"
            save_local_only(path, True)
            self.assertTrue(read_server_config(path)["disable_ollama_cloud"])
            path.write_text(json.dumps({"other": {"setting": 3}, "disable_ollama_cloud": False}), encoding="utf-8")
            save_local_only(path, True)
            self.assertEqual(read_server_config(path), {"other": {"setting": 3}, "disable_ollama_cloud": True})
            saved = path.read_bytes()
            with patch("questionnaire.handwriting.os.replace", side_effect=OSError("write failed")):
                with self.assertRaises(OSError):
                    save_local_only(path, False)
            self.assertEqual(path.read_bytes(), saved)
            self.assertEqual(list(path.parent.iterdir()), [path])
            path.write_text("{invalid", encoding="utf-8")
            with self.assertRaises(HandwritingError):
                save_local_only(path, False)
            self.assertEqual(path.read_text(encoding="utf-8"), "{invalid")

    def test_model_download_handles_large_layers_and_local_port(self):
        response = Mock(status=200)
        response.readline.side_effect = [
            json.dumps({"status": "pulling layer", "total": 4000000000, "completed": 3000000000}).encode() + b"\n",
            b'{"status":"success"}\n',
        ]
        progress = Mock()
        with patch("questionnaire.handwriting.http.client.HTTPConnection") as connection:
            connection.return_value.getresponse.return_value = response
            self.assertTrue(Handwriting(11435).download(lambda: False, progress))
            connection.assert_called_once_with("127.0.0.1", 11435, timeout=3)
            method, route, payload, _ = connection.return_value.request.call_args.args
            self.assertEqual((method, route), ("POST", "/api/pull"))
            self.assertEqual(json.loads(payload), {"model": MODEL, "stream": True})
            self.assertEqual(progress.call_args_list[0].args[1:], (750, 1000))
            connection.return_value.close.assert_called_once()

    def test_cancel_incomplete_and_failed_model_downloads(self):
        for payload, message in ((b"", "완료되기"), (b'{"error":"disk full"}\n', "disk full")):
            with self.subTest(payload=payload), patch("questionnaire.handwriting.http.client.HTTPConnection") as connection:
                response = connection.return_value.getresponse.return_value
                response.status = 200
                response.readline.return_value = payload
                with self.assertRaisesRegex(HandwritingError, message):
                    Handwriting().download(lambda: False, lambda *_: None)
                connection.return_value.close.assert_called_once()
        with patch("questionnaire.handwriting.http.client.HTTPConnection") as connection:
            self.assertFalse(Handwriting().download(lambda: True, lambda *_: None))
            connection.assert_not_called()

    def test_model_download_button_and_saved_local_settings(self):
        if sys.platform != "win32":
            os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        app = QApplication.instance() or QApplication([])
        with TemporaryDirectory() as directory:
            root = Path(directory)
            settings = QSettings(str(root / "settings.ini"), QSettings.Format.IniFormat)
            with patch("questionnaire.window.Path.home", return_value=root):
                dialog = OllamaSettings(settings, None)
            try:
                dialog.show()
                dialog.port.setValue(11435)
                dialog.cloud.setChecked(True)

                def download(client, stopping, progress):
                    self.assertEqual(client.port, 11435)
                    progress("다운로드 중", 750, 1000)
                    return True

                with patch.object(Handwriting, "download", download):
                    dialog.download.click()
                    for _ in range(500):
                        app.processEvents()
                        if dialog.task is None:
                            break
                        QTest.qWait(10)
                    self.assertIsNone(dialog.task)
                    self.assertIn("완료", dialog.status.text())
                dialog.buttons.button(QDialogButtonBox.StandardButton.Save).click()
                self.assertEqual(settings.value("ollama_port", 0, int), 11435)
                self.assertTrue(read_server_config(root / ".ollama" / "server.json")["disable_ollama_cloud"])
            finally:
                if dialog.task is not None:
                    dialog.task.requestInterruption()
                    dialog.task.wait(20000)
                    app.processEvents()
                dialog.close()

    def test_closing_during_download_cancels_before_dismissing_the_dialog(self):
        if sys.platform != "win32":
            os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        app = QApplication.instance() or QApplication([])
        with TemporaryDirectory() as directory:
            root = Path(directory)
            settings = QSettings(str(root / "settings.ini"), QSettings.Format.IniFormat)
            with patch("questionnaire.window.Path.home", return_value=root):
                dialog = OllamaSettings(settings, None)

            def download(client, stopping, progress):
                while not stopping():
                    QTest.qSleep(5)
                return False

            try:
                dialog.show()
                dialog.cloud.setChecked(True)
                with patch.object(Handwriting, "download", download):
                    dialog.download.click()
                    dialog.close()
                    for _ in range(500):
                        app.processEvents()
                        if dialog.task is None:
                            break
                        QTest.qWait(10)
                    self.assertIsNone(dialog.task)
                    self.assertFalse(dialog.isVisible())
                    self.assertFalse((root / ".ollama" / "server.json").exists())
            finally:
                if dialog.task is not None:
                    dialog.task.requestInterruption()
                    dialog.task.wait(20000)
                    app.processEvents()
                dialog.close()


if __name__ == "__main__":
    unittest.main()
