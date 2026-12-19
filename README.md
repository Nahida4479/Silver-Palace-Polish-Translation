# Spolszczenie Silver Palace

![App](./Public/App.png)



<p align="center" style="text-align: center; font-weight: bold;">Nieoficjalne, fanowskie tłumaczenie Silver Palace. Na licencji AGPL.</p>

<div align="center">
<img src="https://img.shields.io/badge/Silver_Palace-Polskie_t%C5%82umaczenie-red" alt="Silver Palace PL">
<img src="https://img.shields.io/badge/Windows-0078D6?logo=windows&logoColor=white" alt="Windows">
<img src="https://img.shields.io/badge/Linux-000000?logo=linux&logoColor=white" alt="Linux">
<a href="./LICENSE"><img src="https://img.shields.io/github/license/Nahida4479/Silver-Palace-Polish-Translation"></a>
<img src="https://github.com/Nahida4479/Silver-Palace-Polish-Translation/actions/workflows/build.yml/badge.svg">
</div>


> [!NOTE]
> Spolszczenie działa jak **napisy do fabuły**: program czyta angielski tekst z ekranu (OCR) i w miejscu kwestii postaci (fabuła, rozmowy z NPC) pokazuje czerwoną chmurkę z polskim tłumaczeniem. Menu i przyciski zostają po angielsku. **Program nie zmienia plików gry.** Gra musi działać w oknie albo w oknie bez ramki (nie w pełnym ekranie wyłącznym). To nieoficjalne spolszczenie, niezatwierdzone przez twórców gry.

## Jak to działa

![Jak_to_dziala?](./Public/Jak_dziala.gif)

# Windows

