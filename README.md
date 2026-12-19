# Spolszczenie Silver Palace

> **Nieoficjalne, fanowskie tłumaczenie.** Projekt nie jest powiązany z twórcami ani wydawcą gry Silver Palace.
> Modyfikacja plików gry może naruszać jej regulamin, a anti-cheat może zablokować konto: używasz na własne ryzyko.
> Spolszczenie jest darmowe. W razie zgłoszenia DMCA sporny plik zostanie usunięty.

Aplikacja instaluje plik `Spolszczenie_P.pak` do `Content/Paks/~mods/` i pilnuje, żeby był zawsze aktualny.
Gry **nie trzeba** uruchamiać przez aplikację: po instalacji paka odpalasz ją normalnie.

## Jak to działa

```
[aplikacja gracza] <-> [serwer API (FastAPI)] -> [DeepL]
        ^                    | repository_dispatch
        |                    v
        +---- Release <- [GitHub Actions: pending -> pl.csv -> .locres -> _P.pak -> /ack]
```

1. Aplikacja pobiera `GET /v1/manifest`, porównuje SHA256 i w razie potrzeby pobiera nowy pak z GitHub Releases.
2. Odczytuje `Game.locres` z paków gry (przez `repak`), znajduje teksty bez tłumaczenia i wysyła je (`POST /v1/submit`, maks. raz na 30 s).
3. Serwer tłumaczy linijkę dopiero, gdy zgłoszą ją co najmniej 3 różne adresy IP (albo autor ją zatwierdzi), w dziennym limicie znaków DeepL.
4. Co 30 min serwer budzi workflow `build.yml`, który dopisuje tłumaczenia do `data/pl.csv`, buduje pak, robi Release i woła `/v1/ack`.

## Steam + Proton (Linux)

Aplikacja sama szuka gry w bibliotekach Steama, także w prefiksach Protona (`steamapps/compatdata/*/pfx/drive_c/...`).
Jeśli nie znajdzie, kliknij **Wskaż folder gry**.

Opcjonalnie możesz robić synchronizację przy każdym starcie gry. Wtedy w Steamie wejdź w Właściwości → Opcje uruchamiania i wpisz:

```
/ścieżka/do/Spolszczenie --wrap %command%
```

Tak samo działa pole „Wrapper command” w Heroic i Lutris.

## Struktura

```
app/                 aplikacja gracza (tkinter + Pillow, PyInstaller)
  assets/            grafika postaci (materiał z gry, patrz niżej)
common/              wspólny kod: format .locres, hash, DeepL, konfiguracja
server/              serwer API (FastAPI + SQLite) i panel autora (admin.py)
scripts/             extract.py, translate.py, build_pak.py, build_app.py, get_repak.py
data/pl.csv          tłumaczenie (hash, namespace, key, source_crc, text): bez angielskich tekstów
data/overrides.csv   ręczne poprawki autora (hash, text): najwyższy priorytet
data/glossary.csv    słownik nazw własnych dla DeepL (en, pl)
tests/               testy (python -m unittest)
.github/workflows/   build.yml (tłumaczenie), app.yml (aplikacja Linux + Windows)
```

`data/en.csv` (oryginalne angielskie teksty) jest w `.gitignore`. Repo zawiera tylko hashe i polskie teksty.

## Hash i bezpieczeństwo

- Każdy tekst ma identyfikator `sha256(namespace \0 key \0 source_crc \0 tekst EN)`. Serwer sam przelicza hash i odrzuca niezgodne zgłoszenia.
- Aplikacja przyjmuje tylko manifest wskazujący na `github.com/Nahida4479/Silver-Palace-Polish-Translation/releases/download/vN/Spolszczenie_P.pak`, pobiera maks. 200 MB i sprawdza SHA256 przed podmianą pliku. Serwer musi działać po HTTPS.
- Klucz DeepL i token GitHuba są tylko na serwerze lub w GitHub Secrets. `/v1/pending` i `/v1/ack` wymagają sekretu (porównanie stałoczasowe).
- Ochrona przed spamem: limit zapytań na IP, cooldown 30 s na wysyłkę, maks. 500 linijek i 512 KB na żądanie, limit długości tekstu, próg 3 zgłaszających (IP trzymane tylko jako HMAC z solą), dzienny limit znaków DeepL, limit wielkości kolejki, ręczne zatwierdzanie i odrzucanie.
- Placeholdery (`{0}`, `<tag>`, `\n`) są chronione przed DeepL. Tłumaczenie, które je zgubi, trafia do ręcznej weryfikacji (`review`).
- `repak` jest pobierany w wersji przypiętej do sumy SHA256 (`scripts/get_repak.py`).

## Co już wiadomo o grze (wersja 1.0.1.0, launcher Global)

- Instalacja: `SilverPalaceLauncherGlobal/Silver Palace/SilverPalace/Content/Paks` (pod Protonem w `compatdata/<id>/pfx/drive_c/Program Files/`).
- Unreal Engine, paki `.pak` w wersji V11 + IoStore (`.utoc/.ucas`), nazwa projektu `SilverPalace`.
- **Paki są zaszyfrowane AES**: indeks części jest jawny, ale dane już nie. Bez klucza nie da się odczytać tekstów.
- **Teksty prawdopodobnie nie są w `Game.locres`**: w paku aktualizacji są własne tabele `TableData/Binary/Client/c_<język>.data` (en, de, fr, ja, ko, ru, zh...). Jeśli to potwierdzi się po odszyfrowaniu, `build_pak` trzeba będzie przestawić z `.locres` na ten format.
- Aktualizacje gra pobiera jako paki `_P` do `Saved/Paks/BaseResource` (aplikacja przeszukuje je przed `Content/Paks`).
- **Anti-cheat: ACE (Anti-Cheat Expert, Tencent)** ze sterownikami jądra (`Binaries/Win64/AntiCheatExpert`). Dodatkowy pak może zostać wykryty: najpierw przetestuj na koncie, którego nie szkoda.

