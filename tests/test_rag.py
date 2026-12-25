from __future__ import annotations

import base64
import tempfile
import unittest
import zipfile
from pathlib import Path

from lokal_rag.config import AppConfig
from lokal_rag.documents import DocumentProcessor, chunk_text
from lokal_rag.engine import RAGEngine


PNG_BYTES = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)


class FakeVisionProvider:
    def __init__(self):
        self.calls = 0

    def describe_image(self, model, image, prompt):
        self.calls += 1
        return "Ein Schaltplan mit zwei beschrifteten Anschluessen."


class FakeEmbeddingProvider:
    def __init__(self):
        self.calls = 0

    def embed(self, model, texts):
        self.calls += 1
        return [[1.0, 0.0] for _ in texts]


class FakeRegistry:
    def __init__(self, provider):
        self.provider = provider

    def get(self, name, **kwargs):
        return self.provider


class RAGTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.config = AppConfig(data_dir=self.root / "data")
        self.engine = RAGEngine(self.config)

    def tearDown(self):
        self.engine.db.close()
        self.temp.cleanup()

    def import_text(self, name, text, application):
        path = self.root / name
        path.write_text(text, encoding="utf-8")
        return self.engine.import_file(
            path, application=application, describe_images=False, use_ocr=False
        )

    def test_retrieval_and_application_filter(self):
        self.import_text("skima.txt", "Skima benötigt eine signierte Zeichnung.", "Skima")
        self.import_text("cad.txt", "CAD exportiert eine signierte Zeichnung als PDF.", "CAD")
        result = self.engine.ask(
            "Wer exportiert PDF?", application="CAD", model="", top_k=5
        )
        self.assertEqual(result["mode"], "retrieval_only")
        self.assertTrue(result["sources"])
        self.assertEqual({source["application"] for source in result["sources"]}, {"CAD"})
        self.assertIn("CAD", result["answer"])

    def test_fts_input_is_treated_as_text(self):
        self.import_text("safe.txt", "Normale Dokumentation mit Suchbegriffen.", "App")
        result = self.engine.search('" OR [ungültig] *', application="App")
        self.assertIsInstance(result, list)

    def test_chunking_has_overlap_and_no_empty_pieces(self):
        pieces = chunk_text("Wort " * 2000, max_chars=300, overlap=60)
        self.assertGreater(len(pieces), 1)
        self.assertTrue(all(piece.strip() for piece in pieces))
        self.assertLessEqual(max(len(piece) for piece in pieces), 300)

    def test_docx_text_and_embedded_image(self):
        path = self.root / "minimal.docx"
        document_xml = """<?xml version="1.0" encoding="UTF-8"?>
        <w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"
         xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"
         xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">
         <w:body><w:p><w:r><w:t>Technische Dokumentation</w:t></w:r></w:p>
         <w:p><w:r><w:drawing><a:blip r:embed="rIdImage"/></w:drawing></w:r></w:p></w:body>
        </w:document>"""
        rels_xml = """<?xml version="1.0" encoding="UTF-8"?>
        <Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
         <Relationship Id="rIdImage" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/image" Target="media/image1.png"/>
        </Relationships>"""
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("word/document.xml", document_xml)
            archive.writestr("word/_rels/document.xml.rels", rels_xml)
            archive.writestr("word/media/image1.png", PNG_BYTES)
        result = self.engine.import_file(
            path, application="Technik", describe_images=False, use_ocr=False
        )
        self.assertTrue(result["ok"])
        self.assertEqual(result["images"], 1)
        self.assertGreaterEqual(result["chunks"], 2)

    def test_odt_text_and_image(self):
        path = self.root / "minimal.odt"
        content_xml = """<?xml version="1.0" encoding="UTF-8"?>
        <office:document-content xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0"
         xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0">
         <office:body><office:text><text:p>ODT Prüfvermerk</text:p></office:text></office:body>
        </office:document-content>"""
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("content.xml", content_xml)
            archive.writestr("Pictures/image1.png", PNG_BYTES)
        extracted = DocumentProcessor().extract(path)
        self.assertEqual(extracted.blocks[0].text, "ODT Prüfvermerk")
        self.assertEqual(len(extracted.images), 1)

    def test_vision_description_is_cached_and_searchable(self):
        self.engine.db.close()
        provider = FakeVisionProvider()
        self.engine = RAGEngine(self.config, providers=FakeRegistry(provider))
        engine = self.engine
        first = self.root / "first.png"
        second = self.root / "second.png"
        first.write_bytes(PNG_BYTES)
        second.write_bytes(PNG_BYTES)
        options = dict(
            application="Technik", describe_images=True, use_ocr=False,
            vision_model="fake-vision",
        )
        first_result = engine.import_file(first, **options)
        second_result = engine.import_file(second, **options)
        self.assertTrue(first_result["ok"])
        self.assertTrue(second_result["ok"])
        self.assertEqual(provider.calls, 1)
        result = engine.ask("Was zeigt der Schaltplan?", application="Technik", model="")
        self.assertTrue(any(source["kind"] == "image" for source in result["sources"]))
        self.assertTrue(any(source["image_id"] for source in result["sources"]))

    def test_vector_search_runs_without_lexical_hits(self):
        self.engine.db.close()
        provider = FakeEmbeddingProvider()
        self.engine = RAGEngine(self.config, providers=FakeRegistry(provider))
        path = self.root / "semantic.txt"
        path.write_text("Katze sitzt auf der Matte.", encoding="utf-8")
        imported = self.engine.import_file(
            path, application="Semantik", describe_images=False, use_ocr=False,
            embedding_model="fake-embedding",
        )
        self.assertTrue(imported["ok"])
        result = self.engine.ask(
            "Hund", application="Semantik", model="",
            embedding_model="fake-embedding",
        )
        self.assertTrue(result["sources"])
        self.assertEqual(result["sources"][0]["document"], "semantic.txt")
        self.assertGreaterEqual(provider.calls, 2)

    def test_image_cache_respects_options_and_model(self):
        self.engine.db.close()
        provider = FakeVisionProvider()
        self.engine = RAGEngine(self.config, providers=FakeRegistry(provider))
        engine = self.engine
        image = self.root / "cache.png"
        image.write_bytes(PNG_BYTES)
        first = engine.import_file(
            image, application="Technik", describe_images=True,
            use_ocr=False, vision_model="vision-one",
        )
        disabled = engine.import_file(
            image, application="Technik", describe_images=False, use_ocr=False,
        )
        self.assertEqual(provider.calls, 1)
        self.assertEqual(
            engine.db.search_chunks("Schaltplan", document_ids=[disabled["document_id"]]),
            [],
        )
        engine.import_file(
            image, application="Technik", describe_images=True,
            use_ocr=False, vision_model="vision-two",
        )
        self.assertEqual(provider.calls, 2)
        self.assertTrue(first["ok"])

    def test_skip_unchanged_uses_hash_and_application(self):
        path = self.root / "incremental.txt"
        path.write_text("Unveränderter Inhalt", encoding="utf-8")
        first = self.engine.import_file(
            path, application="App", describe_images=False, use_ocr=False,
        )
        skipped = self.engine.import_file(
            path, application="App", describe_images=False, use_ocr=False,
            skip_unchanged=True,
        )
        self.assertTrue(skipped["skipped"])
        self.assertEqual(skipped["document_id"], first["document_id"])
        self.assertEqual(skipped["chunks"], first["chunks"])
        path.write_text("Neue inhaltliche Information", encoding="utf-8")
        changed = self.engine.import_file(
            path, application="App", describe_images=False, use_ocr=False,
            skip_unchanged=True,
        )
        self.assertNotIn("skipped", changed)
        self.assertTrue(changed["ok"])


if __name__ == "__main__":
    unittest.main()
