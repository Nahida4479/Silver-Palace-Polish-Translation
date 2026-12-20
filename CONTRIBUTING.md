## Struktura

```
app/                 aplikacja gracza: napisy OCR (tkinter, rapidocr_onnxruntime, mss, PyInstaller)
  assets/            grafika postaci (materiał z gry, patrz niżej)
common/              wspólny kod: tabele .data, paki gry, hash, DeepL, konfiguracja
server/              serwer API (FastAPI + SQLite) i panel autora (admin.py)
scripts/             extract.py, translate.py, build_pak.py, build_app.py, get_repak.py
data/pl.csv          tłumaczenie (hash, namespace, key, source_crc, text): bez angielskich tekstów
data/overrides.csv   ręczne poprawki autora (hash, text): najwyższy priorytet
data/glossary.csv    słownik nazw własnych dla DeepL (en, pl)
tests/               testy (python -m unittest)
.github/workflows/   build.yml (tłumaczenie), app.yml (aplikacja Linux + Windows)
```