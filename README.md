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

Napisy działają w osobnych wątkach niż gra, więc gra i okno aplikacji nie powinny lagować. Najpierw skanowany jest dolny fragment okna gry, gdzie zwykle są dialogi, a gdy w tym miejscu nie zostanie nic znalezione to skanowane jest całe okno. Chmurka pokazuje się tylko, gdy okno Silver Palace jest aktywne. Ponieważ kwestie idą po kolei, tłumaczenie następnej linii pojawia się już po kilku pierwszych literach, zanim gra dopisze resztę.

## Steam + Proton (Linux)

W terminalu sesji graficznej uruchom poniższe polecenie bez `sudo`. Potrzebujesz Bash, curl, Pythona 3, sha256sum, xdotool, libXfixes i systemd z obsługą `graphical-session.target`.

```bash
curl -fsSL https://raw.githubusercontent.com/Nahida4479/Silver-Palace-Polish-Translation/main/scripts/install-linux.sh | bash
```

Instalator sprawdza sumę SHA-256, zapisuje aplikację w `~/.local/bin`, uruchamia ją i włącza autostart przy logowaniu do sesji graficznej. Ponowne wykonanie polecenia aktualizuje aplikację i uruchamia ją ponownie.

Aplikacja szuka gry w bibliotekach Steama. Jeśli jej nie znajdzie, kliknij **Wskaż folder gry**. Napisy włączają się automatycznie także przy ręcznym uruchomieniu aplikacji. OCR czeka na aktywne okno gry w X11. Na Waylandzie wykrywanie okna i kliknięć może nie działać. Napisy możesz też włączyć ręcznie przyciskiem **Włącz napisy**. Zielony przycisk **Wyłącz napisy** zatrzymuje tłumaczenie.

Aby zatrzymać aplikację i wyłączyć autostart, wykonaj `systemctl --user disable --now silver-palace-pl.service`.

# System aktualizacji

Po aktualizacji Silver Palace aplikacja sama wysyła na serwer nowo wykryte teksty z gry, których nie ma jeszcze w paczce tłumaczeń (można to też zrobić przyciskiem **Wyślij nowe teksty**). Serwer przyjmuje je dopiero wtedy, gdy zgłosi je co najmniej kilku różnych graczy (domyślnie 3), a potem uruchamia na GitHubie workflow.

Workflow pobiera nowe teksty z serwera i tłumaczy je za darmo przez Google Tłumacza (`deep-translator`), małymi paczkami, z przerwami i ponawianiem przy błędach. Imiona, nazwy z `data/nazwy.txt`, znaczniki i tekst w cudzysłowie są chronione przed tłumaczeniem. Potem `Claude Sonnet` po API sprawdza i poprawia tłumaczenia według zasad z `common/claude_review.py` i kontekstu z `data/kontekst.txt`. Gotowe teksty trafiają do `data/pl.csv`, a workflow buduje nową paczkę `Spolszczenie.json` i publikuje ją jako [release]((https://github.com/Nahida4479/Silver-Palace-Polish-Translation/releases/latest)). Aplikacja co 2 minuty sprawdza czy na GitHubie znajduje się nowa wersja następnie ją pobiera i weryfikuje sumę kontrolną (aby nikt nie mógł podmienić paczki tłumaczeń).

## Wybór płci Detektywa

W aplikacji przycisk **Postać** pozwala na przełączenie się między `Hugin` a `Munin` (kobietą a mężczyzną), wybór zostaje zapamiętany na stałe, jednak możesz zmienić płeć w każdej chwili. Domyślne tłumaczenie z `data/pl.csv` jest dla mężczyzny. Wersje kwestii dla kobiety trafiają do `data/pl_kobieta.csv`. 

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

Opublikowano na licencji [GNU Affero General Public License v3.0](./LICENSE) (AGPL-3.0-only) © 2026 [nahida4479](https://github.com/Nahida4479).
