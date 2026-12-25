from __future__ import annotations

import json
import math
import mimetypes
import os
from pathlib import Path
from typing import Any, Callable, Iterable

from .config import AppConfig
from .database import Database
from .documents import (
    IMAGE_SUFFIXES,
    SUPPORTED_SUFFIXES,
    DocumentError,
    DocumentProcessor,
    ExtractedImage,
    chunk_text,
    file_sha256,
)
from .providers import ProviderError, ProviderRegistry


class ImportCancelled(RuntimeError):
    """Raised when a user cancels an import between processing units."""


ProgressCallback = Callable[[dict[str, Any]], None]
CancelCheck = Callable[[], bool]


def _check_cancel(cancel_check: CancelCheck | None) -> None:
    if cancel_check and cancel_check():
        raise ImportCancelled("Import abgebrochen.")


def _emit(progress: ProgressCallback | None, event: dict[str, Any]) -> None:
    if progress:
        progress(event)


class RAGEngine:
    """Coordinate ingestion, local retrieval and grounded model answers."""

    def __init__(
        self,
        config: AppConfig,
        database: Database | None = None,
        processor: DocumentProcessor | None = None,
        providers: ProviderRegistry | None = None,
    ):
        self.config = config
        self.config.ensure_dirs()
        self.db = database or Database(config.database_path)
        self.processor = processor or DocumentProcessor()
        self.providers = providers or ProviderRegistry(config.ollama_url)

    def _provider(self, name: str, ollama_url: str | None = None, hf_home: str | None = None):
        return self.providers.get(name, ollama_url=ollama_url, hf_home=hf_home)

    @staticmethod
    def _ocr(image: ExtractedImage) -> str:
        try:
            import pytesseract
            from PIL import Image
            from io import BytesIO
        except ImportError as exc:
            raise ProviderError(
                "OCR benötigt die optionalen Pakete 'pytesseract' und 'Pillow' "
                "sowie das Tesseract-Programm."
            ) from exc
        try:
            with Image.open(BytesIO(image.data)) as picture:
                return pytesseract.image_to_string(
                    picture,
                    lang=os.environ.get("LOKAL_RAG_OCR_LANG", "deu+eng"),
                ).strip()
        except Exception as exc:
            raise ProviderError(f"OCR für '{image.name}' fehlgeschlagen: {exc}") from exc

    @staticmethod
    def _vision_prompt() -> str:
        return (
            "Beschreibe dieses Bild präzise, sachlich und neutral auf Deutsch. "
            "Erfasse sichtbare Beschriftungen, Diagramme, technische Strukturen, "
            "Beziehungen und für die Suche wichtige Details. Erfinde keine Details."
        )

    def _auto_vision_model(
        self, provider_name: str, ollama_url: str | None, hf_home: str | None
    ) -> tuple[str, str]:
        try:
            provider = self._provider(provider_name, ollama_url, hf_home)
            models = provider.list_models()
        except ProviderError as exc:
            return "", str(exc)
        for model in models:
            if model.get("vision") and model.get("local", True):
                return str(model["id"]), ""
        return "", "Kein Vision-Modell gefunden; Bilder werden nur per OCR/Dateiname indexiert."

    def _save_image(self, image: ExtractedImage) -> str:
        suffix = Path(image.name).suffix.lower()
        if suffix not in IMAGE_SUFFIXES:
            suffix = mimetypes.guess_extension(image.mime_type) or ".img"
        target = self.config.image_dir / f"{image.sha256}{suffix}"
        if not target.exists():
            target.write_bytes(image.data)
        return str(target)

    def _process_image(
        self,
        image: ExtractedImage,
        *,
        describe_images: bool,
        use_ocr: bool,
        provider_name: str,
        vision_model: str,
        ollama_url: str | None,
        hf_home: str | None,
        warnings: list[str],
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        # OCR is shared by image hash; vision results are namespaced by provider
        # and model so switching models never reuses an unrelated description.
        ocr_cache_key = f"ocr:{image.sha256}"
        vision_cache_key = "vision:" + json.dumps(
            [provider_name, vision_model, image.sha256], ensure_ascii=False
        )
        ocr_cached = self.db.get_cache(ocr_cache_key) if use_ocr else None
        vision_cached = (
            self.db.get_cache(vision_cache_key)
            if describe_images and vision_model else None
        )
        ocr_text = str((ocr_cached or {}).get("ocr_text") or "") if use_ocr else ""
        description = (
            str((vision_cached or {}).get("description") or "")
            if describe_images else ""
        )

        if use_ocr and not ocr_text:
            try:
                ocr_text = self._ocr(image)
            except ProviderError as exc:
                warnings.append(str(exc))
        if describe_images and vision_model and not description:
            try:
                provider = self._provider(provider_name, ollama_url, hf_home)
                description = provider.describe_image(
                    vision_model, image.data, self._vision_prompt()
                )
            except ProviderError as exc:
                warnings.append(f"Bildbeschreibung für '{image.name}': {exc}")
        # Do not cache failures or empty results: a later retry may succeed after
        # installing OCR or correcting the model configuration.
        if use_ocr and ocr_text:
            self.db.set_cache(ocr_cache_key, ocr_text, "")
        if describe_images and vision_model and description:
            self.db.set_cache(vision_cache_key, "", description)

        image_path = self._save_image(image)
        image_record = {
            "sha256": image.sha256,
            "name": image.name,
            "mime_type": image.mime_type,
            "path": image_path,
            "source": image.source,
            "page": image.page,
            "width": image.width,
            "height": image.height,
        }
        parts = [f"Bilddatei: {image.name}", f"Quelle: {image.source}"]
        if ocr_text:
            parts.append("OCR-Text:\n" + ocr_text)
        if description:
            parts.append("Bildbeschreibung:\n" + description)
        if not ocr_text and not description:
            parts.append(
                "[Kein Bildtext verfügbar. OCR oder ein Vision-Modell kann die "
                "Bildsuche verbessern.]"
            )
        chunk = {
            "content": "\n\n".join(parts),
            "kind": "image",
            "source": image.source,
            "page": image.page,
        }
        return image_record, chunk

    def import_file(
        self,
        file_path: str | Path,
        *,
        application: str = "",
        describe_images: bool = True,
        use_ocr: bool = True,
        provider_name: str = "ollama",
        vision_model: str = "",
        embedding_model: str = "",
        ollama_url: str | None = None,
        hf_home: str | None = None,
        skip_unchanged: bool = False,
        progress: ProgressCallback | None = None,
        cancel_check: CancelCheck | None = None,
    ) -> dict[str, Any]:
        path = Path(file_path).expanduser().absolute()
        application = application.strip()
        digest = file_sha256(path) if skip_unchanged else None
        if skip_unchanged:
            existing = self.db.get_document_by_path(str(path))
            if (
                existing
                and existing.get("sha256") == digest
                and existing.get("application", "") == application
            ):
                return {
                    "ok": True,
                    "skipped": True,
                    "document_id": existing["id"],
                    "path": str(path),
                    "name": existing.get("name", path.name),
                    "application": application,
                    "chunks": existing.get("chunk_count", 0),
                    "images": existing.get("image_count", 0),
                    "warnings": [],
                }
        _check_cancel(cancel_check)
        warnings: list[str] = []
        extracted = self.processor.extract(path)
        warnings.extend(extracted.warnings)
        selected_vision_model = vision_model.strip()
        if describe_images and not selected_vision_model:
            selected_vision_model, warning = self._auto_vision_model(
                provider_name, ollama_url, hf_home
            )
            if warning:
                warnings.append(warning)

        images: list[dict[str, Any]] = []
        chunks: list[dict[str, Any]] = []
        total_units = len(extracted.blocks) + len(extracted.images)
        completed_units = 0
        _emit(progress, {
            "event": "file_progress", "path": str(path),
            "completed": 0, "total": total_units, "phase": "extract",
        })
        for block in extracted.blocks:
            _check_cancel(cancel_check)
            pieces = chunk_text(block.text)
            for piece_number, piece in enumerate(pieces, start=1):
                source = block.source
                if len(pieces) > 1:
                    source += f", Teil {piece_number}/{len(pieces)}"
                chunks.append({
                    "content": piece,
                    "kind": "text",
                    "source": source,
                    "page": block.page,
                })
            completed_units += 1
            _emit(progress, {
                "event": "file_progress", "path": str(path),
                "completed": completed_units, "total": total_units, "phase": "text",
            })

        for image in extracted.images:
            _check_cancel(cancel_check)
            image_record, image_chunk = self._process_image(
                image,
                describe_images=describe_images,
                use_ocr=use_ocr,
                provider_name=provider_name,
                vision_model=selected_vision_model,
                ollama_url=ollama_url,
                hf_home=hf_home,
                warnings=warnings,
            )
            image_index = len(images)
            images.append(image_record)
            image_chunk["image_index"] = image_index
            chunks.append(image_chunk)
            completed_units += 1
            _emit(progress, {
                "event": "file_progress", "path": str(path),
                "completed": completed_units, "total": total_units, "phase": "image",
            })

        if not chunks:
            chunks.append({
                "content": f"Dokument ohne extrahierbaren Text: {path.name}",
                "kind": "metadata",
                "source": path.name,
                "page": None,
            })

        if embedding_model.strip():
            try:
                provider = self._provider(provider_name, ollama_url, hf_home)
                # Batching keeps request sizes bounded for image-heavy documents.
                for start in range(0, len(chunks), 16):
                    _check_cancel(cancel_check)
                    batch = chunks[start:start + 16]
                    vectors = provider.embed(
                        embedding_model.strip(), [chunk["content"] for chunk in batch]
                    )
                    if len(vectors) != len(batch):
                        raise ProviderError("Die Anzahl der Embeddings passt nicht zu den Textblöcken.")
                    for chunk, vector in zip(batch, vectors):
                        chunk["embedding"] = vector
            except ProviderError as exc:
                warnings.append(f"Embeddings nicht erstellt: {exc}")

        _check_cancel(cancel_check)
        document_id = self.db.replace_document(
            path=str(path),
            name=path.name,
            application=application,
            sha256=digest or file_sha256(path),
            suffix=path.suffix.lower(),
            chunks=chunks,
            images=images,
        )
        # Keep warning output useful without repeating the same OCR error per image.
        warnings = list(dict.fromkeys(warning for warning in warnings if warning))
        return {
            "ok": True,
            "document_id": document_id,
            "path": str(path),
            "name": path.name,
            "application": application,
            "chunks": len(chunks),
            "images": len(images),
            "warnings": warnings,
        }

    def collect_import_paths(self, paths: Iterable[str | Path]) -> list[Path]:
        """Expand files/folders once so jobs can report a stable total."""
        if isinstance(paths, (str, Path)):
            paths = [paths]
        candidates: list[Path] = []
        seen: set[str] = set()
        for raw_path in paths:
            path = Path(raw_path).expanduser().absolute()
            if path.is_dir():
                children = sorted(
                    child for child in path.rglob("*")
                    if child.is_file() and child.suffix.lower() in SUPPORTED_SUFFIXES
                )
            else:
                children = [path]
            for child in children:
                key = str(child)
                if key not in seen:
                    seen.add(key)
                    candidates.append(child)
        if not candidates:
            raise DocumentError(
                "Keine unterstützten Dateien gefunden. Bitte Datei oder Ordner auswählen."
            )
        return candidates

    def import_paths(
        self,
        paths: Iterable[str | Path],
        *,
        progress: ProgressCallback | None = None,
        cancel_check: CancelCheck | None = None,
        **options: Any,
    ) -> list[dict[str, Any]]:
        candidates = self.collect_import_paths(paths)
        total = len(candidates)
        results = []
        for index, path in enumerate(candidates):
            _check_cancel(cancel_check)
            _emit(progress, {
                "event": "file_start", "index": index, "total": total,
                "path": str(path), "name": path.name,
            })
            try:
                result = self.import_file(
                    path, progress=progress, cancel_check=cancel_check, **options
                )
            except ImportCancelled:
                raise
            except Exception as exc:
                result = {
                    "ok": False,
                    "path": str(path),
                    "name": path.name,
                    "error": str(exc),
                }
            results.append(result)
            _emit(progress, {
                "event": "file_done", "index": index, "total": total,
                "path": str(path), "result": result,
            })
        return results

    def delete_document(self, document_id: int) -> None:
        # Generated image files are content-addressed and may be shared by documents;
        # leave them in the local cache rather than deleting a shared file.
        self.db.delete_document(document_id)

    @staticmethod
    def _cosine(left: list[float], right: list[float]) -> float:
        if len(left) != len(right) or not left:
            return 0.0
        dot = sum(a * b for a, b in zip(left, right))
        left_norm = math.sqrt(sum(value * value for value in left))
        right_norm = math.sqrt(sum(value * value for value in right))
        if not left_norm or not right_norm:
            return 0.0
        return dot / (left_norm * right_norm)

    def search(
        self,
        query: str,
        *,
        application: str | None = None,
        document_ids: Iterable[int] | None = None,
        limit: int = 8,
        provider_name: str = "ollama",
        embedding_model: str = "",
        ollama_url: str | None = None,
        hf_home: str | None = None,
        warnings: list[str] | None = None,
    ) -> list[dict[str, Any]]:
        limit = max(1, min(int(limit), 50))
        lexical = self.db.search_chunks(
            query, application=application, document_ids=document_ids,
            limit=max(limit * 4, limit),
        )
        if not embedding_model.strip():
            return lexical[:limit]
        try:
            provider = self._provider(provider_name, ollama_url, hf_home)
            query_vector = provider.embed(embedding_model.strip(), [query])[0]
            embedded = self.db.embedded_chunks(
                application=application, document_ids=document_ids
            )
        except ProviderError as exc:
            if warnings is not None:
                warnings.append(f"Vektorsuche nicht verfügbar: {exc}")
            return lexical[:limit]

        lexical_scores = {row["id"]: float(row.get("score", 0.0)) for row in lexical}
        combined: dict[int, dict[str, Any]] = {}
        for row in embedded:
            try:
                vector = json.loads(row.get("embedding") or "[]")
                cosine = self._cosine(query_vector, [float(value) for value in vector])
            except (ValueError, TypeError, json.JSONDecodeError):
                continue
            row["score"] = cosine + 0.01 * lexical_scores.get(row["id"], 0.0)
            combined[row["id"]] = row
        if not combined:
            return lexical[:limit]
        for row in lexical:
            if row["id"] not in combined:
                row["score"] = -1.0 + 0.01 * float(row.get("score", 0.0))
                combined[row["id"]] = row
        return sorted(combined.values(), key=lambda row: row["score"], reverse=True)[:limit]

    @staticmethod
    def _source(row: dict[str, Any], number: int) -> dict[str, Any]:
        content = row.get("content", "")
        return {
            "number": number,
            "chunk_id": row["id"],
            "document_id": row["document_id"],
            "document": row.get("document_name", ""),
            "application": row.get("application", ""),
            "source": row.get("source", ""),
            "page": row.get("page"),
            "kind": row.get("kind", "text"),
            "image_id": row.get("image_id"),
            "score": row.get("score", 0.0),
            "excerpt": content[:700] + ("…" if len(content) > 700 else ""),
        }

    @staticmethod
    def _extractive_answer(results: list[dict[str, Any]]) -> str:
        passages = []
        for number, row in enumerate(results[:3], start=1):
            text = row.get("content", "").strip()
            if len(text) > 1000:
                text = text[:1000] + "…"
            passages.append(f"[{number}] {row.get('source', 'Quelle')}\n{text}")
        return (
            "Es ist kein Sprachmodell ausgewählt. Hier sind die relevantesten "
            "lokalen Textstellen statt einer generierten Antwort:\n\n"
            + "\n\n".join(passages)
        )

    def ask(
        self,
        question: str,
        *,
        application: str | None = None,
        document_ids: Iterable[int] | None = None,
        top_k: int = 6,
        provider_name: str = "ollama",
        model: str = "",
        embedding_model: str = "",
        ollama_url: str | None = None,
        hf_home: str | None = None,
    ) -> dict[str, Any]:
        question = question.strip()
        if not question:
            raise ValueError("Bitte eine Frage eingeben.")
        warnings: list[str] = []
        results = self.search(
            question,
            application=application,
            document_ids=document_ids,
            limit=top_k,
            provider_name=provider_name,
            embedding_model=embedding_model,
            ollama_url=ollama_url,
            hf_home=hf_home,
            warnings=warnings,
        )
        sources = [self._source(row, number) for number, row in enumerate(results, start=1)]
        if not results:
            return {
                "answer": (
                    "Ich habe im lokalen Index keine passende Textstelle gefunden. "
                    "Prüfe den Anwendungsfilter oder indexiere weitere Dokumente."
                ),
                "sources": [],
                "mode": "no_context",
                "warnings": warnings,
            }

        if not model.strip():
            return {
                "answer": self._extractive_answer(results),
                "sources": sources,
                "mode": "retrieval_only",
                "warnings": warnings + ["Kein Sprachmodell ausgewählt; nur Retrieval ausgeführt."],
            }

        context_parts = []
        for number, row in enumerate(results, start=1):
            context_parts.append(
                f"[{number}] Dokument: {row.get('document_name', '')}\n"
                f"Anwendung: {row.get('application', '') or 'nicht angegeben'}\n"
                f"Fundstelle: {row.get('source', '')}\n"
                f"Inhalt:\n{row.get('content', '')}"
            )
        context = "\n\n".join(context_parts)
        # Bound prompt size while retaining the most relevant passages.
        if len(context) > 16000:
            context = context[:16000] + "\n[Weitere Kontextteile gekürzt]"
        scope = application.strip() if application and application.strip() else "alle Anwendungen"
        messages = [
            {
                "role": "system",
                "content": (
                    "Du bist ein lokaler Assistent für technische Dokumentation. "
                    "Antworte auf Deutsch, präzise und ausschließlich auf Grundlage "
                    "des gelieferten Kontexts. Erfinde keine Fakten. Wenn der Kontext "
                    "die Frage nicht beantwortet, sage das ausdrücklich. Kennzeichne "
                    "Aussagen mit den eckigen Quellennummern wie [1]. Nenne am Ende "
                    "die verwendeten Quellen. Gehe bei Bildern auf OCR-Text und "
                    "Bildbeschreibungen ein und unterscheide sie von gesichertem Text."
                ),
            },
            {
                "role": "user",
                "content": (
                    f"Anwendungsbereich: {scope}\n"
                    f"Frage: {question}\n\n"
                    f"Lokaler Kontext:\n{context}"
                ),
            },
        ]
        try:
            provider = self._provider(provider_name, ollama_url, hf_home)
            answer = provider.chat(model.strip(), messages, max_tokens=800)
            if not answer:
                raise ProviderError("Das Modell lieferte eine leere Antwort.")
            mode = "generated"
        except ProviderError as exc:
            warnings.append(f"Modellantwort fehlgeschlagen: {exc}")
            answer = self._extractive_answer(results)
            mode = "retrieval_only"
        return {
            "answer": answer,
            "sources": sources,
            "mode": mode,
            "warnings": warnings,
        }

    def documents(self) -> list[dict[str, Any]]:
        return self.db.list_documents()

    def applications(self) -> list[dict[str, Any]]:
        return self.db.list_applications()

    def stats(self) -> dict[str, int]:
        return self.db.stats()
