import os
import io
import fitz  # PyMuPDF
from docx import Document
from tqdm import tqdm
import ollama

def describe_image_with_ollama(image_bytes):
    """Fragt Llama 3.2 Vision nach einer sachlichen Beschreibung."""
    try:
        response = ollama.chat(
            model="llama3.2-vision",
            messages=[
                {
                    "role": "user",
                    "content": (
                        "Beschreibe diese technische Zeichnung präzise und neutral, "
                        "so dass sie in einem Genehmigungsverfahren verständlich ist."
                    ),
                },
                {"role": "user", "images": [image_bytes]},
            ],
        )
        return response["message"]["content"].strip()
    except Exception as e:
        print(f"Fehler bei Ollama-Anfrage: {e}")
        return "[Bildbeschreibung fehlgeschlagen]"

def extract_text_and_images(file_path):
    """Extrahiert Text aus PDF oder DOCX und ersetzt Bilder durch deren Beschreibung."""
    text_blocks = []

    if file_path.lower().endswith(".pdf"):
        doc = fitz.open(file_path)
        for page in tqdm(doc, desc="Verarbeite PDF-Seiten"):
            text_blocks.append(page.get_text("text"))

            for img in page.get_images(full=True):
                xref = img[0]
                base_image = doc.extract_image(xref)
                description = describe_image_with_ollama(base_image["image"])
                text_blocks.append(f"[Bildbeschreibung: {description}]")

    elif file_path.lower().endswith(".docx"):
        doc = Document(file_path)
        for paragraph in doc.paragraphs:
            text_blocks.append(paragraph.text)

        for rel in doc.part.rels.values():
            if "image" in rel.reltype:
                image_data = rel.target_part.blob
                description = describe_image_with_ollama(image_data)
                text_blocks.append(f"[Bildbeschreibung: {description}]")

    else:
        raise ValueError("Dateiformat wird nicht unterstützt (nur .pdf und .docx)")

    return "\n".join(text_blocks)