Odpal pobrany z [najnowszego release](https://github.com/Nahida4479/Silver-Palace-Polish-Translation/releases/latest) plik `.exe`, podaj ścieżkę do gry (jeżeli nie została automatycznie wykryta) i kliknij **Włącz napisy**.

## Steam + Proton (Linux)

Aplikacja sama szuka gry w bibliotekach Steama, jeśli jej nie znajdzie możesz samemu dodać folder gry za pomocą opcji **Wskaż folder gry**. Opcjonalnie możesz pobierać nowe tłumaczenie przy każdym starcie gry (napisy i tak włącza się w oknie programu). W Steamie wejdź w Właściwości → Opcje uruchamiania i wpisz:

```
/ścieżka/do/Spolszczenie --wrap %command%
```

## Bezpieczeństwo

- Każdy tekst ma identyfikator `sha256`. Serwer sam przelicza hash i odrzuca nieprawidłowe zgłoszenia.
- Ochrona przed spamem: limit zapytań na IP, cooldown 30 s na wysyłkę, maks. 500 linijek i 512 KB na żądanie, limit długości tekstu, próg 3 zgłaszających (IP trzymane tylko jako HMAC z solą), dzienny limit znaków DeepL, limit wielkości kolejki, ręczne zatwierdzanie i odrzucanie.
- `repak` jest pobierany wraz z sumą SHA256 (`scripts/get_repak.py`).


## Jak działają napisy

Od wersji 1.0.1.16 gra wczytuje teksty tylko z paków ze swojej sprawdzanej listy, więc dodatkowy pak z tłumaczeniem jest ignorowany. Dlatego spolszczenie nie zmienia gry, tylko nakłada napisy:

1. Serwer wydaje paczkę `Spolszczenie.json` (tabela → ID → suma CRC angielskiego tekstu + tłumaczenie).
2. Po kliknięciu **Włącz napisy** aplikacja czyta angielskie teksty z plików gry (tylko odczyt, tabele `SilverPalace/Content/TableData/Binary/Client/c_*_en.data`) i bierze z nich dialogi: całe tabele fabuły `c_scenario_*` oraz zdania mówione z `c_en` (rozmowy z NPC; bez znaczników, liczb i zmiennych innych niż imię gracza, min. 4 słowa). Teksty, których angielski oryginał zmienił się po aktualizacji gry, są pomijane.
3. Co ~0,8 s robi zrzut ekranu, rozpoznaje tekst ([RapidOCR](https://github.com/RapidAI/RapidOCR), lokalnie, bez wysyłania obrazu) i dopasowuje wiersze do dialogów (także kwestie w kilku wierszach i z drobnymi błędami OCR; jednowyrazowe kwestie są pomijane, żeby nie myliły się z przyciskami).
4. W miejscu angielskiej kwestii pojawia się czerwona chmurka z tłumaczeniem. Na Windows chmurka jest niewidoczna dla zrzutu ekranu (OCR widzi grę pod nią), a kliknięcia przechodzą do gry. Na Linuksie chmurka chowa się na chwilę na czas zrzutu, więc może lekko migać.
5. **Wyślij nowe teksty** wysyła na serwer wszystkie nieprzetłumaczone teksty gry (nie tylko dialogi). Napisy nadal pokazują tylko dialogi, menu i reszta zostają po angielsku.

Klucze AES do odczytu paków aplikacja pobiera z [silverpalace-keys](https://github.com/formagGinoo/silverpalace-keys) i zapamiętuje lokalnie. Gra musi mieć język tekstu ustawiony na **English**.

## Ręczny pipeline

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
python -m scripts.get_repak
python -m scripts.extract                               # wszystkie teksty z gry -> data/en.csv (gra wykrywana automatycznie albo --game)
DEEPL_API_KEY=... python -m scripts.translate           # -> data/pl.csv (fabuła, potem rozmowy NPC, potem reszta gry; po aktualizacji gry tylko nowe lub zmienione teksty; zapis co 50 tekstów, przy wyczerpanym limicie zatrzymuje się i zachowuje postęp)
python -m scripts.build_pak                             # -> dist/Spolszczenie.json
python -m scripts.build_pak --local                     # jw. + kopia do aplikacji na tym komputerze (test bez serwera)
```

Lokalnie przez Ollamę (bez klucza i limitu znaków, z `data/glossary.csv`; zapis co 20 tekstów, można przerwać i wznowić):

```bash
python -m scripts.translate --ollama MODEL                 # np. SpeakLeash/bielik-11b-v2.3-instruct:Q5_K_M
```

Bez klucza API (tłumaczenie dokumentów .docx, np. Google Tłumacz albo DeepL):

```bash
python -m scripts.translate --export                                    # nieprzetłumaczone teksty (nowe lub zmienione) -> data/do_tlumaczenia/czesc_01.docx... (maks. 90 000 znaków na plik, zmień: --export 50000)
python -m scripts.translate --export --txt                              # to samo jako .txt (gdy tłumacz nie przyjmuje .docx; blok: linia #id#, potem tekst)
python -m scripts.translate --import "data/do_tlumaczenia/czesc_01 pl.docx"  # przetłumaczony plik -> data/pl.csv
```

Plik to tabela: kolumna 1 to krótki id (`001-20010001` = rozdział 001, ID tekstu; nie zmieniaj), 2 to tekst. Import pomija wiersze, w których tłumaczenie zgubiło znaczniki (`{PlayerName}`, `{0}`, `<...>`, nowe linie).

Bez zmiennej `SPOLSZCZENIE_SERVER` aplikacja działa w trybie lokalnym: nie łączy się z serwerem i używa paczki z `build_pak --local`.

`SPOLSZCZENIE_KEYS=/ścieżka/keys.json` pozwala użyć lokalnego pliku z kluczami zamiast pobierania.


## Serwer

```bash
pip install -r server/requirements.txt
cp server/.env.example server/.env    # uzupełnij sekrety (min. 32 znaki)
set -a; . server/.env; set +a
uvicorn server.app:app --host 127.0.0.1 --port 8000
cloudflared tunnel --url http://127.0.0.1:8000     # albo nazwany tunel na Twojej domenie
```


## Budowanie aplikacji lokalnie

```bash
python -m scripts.build_app     # dist/linux/Spolszczenie albo dist/windows/Spolszczenie.exe
```

> [!WARNING]
> Grafika postaci (`app/assets/red_rose.webp`) to materiał z gry Silver Palace, należy do jej twórców i jest użyta w celach fanowskich, niekomercyjnych.

# Licencja

Opublikowano na licencji [GNU Affero General Public License v3.0](./LICENSE) (AGPL-3.0-only) © 2026 [nahida4479](https://github.com/Nahida4479).
