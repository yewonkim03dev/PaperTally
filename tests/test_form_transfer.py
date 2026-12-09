import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from questionnaire.form_transfer import export_form, read_form
from questionnaire.forms import Box, Field, Form, FormStore, Option


def sample_form() -> Form:
    reference = np.arange(64 * 80, dtype=np.uint8).reshape((64, 80))
    fields = [
        Field("만족도", "single", [Option("매우 만족", Box(4, 5, 21, 18))]),
        Field("의견", "text", [Option("", Box(5, 30, 64, 24))]),
    ]
    return Form("만족도 설문지", False, fields, reference)


class FormTransferTest(unittest.TestCase):
    def test_deleting_a_form_only_removes_the_matching_record(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            store = FormStore(root / "forms.db")
            form = sample_form()
            other = sample_form()
            other.name = "다른 양식"
            kept = store.save(other)
            deleted = store.save(form)
            package = root / "설문 양식.qform"
            export_form(package, store.get(deleted))

            with self.assertRaises(ValueError):
                store.delete(deleted, other.name)
            store.delete(deleted, form.name)
            self.assertEqual(store.entries(), [(kept, other.name)])

            restored = store.save(read_form(package))
            self.assertEqual(store.get(restored).fields, form.fields)

    def test_round_trip_in_another_database_preserves_images_and_regions(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            source = FormStore(root / "source.db")
            saved = sample_form()
            form_id = source.save(saved)
            package = root / "설문 양식.qform"
            export_form(package, source.get(form_id))

            target = FormStore(root / "target.db")
            existing = sample_form()
            existing.blank = True
            existing_id = target.save(existing)
            for number in (2, 3):
                incoming = read_form(package)
                self.assertIsNone(incoming.id)
                imported_id = target.save(incoming, rename_on_duplicate=True)
                self.assertNotEqual(imported_id, existing_id)
                restored = target.get(imported_id)
                self.assertEqual(restored.name, f"{saved.name} ({number})")
                self.assertEqual(restored.blank, saved.blank)
                self.assertEqual(restored.fields, saved.fields)
                np.testing.assert_array_equal(restored.reference, saved.reference)
            self.assertTrue(target.get(existing_id).blank)

    def test_rejects_unknown_version_invalid_regions_and_truncated_image(self):
        with TemporaryDirectory() as directory:
            package = Path(directory) / "invalid.qform"
            export_form(package, sample_form())
            valid_data = package.read_text(encoding="utf-8")

            for key, value, message in (
                ("version", 500, "버전"),
                ("reference_png", "aGVsbG8=", "기준 이미지"),
            ):
                with self.subTest(key=key):
                    data = json.loads(valid_data)
                    data[key] = value
                    package.write_text(json.dumps(data), encoding="utf-8")
                    with self.assertRaisesRegex(ValueError, message):
                        read_form(package)

            data = json.loads(valid_data)
            data["fields"][0]["options"][0]["box"]["x"] = 1000
            package.write_text(json.dumps(data), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "영역"):
                read_form(package)
