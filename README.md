<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/logo/white.png">
    <img src="assets/logo/black.png" alt="VoltEMS" width="420">
  </picture>
</p>

<p align="center">
  Zarządzanie energią w domu z fotowoltaiką, magazynem i falownikiem Deye - w Home Assistant.<br>
  <b>Konfigurujesz raz i zapominasz.</b>
</p>

<p align="center">
  <b>Obsługiwane falowniki: Deye</b> (hybrydowe, także zgodne Sunsynk)
</p>

<p align="center">
  <a href="https://my.home-assistant.io/redirect/marketplace_repository/?owner=Fificzu&repository=voltems&category=integration"><img src="assets/badges/my-ha-marketplace-pl.svg" alt="Otwórz repozytorium VoltEMS w Marketplace swojego Home Assistant" height="40"></a>
</p>

<p align="center">
  <a href="https://github.com/Fificzu/voltems/releases"><img src="https://img.shields.io/github/v/release/Fificzu/voltems?label=wydanie&color=18bcf2&logo=github" alt="Najnowsze wydanie"></a>
  <a href="https://www.home-assistant.io/"><img src="https://img.shields.io/badge/Home_Assistant-2026.11%2B-18bcf2?logo=homeassistant&logoColor=white" alt="Home Assistant 2026.11 lub nowszy"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/licencja-GPL--3.0-blue" alt="Licencja GPL-3.0"></a>
  <a href="https://discord.gg/BQ5uEN9hJ"><img src="https://img.shields.io/badge/Discord-do%C5%82%C4%85cz-5865F2?logo=discord&logoColor=white" alt="Dołącz do Discorda VoltEMS"></a>
  <a href="https://buycoffee.to/fificzu"><img src="https://img.shields.io/badge/Postaw_kaw%C4%99-buycoffee.to-00C48C?logo=buymeacoffee&logoColor=white" alt="Postaw kawę na buycoffee.to"></a>
</p>

<p align="center">
  <img src="assets/screenshots/mix.png" alt="VoltEMS na komputerze i telefonie: Start, Ceny i plan AUTO">
</p>

---

VoltEMS to integracja Home Assistant z własnym panelem w bocznym menu. Pokazuje przepływy
energii, liczy ceny zakupu i sprzedaży z Twojej taryfy i cen RCE, prognozuje produkcję PV
i zużycie, a planer **AUTO** układa plan pracy baterii na resztę dnia i całe jutro. Wszystko
działa lokalnie, w Twoim Home Assistant.

> **Sterowanie falownikiem jest domyślnie wyłączone.** Bez niego VoltEMS pracuje w **trybie
> podglądu**: odczytuje falownik, liczy plan i podaje instrukcję, co ustawić ręcznie. Sterowanie
> włączasz sam, po liście kontrolnej. Od tej chwili VoltEMS zapisuje ustawienia do falownika.

## Co potrafi

- **Start:** przepływ energii na żywo (PV, sieć, dom, bateria), bateria z SOC i czasem do pełna,
  podsumowanie dnia w kWh i zł, temperatury.
- **Ceny:** cena zakupu z taryfy (operator + sprzedawca, strefy, święta) i cena sprzedaży z RCE
  (PSE) na dziś i jutro, z rozbiciem na składniki.
- **Prognoza:** produkcja PV z Solcast (opcjonalnie) i zużycie domu z historii Home Assistant.
- **Harmonogram:** plan 24 h w trybach Normalna praca / Ładowanie / Sprzedaż, skompilowany do
  6 programów Time of Use falownika, z porównaniem z tym, co falownik ma ustawione.
- **AUTO:** planer wybiera godziny ładowania, sprzedaży i trzymania energii według strategii
  (Bezpieczeństwo, Zrównoważona, Maksymalny zysk), z uzasadnieniem każdej godziny. Przy
  włączonym sterowaniu sam wysyła plan do falownika. Opcjonalna rezerwa na burzę lub blackout:
  gdy wybrany alarm (np. ostrzeżenie IMGW) jest włączony, bateria trzyma zadany poziom.
  Opcjonalne ładowanie do 100 % co kilka dni wyrównuje ogniwa w najtańszych godzinach.
- **Sterowanie:** wysyłka harmonogramu (Manual) albo planu AUTO, podgląd dokładnych zapisów
  przed wysyłką, odczyt kontrolny i naprawa rozbieżności.
- **Statystyki:** sprzedaż, zakup i bilans w zł i kWh za dzień, tydzień, miesiąc i rok,
  rozliczane godzina po godzinie, także wstecz z historii Home Assistant.
- **Encje do automatyzacji:** `binary_sensor.voltems_cheap_hour` (najtańsze godziny w ciągu
  24 h: ładowarka EV, bojler, zmywarka) i `binary_sensor.voltems_pv_surplus` (nadwyżka PV przy
  pełnej baterii: grzałka, klimatyzacja).
