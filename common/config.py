import os

REPO = "Nahida4479/Silver-Palace-Polish-Translation"
RELEASE_PREFIX = f"https://github.com/{REPO}/releases/download/"
# pusty = tryb lokalny: bez serwera, aplikacja używa paczki z `python -m scripts.build_pak --local`
SERVER_URL = os.environ.get("SPOLSZCZENIE_SERVER", "").rstrip("/")

# Paczka tłumaczeń z serwera (JSON); aplikacja pokazuje je jako napisy OCR nad grą
PAK_NAME = "Spolszczenie.json"
# Klucze AES gry (mainKey + dynamicKeys, wersja global): https://github.com/formagGinoo/silverpalace-keys
#   global: https://formagginoo.github.io/silverpalace-keys/global/keys.json
#   cn:     https://formagginoo.github.io/silverpalace-keys/cn/keys.json
KEYS_URL = "https://formagginoo.github.io/silverpalace-keys/global/keys.json"
# Opcjonalnie: lokalny plik keys.json (zamiast pobierania) i dodatkowy klucz
KEYS_FILE = os.environ.get("SPOLSZCZENIE_KEYS", "")
GAME_AES_KEY = os.environ.get("SPOLSZCZENIE_AES", "")
GAME_TITLES = ("silverpalace",)

MAX_PAK_BYTES = 200 * 1024 * 1024
MAX_BATCH = 5000
MAX_STATUS = 10000
MAX_BODY = 8 * 1024 * 1024
MAX_RELEASE = 20000
MAX_SOURCE_CHARS = 2000
MAX_ID_CHARS = 256
