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


## Jak to działa

![Jak_to_dziala?](./Public/dziala_tlumaczenie.gif)
<p align="center" style="text-align: center; font-weight: bold;">Program czyta angielski tekst z ekranu przez OCR i w miejscu kwestii postaci pokazuje chmurkę z polskim tłumaczeniem. Menu i przyciski zostają po angielsku. **Program nie zmienia plików gry** więc nie ma ryzyka na zbanowanie konta.
</p>

# Windows

Odpal pobrany z [najnowszego release](https://github.com/Nahida4479/Silver-Palace-Polish-Translation/releases/latest) plik `.exe`, podaj ścieżkę do gry (jeżeli nie została automatycznie wykryta) i kliknij **Włącz napisy**.

## Steam + Proton (Linux)

Aplikacja sama szuka gry w bibliotekach Steama, jeśli jej nie znajdzie możesz samemu dodać folder gry za pomocą opcji **Wskaż folder gry**. 

# System aktualizacji

Po aktualizacji Silver Palace aplikacja wysyła na serwer nowo dodane teksty z gry, których nie ma jeszcze w paczce tłumaczeń. Serwer przyjmuje je dopiero wtedy, gdy zgłosi je co najmniej kilku różnych graczy (domyślnie 3), a potem tłumaczy je przez `DeepL` w ramach dziennego limitu znaków. Gdy tłumaczenia są gotowe, serwer uruchamia na GitHubie workflow. Workflow pobiera tłumaczenia z serwera następnie dopisuje je do `data/pl.csv` oraz buduje nową paczkę Spolszczenie.json i publikuje ją jako nowe wydanie (release) w repozytorium. Aplikacja sprawdza czy na serwerze znajduje się nowa wersja paczki, jeżeli tak to ją pobiera i weryfikuje sumę kontrolną. 

## Budowanie aplikacji lokalnie

```bash
python -m scripts.build_app     
```


# Licencja

Opublikowano na licencji [GNU Affero General Public License v3.0](./LICENSE) (AGPL-3.0-only) © 2026 [nahida4479](https://github.com/Nahida4479).
