import os
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
from PySide6.QtCore import QModelIndex
from PySide6.QtWidgets import QApplication

from questionnaire.forms import Box, Field, Form, FormStore, Option
from questionnaire.widgets import TemplateEditor


class TemplateEditorTest(unittest.TestCase):
    def test_replacing_and_reordering_options_preserves_labels_and_areas(self):
        if sys.platform != "win32":
            os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        app = QApplication.instance() or QApplication([])
        with TemporaryDirectory() as directory:
            store = FormStore(Path(directory) / "forms.sqlite3")
            first = Option("그렇다", Box(15, 18, 20, 25))
            second = Option("보통이다", Box(50, 18, 20, 25))
            last = Option("그렇지 않다", Box(85, 18, 20, 25))
            field = Field("만족도", "single", [first, second, last])
            reference = np.full((100, 130), 255, dtype=np.uint8)
            form_id = store.save(Form("기존 양식", True, [field], reference))
            editor = TemplateEditor(store.get(form_id), store, None)
            editor.options.setCurrentRow(0)
            self.assertTrue(editor.redraw_option.isEnabled())
            editor.redraw_option.click()
            replacement = Box(12, 14, 27, 32)
            editor.canvas.box_drawn.emit(replacement)
            self.assertEqual(editor.field().options, [Option(first.name, replacement), second, last])
            self.assertFalse(editor.redraw_option.isChecked())

            model = editor.options.model()
            root = QModelIndex()
            self.assertTrue(model.moveRows(root, 0, 1, root, 3))
            self.assertEqual(editor.option_name.text(), first.name)
            self.assertEqual(editor.options.item(2).text(), "3. 그렇다")
            self.assertTrue(model.moveRows(root, 1, 1, root, 0))
            app.processEvents()
            self.assertEqual(store.get(form_id).fields[0].options, [first, second, last])
            editor.save()
            self.assertEqual(store.get(form_id).fields[0].options, [last, second, Option(first.name, replacement)])
