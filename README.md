# Silver-Palace-Polish-Translation

![App](./Public/App.png)



<p align="center" style="text-align: center; font-weight: bold;">Nieoficjalne, fanowskie tłumaczenie Silver Palace. Na licencji AGPL.</p>

<div align="center">
<img src="https://img.shields.io/badge/Silver_Palace-Polskie_t%C5%82umaczenie-red" alt="Silver Palace PL">
<img src="https://img.shields.io/badge/Windows-0078D6?logo=windows&logoColor=white" alt="Windows">
<img src="https://img.shields.io/badge/Linux-000000?logo=linux&logoColor=white" alt="Linux">
<a href="./LICENSE"><img src="https://img.shields.io/badge/license-AGPL--3.0-blue"></a>
<img src="https://github.com/Nahida4479/Silver-Palace-Polish-Translation/actions/workflows/build.yml/badge.svg">
</div>

<!-- 
## Jak to działa

![Jak_to_dziala?](./Public/dziala_tlumaczenie.gif)
<p align="center" style="text-align: center; font-weight: bold;">Program czyta angielski tekst z ekranu przez OCR i w miejscu kwestii postaci pokazuje chmurkę z polskim tłumaczeniem. Menu i przyciski zostają po angielsku. **Program nie zmienia plików gry** więc nie ma ryzyka na zbanowanie konta.
</p> -->

# Windows

Odpal pobrany z [najnowszego release](https://github.com/Nahida4479/Silver-Palace-Polish-Translation/releases/latest) plik `.exe`, podaj ścieżkę do gry (jeżeli nie została automatycznie wykryta) i kliknij **Włącz napisy**.

Napisy działają w osobnych wątkach (zrzut `mss`, OCR `rapidocr_onnxruntime`), więc gra i okno aplikacji się nie zacinają. Najpierw skanowany jest dolny fragment okna gry, gdzie zwykle są dialogi (`ROI` w `app/subtitles.py`), a gdy tam nic nie pasuje, całe okno. Chmurka pokazuje się tylko, gdy okno Silver Palace jest aktywne. Ponieważ kwestie idą po kolei, tłumaczenie następnej linii pojawia się już po kilku pierwszych literach, zanim gra dopisze resztę.

## Steam + Proton (Linux)

Aplikacja sama szuka gry w bibliotekach Steama, jeśli jej nie znajdzie możesz samemu dodać folder gry za pomocą opcji **Wskaż folder gry**. 

# System aktualizacji

Po aktualizacji Silver Palace aplikacja sama wysyła na serwer nowo wykryte teksty z gry, których nie ma jeszcze w paczce tłumaczeń (można to też zrobić przyciskiem **Wyślij nowe teksty**). Serwer przyjmuje je dopiero wtedy, gdy zgłosi je co najmniej kilku różnych graczy (domyślnie 3), a potem uruchamia na GitHubie workflow.

Workflow pobiera nowe teksty z serwera i tłumaczy je za darmo przez Google Tłumacza (`deep-translator`), małymi paczkami, z przerwami i ponawianiem przy błędach. Imiona, nazwy z `data/nazwy.txt`, znaczniki i tekst w cudzysłowie są chronione przed tłumaczeniem. Potem Claude Sonnet sprawdza i poprawia tłumaczenia według zasad z `common/claude_review.py`, kontekstu z `data/kontekst.txt` i glosariusza. Gotowe teksty trafiają do `data/pl.csv`, a workflow buduje nową paczkę Spolszczenie.json i publikuje ją jako wydanie. Aplikacja co 2 minuty sprawdza na GitHubie, czy jest nowa wersja, pobiera ją i weryfikuje sumę kontrolną.

Istniejące tłumaczenia z `data/pl.csv` i poprawki z `data/overrides.csv` nie są nadpisywane. Teksty, których nie udało się przetłumaczyć poprawnie, dostają na serwerze status `review` (`python -m server.admin list`).

## Postać gracza: kobieta albo mężczyzna

W aplikacji przycisk **Postać** przełącza między męską i kobiecą postacią gracza, a wybór zostaje zapamiętany po ponownym uruchomieniu. Domyślne tłumaczenie z `data/pl.csv` jest dla mężczyzny. Wersje kwestii dla kobiety trafiają do `data/pl_kobieta.csv` (kolumny `hash` i `text`, hash z `pl.csv`). Gdy kwestia nie ma wersji żeńskiej, aplikacja pokazuje zwykłą.

## Ustawienia tłumaczenia w GitHub Actions

Sekrety (Settings > Secrets and variables > Actions > Secrets):

- `ANTHROPIC_API_KEY`: klucz API do sprawdzania przez Claude. Bez niego zostaje samo tłumaczenie Google.
- `DEEPL_API_KEY` (opcjonalnie): zapasowe tłumaczenie, gdy Google zablokuje zapytania.

Zmienne (zakładka Variables), wszystkie opcjonalne:

| Zmienna | Domyślnie | Znaczenie |
|---|---|---|
| `GOOGLE_MAX_CHARS` | 200000 | maks. znaków do Google na jedno uruchomienie, reszta w kolejnym |
| `GOOGLE_DELAY` | 1 | sekundy przerwy między zapytaniami do Google |
| `REVIEW_MAX_CHARS` | 60000 | maks. znaków sprawdzanych przez Claude na jedno uruchomienie |
| `REVIEW_MAX_USD_RUN` | 0.5 | maks. koszt Claude na jedno uruchomienie (USD) |
| `REVIEW_MAX_USD_MONTH` | 5 | maks. koszt Claude w miesiącu (USD), licznik w `data/claude_usage.json` |

Warto też ustawić miesięczny limit wydatków w Anthropic Console.

## Budowanie aplikacji lokalnie

```bash
python -m scripts.build_app     
```


# Licencja

Opublikowano na licencji [GNU Affero General Public License v3.0](./LICENSE) (AGPL-3.0-only) © 2026 [nahida4479](https://github.com/Nahida4479).
