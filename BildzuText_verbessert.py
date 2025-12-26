import os
import io
import fitz  # PyMuPDF
from PIL import Image
from docx import Document
from docx.shared import Pt
from tqdm import tqdm
import ollama

DOCS_PATH = "docs"
OUTPUT_PATH = "output_docs"
os.makedirs(OUTPUT_PATH, exist_ok=True)

# ==============================
# Ollama Vision Beschreibung
# ==============================
def describe_image_with_ollama(image_bytes):
    """Sendet ein Bild an Llama 3.2 Vision und erhält eine Beschreibung."""
    try:
        response = ollama.chat(
            model="llama3.2-vision",
            messages=[
                {
                    "role": "user",
                    "content": (
                        "Beschreibe die technische Zeichnung sachlich, "
                        "neutral und für ein Genehmigungsverfahren verständlich. "
                        "Gehe auf Aufbau, Strukturen und Beschriftungen ein."
                    ),
                },
                {"role": "user", "images": [image_bytes]},
            ],
        )
        return response["message"]["content"].strip()
    except Exception as e:
        print("⚠️ Fehler bei der Bildbeschreibung:", e)
        return "[Fehler bei der Bildanalyse]"

# ==============================
# DOCX-Verarbeitung
# ==============================
def process_docx(file_path):
    print(f"\n📄 Bearbeite Word-Dokument: {os.path.basename(file_path)}")
    doc = Document(file_path)

    for rel in tqdm(list(doc.part.rels.values()), desc="Ersetze Bilder"):
        if "image" in rel.reltype:
            image_data = rel.target_part.blob
            description = describe_image_with_ollama(image_data)

            # Suche Textstelle, an der das Bild eingebettet ist
            found = False
            for paragraph in doc.paragraphs:
                for run in paragraph.runs:
                    if "graphicData" in run._element.xml:
                        run.clear()
                        run.add_text(f"[Bildbeschreibung: {description}]")
                        run.font.size = Pt(10)
                        run.italic = True
                        found = True
                        break
                if found:
                    break

    output_file = os.path.join(OUTPUT_PATH, os.path.basename(file_path))
    doc.save(output_file)
    print(f"✅ Gespeichert unter: {output_file}")

# ==============================
# PDF-Verarbeitung
# ==============================
def process_pdf(file_path):
    print(f"\n📘 Bearbeite PDF: {os.path.basename(file_path)}")
    doc = fitz.open(file_path)
    all_descriptions = []

    for page_number in tqdm(range(len(doc)), desc="Extrahiere Bilder"):
        page = doc[page_number]
        images = page.get_images(full=True)
        for img_index, img in enumerate(images):
            xref = img[0]
            base_image = doc.extract_image(xref)
            image_bytes = base_image["image"]

            description = describe_image_with_ollama(image_bytes)
            all_descriptions.append(
                f"Seite {page_number+1}, Bild {img_index+1}:\n{description}\n"
            )

    # Speichere alle Beschreibungen als Textdatei
    output_file = os.path.join(
        OUTPUT_PATH, os.path.splitext(os.path.basename(file_path))[0] + "_beschreibungen.txt"
    )
    with open(output_file, "w", encoding="utf-8") as f:
        f.write("\n".join(all_descriptions))
    print(f"✅ Bildbeschreibungen gespeichert unter: {output_file}")

# ==============================
# Hauptprogramm
# ==============================
def main():
    files = [f for f in os.listdir(DOCS_PATH) if f.lower().endswith((".docx", ".pdf"))]
    if not files:
        print("⚠️ Keine DOCX- oder PDF-Dateien im 'docs'-Ordner gefunden.")
        return

    for filename in files:
        file_path = os.path.join(DOCS_PATH, filename)
        if filename.lower().endswith(".docx"):
            process_docx(file_path)
        elif filename.lower().endswith(".pdf"):
            process_pdf(file_path)

    print("\n🎯 Verarbeitung abgeschlossen!")

if __name__ == "__main__":
    main()
