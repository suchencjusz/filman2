# Seans: dostępność VOD + klikanie w plakat (1.2.5)

## Po co

Ekipa wybrała w `/filmweb seans` kilka filmów i okazało się, że żadnego z nich nie da się nigdzie obejrzeć. Plik seansu ma od razu pokazywać, czy tytuł jest na jakimkolwiek VOD i na ilu serwisach. Szczegóły (które serwisy, na jakich zasadach) mają się pojawiać dopiero po kliknięciu.

Przy okazji wybieranie ma być wygodniejsze. Pojedyncze kliknięcie w plakat dodaje tytuł do wybranych, podwójne otwiera jego stronę na Filmwebie, a przycisk „➕ Do wyboru” jest większy.

## Cele

1. Każda karta tytułu w seansie pokazuje jeden z trzech stanów:
   - `📺 na N VOD`: tytuł jest na N serwisach.
   - `🚫 brak na VOD`: dostępność sprawdzono i tytułu nigdzie nie ma.
   - `❔ VOD: brak danych`: dostępności jeszcze nie pobrano.
2. Kliknięcie w stan „na N VOD” rozwija szczegóły na karcie. Dla każdego serwisu pokazuje nazwę, rodzaj dostępu (abonament / za darmo / wypożyczenie / kupno), najniższą cenę, link do serwisu oraz datę sprawdzenia („sprawdzono 21.12”). Ponowne kliknięcie zwija szczegóły.
3. W okienku z wylosowanym / wybranym tytułem (`showRoll`: kostka, koło, turniej, odsłona) szczegóły VOD są widoczne od razu.
4. Crawler pobiera dostępność dla wszystkich tytułów z watchlist i odświeża ją co 3 dni.
5. Plakat na karcie:
   - pojedyncze kliknięcie przełącza „wybrany / niewybrany” (to samo co przycisk),
   - podwójne kliknięcie otwiera stronę tytułu na Filmwebie w nowej karcie i nie zmienia wyboru.
6. Przycisk „➕ Do wyboru / ✓ Wybrany” zajmuje całą szerokość karty i jest wyraźnie większy niż dziś.

## Poza zakresem

- Filtr „tylko dostępne na VOD”. Użytkownik chce samą informację („Tyle.”), więc filtra nie dodajemy.
- Wybieranie „swoich” abonamentów i liczenie dostępności tylko na nich. Odrzucone w rozmowie.
- VOD dla obejrzanych tytułów (historia, podsumowania). Dotyczy tylko watchlist, bo z niej korzysta seans.
- VOD w osadzeniu na Discordzie, w `/filmweb info` i podobnych miejscach.
- Telewizja / programy TV.

## Czego unikać

- Rozjechania się stanu „nie sprawdzono” z „nigdzie nie ma”. Pusta lista z Filmwebu oznacza „brak na VOD”, a brak danych w bazie oznacza „brak danych”. Błąd sieci lub odpowiedź inna niż 200 nie może nadpisać zapisanych wcześniej danych pustą listą.
- Zdradzenia tytułu w trybie „🙈 Ślepy los”. Na kartach ślepych nie pokazujemy ani stanu VOD, ani szczegółów, bo linki zawierają tytuł. W okienku po odsłonięciu tytułu VOD już się pojawia.
- Spowolnienia `/filmweb seans`. Komenda nie wysyła żadnych zapytań do Filmwebu, wszystko jest w bazie.
- Dociążenia Filmwebu. Obowiązuje ten sam limit zapytań co dla reszty crawlera (`Updaters.fetch`), a każdy tytuł jest pobierany najwyżej raz na 3 dni.

## Rozważone podejścia (wybrane: 1)

