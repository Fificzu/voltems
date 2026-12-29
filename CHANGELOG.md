# Zmiany

Wszystkie istotne zmiany w VoltEMS. Format według [Keep a Changelog](https://keepachangelog.com/pl/1.1.0/),
wersje według [SemVer](https://semver.org/lang/pl/). Wersje 0.x były wydaniami próbnymi.

## [Nieopublikowane]

## [1.1.1] - 2026-12-30

### Naprawiono

- **Ponowne dodanie VoltEMS po starej wersji nie włącza już sterowania:** jeśli integracja została
  usunięta w wersji 1.0.8 lub starszej przy włączonym sterowaniu, w Home Assistant zostawał plik
  z jej stanem i po ponownym dodaniu sterowanie wracało samo, ze starym harmonogramem. Kreator
  usuwa teraz takie pozostałości, więc nowa instalacja zawsze zaczyna z wyłączonym sterowaniem.
  Zwykłej aktualizacji to nie dotyczy: sterowanie zostaje takie, jakie było.

## [1.1.0] - 2026-12-25

### Dodano

- **Ładowanie do 100 % co kilka dni (opcja):** w ustawieniach AUTO wybierasz, co ile dni bateria ma
  być naładowana do pełna i przez ile godzin ma zostać pełna, żeby ogniwa się wyrównały. VoltEMS
  pamięta ostatnie pełne ładowanie (także sprzed włączenia opcji, ze statystyk Home Assistant),
  a AUTO wybiera najtańsze godziny przed terminem, najchętniej z PV. Jeśli bateria sama była pełna
  wystarczająco długo, czas liczy się od nowa. W trybie Manual harmonogram się nie zmienia,
  dostajesz tylko przypomnienie po terminie. Domyślnie wyłączone.
- **Nowe powiadomienie:** termin ładowania baterii do 100 %, z osobnym przełącznikiem.

### Naprawiono

- **Falownik nie utrzymał godziny startu programu:** gdy zapisana godzina po chwili wraca do starej
  wartości, VoltEMS od razu zapisuje ją jeszcze raz, zamiast wycofać całą wysyłkę i czekać z kolejną
  próbą pół godziny. Jeśli wartość wróci drugi raz, wycofuje zmiany i podaje właściwą przyczynę
  zamiast rady o restarcie dodatku Sunsynk.

## [1.0.13] - 2026-12-20

### Zmieniono

- **Taryfy na 2027:** stawki dystrybucji z taryf zatwierdzonych przez URE 17.12.2026 dla Enea
  Operator, PGE Dystrybucja, TAURON Dystrybucja, Energa-Operator i Stoen Operator (od 1.01.2027
  niższe o ok. 2 %), stawka jakościowa 0,0358 zł/kWh, opłata OZE 6,40 zł/MWh i kogeneracyjna
  3,41 zł/MWh netto. Ceny energii PGE Obrót i TAURON Sprzedaż bez zmian. Enea, Energa i E.ON nie
  mają jeszcze taryfy 2027, więc zostają ich ceny z 2026. Katalog jest ważny do 31.12.2027.
  Statystyki z 2026 liczą się dalej po stawkach 2026.
- **Enea G13active od 2027 ma strefy kwartalne:** w I i IV kwartale tania strefa 22–6 i droga 6–10
  oraz 15–22, w II i III kwartale tania 9–17 i droga 6–9 oraz 17–22. Weekendy i święta w całości
  w strefie taniej. Strefa droga kosztuje w dystrybucji 0,4567 zamiast 0,3032 zł/kWh.

### Naprawiono

- **Dwie stawki 2026 poprawione według taryf:** PGE G12n w nocy 0,0347 (było 0,0349) i Energa
  G12r poza szczytem 0,0882 (było 0,0879) zł/kWh.

## [1.0.12] - 2026-12-20

### Dodano

- **Wiersz „Falownik” na Start:** tryb pracy odczytany z falownika, zgodność programu ToU
  z wysłanym i godzina odczytu. Przy wstrzymaniu podaje przyczynę, a gdy AUTO ma nowszy plan,
  mówi, na co czeka.
- **Zysk AUTO względem pracy bez sterowania:** szacunek na Start i w planie AUTO, z końcem
  horyzontu planu. Ten sam model liczy oba warianty dla tych samych cen i prognoz.
- **Próg sprzedaży z profilu Sprzedaż w AUTO (opcja):** w ustawieniach AUTO (strategia
  „Maksymalny zysk”) można kazać AUTO nie sprzedawać poniżej minimalnej ceny z profilu.
- **Naprawy:** ostrzeżenie, gdy strefa czasowa Home Assistant nie jest polska, oraz gdy katalog
  taryf jest po dacie ważności.
- **Arkusze na telefonie:** gest „wstecz” zamyka najwyższy arkusz zamiast opuszczać ekran,
  a arkusz można zamknąć, przeciągając go w dół.
- **Cofnięcie** „Wczytaj z falownika” i „Odrzuć szkic” oraz potwierdzenie przełączenia
  Manual/AUTO, gdy sterowanie jest włączone.

### Zmieniono

- **AUTO sam waży sprzedaż z baterii:** domyślnie bez progu z profilu Sprzedaż (patrz opcja wyżej).
- **Rezerwa na tani dzień nie wymusza zakupu w drogiej strefie:** jej niedobór kosztuje planer
  mniej niż niedobór rezerwy podstawowej, więc nie dokupuje energii w szczycie tuż przed tanią
  strefą.
- **Rezerwa burzowa działa także w strategii „Jedno okno”.**
- **Szybsze przeliczanie planu:** jeden przebieg i rzadsza siatka dla magazynów powyżej 40 kWh.
- **Powiadomienia o błędach:** ten sam błąd najwyżej raz na 6 h, z przyczyną opisaną słowami.
- **Panel:** objaśnienia pojęć, odmiana liczebników, większe pola dotyku przy tym samym wyglądzie,
  błąd przy akcji, której dotyczy (z ponowieniem), animacje przepływu wstrzymane, gdy ich nie widać.

### Naprawiono

- **Zawieszona usługa falownika:** wywołanie bez odpowiedzi przez 30 s przerywa transakcję, a pola,
  które mogły się zapisać, są wycofywane.
- **Wyłączenie sterowania i przeładowanie integracji** czekają na koniec trwającego zapisu.
  Wyłączenie mówi, czy profil bezpieczny się zapisał.
- **Pauzy i blokady AUTO przetrwają restart** (także licznik nieudanych wysyłek).
- **Zmiana mapowania encji wyłącza sterowanie** z wpisem w dzienniku, zamiast sterować nowymi encjami.
- **Pola sterowania tylko z urządzenia falownika:** kreator i import kopii odrzucają encje
  zapisu z innego urządzenia.
- **Sprzedaż w AUTO tylko według aktualnego planu:** wysłany wcześniej program nie sprzeda w godzinie,
  w której nowy plan już nie sprzedaje.
- **Przywrócenie kopii nie nadpisuje wysłanego programu,** tylko szkic.
- **Czas polski dla RCE, stref taryf i statystyk** niezależnie od strefy czasowej Home Assistant.
  Częściowa odpowiedź PSE nie nadpisuje już pełnego dnia cen.
- **Zmiana czasu jesienią:** powtórzona godzina jest osobną godziną w wykonawcy.
- **Ceny dynamiczne:** dokładne okresy, sprzeczne ceny jako brak ceny, poprawne ceny po północy.
- **„Tania godzina”** dopiero przy co najmniej 6 znanych cenach dnia.
- **Budżet zapytań Solcast** sprawdzany względem liczby instalacji.
- **Statystyki:** brak odczytu w 5-minutowym przedziale jest brakiem, a nie zerem.
- **Pochodzenie energii w baterii** (z sieci czy z PV) liczone dokładniej.
- **Karta „Teraz” na wąskich ekranach:** długie wartości nie ściskają już etykiet.

## [1.0.11] - 2026-12-20

### Zmieniono

- **Kreator sam wybiera preset znalezionego falownika:** jeśli w Home Assistant jest
  urządzenie ha-solarman albo ESPHome Lewa-Reka (a nie ma Sunsynk), kreator zaznacza jego preset
  zamiast zawsze Sunsynk. Przy kilku pierwszeństwo ma Sunsynk (zweryfikowany).

### Naprawiono

- **Zgodność z Home Assistant 2027.10:** VoltEMS czytał listę wpisów konfiguracji urządzenia
  (`DeviceEntry.config_entries`), którą HA wycofuje (od 2026.12 ostrzeżenie w logu). Teraz
  korzysta z jednego wpisu urządzenia (`config_entry_id`), dostępnego od wspieranego minimum.

## [1.0.10] - 2026-12-19

### Zmieniono

- **Własne mapowanie mówi wprost, że jest tylko do odczytu:** przegląd pól nie wypisuje już
  „nieznane wartości wyboru” przy trybie pracy i ładowaniu w każdym programie ToU, co
  sugerowało złą encję. Zamiast tego jedna uwaga: harmonogram i sterowanie wymagają presetu
  integracji (Sunsynk, Solarman albo ESPHome Lewa-Reka). Panel przy blokadzie sterowania
  mówi to samo.

## [1.0.9] - 2026-12-18

### Naprawiono

- **Ponowne dodanie integracji zaczyna od wyłączonego sterowania:** po usunięciu VoltEMS
  zostawał zapisany stan sterowania, więc po ponownym dodaniu sterowanie włączało się samo
  i zapisywało nastawy ze starego programu. Usunięcie integracji kasuje teraz stan sterowania,
  wysłany program i plan AUTO. Dziennik, statystyki i kopie ustawień zostają.
- **Zapis testowy wraca także przy przeładowaniu i restarcie:** zapis ustawień w trakcie
  obserwacji zapisu testowego zostawiał wartość testową w falowniku. Teraz VoltEMS najpierw ją
  przywraca. Po restarcie przywraca ją, jeśli falownik wciąż ma wartość testową.
- **Bez zgadywania prądów:** bez zapisanych profili trybów i przy braku odczytu prądów lub
  limitu eksportu z falownika VoltEMS podstawiał maksimum falownika. Teraz harmonogram i AUTO
  czekają na odczyt albo na zapisanie profili.
- **Prąd ładowania z sieci nie przekracza profilu:** przy pełnym ładowaniu zaokrąglenie mogło dać
  1 A więcej, niż ustawiono w profilu Ładowanie.

## [1.0.8] - 2026-12-18

### Dodano

- **Presety ha-solarman i ESPHome Lewa-Reka (eksperymentalne):** kreator sam dopasuje encje
  falownika Deye z integracji [ha-solarman](https://github.com/davidrapan/ha-solarman) (profile
  trójfazowy i jednofazowy hybrydowy) oraz z konfiguracji ESPHome
  [Lewa-Reka](https://github.com/Lewa-Reka/esphome-deye-inverter) (3P i 1P). Presety nie były
  jeszcze sprawdzone na falowniku, więc wysyłka czeka, aż zapis testowy potwierdzi każdy rodzaj
  pola (liczbę, listę, przełącznik i godzinę).
- **Kontrola znaków mocy:** jeśli moc sieci albo baterii ma odwrócony znak (bilans PV + sieć +
  bateria nie zgadza się z domem), kreator to pokaże, a w trakcie pracy pojawi się zgłoszenie w
  Naprawach.
- **Sprzedaż w programie falownika (Sell, nowszy firmware Deye):** gdy któryś program ma
  włączoną sprzedaż, VoltEMS nie zapisuje programu i wyjaśnia, co wyłączyć.

## [1.0.7] - 2026-12-17

### Naprawiono

- **Mniej fałszywych odchyleń SOC:** plan przyjęty w trakcie godziny jest porównywany z SOC od
  chwili, w której powstał, a nie od pełnej godziny. Wcześniej AUTO mogło niepotrzebnie
  przeliczać i wymieniać plan.
- **Sprzedaż niezależna od progu eksportu PV:** gdy próg eksportu nadwyżki PV był wyższy niż
  próg sprzedaży z baterii, AUTO nie planowało sprzedaży, choć falownik by ją wykonał.
- **Arbitraż w jednym oknie przy niepełnych danych:** gdy prognoza zużycia kończyła się w
  szczycie, plan mógł uznać szczyt za najtańszą strefę i ładować w nim z sieci.
- **Opis „ładowanie do rezerwy”** pojawia się tylko wtedy, gdy ładowana energia rzeczywiście czeka
  na rezerwę.

## [1.0.6] - 2026-12-17

### Naprawiono

- **Sprzedaż AUTO w limicie profilu Sprzedaży:** godziny sprzedaży dostawały większy z limitów
  eksportu profili Sprzedaży i Normalnego, więc mogły eksportować więcej, niż pozwala profil
  Sprzedaży. Plan liczy też ładowanie z sieci i sprzedaż z prądami ich własnych profili, tak jak
  potem wykonuje je falownik.
- **Symulacja godziny sprzedaży zaczynającej się na SOC stopu:** falownik pracuje wtedy normalnie
  (bateria zasila dom, PV ładuje baterię), a symulacja AUTO i szacunek Manual zakładały sprzedaż.

## [1.0.5] - 2026-12-17

### Naprawiono

- **Brak zapisów przy nieaktualnych danych falownika:** naprawy programu i nastawy godzinowe
  czekają, aż dane znów będą aktualne (wcześniej sprawdzała to tylko wysyłka).
- **Uczciwy wynik wysyłki AUTO:** wysyłka liczy się jako udana dopiero, gdy falownik przyjął
  program i nastawy bieżącej godziny. Błąd nastaw nie jest już zgłaszany jako „AUTO wysłało plan”.
- **Sprzedaż według planu AUTO, gdy nowszy plan czeka:** wysłany plan AUTO nie dostaje już progu
  opłacalności sprzedaży z trybu Manual.
- **Stop sprzedaży bez „wojny” o tryb pracy:** po zejściu do SOC stopu falownik pracuje normalnie
  do końca godziny. SOC wahający się wokół stopu nie wstrzymuje już napraw z powiadomieniem o błędzie.
- **Limit zapisów nie przerywa wycofania:** zapis rusza tylko, gdy w dziennym limicie zmieści się
  też jego ewentualne wycofanie. Licznik zapisów dnia przeżywa restart HA.
- **AUTO wysyła tylko świeży plan:** po restarcie, nieudanym przeliczeniu albo zmianie ustawień
  w trakcie obliczeń falownik zostaje przy ostatnim programie, aż powstanie aktualny plan.
- **Arbitraż w jednym oknie:** łączenie programów nie przenosi już ładowania z sieci do drogiej
  strefy.

## [1.0.4] - 2026-12-17

### Naprawiono

- **AUTO nie usuwa opłacalnej sprzedaży przy dopasowaniu do 6 programów:** symulacja
  harmonogramu zakładała, że godzina sprzedaży sprzedaje także następnego dnia, nawet po cenie
  poniżej progu albo nieznanej, choć falownik wtedy nie sprzedaje. Przez to łączenie programów
  mogło usunąć dzisiejszą sprzedaż, a AUTO niepotrzebnie wymieniać plan. Symulacja uwzględnia
  też, że slot ładowania powyżej swojego celu zasila dom z baterii, i liczy z limitów mocy
  każdej godziny. Oczekiwany SOC (kontrola odchyleń, SOC falownika w panelu) jest dokładniejszy.
- **Szacunek szkicu Manual:** godzina sprzedaży zablokowana przez minimalną cenę nie eksportuje
  już nadwyżki PV (jak falownik), a „sprzedane z baterii” w bieżącej godzinie liczy tylko jej
  pozostałą część.

## [1.0.3] - 2026-12-15

### Naprawiono

- **AUTO używa baterii na taryfie jednostrefowej (G11):** przy stałej cenie prądu plan trzymał
  baterię przez cały horyzont zamiast zasilać nią dom, a strategia Bezpieczeństwo ładowała ją
  dodatkowo z sieci do 100 % na koniec horyzontu. Energia zostająca w baterii jest teraz warta
  tyle, ile naprawdę zaoszczędzi, i nigdy więcej niż koszt jej uzupełnienia z sieci. Plan
  patrzy przy tym na trzy kolejne doby, więc np. przed tanim weekendem G12w trzyma baterię na
  poniedziałek tak samo w czwartek, w piątek i w sobotę.
- **Zmiana czasu na zimowy:** w dniu, który ma 25 godzin, jedna godzina harmonogramu AUTO
  dostawała domyślną normalną pracę zamiast godziny z planu.

### Zmieniono

- **Strategia Bezpieczeństwo** nie zawyża już wartości energii na końcu horyzontu. Jej
  ostrożność to pesymistyczna prognoza PV (p10) i rezerwa wyższa o 20 pp.

## [1.0.2] - 2026-12-12

### Zmieniono

- **Wybór encji do rezerwy burzowej z wyszukiwaniem:** przy dłuższej liście (od 10 encji) nad
  listą jest pole szukania po nazwie lub identyfikatorze, bez względu na polskie znaki.
  Encje wyglądające na ostrzeżenia pogodowe są w osobnej grupie „Sugerowane”.

## [1.0.1] - 2026-12-12

### Naprawiono

- **AUTO nie gubi ładowania rezerwy:** przy łączeniu planu w 6 programów falownika ładowanie
  do rezerwy mogło wypaść, gdy cena prądu była taka sama przez całą dobę. Falownik trzymał
  wtedy baterię na niskim poziomie zamiast naładować ją do rezerwy. Plan, który nie utrzyma
  rezerwy, jest teraz od razu zastępowany planem, który ją utrzyma.

### Zmieniono

- **Plan AUTO pokazuje SOC falownika:** godziny, w których program wysłany do falownika
  odbiega od planu o ponad 5 pp, są wyróżnione i pokazują SOC, który faktycznie wyjdzie.
  Szczegóły godziny pokazują oba. Uwaga w planie, gdy program nie utrzyma rezerwy.

## [1.0.0] - 2026-12-12

Pierwsze wydanie stabilne. VoltEMS **steruje falownikiem**: w trybie Manual wysyła Twój
harmonogram, a w trybie AUTO swój plan. Sterowanie jest domyślnie wyłączone i włączasz je
świadomie, po liście kontrolnej.

### Dodano

- **Sterowanie falownikiem:** wysyłka programu Time of Use i nastaw godzinowych przez jeden
  moduł z kontrolami, odczyt kontrolny po zapisie, naprawa rozbieżności tylko w różniących się
  polach, limit dobowy zapisów, profil bezpieczny przy wyłączaniu.
- **AUTO steruje:** przy włączonym sterowaniu AUTO wysyła przyjęty plan. Nowy plan przy
  umiarkowanym odchyleniu SOC jest przyjmowany tylko wtedy, gdy się opłaca.
- **Podgląd AUTO w trybie Manual:** linia AUTO w szacunku, szczegóły różnic, ścieżka SOC
  i wczytanie planu AUTO do szkicu.
- **Szacunek szkicu Manual** na najbliższe 24 h.
- **Prognoza zużycia v3:** kształt dnia z 14 dni, suma dnia z temperatury zewnętrznej
  (czujnik w HA albo Open-Meteo, opcjonalnie), ogrzewanie elektryczne, **rytm dnia** (dni
  "rano w domu" i "wieczorem w domu"; domyślnie wyłączony).
- **Model baterii i depozyt prosumencki:** zmierzona sprawność ładowania, minimalny zysk na kWh
  sprzedanej z baterii, wartość depozytu (lato i zima).
- **Statystyki:** autokonsumpcja i samowystarczalność godzina po godzinie, nowe kafelki.
- **Ceny:** najlepsze godziny w najbliższych 24 h, odczyt wykresu z linią pomocniczą.
- **Dziennik:** każda godzina sprzedaży z ceną i progami, wysyłki AUTO.
- **Panel na komputerze:** okna jako szuflada lub okno dialogowe, układy dwukolumnowe.
- **Pierwsza konfiguracja w panelu:** przypięty pasek postępu (procent i kroki, kliknięcie
  przewija do kroku), po ostatnim wymaganym kroku ekran zostaje, żeby dało się dodać prognozę
  PV, i przechodzi do panelu przyciskiem.
- **Wynik zapisu przy przycisku „Zapisz”** w konfiguracji i w Ustawieniach (zapisywanie,
  zapisano, nie zapisano) zamiast komunikatu na górze ekranu.
- **Zanik sieci:** przy pracy wyspowej (albo nieznanym stanie sieci) VoltEMS wstrzymuje wszystkie
  zapisy do falownika i wznawia je po powrocie sieci; wpis w dzienniku i powiadomienie.
- **Encje do automatyzacji:** `binary_sensor.voltems_cheap_hour` (najtańsze godziny w ciągu
  24 h) i `binary_sensor.voltems_pv_surplus` (nadwyżka PV przy pełnej baterii).
- **Rezerwa na burzę lub blackout** w AUTO: gdy wybrana encja on/off jest włączona, każda
  godzina trzyma zadany poziom baterii.
- **Wybór motywu** w Ustawieniach → Wygląd: jak w Home Assistant (domyślnie), ciemny albo jasny;
  zapamiętywany w przeglądarce.

### Zmieniono

- Wymagany Home Assistant 2026.11 lub nowszy.
- Taryfa TAURON Dystrybucja G13 zweryfikowana z taryfą na 2026 rok.
- Lista kontrolna przed włączeniem sterowania nie sprawdza już przełączników innych
  integracji. Zmiany ustawień falownika spoza VoltEMS nadal blokują włączenie przez 15 minut.
- Pełny limit eksportu w godzinach sprzedaży; ilość energii wyznacza SOC zatrzymania.

### Poprawiono

- AUTO odnawia przyjęty plan, zanim się skończy. Przy stabilnych cenach i prognozie plan sprzed
  dwóch dni zostawał bez godzin: historia planu miała luki, a kontrola odchylenia SOC nie działała.
- Odchylenie SOC liczone względem harmonogramu, który wykonuje falownik, i w trakcie godziny.
  Koniec niepotrzebnych zmian planu z powodem "bateria odbiegła od planu" po połączeniu godzin
  nocnego ładowania w jeden program.
- Nastawy godzinowe stosowane o XX:00:01, a nie z opóźnieniem do minuty.
- Prąd ładowania z sieci ustawiany od razu przy wysyłce.
- Wysyłka ToU zatrzymuje się, gdy dodatek falownika nie udostępnia czasu startu programu.
- Daty i liczby w panelu po polsku także wtedy, gdy Home Assistant ma inny język (np. angielski).
  Jawnie wybrany w profilu HA format liczb jest respektowany.
- Zapis ustawień nie przenosi już na pulpit Home Assistant ani na górę strony: panel zostaje
  na miejscu, gdy VoltEMS przeładowuje się z nowymi ustawieniami.
- Rezerwa na burzę lub blackout: lista encji mieści się w oknie i nie zawiera encji samego VoltEMS.
- Liczne poprawki układu panelu na telefonie.

## [0.9.0] - 2026-11-10

Pierwsze wydanie próbne. VoltEMS pracuje w **trybie podglądu**: odczytuje falownik, liczy plan
i podaje instrukcję, co ustawić ręcznie. Zapis do falownika jest w tej wersji zablokowany.

### Dodano

- **Panel w Home Assistant** (mobile first, motyw jasny i ciemny): Start, Ceny, Prognoza,
  Harmonogram, Statystyki, Dziennik i Ustawienia.
- **Start:** przepływ energii PV, sieć, bateria i dom, stan baterii z czasem do pełna lub do
  rezerwy, bieżąca i następna akcja.
- **Ceny:** RCE z PSE, katalog taryf polskich OSD i sprzedawców (Enea, PGE, Tauron, Energa,
  Stoen) albo sensor cen dynamicznych; cena zakupu i sprzedaży godzina po godzinie, dziś
  i jutro.
- **Prognoza:** produkcja PV z Solcast (opcjonalnie) i zużycie domu z historii Home Assistant,
  z trafnością prognoz.
- **Harmonogram Manual:** plan 24 h w trybach Normalna praca / Ładowanie / Sprzedaż,
  kompilowany do 6 programów Time of Use, z walidacją, różnicami względem falownika
  i instrukcją ręczną.
- **Planer AUTO** (tryb podglądu): strategie Bezpieczeństwo, Zrównoważona i Maksymalny zysk,
  arbitraż (jedno okno albo pełny), rezerwa na dni tanie, uzasadnienie każdej godziny,
  powiadomienie o zmianie planu.
- **Realizacja AUTO:** plan a pomiar z ostatnich 7 dni i przegląd tygodnia (stabilność planów,
  co AUTO planowało, trafność prognoz).
- **Falownik:** odczyt fizycznego programu ToU i nastaw, status zgodności, dziennik zmian
  spoza VoltEMS (np. innego sterownika), kopie ustawień falownika.
- **Sterowanie falownikiem, przygotowane i zablokowane:** lista kontrolna przed włączeniem
  (dane, cisza 15 min, sterowanie innego systemu wyłączone, kopia z 24 h, potwierdzenia
  ręczne), podgląd zapisów z dokładnymi wywołaniami usług, zapis testowy jednego pola
  z odczytem kontrolnym i przywróceniem, profil bezpieczny przy wyłączaniu.
- **Statystyki:** sprzedaż, zakup i bilans w zł i kWh za dzień, tydzień, miesiąc i rok,
  rozliczane godzinowo, także wstecz z historii Home Assistant.
- **Dziennik i powiadomienia:** dziennik zdarzeń z 30 dni, powiadomienia na wybrane
  urządzenie według kategorii, podsumowanie dnia.
- **Kopie i przenoszenie:** kopia przed każdą zmianą ustawień, eksport i import konfiguracji
  z podglądem zmian, diagnostyka z ukrytymi sekretami.
- Licencja GPL-3.0, sekcja "O VoltEMS" w ustawieniach.

### Bezpieczeństwo

- Każdy zapis do falownika przechodzi przez jeden moduł z kontrolami (zakres, opcje,
  dostępność, limit dobowy, tylko encje zmapowanego falownika). W tej wersji zapis jest
  zablokowany w kodzie.
- Brak danych albo dane nieaktualne oznaczają brak zapisu (fail-closed).
- VoltEMS łączy się tylko z PSE i Solcast. Nie ma serwera ani telemetrii.
