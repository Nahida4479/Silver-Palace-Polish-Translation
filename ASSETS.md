# Materiały graficzne, dialogi i indeks OCR

[AGPL-3.0-only](LICENSE) określa warunki udostępniania własnego kodu projektu. Obecność materiału w repozytorium lub instalatorze nie oznacza, że autorzy projektu mogą udzielić licencji na wszystkie jego elementy.

## Grafiki i prezentacja aplikacji

| Plik | Zastosowanie | Pochodzenie i stan dokumentacji |
|---|---|---|
| `app/assets/red_rose.webp` | Tło okna i ikona aplikacji | Grafika postaci z gry. Repozytorium nie zawiera odrębnej licencji na tę ilustrację. |
| `app/assets/hugin.png`, `app/assets/munin.png` | Portrety w przycisku wyboru postaci | Pliki dostarczone do projektu. Nazwy wskazują zamierzone role. Brakuje udokumentowanego źródła i warunków redystrybucji. |
| `Public/App.png`, `Public/dzialanie.png`, `Public/dziala_tlumaczenie.gif` | Prezentacja programu i jego działania | Materiały demonstracyjne mogą zawierać grafikę, interfejs oraz tekst gry. Prawa do tych elementów pozostają przy ich uprawnionych. |

[Skrypt budowania](scripts/build_app.py) dołącza do programu cały katalog `app/assets`. Kadrowanie portretu na ekranie nie usuwa oryginalnego pliku z dystrybucji. Pliki z `Public` są częścią repozytorium, ale ten skrypt nie dodaje ich do aplikacji.

## Teksty i dane

| Zasób | Zawartość i dystrybucja |
|---|---|
| `data/en.csv` | Lokalny eksport angielskich tekstów gry. Git ignoruje ten plik. |
| `app/assets/ocr.json.gz` | Indeks dołączony do programu. Zawiera identyfikatory, sumy kontrolne i **czytelne po rozpakowaniu, znormalizowane angielskie dialogi**. Kompresja i normalizacja nie usuwają treści utworu. |
| `data/ocr_updates.json` | Plik tworzony przy aktualizacjach indeksu. Workflow może go zapisać w Git, a jego wpisy trafiają do paczki tłumaczeń. |
| `data/pl.csv`, `data/pl_kobieta.csv`, `data/overrides.csv`, `data/Przetłumaczone/` | Polskie tłumaczenia, warianty i materiały redakcyjne oparte na dialogach gry. |
| `data/nazwy.txt`, `data/glossary.csv`, `data/kontekst.txt` | Materiały pomocnicze wykorzystywane podczas tłumaczenia i redakcji. |
| `Spolszczenie.json` | Publikowana paczka z polskimi tekstami, wariantami oraz, jeśli są dostępne, aktualizacjami indeksu OCR. |

Tłumaczenia mogą stanowić opracowania oryginalnych utworów. Prawa do wkładu tłumaczy i redaktorów nie zastępują praw do scenariusza. Zobacz [art. 2 polskiej ustawy o prawie autorskim i prawach pokrewnych](https://eli.gov.pl/eli/DU/2025/24/ogl).

## Przed kolejnym wydaniem

1. Dla każdej grafiki zapisz źródło, autora lub uprawnionego, datę pozyskania i podstawę udostępnienia. Ustal, czy zgoda obejmuje kadrowanie oraz dystrybucję w aplikacji.
2. Zweryfikuj osobno uprawnienia do pozyskiwania dialogów, przekazywania ich usługom tłumaczeniowym, publikacji tłumaczeń i rozpowszechniania angielskiego indeksu. Sprawdź [zasady wydawcy](https://silverpalace.elementagames.com/en-us/newsDetail?id=86).
3. Jeśli nie można potwierdzić podstawy użycia, wstrzymaj publikację danego materiału. Sprawdź również wcześniejsze wydania, archiwa i historię Git.

W zgłoszeniu dotyczącym praw do materiału wskaż ścieżkę, wersję i źródło oryginału. [Publiczne zgłoszenia projektu](https://github.com/Nahida4479/Silver-Palace-Polish-Translation/issues) służą do przekazania informacji niewymagających poufności.
