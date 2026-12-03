# ECHO-DATA

Publiczne dane makroekonomiczne dla ECHO News. Bez prywatnych raportów, danych osobowych, tokenów i płatnych API.

## Etap 1 – kolektory

| Seria | Źródło | Zakres |
|---|---|---|
| CPI r/r i m/m | [GUS – miesięczne wskaźniki CPI](https://publikacje.new.stat.gov.pl/portal-publikacje/miesieczne-wskazniki-cen-towarow-i-uslug-konsumpcyjnych-od-1982-r) | Od 2015 r., o ile tablica jest poprawnie odczytana |
| Bezrobocie rejestrowane | [GUS – rynek pracy](https://stat.gov.pl/obszary-tematyczne/rynek-pracy/bezrobocie-rejestrowane/) | Od 2015 r., kraj, miesięcznie |
| Mediana wynagrodzeń brutto | GUS – miesięczne publikacje rozkładu wynagrodzeń | Kolejne dostępne miesiące i okresy porównawcze |
| Kursy średnie | [NBP Web API](https://api.nbp.pl/) – tabela A | Od pierwszego poprawnego uruchomienia |

CPI z tablic historycznych nie jest szybkim szacunkiem. Szybkie szacunki CPI będą osobnym źródłem w kolejnym etapie. Nie zastępujemy CPI przez HICP ani bezrobocia rejestrowanego przez BAEL.

## Automatyzacja

W zakładce Actions uruchom workflow **ECHO-DATA – aktualizacja statystyk** przez **Run workflow**. Workflow wykonuje testy parserów, pobiera dane, zapisuje zmiany i sygnalizuje nieudane pobrania. Harmonogram: codziennie 05:17 UTC (06:17 zimą, 07:17 latem w Polsce), bez gwarancji punktualnego startu.

Wyniki, po pierwszym uruchomieniu:
- `data/latest.json` – aktualny stan wskaźników dla portalu i analityka.
- `data/series/*.json` – historia według okresu.
- `data/status.json` – rezultat pobrania poszczególnych źródeł.

Każdy rekord zawiera okres i źródło. Przy awarii zachowujemy ostatnią poprawną serię, oznaczamy niepowodzenie; brak danych nie jest zastępowany zerem. Git zachowuje historię zmian i rewizji. Dane z tabel GUS są przypisywane GUS.

## Uruchomienie lokalne (opcjonalne)

Python 3.12:

```sh
python -m pip install -r requirements.txt
python -m unittest discover -s tests -v
python scripts/collect.py
```

## Dalsze etapy

1. Zweryfikować pierwsze rzeczywiste pobranie względem publikacji źródłowych.
2. Dodać szybki szacunek CPI, BAEL, bezrobocie 16 województw i dane o długotrwałym bezrobociu oraz wieku produkcyjnym.
3. Dodać ustawową płacę minimalną według dat obowiązywania i stopy NBP.
4. Generować spójne dane JSON barometru, mapę i obliczenia wskaźników.
5. Podłączyć ECHO News i codzienny raport dopiero po weryfikacji.

Stan: kod pierwszego etapu, testy jednostkowe i workflow. Integracja z rzeczywistymi źródłami wymaga potwierdzenia po uruchomieniu Actions.
