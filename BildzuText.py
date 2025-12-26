import os
from docx import Document
from docx.shared import Pt
from PIL import Image
import io
import ollama
from tqdm import tqdm

# Pfad zum Ordner mit Word-Dokumenten
DOCS_PATH = "docs"
OUTPUT_PATH = "output_docs"
os.makedirs(OUTPUT_PATH, exist_ok=True)

def describe_image_with_ollama(image_bytes):
    """Sendet ein Bild an Llama 3.2 Vision (11B) und gibt eine Beschreibung zurück."""
    try:
        response = ollama.chat(model="llama3.2-vision",
                               messages=[
                                   {
                                       "role": "user",
                                       "content": "Beschreibe die technische Zeichnung detailliert, sachlich und neutral, "
                                                  "so dass sie für ein Genehmigungsverfahren verständlich ist."
                                   },
                                   {
                                       "role": "user",
                                       "images": [image_bytes]
                                   }
                               ])
        return response["message"]["content"].strip()
    except Exception as e:
        print("Fehler bei der Bildbeschreibung:", e)
        return "[Fehler bei der Bildanalyse]"

def process_docx(file_path):
    """Liest ein Word-Dokument ein, ersetzt Bilder durch Beschreibungen und speichert eine neue Version."""
    print(f"Bearbeite Datei: {os.path.basename(file_path)}")
    doc = Document(file_path)

    # Durchlaufe alle Absätze und eingebetteten Bilder
    for rel in tqdm(doc.part.rels.values(), desc="Ersetze Bilder"):
        if "image" in rel.reltype:
            image_data = rel.target_part.blob
            description = describe_image_with_ollama(image_data)

            # Füge Beschreibungstext anstelle des Bildes ein
            paragraph = doc.add_paragraph()
            run = paragraph.add_run(description)
            run.font.size = Pt(10)
            run.italic = True

            # Optional: Entferne das Bild aus dem Dokument
            rel._target = None

    # Speichern des neuen Dokuments
    output_file = os.path.join(OUTPUT_PATH, os.path.basename(file_path))
    doc.save(output_file)
    print(f"Gespeichert unter: {output_file}\n")

def main():
    for filename in os.listdir(DOCS_PATH):
        if filename.endswith(".docx"):
            process_docx(os.path.join(DOCS_PATH, filename))

if __name__ == "__main__":
    main()
