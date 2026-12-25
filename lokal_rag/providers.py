from __future__ import annotations

import base64
import json
import os
import re
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Iterable


class ProviderError(RuntimeError):
    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


VISION_MARKERS = (
    "vision", "llava", "bakllava", "cogvlm", "minicpm-v",
    "qwen2-vl", "qwen2.5vl", "qwen2.5-vl", "qwen3-vl",
    "gemma3", "mistral-small3.1", "moondream", "internvl",
    "pixtral", "paligemma", "idefics", "florence", "phi3-v",
)


def has_vision_marker(name: str, details: dict[str, Any] | None = None) -> bool:
    details = details or {}
    families = " ".join(details.get("families") or [])
    value = f"{name} {families}".lower()
    compact = re.sub(r"[^a-z0-9]+", "", value)
    return any(
        marker in value or re.sub(r"[^a-z0-9]+", "", marker) in compact
        for marker in VISION_MARKERS
    )


class OllamaProvider:
    """Ollama's local HTTP API, using only the Python standard library."""

    name = "ollama"

    def __init__(self, base_url: str = "http://127.0.0.1:11434", timeout: float = 120):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self._cloud_models: set[str] = set()

    @staticmethod
    def _is_cloud_name(name: str) -> bool:
        normalized = name.lower()
        return normalized.endswith("-cloud") or normalized.endswith(":cloud")

    def _ensure_local_model(self, model: str) -> None:
        if model in self._cloud_models or self._is_cloud_name(model):
            raise ProviderError(
                f"Das Ollama-Cloud-Modell '{model}' ist in dieser lokalen Anwendung "
                "deaktiviert. Bitte ein lokal installiertes Modell wählen."
            )

    def _request(
        self, method: str, path: str, payload: dict[str, Any] | None = None,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        data = None
        headers = {"Accept": "application/json"}
        if payload is not None:
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(
            self.base_url + path, data=data, headers=headers, method=method
        )
        try:
            with urllib.request.urlopen(
                request, timeout=timeout or self.timeout
            ) as response:
                raw = response.read()
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")[:1000]
            raise ProviderError(
                f"Ollama HTTP {exc.code}: {detail or exc.reason}", exc.code
            ) from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise ProviderError(
                f"Ollama ist nicht erreichbar unter {self.base_url}: {exc}"
            ) from exc
        try:
            value = json.loads(raw.decode("utf-8"))
            return value if isinstance(value, dict) else {"response": value}
        except (ValueError, UnicodeDecodeError) as exc:
            raise ProviderError("Ollama hat eine ungültige JSON-Antwort gesendet.") from exc

    @staticmethod
    def _is_vision(name: str, details: dict[str, Any]) -> bool:
        return has_vision_marker(name, details)

    def list_models(self) -> list[dict[str, Any]]:
        response = self._request("GET", "/api/tags", timeout=15)
        models = []
        for item in response.get("models", []):
            name = item.get("name") or item.get("model") or ""
            if not name:
                continue
            details = item.get("details") or {}
            cloud = bool(
                item.get("remote_model") or item.get("remote_host")
                or self._is_cloud_name(name)
            )
            if cloud:
                self._cloud_models.add(name)
            models.append({
                "id": name,
                "name": name,
                "provider": "ollama",
                "vision": self._is_vision(name, details),
                "size": item.get("size", 0),
                "family": ", ".join(details.get("families") or []),
                "local": not cloud,
                "cloud": cloud,
            })
        return sorted(models, key=lambda model: model["name"].lower())

    def chat(
        self,
        model: str,
        messages: list[dict[str, Any]],
        *,
        images: Iterable[bytes | str] | None = None,
        max_tokens: int = 700,
    ) -> str:
        self._ensure_local_model(model)
        prepared = [dict(message) for message in messages]
        image_values = []
        for image in images or []:
            if isinstance(image, bytes):
                image_values.append(base64.b64encode(image).decode("ascii"))
            else:
                image_values.append(image)
        if image_values:
            if not prepared:
                prepared = [{"role": "user", "content": "Beschreibe das Bild."}]
            prepared[-1]["images"] = image_values
        response = self._request(
            "POST",
            "/api/chat",
            {
                "model": model,
                "messages": prepared,
                "stream": False,
                "options": {"temperature": 0.2, "num_predict": max_tokens},
            },
        )
        message = response.get("message") or {}
        return str(message.get("content") or response.get("response") or "").strip()

    def describe_image(self, model: str, image: bytes, prompt: str) -> str:
        return self.chat(
            model,
            [{"role": "user", "content": prompt}],
            images=[image],
            max_tokens=500,
        )

    def embed(self, model: str, texts: list[str]) -> list[list[float]]:
        self._ensure_local_model(model)
        try:
            response = self._request(
                "POST", "/api/embed", {"model": model, "input": texts}
            )
            vectors = response.get("embeddings")
            if vectors is not None:
                return [[float(value) for value in vector] for vector in vectors]
        except ProviderError as exc:
            if exc.status not in (404, 405):
                raise
        # Older Ollama versions expose only /api/embeddings.
        vectors = []
        for text in texts:
            response = self._request(
                "POST", "/api/embeddings", {"model": model, "prompt": text}
            )
            vector = response.get("embedding")
            if vector is None:
                raise ProviderError("Ollama lieferte kein Embedding zurück.")
            vectors.append([float(value) for value in vector])
        return vectors


class HuggingFaceProvider:
    """Run models already present in the local Hugging Face cache.

    No Hub download is performed: ``local_files_only=True`` is intentional.
    Transformers and torch are optional and imported only when a model is used.
    """

    name = "huggingface"

    def __init__(self, cache_dir: str | Path | None = None):
        self.cache_dir = Path(
            cache_dir
            or os.environ.get("HF_HOME", str(Path.home() / ".cache" / "huggingface"))
        ).expanduser()
        self._text_models: dict[str, tuple[Any, Any, bool, str]] = {}
        self._embedding_models: dict[str, tuple[Any, Any, str]] = {}

    def list_models(self) -> list[dict[str, Any]]:
        ids: set[str] = set()
        for root in (self.cache_dir / "hub", Path.home() / ".cache" / "huggingface" / "hub"):
            if not root.is_dir():
                continue
            for child in root.glob("models--*"):
                model_id = child.name[len("models--"):].replace("--", "/")
                if model_id:
                    ids.add(model_id)
        configured = os.environ.get("LOKAL_RAG_HF_MODELS", "")
        ids.update(value.strip() for value in configured.split(",") if value.strip())
        return [
            {"id": value, "name": value, "provider": "huggingface",
             "vision": has_vision_marker(value),
             "size": 0, "family": "lokaler Hugging-Face-Cache",
             "local": True, "cloud": False}
            for value in sorted(ids, key=str.lower)
        ]

    @staticmethod
    def _imports():
        try:
            import torch
            import transformers
        except ImportError as exc:
            raise ProviderError(
                "Hugging Face benötigt die optionalen Pakete 'transformers' und 'torch'."
            ) from exc
        return torch, transformers

    def _device(self, torch: Any) -> str:
        configured = os.environ.get("LOKAL_RAG_DEVICE", "")
        if configured:
            return configured
        return "cuda" if torch.cuda.is_available() else "cpu"

    def _load_text_model(self, model_id: str):
        if model_id in self._text_models:
            return self._text_models[model_id]
        torch, transformers = self._imports()
        device = self._device(torch)
        try:
            tokenizer = transformers.AutoTokenizer.from_pretrained(
                model_id, local_files_only=True, trust_remote_code=False
            )
            try:
                model = transformers.AutoModelForCausalLM.from_pretrained(
                    model_id, local_files_only=True, trust_remote_code=False
                )
                causal = True
            except Exception:
                model = transformers.AutoModelForSeq2SeqLM.from_pretrained(
                    model_id, local_files_only=True, trust_remote_code=False
                )
                causal = False
            model.to(device)
            model.eval()
        except Exception as exc:
            raise ProviderError(
                f"Hugging-Face-Modell '{model_id}' konnte nicht lokal geladen werden: {exc}"
            ) from exc
        value = (tokenizer, model, causal, device)
        self._text_models[model_id] = value
        return value

    @staticmethod
    def _move(value: Any, device: str) -> Any:
        if hasattr(value, "to"):
            return value.to(device)
        if isinstance(value, dict):
            return {key: HuggingFaceProvider._move(item, device) for key, item in value.items()}
        return value

    def chat(
        self,
        model: str,
        messages: list[dict[str, Any]],
        *,
        images: Iterable[bytes | str] | None = None,
        max_tokens: int = 700,
    ) -> str:
        if images:
            raise ProviderError(
                "Für Bildbeschreibungen mit Hugging Face wird ein Vision-Modell benötigt; "
                "andernfalls Ollama-Vision oder OCR verwenden."
            )
        torch, _ = self._imports()
        tokenizer, model_object, causal, device = self._load_text_model(model)
        try:
            if getattr(tokenizer, "chat_template", None):
                try:
                    encoded = tokenizer.apply_chat_template(
                        messages, add_generation_prompt=True, return_tensors="pt",
                        return_dict=True,
                    )
                except TypeError:
                    encoded = tokenizer.apply_chat_template(
                        messages, add_generation_prompt=True, return_tensors="pt"
                    )
            else:
                prompt = "\n".join(
                    f"{message.get('role', 'user')}: {message.get('content', '')}"
                    for message in messages
                ) + "\nassistant:"
                encoded = tokenizer(prompt, return_tensors="pt")
            if isinstance(encoded, dict):
                input_ids = encoded["input_ids"]
                inputs = self._move(encoded, device)
            else:
                # Older transformers versions return only an input_ids tensor.
                input_ids = encoded
                inputs = {"input_ids": self._move(encoded, device)}
            input_ids = input_ids.to(device)
            prompt_length = input_ids.shape[-1]
            with torch.no_grad():
                output = model_object.generate(
                    **inputs, max_new_tokens=max_tokens, do_sample=False,
                    pad_token_id=tokenizer.eos_token_id,
                )
            tokens = output[0][prompt_length:] if causal else output[0]
            return tokenizer.decode(tokens, skip_special_tokens=True).strip()
        except Exception as exc:
            raise ProviderError(f"Hugging-Face-Inferenz fehlgeschlagen: {exc}") from exc

    def describe_image(self, model: str, image: bytes, prompt: str) -> str:
        torch, transformers = self._imports()
        try:
            from PIL import Image
            from io import BytesIO
            device = self._device(torch)
            processor = transformers.AutoProcessor.from_pretrained(
                model, local_files_only=True, trust_remote_code=False
            )
            try:
                vision_model = transformers.AutoModelForVision2Seq.from_pretrained(
                    model, local_files_only=True, trust_remote_code=False
                )
            except Exception:
                vision_model = transformers.AutoModelForImageTextToText.from_pretrained(
                    model, local_files_only=True, trust_remote_code=False
                )
            vision_model.to(device)
            vision_model.eval()
            picture = Image.open(BytesIO(image)).convert("RGB")
            inputs = processor(text=prompt, images=picture, return_tensors="pt")
            inputs = self._move(inputs, device)
            with torch.no_grad():
                output = vision_model.generate(**inputs, max_new_tokens=500)
            return processor.decode(output[0], skip_special_tokens=True).strip()
        except Exception as exc:
            raise ProviderError(f"Hugging-Face-Bildanalyse fehlgeschlagen: {exc}") from exc

    def embed(self, model: str, texts: list[str]) -> list[list[float]]:
        torch, transformers = self._imports()
        if model not in self._embedding_models:
            try:
                tokenizer = transformers.AutoTokenizer.from_pretrained(
                    model, local_files_only=True, trust_remote_code=False
                )
                model_object = transformers.AutoModel.from_pretrained(
                    model, local_files_only=True, trust_remote_code=False
                )
                device = self._device(torch)
                model_object.to(device)
                model_object.eval()
                self._embedding_models[model] = (tokenizer, model_object, device)
            except Exception as exc:
                raise ProviderError(
                    f"Embedding-Modell '{model}' konnte nicht lokal geladen werden: {exc}"
                ) from exc
        tokenizer, model_object, device = self._embedding_models[model]
        try:
            vectors = []
            for text in texts:
                inputs = tokenizer(text, return_tensors="pt", truncation=True, max_length=512)
                inputs = self._move(inputs, device)
                with torch.no_grad():
                    output = model_object(**inputs)
                    hidden = output.last_hidden_state
                    mask = inputs["attention_mask"].unsqueeze(-1)
                    vector = (hidden * mask).sum(dim=1) / mask.sum(dim=1).clamp(min=1)
                    vector = torch.nn.functional.normalize(vector, p=2, dim=1)
                vectors.append([float(value) for value in vector[0].cpu().tolist()])
            return vectors
        except Exception as exc:
            raise ProviderError(f"Hugging-Face-Embedding fehlgeschlagen: {exc}") from exc


class ProviderRegistry:
    def __init__(self, default_ollama_url: str = "http://127.0.0.1:11434"):
        self.default_ollama_url = default_ollama_url
        self._providers: dict[tuple[str, str], Any] = {}

    def get(
        self, name: str, *, ollama_url: str | None = None, hf_home: str | None = None
    ) -> Any:
        normalized = (name or "ollama").lower()
        if normalized in ("huggingface", "hugging_face", "hf"):
            normalized = "huggingface"
            key = (normalized, hf_home or "")
            if key not in self._providers:
                self._providers[key] = HuggingFaceProvider(hf_home)
            return self._providers[key]
        if normalized != "ollama":
            raise ProviderError(f"Unbekannter Modell-Provider: {name}")
        url = (ollama_url or self.default_ollama_url).rstrip("/")
        key = (normalized, url)
        if key not in self._providers:
            self._providers[key] = OllamaProvider(url)
        return self._providers[key]
