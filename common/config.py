import os

REPO = "Nahida4479/Silver-Palace-Polish-Translation"
RELEASE_PREFIX = f"https://github.com/{REPO}/releases/download/"
SERVER_URL = os.environ.get(
    "SPOLSZCZENIE_SERVER", "https://sp.nahida4479.org"
).rstrip("/")
PAK_NAME = "Spolszczenie.json"
KEYS_URL = "https://formagginoo.github.io/silverpalace-keys/global/keys.json"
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