1. **Crawler pobiera, baza przechowuje. Wybrane przez użytkownika.** Dostępność jest odświeżana w tle, a komenda zostaje szybka. Plik dalej działa offline, a dane mają co najwyżej kilka dni. Kosztem jest migracja bazy oraz zmiany w crawlerze, serwerze i raporcie.
2. Bot pobiera przy każdej komendzie. Dane są zawsze świeże, ale przy kilkuset tytułach i limicie ~1 zapytanie/s komenda trwałaby minuty. Odrzucone.
3. Plik HTML pyta Filmweb z przeglądarki. Przeglądarka zablokuje takie zapytania (CORS), a plik przestałby być „lokalny, nic nie wysyła”. Odrzucone.

## Źródło danych (sprawdzone 22.12.2026)

Nieoficjalne API Filmwebu, bez logowania, nagłówek `x-locale: pl_PL`:

- `GET https://www.filmweb.pl/api/v1/vod/film/{id}/providers/list`: oferty dla jednego tytułu. Działa dla filmów i seriali (to samo `id` co w `filmweb_media`). Gdy tytułu nigdzie nie ma, zwraca `[]` z kodem 200.

  Element listy:
  ```json
  {"vodProvider":47,"id":159488,"film":628,"start":"2023-05-19T16:56:24",
   "end":"2026-12-31T00:00:00",            // nie zawsze
   "link":"https://www.rakuten.tv/pl/movies/matrix?from=filmweb",
   "status":0,
   "payments":[{"accessType":0,"price":3999,"currency":0,"resolution":1,
                "subscription":false,"free":false,"rent":false,"buy":true,"internetTv":false}]}
  ```
  `payments` bywa puste albo nieobecne. Tak było np. dla Netfliksa w „Breaking Bad”. Cena jest w groszach.
- `GET https://www.filmweb.pl/api/v1/vod/providers/list`: słownik 64 serwisów, `id` → `displayName` (np. 47 → „Rakuten TV”).

Obserwacje z próbki 44 ofert: `status` zawsze 0, a każde `end` leży w przyszłości. API najpewniej samo pomija wygasłe oferty.

## Projekt

### Baza

- Migracja alembic `20261222_01_add_media_vod.py` dodaje do `filmweb_media` dwie kolumny:
  - `vod_offers` (`JSON`, nullable),
  - `vod_updated_at` (`DateTime`, nullable).
- `vod_updated_at IS NULL` oznacza „brak danych”. `vod_offers = []` przy niepustym `vod_updated_at` oznacza „brak na VOD”.
- Zapisywana jest lista już uproszczona przez crawler, po jednym elemencie na serwis:
  ```json
  {"provider": "Rakuten TV", "link": "https://...", "access": ["buy", "rent"], "price": 999}
  ```
  - `access` to podzbiór `subscription | free | rent | buy`, zbudowany z flag w `payments`. Może być pusty, gdy Filmweb nie podał sposobu dostępu.
  - `price` to najniższa cena w groszach, liczona tylko z płatności `rent` / `buy` z `price > 0` i `currency` równym 0 lub `null`. Bez takiej płatności `price` to `null`. *(Moja decyzja: Filmweb podaje ceny także przy abonamencie, np. 2399 jako opłata miesięczna albo -1 jako znacznik braku ceny, i przy „za darmo”, czyli 0. Pokazywanie ich jako „od X zł” wprowadzałoby w błąd. Ceny abonamentu nie pokazujemy wcale, bo ma być tylko podstawowa informacja.)*
  - Kilka ofert tego samego serwisu łączymy w jeden element: suma `access`, minimum `price`, pierwszy link.
  - Pomijamy oferty, które mają `start` w przyszłości lub `end` w przeszłości (na wszelki wypadek) albo `status != 0`.
  - Flaga `internetTv` jest ignorowana, bo nie wiemy, co oznacza.

### Crawler

