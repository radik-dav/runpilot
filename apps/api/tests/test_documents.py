import json
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from unittest.mock import patch

from test_api import LiveServerCase


class DocumentsApiTests(LiveServerCase):
    def upload(self, name="race.md", content=b"# Synthetic", **headers):
        query = urlencode({"collection": "demo", "filename": name})
        request = Request(self.base + "/api/v1/documents/upload?" + query, data=content,
                          method="PUT", headers={"Content-Type": "application/octet-stream", **headers})
        try:
            response = urlopen(request, timeout=5)
        except HTTPError as error:
            response = error
        with response:
            return response.status, json.load(response)

    def test_import_passes_filename_and_contents_to_index(self):
        def importer(index, collection, path):
            self.assertEqual(collection, "demo")
            self.assertEqual(path.name, "race.md")
            self.assertEqual(path.read_bytes(), b"# Synthetic")
            return {"document": path.name, "fragments": 1}

        with patch.dict("os.environ", {"RUNPILOT_DOCUMENT_DB_URL": "test"}), \
             patch("apps.api.documents.import_file", side_effect=importer):
            self.assertEqual(self.upload(), (200, {"document": "race.md", "fragments": 1}))

    def test_rejects_bad_file_and_cross_origin_before_indexing(self):
        with patch.dict("os.environ", {"RUNPILOT_DOCUMENT_DB_URL": "test"}), \
             patch("apps.api.documents.MAX_BYTES", 4), \
             patch("apps.api.documents.import_file") as importer:
            self.assertEqual(self.upload(name="race.txt")[0], 422)
            self.assertEqual(self.upload(content=b"12345")[0], 413)
            self.assertEqual(self.upload(Origin="https://example.test")[0], 403)
            importer.assert_not_called()