- **Panel na telefonie i komputerze:** motyw jasny albo ciemny, domyślnie jak w Home Assistant,
  do zmiany w Ustawieniach → Wygląd.
- **Dziennik, powiadomienia, kopie:** zmiany w falowniku spoza VoltEMS, plany AUTO,
  powiadomienia na telefon z podsumowaniem dnia, kopia przed każdą zmianą ustawień,
  eksport i import konfiguracji.

## Zrzuty ekranu

Zrzuty pochodzą z podglądu panelu na danych przykładowych (`npm run screenshots`).

### Telefon

| Start | Ceny | Prognoza | Harmonogram | Statystyki |
|:---:|:---:|:---:|:---:|:---:|
| <img src="assets/screenshots/mobile/start.png" width="160" alt="Start na telefonie"> | <img src="assets/screenshots/mobile/prices.png" width="160" alt="Ceny na telefonie"> | <img src="assets/screenshots/mobile/forecast.png" width="160" alt="Prognoza na telefonie"> | <img src="assets/screenshots/mobile/schedule.png" width="160" alt="Plan AUTO na telefonie"> | <img src="assets/screenshots/mobile/stats.png" width="160" alt="Statystyki na telefonie"> |

### Komputer

<p align="center">
  <img src="assets/screenshots/desktop/start.png" alt="Start: przepływ energii, ceny teraz, temperatury, bateria i podsumowanie dnia">
</p>

| Ceny | Prognoza |
|:---:|:---:|
| <img src="assets/screenshots/desktop/prices.png" alt="Ceny: wykres godzinowy, najlepsze godziny i składniki ceny"> | <img src="assets/screenshots/desktop/forecast.png" alt="Prognoza produkcji PV i zużycia"> |

| Harmonogram | Statystyki |
|:---:|:---:|
| <img src="assets/screenshots/desktop/schedule.png" alt="Plan AUTO godzina po godzinie"> | <img src="assets/screenshots/desktop/stats.png" alt="Statystyki dnia: bilans, autokonsumpcja, sprzedaż i zakup"> |

## Wymagania

