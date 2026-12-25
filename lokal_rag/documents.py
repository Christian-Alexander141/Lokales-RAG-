from __future__ import annotations

import hashlib
import mimetypes
import posixpath
import re
import zipfile
from dataclasses import dataclass, field
from html.parser import HTMLParser
from io import BytesIO
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

SUPPORTED_SUFFIXES = {
    ".txt", ".md", ".markdown", ".csv", ".json", ".log", ".py", ".html", ".htm",
    ".pdf", ".docx", ".odt", ".png", ".jpg", ".jpeg", ".webp", ".bmp",
    ".tif", ".tiff",
}
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"}


class DocumentError(ValueError):
    pass


@dataclass
class TextBlock:
    text: str
    source: str
    page: int | None = None


@dataclass
class ExtractedImage:
    data: bytes
    name: str
    mime_type: str
    sha256: str
    source: str
    page: int | None = None
    width: int | None = None
    height: int | None = None


@dataclass
class ExtractionResult:
    blocks: list[TextBlock] = field(default_factory=list)
    images: list[ExtractedImage] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def chunk_text(text: str, max_chars: int = 1600, overlap: int = 240) -> list[str]:
    """Split text into overlapping, reasonably sized retrieval units."""
    text = re.sub(r"\r\n?", "\n", text or "").strip()
    if not text:
        return []
    if len(text) <= max_chars:
        return [text]
    max_chars = max(200, max_chars)
    overlap = max(0, min(overlap, max_chars // 3))
    result: list[str] = []
    start = 0
    while start < len(text):
        end = min(start + max_chars, len(text))
        split = end
        if end < len(text):
            newline = text.rfind("\n", start + max_chars // 2, end)
            space = text.rfind(" ", start + max_chars // 2, end)
            split = max(newline, space)
            if split <= start:
                split = end
        piece = text[start:split].strip()
        if piece:
            result.append(piece)
        if split >= len(text):
            break
        next_start = max(0, split - overlap)
        if next_start <= start:
            next_start = split
        start = next_start
    return result


class _HTMLText(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []
        self._ignored = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() in ("script", "style"):
            self._ignored += 1
        if tag.lower() in ("p", "br", "div", "li", "h1", "h2", "h3", "tr"):
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() in ("script", "style") and self._ignored:
            self._ignored -= 1
        if tag.lower() in ("p", "div", "li", "h1", "h2", "h3", "tr"):
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self._ignored:
            self.parts.append(data)


class DocumentProcessor:
    """Extract text and embedded images without modifying the source file."""

    def extract(self, file_path: str | Path) -> ExtractionResult:
        path = Path(file_path).expanduser().absolute()
        if not path.is_file():
            raise DocumentError(f"Datei nicht gefunden: {path}")
        suffix = path.suffix.lower()
        if suffix not in SUPPORTED_SUFFIXES:
            raise DocumentError(
                f"Dateiformat '{suffix or 'unbekannt'}' wird nicht unterstützt. "
                "Unterstützt: PDF, DOCX, ODT, Text, Markdown und Bilder."
            )
        if suffix in IMAGE_SUFFIXES:
            result = ExtractionResult()
            result.images.append(self._make_image(path.read_bytes(), path.name, "Bilddatei"))
            return result
        if suffix == ".docx":
            return self._extract_docx(path)
        if suffix == ".odt":
            return self._extract_odt(path)
        if suffix == ".pdf":
            return self._extract_pdf(path)
        return self._extract_text(path)

    def _extract_text(self, path: Path) -> ExtractionResult:
        data = path.read_bytes()
        text = None
        for encoding in ("utf-8-sig", "utf-8", "latin-1"):
            try:
                text = data.decode(encoding)
                break
            except UnicodeDecodeError:
                continue
        if text is None:
            raise DocumentError(f"Textdatei konnte nicht dekodiert werden: {path.name}")
        if path.suffix.lower() in (".html", ".htm"):
            parser = _HTMLText()
            parser.feed(text)
            text = "".join(parser.parts)
        return ExtractionResult(
            blocks=[TextBlock(text=text, source=path.name)]
        )

    @staticmethod
    def _word_text(paragraph: Any) -> str:
        parts: list[str] = []
        for node in paragraph.iter():
            name = local_name(node.tag)
            if name == "t" and node.text:
                parts.append(node.text)
            elif name == "tab":
                parts.append("\t")
            elif name in ("br", "cr"):
                parts.append("\n")
        return "".join(parts)

    def _make_image(
        self, data: bytes, name: str, source: str, page: int | None = None
    ) -> ExtractedImage:
        width = height = None
        mime_type = mimetypes.guess_type(name)[0] or "application/octet-stream"
        try:
            from PIL import Image
            with Image.open(BytesIO(data)) as picture:
                width, height = picture.size
                if picture.format:
                    mime_type = Image.MIME.get(picture.format, mime_type)
        except Exception:
            # Image bytes can still be indexed and sent to a vision model.
            pass
        return ExtractedImage(
            data=data,
            name=Path(name).name,
            mime_type=mime_type,
            sha256=sha256_bytes(data),
            source=source,
            page=page,
            width=width,
            height=height,
        )

    def _extract_docx(self, path: Path) -> ExtractionResult:
        result = ExtractionResult()
        try:
            with zipfile.ZipFile(path) as archive:
                document = ET.fromstring(archive.read("word/document.xml"))
                paragraph_number = 0
                for element in document.iter():
                    if local_name(element.tag) != "p":
                        continue
                    text = self._word_text(element).strip()
                    if text:
                        paragraph_number += 1
                        result.blocks.append(TextBlock(
                            text=text, source=f"DOCX Absatz {paragraph_number}"
                        ))

                relationships: dict[str, str] = {}
                rel_name = "word/_rels/document.xml.rels"
                if rel_name in archive.namelist():
                    rel_root = ET.fromstring(archive.read(rel_name))
                    for rel in rel_root:
                        rel_id = rel.attrib.get("Id")
                        target = rel.attrib.get("Target", "")
                        if rel_id and rel.attrib.get("Type", "").endswith("/image"):
                            relationships[rel_id] = target
                used_ids = {
                    value for element in document.iter()
                    for key, value in element.attrib.items()
                    if local_name(key) == "embed" and value in relationships
                }
                selected = used_ids or set(relationships)
                seen: set[str] = set()
                for rel_id in sorted(selected):
                    target = relationships.get(rel_id)
                    if not target:
                        continue
                    archive_path = (
                        target.lstrip("/") if target.startswith("/")
                        else posixpath.normpath(posixpath.join("word", target))
                    )
                    try:
                        data = archive.read(archive_path)
                    except KeyError:
                        result.warnings.append(
                            f"DOCX-Bild {rel_id} wurde nicht gefunden: {archive_path}"
                        )
                        continue
                    image = self._make_image(
                        data, posixpath.basename(archive_path),
                        f"DOCX Bild {len(result.images) + 1}",
                    )
                    if image.sha256 in seen:
                        continue
                    seen.add(image.sha256)
                    result.images.append(image)
        except (zipfile.BadZipFile, KeyError, ET.ParseError) as exc:
            raise DocumentError(f"DOCX konnte nicht gelesen werden: {exc}") from exc
        return result

    def _extract_odt(self, path: Path) -> ExtractionResult:
        result = ExtractionResult()
        try:
            with zipfile.ZipFile(path) as archive:
                root = ET.fromstring(archive.read("content.xml"))
                number = 0
                for element in root.iter():
                    if local_name(element.tag) not in ("p", "h"):
                        continue
                    text = "".join(element.itertext()).strip()
                    if text:
                        number += 1
                        result.blocks.append(TextBlock(
                            text=text, source=f"ODT Absatz {number}"
                        ))
                seen: set[str] = set()
                for name in sorted(archive.namelist()):
                    if not name.startswith("Pictures/") or name.endswith("/"):
                        continue
                    if Path(name).suffix.lower() not in IMAGE_SUFFIXES:
                        continue
                    image = self._make_image(
                        archive.read(name), Path(name).name,
                        f"ODT Bild {len(result.images) + 1}",
                    )
                    if image.sha256 in seen:
                        continue
                    seen.add(image.sha256)
                    result.images.append(image)
        except (zipfile.BadZipFile, KeyError, ET.ParseError) as exc:
            raise DocumentError(f"ODT konnte nicht gelesen werden: {exc}") from exc
        return result

    def _extract_pdf(self, path: Path) -> ExtractionResult:
        try:
            import fitz  # PyMuPDF, optional at runtime
        except ImportError:
            fitz = None
        if fitz is not None:
            return self._extract_pdf_fitz(path, fitz)
        try:
            from pypdf import PdfReader
        except ImportError as exc:
            raise DocumentError(
                "PDF-Unterstützung benötigt 'PyMuPDF' (oder 'pypdf'). "
                "Installationspaket: pip install -r requirements.txt"
            ) from exc
        result = ExtractionResult()
        try:
            reader = PdfReader(str(path))
            for page_number, page in enumerate(reader.pages, start=1):
                text = page.extract_text() or ""
                if text.strip():
                    result.blocks.append(TextBlock(
                        text=text, source=f"PDF Seite {page_number}", page=page_number
                    ))
                try:
                    for image_number, image in enumerate(page.images, start=1):
                        data = image.data
                        result.images.append(self._make_image(
                            data, image.name or f"bild-{image_number}.png",
                            f"PDF Seite {page_number}, Bild {image_number}", page_number,
                        ))
                except Exception as exc:
                    result.warnings.append(
                        f"PDF-Bilder auf Seite {page_number} konnten nicht gelesen werden: {exc}"
                    )
        except Exception as exc:
            raise DocumentError(f"PDF konnte nicht gelesen werden: {exc}") from exc
        return result

    def _extract_pdf_fitz(self, path: Path, fitz: Any) -> ExtractionResult:
        result = ExtractionResult()
        document = None
        try:
            document = fitz.open(str(path))
            for page_number, page in enumerate(document, start=1):
                text = page.get_text("text")
                if text.strip():
                    result.blocks.append(TextBlock(
                        text=text, source=f"PDF Seite {page_number}", page=page_number
                    ))
                seen_xrefs: set[int] = set()
                for image_number, info in enumerate(page.get_images(full=True), start=1):
                    xref = int(info[0])
                    if xref in seen_xrefs:
                        continue
                    seen_xrefs.add(xref)
                    try:
                        extracted = document.extract_image(xref)
                        data = extracted["image"]
                        extension = extracted.get("ext", "png")
                        result.images.append(self._make_image(
                            data, f"bild-{xref}.{extension}",
                            f"PDF Seite {page_number}, Bild {image_number}", page_number,
                        ))
                    except Exception as exc:
                        result.warnings.append(
                            f"PDF-Bild auf Seite {page_number} konnte nicht gelesen werden: {exc}"
                        )
        except Exception as exc:
            raise DocumentError(f"PDF konnte nicht gelesen werden: {exc}") from exc
        finally:
            if document is not None:
                document.close()
        return result
