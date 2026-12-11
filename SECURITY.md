# Bezpieczeństwo

VoltEMS może zapisywać ustawienia do falownika, dlatego luki bezpieczeństwa traktuję poważnie.

## Jak zgłosić lukę

**Nie zgłaszaj luk w publicznych Issues ani na Discordzie.** Użyj prywatnego zgłoszenia na
GitHubie: zakładka **Security → Report a vulnerability** w tym repozytorium. Zgłoszenie widzę
tylko ja i odpowiadam na nie, zanim cokolwiek zostanie upublicznione.

Opisz, proszę:

- czego dotyczy luka (np. zapis do falownika z pominięciem kontroli, dostęp do panelu lub API
  websocket bez uprawnień, wyciek klucza Solcast albo danych z diagnostyki),
- jak ją odtworzyć (wersja VoltEMS i Home Assistant, kroki),
- jakie mogą być skutki.

To projekt rozwijany po godzinach: odpowiadam zwykle w ciągu kilku dni. Poprawka trafia do
najbliższego wydania, a w opisie zmian podaję, czego dotyczyła, gdy jest już bezpiecznie.

## Wspierane wersje

Poprawki bezpieczeństwa trafiają do najnowszego wydania. Aktualizuj VoltEMS do najnowszej
wersji z Marketplace.

## Co nie jest luką w VoltEMS

- Problemy samego Home Assistant, Marketplace, dodatku falownika (np. Sunsynk/Deye od kellerza)
  albo firmware falownika: zgłaszaj je ich autorom.
- Skutki ustawień wybranych świadomie w panelu (np. strategia, limity, włączone sterowanie).
