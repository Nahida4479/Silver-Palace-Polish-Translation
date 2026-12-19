import os

REPO = "Nahida4479/Silver-Palace-Polish-Translation"
RELEASE_PREFIX = f"https://github.com/{REPO}/releases/download/"
SERVER_URL = os.environ.get("SPOLSZCZENIE_SERVER", "https://spolszczenie.example.com").rstrip("/")

PAK_NAME = "Spolszczenie_P.pak"
PAK_VERSION = "V11"
MOUNT_POINT = "../../../"
PROJECT_NAME = os.environ.get("SPOLSZCZENIE_PROJECT", "SilverPalace")
LOCRES_SUFFIX = "Content/Localization/Game/en/Game.locres"
LOCRES_PATH = f"{PROJECT_NAME}/{LOCRES_SUFFIX}"
GAME_AES_KEY = os.environ.get("SPOLSZCZENIE_AES", "")
GAME_TITLES = ("silverpalace",)

MAX_PAK_BYTES = 200 * 1024 * 1024
MAX_BATCH = 500
MAX_STATUS = 2000
MAX_SOURCE_CHARS = 2000
MAX_ID_CHARS = 256