## Do sprawdzenia (TODO)

| Co | Gdzie | Domyślnie |
|---|---|---|
| Klucz AES paków | `GAME_AES_KEY` / `SPOLSZCZENIE_AES` | brak |
| Format `c_en.data` albo obecność `Game.locres` | po odszyfrowaniu, FModel | ? |
| Czy gra wczytuje `~mods` i czy ACE na to reaguje | ręczny test | ? |
| Adres serwera | `SERVER_URL` / `SPOLSZCZENIE_SERVER` | `https://spolszczenie.example.com` |
| Polskie znaki w czcionce | ręcznie | ? |

Spolszczenie nadpisuje angielski `Game.locres`, więc w grze ustaw język **angielski**.
Plik jest zapisywany w wersji Compact (UE sam przelicza hashe kluczy), a `source_crc` jest brany z oryginalnego pliku gry.

Pierwszy test: zbuduj pak (`python -m scripts.build_pak`), wrzuć do `Content/Paks/~mods/` i sprawdź, czy gra startuje i pokazuje tekst.

## Ręczny pipeline (MVP)

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
python -m scripts.get_repak
tools/repak --aes-key KLUCZ get Gra/Content/Paks/pakchunk0-Windows.pak SilverPalace/Content/Localization/Game/en/Game.locres > Game.locres
python -m scripts.extract Game.locres                  # -> data/en.csv
DEEPL_API_KEY=... python -m scripts.translate          # -> data/pl.csv
python -m scripts.build_pak --repak tools/repak         # -> dist/Spolszczenie_P.pak
```

### Pierwsze tłumaczenie bez DeepL API

Żeby nie zużywać limitu DeepL, pierwsze (duże) tłumaczenie możesz zrobić sam: ręcznie, w DeepL przez przeglądarkę albo innym narzędziem.

1. `python -m scripts.extract Game.locres` tworzy prywatny `data/en.csv` (`hash, namespace, key, source_crc, source`).
2. Zrób kopię, np. `moje.csv`, i dopisz kolumnę `text` z polskim tekstem. Kolumna `hash` musi zostać bez zmian, a placeholdery (`{0}`, `<tag>`, `\n`) muszą zostać zachowane.
3. `python -m scripts.translate --import moje.csv` dopisuje tłumaczenia do `data/pl.csv` (bez klucza DeepL). Wiersze ze złym hashem, pustym tekstem albo zgubionymi placeholderami są pomijane i wypisywane.
4. Commit i push `data/pl.csv`: workflow `build.yml` sam zbuduje pak, zrobi Release i zaktualizuje manifest na serwerze.

Serwer nie musi znać tych tłumaczeń: aplikacja porównuje grę z zainstalowanym pakiem, więc wysyła tylko linijki, których w paku nie ma.
Do DeepL trafią więc tylko teksty z przyszłych aktualizacji gry.

Słownik nazw własnych: uzupełnij `data/glossary.csv`, uruchom `python -m scripts.translate --create-glossary` i wpisz ID do `DEEPL_GLOSSARY_ID`.

## Serwer

```bash
pip install -r server/requirements.txt
cp server/.env.example server/.env    # uzupełnij sekrety (min. 32 znaki)
set -a; . server/.env; set +a
uvicorn server.app:app --host 127.0.0.1 --port 8000
cloudflared tunnel --url http://127.0.0.1:8000     # albo nazwany tunel na Twojej domenie
```

Serwer słucha tylko na `127.0.0.1`. Ruch przychodzi przez Cloudflare Tunnel, który ustawia `CF-Connecting-IP`.
Token GitHuba: fine-grained, tylko to repo, uprawnienie Contents: read/write.

Panel autora (na serwerze, bez HTTP):

```bash
python -m server.admin list --status review
python -m server.admin set HASH "poprawne tłumaczenie"
python -m server.admin approve HASH ...
python -m server.admin reject HASH ...
python -m server.admin run
```

## GitHub

Sekrety repo (Settings → Secrets → Actions): `SERVER_URL`, `SERVER_SECRET` (= `ACTIONS_SECRET` z serwera).
Opcjonalna zmienna: `PROJECT_NAME`.

- `build.yml`: `repository_dispatch` (`new-translations`), ręcznie albo po pushu zmian w `data/pl.csv` / `data/overrides.csv`.
- `app.yml`: tag `app-v*` albo ręcznie. Buduje Linux (Ubuntu 22.04) i Windows, robi Release z `SHA256SUMS`.

## Budowanie aplikacji lokalnie

```bash
python -m scripts.build_app     # dist/linux/Spolszczenie albo dist/windows/Spolszczenie.exe
```

Grafika postaci (`app/assets/red_rose.webp`) to materiał z gry Silver Palace, należy do jej twórców i jest użyta w celach fanowskich, niekomercyjnych.
Na prośbę właściciela praw zostanie usunięta. Bez niej aplikacja działa, tylko bez postaci w tle.

## Testy

```bash
python -m unittest discover -s tests -t .
```