- **Home Assistant 2026.11** lub nowszy, z włączonym `recorder` (domyślnie jest).
- **Falownik Deye** (lub zgodny Sunsynk) widoczny w Home Assistant przez jedną z integracji:
  - dodatek [Sunsynk/Deye Inverter (kellerza)](https://github.com/kellerza/sunsynk), sprawdzony
    na falowniku;
  - [ha-solarman](https://github.com/davidrapan/ha-solarman) (profil Deye P3 lub hybrydowy
    jednofazowy), **eksperymentalnie**;
  - [ESPHome Lewa-Reka](https://github.com/Lewa-Reka/esphome-deye-inverter) (RS485),
    **eksperymentalnie**.

  Przy presecie eksperymentalnym VoltEMS wyśle program do falownika dopiero wtedy, gdy zapis
  testowy (panel: Sterowanie → Zapis testowy) potwierdzi każdy rodzaj pola: liczbę, listę,
  przełącznik i godzinę. Dla innych integracji encje można zmapować ręcznie (preset "Własne
  mapowanie").
- **Taryfa z katalogu VoltEMS:** Enea, PGE, Tauron, Energa, Stoen; albo sensor z cenami
  dynamicznymi (np. Pstryk).
- **Opcjonalnie:** darmowe konto [Solcast](https://toolkit.solcast.com.au/) (konto hobbystyczne)
  dla prognozy PV.

## Instalacja

<a href="https://my.home-assistant.io/redirect/marketplace_repository/?owner=Fificzu&repository=voltems&category=integration"><img src="assets/badges/my-ha-marketplace-pl.svg" alt="Otwórz repozytorium VoltEMS w Marketplace swojego Home Assistant" height="40"></a>

1. Kliknij przycisk powyżej: otworzy VoltEMS w Marketplace Twojego Home Assistant. Możesz też
   dodać repozytorium ręcznie jako własne: `https://github.com/Fificzu/voltems`, kategoria
   **Integracja**.
2. Pobierz **VoltEMS** w Marketplace i zrestartuj Home Assistant.
3. **Ustawienia → Urządzenia i usługi → Dodaj integrację → VoltEMS.** Kreator dopasuje encje
   falownika (preset Sunsynk/kellerza, ha-solarman lub Lewa-Reka robi to automatycznie) i pokaże
   status każdego pola.
4. Otwórz **VoltEMS** w bocznym menu. Panel poprosi o **baterię** (pojemność, rezerwa, koszt
   zużycia) i **taryfę** (operator, sprzedawca, zegar licznika). Prognoza PV jest opcjonalna.
5. Gotowe. Dalsze zmiany robisz w panelu: **Więcej → Ustawienia**.

## Bezpieczeństwo

- Sterowanie jest domyślnie wyłączone. Włączysz je dopiero po liście kontrolnej: dane w
  porządku, program ToU czytelny, 15 minut bez zmian w falowniku spoza VoltEMS, świeża kopia
  ustawień falownika i kopia zapasowa Home Assistant.
- Każdy zapis do falownika przechodzi przez jeden moduł z kompletem kontroli (wyłącznik,
  tylko encje zmapowanego falownika, dostępność, zakresy wartości, limit dobowy, odczyt
  kontrolny). Test w kodzie pilnuje, że nigdzie indziej nie ma wywołań zapisu.
- Przy zaniku sieci (praca wyspowa) albo gdy stanu sieci nie da się odczytać, VoltEMS nie
  zapisuje do falownika nic, aż sieć wróci.
- Przed włączeniem wyłącz sterowanie w innych systemach, które zmieniają ustawienia falownika.
  Dwa sterowniki naraz będą sobie nadpisywać ustawienia.
- Brak danych, dane nieaktualne albo `unavailable` oznaczają: brak decyzji i wpis w dzienniku.
  VoltEMS niczego nie zgaduje.
- Przed każdą zmianą ustawień powstaje kopia, którą przywrócisz jednym dotknięciem.

## Prywatność

VoltEMS działa w całości w Twoim Home Assistant. Łączy się tylko z:

- **PSE** (`api.raporty.pse.pl`) - publiczne ceny RCE,
- **Solcast** - prognoza PV, wyłącznie jeśli podasz klucz,
- **Open-Meteo** (`api.open-meteo.com`) - temperatura zewnętrzna, wyłącznie jeśli wybierzesz ją
  w Ustawieniach → Ogrzewanie i temperatura. Wysyłamy tylko lokalizację z Home Assistant
  zaokrągloną do ok. 10 km, bez klucza. Dane pogodowe: Open-Meteo.com (CC BY 4.0).

Nie wysyła żadnych danych o Twojej instalacji ani telemetrii. Klucz Solcast jest przechowywany
w konfiguracji Home Assistant i nigdy nie trafia do panelu; eksport konfiguracji pomija go,
chyba że wyraźnie zaznaczysz inaczej.

## Odpowiedzialność

VoltEMS zmienia ustawienia urządzenia elektrycznego. Używasz go **na własną
odpowiedzialność**: sprawdź plan i podgląd zapisów przed włączeniem sterowania, a ustawienia
bezpieczeństwa falownika i baterii (limity prądów, SOC) zostaw zgodne z zaleceniami producenta
i instalatora. Autor nie odpowiada za szkody, koszty energii ani skutki zmian w falowniku.
VoltEMS nie jest powiązany z producentami falowników ani z innymi projektami do sterowania nimi.

## Licencja

VoltEMS jest wolnym oprogramowaniem na licencji [GPL-3.0](LICENSE): bez opłat i **bez
gwarancji**. Wszystkie funkcje, w tym AUTO, są dostępne dla każdego. Możesz go używać,
zmieniać i rozpowszechniać, a zmienione wersje muszą pozostać na tej samej licencji.
Licencja nie obejmuje nazwy i logo VoltEMS: wersja zmieniona przez kogoś innego nie może
występować jako oficjalny VoltEMS.
Jeśli VoltEMS Ci się przydaje, możesz dobrowolnie wesprzeć projekt:

<a href="https://buycoffee.to/fificzu"><img src="https://buycoffee.to/static/img/share/share-button-primary--pl.png" width="195" height="51" alt="Postaw kawę dla Fificzu na buycoffee.to"></a>

## Zgłoszenia

Błędy i propozycje (także nowe taryfy) zgłaszaj w
[Issues](https://github.com/Fificzu/voltems/issues). Pytania i rozmowy o konfiguracji:
[Discord VoltEMS](https://discord.gg/BQ5uEN9hJ). Do zgłoszenia błędu dołącz diagnostykę
z Home Assistant (**Ustawienia → Urządzenia i usługi → VoltEMS → Pobierz diagnostykę**);
sekrety są w niej ukryte.

## Rozwój

```bash
uv python install 3.14 && uv sync && npm ci
npm run check    # typy, lint i testy (Python i TypeScript)
npm run build    # panel do custom_components/voltems/frontend/
npm run deploy   # build na Twój HA przez SSH: upload, sprawdzenie konfiguracji, restart (pyta)
npm run dev      # zmiany w panelu wysyłane na HA na bieżąco, bez restartu
```

Oznaczenia `D-123` i odwołania do `docs/` w komentarzach kodu odnoszą się do wewnętrznego dziennika
decyzji i dokumentacji projektu, które nie są publikowane. Kod i komentarze opisują zachowanie
samodzielnie.

`deploy` i `dev` potrzebują pliku `.env.local` z adresem HA, tokenem i dostępem SSH: skopiuj
`.env.example` do `.env.local` i uzupełnij. Plik jest poza repo i nie trafia do wydania.
