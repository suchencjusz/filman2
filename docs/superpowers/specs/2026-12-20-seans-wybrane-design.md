# Seans — „Tylko wybrane” (krótka lista) — projekt

## Po co
Ekipa chce rozstrzygać między kilkoma ręcznie wskazanymi tytułami (każdy rzuca 2–3 propozycje),
a nie między wszystkim, co przechodzi filtry. Losowanie, koło, turniej i filtry mają działać na tej krótkiej liście.

## Cele
- Na karcie tytułu przycisk **➕ Do wyboru** / **✓ Wybrany** (przełącznik).
- Pasek **„Wybrane (n)”** nad wynikami: miniatury z ✕, **Wyczyść**, **✅ Zatwierdź wybór** (aktywny od 2 tytułów),
  **📋 Kopiuj listę** (tekst do wklejenia na Discorda).
- Po zatwierdzeniu tryb **„Tylko wybrane”**: siatka i 🎲 🎡 ⚔️ 🕰️ działają wyłącznie na wybranych;
  baner z **↩ Wróć do wszystkich** (wybór zostaje).
- **Filtry dalej zawężają zatwierdzoną listę** (decyzja użytkownika). Baner pokazuje, ile wybranych ukrył filtr
  („4 z 6 — 2 ukryte przez filtry”), żeby nic nie znikało po cichu.
- W trybie wybranych szanse **równe**; przełącznik „ważone dopasowaniem”.
- Koło do 24 pól w trybie wybranych (poza nim bez zmian: 12).
- Turniej w trybie wybranych bierze wszystkie pasujące (do 16); przy liczbie niebędącej potęgą 2 część tytułów
  dostaje wolny los do następnej rundy. Poza trybem wybranych bez zmian.

## Nie-cele
- Wybór w samym Discordzie (limit 25 opcji w menu).
- Zapisywanie wyboru między otwarciami pliku / współdzielenie stanu.
- Zmiany po stronie serwera, API czy `seans_service.py` (poza numerem wersji).

## Anty-cele
- Wybrany tytuł znika bez śladu przez filtr lub ✕ „odpada na dziś”.
- Stary przepływ (bez wybierania) działa inaczej niż dotąd.

## Ograniczenia
- Wszystko w `src/filman_reports/templates/seans_picker.html` (jeden plik, czysty JS, bez zależności).
- Szablon musi zachować dokładnie dwa bloki `<script>` (test `test_seans_export.py`).

## Podejścia
1. **Zaznaczanie w pliku HTML (wybrane)** — działa offline, bez limitów, pasuje do obecnej architektury.
2. Menu wyboru w Discordzie — limit 25 pozycji, watchlisty są dłuższe; odrzucone.
3. Osobny plik HTML z krótką listą — dodatkowy krok i wysyłka; odrzucone.

## Zostawione budowniczemu
- Dokładny wygląd paska i banera (spójny z obecnym stylem).
- Relacja z ✕ „odpada na dziś”: odrzucenie tytułu usuwa go też z wybranych (decyzja budowniczego, wymienić w podsumowaniu).
- Bump wersji (`SEANS_VERSION`, `version.py`) do 1.2.4.