- Nowy typ zadania `TaskTypes.SCRAP_FILMWEB_VOD = "scrap_filmweb_vod"`, gdzie `task_job` to id tytułu. Dochodzi do `TASK_TYPES` i rozdzielacza w `filman_crawler/main.py`.
- Nowy plik `filman_crawler/tasks/scrap_vod.py` działa na wzór `scrap_movie.py`:
  1. Pobiera słownik serwisów. Proces trzyma go w pamięci przez 24 h, więc na typowe zadanie przypada jedno zapytanie do Filmwebu.
  2. Pobiera oferty tytułu przez `Updaters.fetch`, z tym samym limitem i ponawianiem po 429.
  3. Upraszcza wynik jak wyżej. Nieznane `vodProvider` dostaje nazwę `Serwis #<id>`.
  4. Wysyła wynik na serwer, a potem oznacza zadanie jako ukończone.
  5. Przy błędzie sieci lub nieczytelnej odpowiedzi kończy z `False` (zadanie → error) i niczego nie zapisuje.

### Serwer

- `POST /filmweb/media/{id}/vod` z ciałem `{"offers": [...]}` ustawia `vod_offers` i `vod_updated_at = now`. Gdy tytułu nie ma w `filmweb_media`, zwraca 404.
- `crud.create_scrap_filmweb_vod_task(db)` kolejkuje (przez `_create_bulk_tasks`) tytuły, które są na watchliście któregokolwiek użytkownika i mają `vod_updated_at` puste albo starsze niż `VOD_TTL = 3 dni`. Kolejność: najpierw puste, potem najstarsze. Na jeden przebieg najwyżej `VOD_BATCH = 150` tytułów. *(Moja decyzja: bez limitu cała watchlista wygasałaby jednocześnie co 3 dni i kilkaset zadań blokowałoby na kilka minut kolejkę metadanych i watchlist, bo kolejka jest FIFO przy tym samym priorytecie. Z limitem i kolejnością „najstarsze pierwsze” odświeżanie samo rozkłada się w czasie: 4 przebiegi × 150 = do 600 tytułów na dobę.)*
- Endpoint `GET /tasks/new/scrap/filmweb/vod` i nowy wpis w `cron.py`. Uruchamia się raz dziennie o porach z `METADATA_REFRESH_TIMES`, czyli 4 razy na dobę. Przy TTL 3 dni wychodzi ok. 1/3 watchlisty dziennie. Dodatkowo uruchomienie przy starcie serwera (`tasks_on_startup`), żeby po wdrożeniu dane uzupełniły się od razu.
- `sync_watchlist` po dodaniu tytułu nie kolejkuje VOD osobno. Nowe tytuły złapie najbliższy przebieg crona (do 6 h). To decyzja na rzecz prostoty.
- Eksport `GET /filmweb/user/watched/export`: elementy `watchlist` dostają pola `vod` (lista lub `null`) i `vod_updated_at` (ISO lub `null`). Elementy obejrzane pozostają bez zmian.

### Raport seansu

- `seans_service._fresh_candidate` przenosi do kandydata `vod` i `vod_updated_at`. `_fill_gaps` uzupełnia je, gdy brakują, tak jak inne pola.
- `seans_picker.html`:
  - `vodChip(c)` rysuje jeden z trzech stanów. Stan „na N VOD” jest przyciskiem (`data-vod="<key>"`), który rozwija lub zwija listę `vodDetails(c)` w karcie. Rozwinięte karty trzymamy w zbiorze `state.vodOpen` (bez zapisywania).
  - `vodDetails(c)` pokazuje po jednym wierszu na serwis:
    - nazwę serwisu jako link z `target="_blank" rel="noopener noreferrer"`,
    - etykiety „abonament”, „za darmo”, „wypożyczenie”, „kupno”, a przy pustym `access` napis „dostępny”,
    - „od X,XX zł”, gdy jest cena,
    - na końcu wiersz „sprawdzono DD.MM”.

    Kolejność wierszy: najpierw za darmo, potem abonament, potem reszta. W obrębie grupy alfabetycznie.
  - W okienku `showRoll` `vodDetails(c)` jest widoczne od razu. Dla „brak na VOD” i „brak danych” pokazujemy jedną linię ze stanem.
  - Tryb ślepy: na kartach nie ma ani chipa, ani szczegółów. W okienku po odsłonięciu tytułu są.
  - Sekcja „Jak to działa?” dostaje jedno zdanie o VOD: skąd dane, jak często są odświeżane i że bywają niepełne.

