# Silver-Palace-Polish-Translation

![App](./Public/App.png)



<p align="center" style="text-align: center; font-weight: bold;">Nieoficjalne, fanowskie tłumaczenie Silver Palace. Kod projektu na licencji AGPL.</p>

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
<p align="center" style="text-align: center; font-weight: bold;">Program czyta angielski tekst z ekranu przez OCR i w miejscu kwestii postaci pokazuje chmurkę z polskim tłumaczeniem. Menu i przyciski zostają po angielsku. Program nie zmienia plików gry.
</p> -->

## Przed instalacją

Zapoznaj się z [informacjami o ryzyku korzystania z aplikacji](DISCLAIMER.md) i [zasadami prywatności — wersja robocza](PRIVACY.md). Rozpoznawanie obrazu odbywa się lokalnie bez ingerencji w pliki gry (za pomocą OCR). Brakujące dialogi z plików gry mogą być automatycznie zgłaszane na serwer także po wyłączeniu napisów.

# Windows

W [wydaniach](https://github.com/Nahida4479/Silver-Palace-Polish-Translation/releases) znajdź najnowszą wersję oznaczoną `app-v` i uruchom `Spolszczenie-windows.exe`. Napisy włączają się automatycznie. Jeśli aplikacja nie znajdzie instalacji, użyj **Wskaż folder gry**.

OCR sprawdza tytuł i proces aktywnego okna. Czyta dolny środek okna gry, pomijając boczne przyciski i dolne rogi. Rozpoznana w całości kwestia pojawia się od razu. Krótkie kwestie mogą być dopasowane w całości. Dłuższy dialog może zostać rozpoznany już po pierwszym słowie, jeśli jest jednoznaczne lub pomaga kolejność kwestii. Lewy przycisk myszy odsłania tekst bez blokowania kliknięcia w grze.

## Steam + Proton (Linux)

W terminalu uruchom poniższe polecenie bez `sudo`. Potrzebujesz Bash, curl, Pythona 3, sha256sum, xdotool, libXfixes, libxcb z modułem Composite (libxcb-composite.so.0) i systemd z obsługą `graphical-session.target`.

```bash
curl -fsSL https://raw.githubusercontent.com/Nahida4479/Silver-Palace-Polish-Translation/main/scripts/install-linux.sh | bash
```

Instalator sprawdza sumę SHA-256, zapisuje aplikację w `~/.local/bin`, uruchamia ją i włącza autostart. Ponowne wykonanie polecenia aktualizuje aplikację i uruchamia ją ponownie.

Aplikacja szuka gry w bibliotekach Steama. Jeśli jej nie znajdzie, kliknij **Wskaż folder gry**. Napisy włączają się automatycznie także przy ręcznym uruchomieniu aplikacji. OCR czeka na aktywne okno gry w X11 lub XWayland. Grę uruchomioną przez gamescope na pełnym ekranie aplikacja czyta ze strumienia PipeWire, który gamescope udostępnia. Do tego potrzebujesz xrandr, pw-dump oraz GStreamera z wtyczką PipeWire i PyGObject dla systemowego Pythona. Napisy możesz też włączyć ręcznie przyciskiem **Włącz napisy**.

Aby zatrzymać aplikację i wyłączyć autostart, wykonaj `systemctl --user disable --now silver-palace-pl.service`.

# System aktualizacji

## Aplikacja

Program na Windowsie i Linuksie sprawdza wydania na GitHubie po uruchomieniu GUI i co 6 godzin. Numer wersji znajdziesz na pasku tytułu. Program pobiera w tle nowsze stabilne wydanie z tagiem `app-vX.Y.Z`, sprawdza sumę SHA-256 z pliku `SHA256SUMS` i czeka na zamknięcie wykrytej gry. Przed podmianą sprawdza, czy nowa wersja potrafi utworzyć okno. Następnie automatycznie uruchamia się ponownie z zachowaniem ustawień.

Folder aplikacji musi być zapisywalny. Kopia poprzedniego programu ma końcówkę `.sp-previous`. Jeśli podmiana lub wywołanie nowego procesu się nie powiedzie, program próbuje przywrócić poprzedni plik. W razie późniejszej awarii zamknij aplikację i przywróć kopii pierwotną nazwę. Starsze wersje bez aktualizatora wymagają jednorazowej ręcznej aktualizacji.

Uruchomienie ze źródeł oraz tryby `--sync` i `--wrap` nie aktualizują programu. Lokalna kompilacja korzysta z ostatniego osiągalnego tagu aplikacji i może zostać zastąpiona przez nowsze wydanie. Bez numeru wersji aktualizator pozostaje wyłączony.

## Tłumaczenia

Do wyświetlania znanych dialogów służą indeks OCR dołączony do aplikacji i paczka tłumaczeń `Spolszczenie.json`. Przy pierwszym uruchomieniu potrzebna jest paczka z tłumaczeniami. Jeśli aplikacja nie może odczytać plików PAK, nadal wyświetla znane napisy, ale nie zgłasza nowych dialogów. Nie modyfikuje plików gry.

Aplikacja sprawdza dostępność aktualizacji tłumaczeń co około 2 minuty. Odczytuje PAK, aby wykryć brakujące dialogi. Można je też zgłosić przyciskiem **Wyślij nowe teksty**. Po osiągnięciu progu niezależnych zgłoszeń (domyślnie 3) serwer kieruje dialog do tłumaczenia. Gdy kolejka jest pełna, aplikacja ponawia nieprzyjęte zgłoszenia.

Automatyczne tłumaczenie obejmuje wpisy rozpoznane jako dialogi. Serwer może używać DeepL. GitHub Actions korzysta z Google, a po blokadzie może skorzystać z DeepL. Weryfikacja przez Claude zależy od konfiguracji i dostępnego budżetu. Workflow zapisuje tłumaczenia w `data/pl.csv`, znormalizowane klucze OCR w `data/ocr_updates.json` i publikuje nową paczkę z sumą SHA-256.

## Wybór płci Detektywa

W prawym górnym rogu kliknij **Wygląd dymka**. Wybierz jednolite tło lub gradient z 2–4 kolorów. Kliknij próbki, aby zmienić kolory i zobaczyć podgląd ze złotą ramką. **Zapisz** od razu zmienia wygląd napisów i zapamiętuje ustawienia na kolejne uruchomienia. Aby wrócić do bordowego gradientu, wybierz **Domyślne**, a potem **Zapisz**.

**Hugin** to postać męska, **Munin** to postać żeńska. Aby zmienić postać, kliknij **Wyłącz napisy**, następnie przycisk z imieniem postaci i **Włącz napisy**. Aplikacja zapamięta wybór. Każde włączenie napisów ponownie wczytuje tłumaczenia dla wybranej postaci. Warianty żeńskie pochodzą z `data/pl_kobieta.csv`.

## Budowanie aplikacji lokalnie

```bash
python -m scripts.build_app     
```

# Serwer Docker
```bash
docker run -d \
  --name silver-palace-server \
  --restart unless-stopped \
  --env-file .env \
  -p 8005:8000 \
  -v silver-palace-data:/data \
  ghcr.io/nahida4479/silver-palace-polish-translation-serwer:latest
```

# Licencja

Własny kod projektu jest dostępny na licencji [GNU Affero General Public License v3.0](./LICENSE) (AGPL-3.0-only). © 2026 [Nahida4479](https://github.com/Nahida4479).

Osobne warunki obejmują [grafiki, dialogi i indeks OCR](ASSETS.md) oraz [komponenty zewnętrzne](THIRD_PARTY_NOTICES.md).
