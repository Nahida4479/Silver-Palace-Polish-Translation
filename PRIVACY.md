# Prywatność w Silver Palace Polish Translation

## Co dzieje się po uruchomieniu

**Rozpoznawanie obrazu odbywa się na komputerze gracza.** Aplikacja sprawdza tytuł aktywnego okna, proces, położenie i rozmiar okna gry. Monitoruje też stan lewego przycisku myszy, aby odsłonić całą kwestię. Kod klienta nie wysyła zrzutów ekranu ani wyników OCR na serwer tłumaczeń.

**Automatyczne zgłaszanie brakujących dialogów działa osobno.** Aplikacja może odczytywać angielskie teksty z archiwów gry i wysyłać brakujące kwestie bez klikania przycisku „Wyślij nowe teksty”. Wyłączenie napisów zatrzymuje OCR, ale nie wyłącza synchronizacji ani zgłoszeń.

## Dane na komputerze

- W systemie Windows aplikacja zapisuje dane w `%APPDATA%\spolszczenie-silver-palace`. W Linuksie używa `$XDG_CONFIG_HOME/spolszczenie-silver-palace`, domyślnie `~/.config/spolszczenie-silver-palace`.
- Plik `state.json` może zawierać ścieżkę instalacji, wybór postaci, wersje gry i tłumaczenia, identyfikatory zgłoszeń oraz daty synchronizacji. W tym samym katalogu mogą znajdować się `Spolszczenie.json` i lokalna pamięć podręczna `keys.json`.
- W trybie awaryjnym KDE Spectacle wykonuje zrzut aktywnego okna do tymczasowego pliku PNG. Program usuwa katalog tymczasowy po obsłużeniu zrzutu. Przy przełączaniu okien zrzut może objąć inne okno.
- Włączenie `SPOLSZCZENIE_DEBUG` może spowodować wypisanie rozpoznanych tekstów do konsoli lub dziennika usługi. Przed udostępnieniem logów usuń informacje prywatne.

## Połączenia i odbiorcy

| Odbiorca | Cel i przekazywane informacje |
|---|---|
| Serwer projektu, domyślnie `sp.nahida4479.org` | Pobieranie informacji o wydaniu, sprawdzanie statusu oraz zgłaszanie braków. Zgłoszenie zawiera wersję gry, angielskie dialogi, nazwy tabel, identyfikatory wpisów, sumy kontrolne i skróty. Zapytanie o status zawiera skróty wpisów. |
| GitHub i infrastruktura pobierania plików | Sprawdzanie wydań, pobieranie paczek, sum kontrolnych i instalatora. Przy odczycie archiwów aplikacja może też pobrać dane pomocnicze z `formagginoo.github.io`. |
| GitHub Actions, Google, DeepL, Anthropic | W zależności od konfiguracji serwer i workflow przekazują teksty gry do tłumaczenia lub weryfikacji. Mogą też przekazać robocze tłumaczenia, słownik i kontekst. Kod zgłoszeń nie przekazuje tym usługom identyfikatora zgłaszającego z bazy serwera. |
| Publiczne repozytorium i wydania | Polskie tłumaczenia i znormalizowane angielskie teksty indeksu OCR mogą być publiczne. Historia Git i pobrane kopie mogą zachować wcześniejsze wersje. |

Przy bezpośrednim połączeniu odbiorca i obsługująca go infrastruktura mogą otrzymać adres IP oraz dane techniczne żądania. Aplikacja nie wymaga podania hasła ani loginu do gry. Wybór postaci i lokalna ścieżka instalacji nie należą do pól zgłoszenia dialogu.

## Adres IP i przechowywanie zgłoszeń

Serwer używa adresu IP do ograniczania liczby zapytań i rozróżniania zgłoszeń. Zależnie od konfiguracji odczytuje adres połączenia albo nagłówek `CF-Connecting-IP`. W pamięci procesu przechowuje adresy i znaczniki czasu. Okno limitowania ruchu nie jest gwarantowanym terminem usunięcia adresu z pamięci.

W tabeli zgłoszeń SQLite serwer zapisuje obok skrótu dialogu pseudonimowy identyfikator wyliczony z adresu IP i sekretu serwera. Pozwala on powiązać zgłoszenia z tego samego adresu. Nie gwarantuje anonimowości. Logi serwera i infrastruktury mogą osobno zawierać adresy IP. Kod nie ustala automatycznego terminu usuwania rekordów zgłoszeń. Wolumen Dockera zachowuje bazę po wymianie kontenera.

## Jak ograniczyć działanie programu

Zamknij aplikację, aby zatrzymać jej bieżące działanie. Jeśli korzystasz z instalatora linuksowego, zatrzymaj usługę i wyłącz autostart poleceniem `systemctl --user disable --now silver-palace-pl.service`. Po zamknięciu programu możesz usunąć lokalny katalog ustawień. Utracisz zapisane preferencje i pobraną paczkę. Nie usunie to zgłoszeń już przesłanych na serwer.