### Klikanie w plakat

- Dotyczy tylko kart w trybie zwykłym. W trybie ślepym kliknięcie w kartę dalej odsłania tytuł, jak dziś.
- Kliknięcie w plakat (`.poster`, z pominięciem przycisku ✕) uruchamia timer na ok. 280 ms. Gdy w tym czasie nie przyjdzie drugie kliknięcie w ten sam tytuł, wykonujemy `togglePick(key)`.
- Drugie kliknięcie w ten sam tytuł przed upływem timera kasuje timer i otwiera `c.url` przez `window.open(url, "_blank", "noopener")`. Robimy to w obsłudze tego kliknięcia, więc przeglądarka nie zablokuje okna. Wybór się nie zmienia.
- Nie używamy zdarzenia `dblclick`. `render()` po pierwszym kliknięciu podmienia DOM, więc `dblclick` mógłby nie dotrzeć, a stan klikania trzymamy w zmiennej po kluczu tytułu.
- Plakat dostaje `cursor: pointer`, `touch-action: manipulation` (bez zoomu przy podwójnym tapnięciu na telefonie) i podpowiedź `title="Kliknij: wybierz · 2× kliknij: otwórz na Filmwebie"`.
- Tytuł-link pod plakatem zostaje.

### Przycisk wyboru

- `.pick` dostaje `width: 100%`, większy padding i czcionkę (ok. 15 px, ok. 10 px w pionie) oraz wyraźny stan `on`. Konkretny wygląd zostawiam wykonawcy, w stylu istniejących przycisków.

### Wersja i opisy

- `BOT_VERSION = "1.2.5"`, wpis w „ostatnich zmianach” (`endpoints/info.py`), zdanie w pomocy seansu (`endpoints/help.py`), jeśli opisuje karty.

## Ograniczenia

- Python 3.11, SQLAlchemy + alembic, MySQL w produkcji (testy na sqlite). Kolumna `JSON` już jest używana (`votes_distribution`), więc działa w obu.
- Plik seansu pozostaje jednym samodzielnym HTML-em bez zewnętrznych skryptów. Ikon serwisów nie osadzamy, wystarczy nazwa.
- API jest nieoficjalne. Gdy Filmweb zmieni format, crawler ma kończyć zadanie błędem (log), a nie zapisywać śmieci. Seans pokaże wtedy stare dane z datą sprawdzenia.

## Testy (minimum)

- Crawler:
  - uproszczenie ofert: łączenie serwisów, cena minimalna tylko z wypożyczenia lub kupna (bez -1, 0 i ceny abonamentu), puste `payments`, odfiltrowanie `end` w przeszłości, nieznany serwis,
  - pusta lista zapisuje `[]`,
  - błąd HTTP niczego nie zapisuje.
- Serwer:
  - `POST .../vod` zapisuje dane i datę, a dla nieznanego tytułu zwraca 404,
  - kolejkowanie bierze tylko tytuły z watchlist z pustym lub starym `vod_updated_at`, najstarsze pierwsze, najwyżej `VOD_BATCH`,
  - eksport zawiera `vod` i `vod_updated_at`.
- Migracja przechodzi `upgrade` / `downgrade` na sqlite.
- Seans (Playwright, istniejąca uprząż `check.js`):
  - trzy stany chipa,
  - rozwijanie i zwijanie szczegółów,
  - szczegóły w okienku losowania,
  - brak VOD w trybie ślepym,
  - pojedyncze kliknięcie w plakat przełącza wybór,
  - podwójne otwiera URL i nie zmienia wyboru,
  - przycisk ma pełną szerokość.

## Zostawione wykonawcy

- Dokładny wygląd chipa, listy szczegółów i przycisku.
- Nazwy funkcji pomocniczych, układ testów, nazwa pliku migracji.
- Czy słownik serwisów trzymać w pamięci procesu crawlera, czy pobierać przy każdym zadaniu (byle nie częściej niż raz na zadanie).
