import os
from docx import Document
from docx.shared import Pt
from PIL import Image
import ollama
from tqdm import tqdm

# Pfade anpassen
DOCS_PATH = "docs"
OUTPUT_PATH = "output_docs"
os.makedirs(OUTPUT_PATH, exist_ok=True)

# ==============================
#  Ollama Vision – Bildbeschreibung
# ==============================
def describe_image_with_ollama(image_bytes):
    """Erzeugt eine sachliche Beschreibung eines Bildes mit Llama 3.2 Vision."""
    try:
        response = ollama.chat(
            model="llama3.2-vision",
            messages=[
                {
                    "role": "user",
                    "content": (
                        "Beschreibe die technische Zeichnung präzise, sachlich und neutral, "
                        "so dass sie für ein Genehmigungsverfahren verständlich ist. "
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
#  DOCX-Verarbeitung
# ==============================
def process_docx(file_path):
    """Liest ein Word-Dokument ein, ersetzt eingebettete Bilder durch Beschreibungen."""
    print(f"\n📄 Bearbeite Datei: {os.path.basename(file_path)}")
    doc = Document(file_path)

    # Alle eingebetteten Bilder auslesen
    image_rels = [r for r in doc.part.rels.values() if "image" in r.reltype]

    for rel in tqdm(image_rels, desc="Bilder analysieren"):
        image_data = rel.target_part.blob
        description = describe_image_with_ollama(image_data)

        # Bild-Text im Dokument ersetzen
        replaced = False
        for paragraph in doc.paragraphs:
            for run in paragraph.runs:
                # Wenn das XML des Runs eine Grafik enthält → ersetzen
                if "graphicData" in run._element.xml:
                    run.clear()
                    run.add_text(f"[Bildbeschreibung: {description}]")
                    run.font.size = Pt(10)
                    run.italic = True
                    replaced = True
                    break
            if replaced:
                break

        # Falls kein Run gefunden wurde, Beschreibung am Ende ergänzen
        if not replaced:
            para = doc.add_paragraph(f"[Bildbeschreibung: {description}]")
            para.runs[0].font.size = Pt(10)
            para.runs[0].italic = True

    # Speichern des neuen Dokuments
    output_file = os.path.join(OUTPUT_PATH, os.path.basename(file_path))
    doc.save(output_file)
    print(f"✅ Gespeichert unter: {output_file}\n")

# ==============================
#  Hauptprogramm
# ==============================
def main():
    print("🔍 Starte Verarbeitung ...")
    for filename in os.listdir(DOCS_PATH):
        if filename.lower().endswith(".docx"):
            file_path = os.path.join(DOCS_PATH, filename)
            process_docx(file_path)
    print("🎯 Alle Dokumente wurden verarbeitet!")

if __name__ == "__main__":
    main()
