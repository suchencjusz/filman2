# Seans — „Tylko wybrane” Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** W pliku HTML `/filmweb seans` można zaznaczyć tytuły, zatwierdzić je jako krótką listę i losować / kręcić kołem / grać turniej tylko na nich, przy dalej działających filtrach.

**Architecture:** Cała zmiana żyje w `src/filman_reports/templates/seans_picker.html` (jeden IIFE, stan w obiekcie `state`, render przez `render()`/`renderResults()`). Nowy stan: `picked` (klucze `type:id` w kolejności zaznaczania), `pickedOnly`, `pickWeighted`. `visible(s)` przy `pickedOnly` zawęża wiersze do `picked`, więc wszystkie tryby (🎲 🎡 ⚔️ 🕰️) dziedziczą zawężenie za darmo. Python: tylko bump wersji i opisy.

**Tech Stack:** czysty JS/HTML/CSS w szablonie; weryfikacja przez Node + Playwright (preinstalowany) na wygenerowanym pliku, przez istniejący hak `window.__seans`; pytest dla Pythona.

**Spec:** `docs/superpowers/specs/2026-12-20-seans-wybrane-design.md`

## Global Constraints

- Szablon ma dokładnie dwa `<script>` i jeden placeholder `__SEANS_DATA__` (pilnuje `tests/unit/tests_filman_reports/test_seans_export.py`).
- Bez zależności zewnętrznych, bez zapisu stanu (localStorage itp.).
- Poza trybem wybranych zachowanie bez zmian: koło 12 pól, turniej 2/4/8, wagi wg dopasowania.
- Teksty UI po polsku, spójne z obecnymi.
- Wersja bota: `1.2.4`, data `2026-12-20`.

## Review Focus

1. Wybrany tytuł znika z puli, bo odznaczono osobę w „Kto ogląda” → liczy się jako ukryty, nie znika z wyboru (test w Task 1).
2. ✕ „odpada na dziś” na wybranym tytule → usuwa go także z wybranych (test w Task 1).
3. „Wyczyść filtry” i preset klimatu → nie kasują wyboru ani trybu (test w Task 1).
4. Tryb wybranych, a filtry ukrywają wszystko → pusta siatka z komunikatem, przyciski losowania wyłączone (test w Task 2).
5. Turniej z 3, 5, 9, 16 i 17 wybranymi → nikt nie gra z „wolnym losem” w parze z drugim wolnym losem, przy 17 bierze 16 (test w Task 3).

## Weryfikacja (wspólna dla tasków JS)

Harness poza repo (repo nie ma infrastruktury JS; YAGNI): `/tmp/claude-0/s/121008036388/scratchpad/seans_check/`.
- `make_html.py` — `build_seans_data` dla 2 osób z ~20 tytułami (różne czasy 80–180 min, gatunki, jeden widziany przez osobę B, część tylko u A), `export_seans_html` do tego katalogu. Uruchamiać z katalogu repo: `PYTHONPATH=src python3 <scratch>/make_html.py`.
- `check.js` — `chromium.launch()`, `page.goto('file://…')`, asercje przez `page.evaluate(() => window.__seans…)` i kliknięcia w DOM. Każdy task dopisuje swoje sekcje; skrypt kończy się `process.exit(1)` przy pierwszej nieudanej asercji i wypisuje `OK <nazwa>` przy udanej.
- Uruchomienie: `PYTHONPATH=src python3 <scratch>/make_html.py && node <scratch>/check.js` → oczekiwane same linie `OK …`, kod wyjścia 0.

---

### Task 1: Stan i logika wyboru

**Files:**
- Modify: `src/filman_reports/templates/seans_picker.html` (`defaultState`, `visible`, `weightsFor`, `rollOne`, `sampleWeighted`, `dismiss`, `applyPreset`, handler `#reset`, `window.__seans`)
- Test: scratchpad `check.js`

**Interfaces:**
- Produces:
  - `state.picked: string[]` (klucze `"movie:1"`), `state.pickedOnly: boolean`, `state.pickWeighted: boolean` — w `defaultState()` odpowiednio `[]`, `false`, `false`.
  - `togglePick(key: string): void` — dodaje na koniec / usuwa; gdy po usunięciu `picked.length < 2` i `pickedOnly`, wyłącza `pickedOnly`. Wywołuje `render()`.
  - `pickedStats(s): { total: number, shown: number, hidden: number }` — `total = s.picked.length`, `shown` = ile z wybranych przechodzi `passes` i jest w puli `candidates`, `hidden = total - shown`.
  - `weightsFor(rows, s = state)` — przy `s.pickedOnly && !s.pickWeighted` same jedynki; inaczej jak dotąd.
  - Eksport w `window.__seans`: `togglePick`, `pickedStats`, `weightsFor`.

- [ ] **Step 1: Napisz harness i testy Task 1 w `check.js`**

Asercje:
```js
// zaznaczanie
s.setState({ picked: [], pickedOnly: false }); s.togglePick(k1); s.togglePick(k2); s.togglePick(k3);
eq(s.getState().picked, [k1, k2, k3]);
s.setState({ pickedOnly: true });
eq(s.visible(s.getState()).map(r => r.c.key).sort(), [k1, k2, k3].sort());
// filtry zawężają: k3 ma 180 min
s.setState({ durMax: 120 });
eq(s.pickedStats(s.getState()), { total: 3, shown: 2, hidden: 1 });
// równe wagi w trybie wybranych, ważone po przełączeniu
eq(new Set(s.weightsFor(s.visible(s.getState()))).size, 1);
s.setState({ pickWeighted: true }); ok(new Set(s.weightsFor(s.visible(s.getState()))).size > 1); // k1,k2 mają różne score
// Review Focus 1: odznaczenie osoby
s.setWho([personB]); eq(s.getState().picked.length, 3); ok(s.pickedStats(s.getState()).hidden >= 1); s.setWho(people);
// Review Focus 2: ✕ usuwa z wybranych (klik w DOM button[data-dismiss=k1])
ok(!s.getState().picked.includes(k1));
// Review Focus 3: reset i preset nie kasują wyboru
click('#reset'); eq(s.getState().picked, [k2, k3]); eq(s.getState().pickedOnly, true);
s.applyPreset(s.presets[1]); eq(s.getState().picked, [k2, k3]);
// spadek poniżej 2 wyłącza tryb
s.togglePick(k2); eq(s.getState().pickedOnly, false);
// poza trybem: wagi jak dotąd
eq(s.weightsFor(rows, { ...st, pickedOnly: false }), oldWeights);
```
`k1/k2/k3` dobrane z fixture: `k1`, `k2` ≤ 120 min tylko u A, `k3` 180 min; `k2` musi być u obu osób, żeby po `setWho([personB])` tylko `k1` było ukryte.

- [ ] **Step 2: Uruchom — oczekiwane FAIL** (`s.togglePick is not a function`).

- [ ] **Step 3: Zaimplementuj**
- `visible(s)`: przy `s.pickedOnly` filtruj `candidates` dodatkowo przez `new Set(s.picked)`.
- `weightsFor(rows, s = state)`; `rollOne` i `sampleWeighted` przekazują `s`/`state`.
- `dismiss(key)`: usuwa też z `picked` (i wyłącza `pickedOnly` przy < 2).
- `applyPreset` i `#reset`: zachowują `picked`, `pickedOnly`, `pickWeighted` (dopisz do `keep`; w resecie `{ ...defaultState(), picked, pickedOnly, pickWeighted }`).

- [ ] **Step 4: Uruchom — oczekiwane same `OK`**, oraz `pytest tests/unit/tests_filman_reports -q` → PASS.

- [ ] **Step 5: Commit** `feat(seans): shortlist state and filtering`

---

### Task 2: UI — przycisk na karcie, pasek „Wybrane”, tryb „Tylko wybrane”

**Files:**
- Modify: `src/filman_reports/templates/seans_picker.html` (CSS, HTML nad `#grid`, `movieCard`, `renderResults`, handlery, sekcja „Jak to działa?”)
- Test: scratchpad `check.js`

**Interfaces:**
- Consumes: `togglePick`, `pickedStats`, `state.picked/pickedOnly/pickWeighted` (Task 1).
- Produces (DOM):
  - na karcie: `button.pick[data-shortlist="<key>"]`, tekst `➕ Do wyboru` / `✓ Wybrany`, klasa `on` gdy wybrany; karta wybrana ma klasę `picked`.
  - `#shortlist` (ukryty gdy `picked` puste): `#shortlist-items` (miniatura + tytuł + `button[data-unpick="<key>"]` ✕), `#shortlist-clear` „Wyczyść”, `#shortlist-confirm` „✅ Zatwierdź wybór (n)” (`disabled` gdy n < 2), `#shortlist-copy` „📋 Kopiuj listę”.
  - W trybie wybranych zamiast `#shortlist-confirm`: `#shortlist-banner` z tekstem `Tylko wybrane: {shown} z {total}` + ` — {hidden} ukryte przez filtry` gdy hidden > 0, `#shortlist-back` „↩ Wróć do wszystkich”, `input#shortlist-weighted` „ważone dopasowaniem”.
  - `shortlistText(s): string` (eksport w `__seans`) — format:
    ```
    🎬 Nasza krótka lista (3):
    1. Tytuł (2019) — https://www.filmweb.pl/…
    ```
    kolejność = `picked`; tytuły spoza `data.candidates` pomijane.

- [ ] **Step 1: Testy w `check.js`**
```js
click(`[data-shortlist="${k1}"]`); click(`[data-shortlist="${k2}"]`);
ok(!$('#shortlist').hidden); eq(text('#shortlist-confirm'), '✅ Zatwierdź wybór (2)');
click('#shortlist-confirm'); eq(count('#grid article.movie'), 2);
ok(text('#shortlist-banner').startsWith('Tylko wybrane: 2 z 2'));
eq(text('#count').startsWith('Pasuje 2'), true);
// Review Focus 4: filtry ukrywają wszystko
s.setState({ durMax: 1 }); ok(text('#grid').includes('Żaden z wybranych nie pasuje')); ok(disabled('#roll')); ok(text('#shortlist-banner').includes('2 ukryte przez filtry'));
s.setState({ durMax: null });
click('#shortlist-back'); ok(count('#grid article.movie') > 2); eq(s.getState().picked.length, 2);
ok(s.shortlistText(s.getState()).startsWith('🎬 Nasza krótka lista (2):\n1. '));
click(`[data-unpick="${k1}"]`); eq(s.getState().picked, [k2]); ok(disabled('#shortlist-confirm'));
click('#shortlist-clear'); ok($('#shortlist').hidden);
// tryb ślepy: przycisk wyboru nie odsłania karty (klik w .pick nie otwiera overlay)
```

- [ ] **Step 2: Uruchom — FAIL** (brak `#shortlist`).

- [ ] **Step 3: Zaimplementuj**
- W handlerze `#grid` obsłuż `button[data-shortlist]` przed `data-reveal` (inaczej w trybie ślepym klik odsłoni kartę).
- `renderResults`: w trybie wybranych `#count` = `Pasuje {shown} <small>z {total} wybranych</small>`; pusta siatka: `<strong>Żaden z wybranych nie pasuje</strong>Poluzuj filtry albo wróć do wszystkich.`
- `renderShortlist()` wołane z `renderResults()`.
- Kopiowanie: `navigator.clipboard.writeText`, przy błędzie fallback `textarea` + `document.execCommand("copy")`; `toast("Skopiowano listę — wklej na Discorda.")`.
- „Jak to działa?”: nowy `<article>` „✅ Tylko wybrane” (zaznacz ➕, zatwierdź, filtry dalej działają, szanse równe chyba że „ważone dopasowaniem”, koło do 24, turniej do 16 z wolnymi losami).

- [ ] **Step 4: Uruchom `check.js` + `pytest tests/unit/tests_filman_reports -q`** → OK / PASS. Zrób zrzut ekranu (deviceScaleFactor 1) i obejrzyj pasek i baner.

- [ ] **Step 5: Commit** `feat(seans): shortlist bar and picked-only mode`

---

### Task 3: Koło do 24 i turniej z wolnymi losami w trybie wybranych

**Files:**
- Modify: `src/filman_reports/templates/seans_picker.html` (`openWheel`, `startTournament`, `bracketHtml`, `renderDuel`, `advanceCup`, `pickDuel`)
- Test: scratchpad `check.js`

**Interfaces:**
- Consumes: Task 1.
- Produces: stała `WHEEL_SIZE_PICKED = 24`, `CUP_MAX_PICKED = 16`, znacznik `BYE` (obiekt-sentinel, nie `null`, bo `null` to pusty slot); `cupSize(n, pickedOnly): number`.

- [ ] **Step 1: Testy**
```js
// koło
s.setState({ picked: keys20, pickedOnly: true }); s.openWheel({ spin: false }); eq(s.wheelSlices().length, 20);
// równe pola
ok(s.wheelSlices().every(x => Math.abs((x.to - x.from) - TAU / 20) < 1e-9));
// turniej: rozmiar drabinki
for (const [n, size, byes] of [[3,4,1],[5,8,3],[9,16,7],[16,16,0],[17,16,0]]) {
  s.setState({ picked: keysN(n), pickedOnly: true }); s.startTournament();
  const r0 = s.cup().rounds[0]; eq(r0.length, size); eq(r0.filter(isBye).length, byes);
  for (let i = 0; i < size; i += 2) ok(!(isBye(r0[i]) && isBye(r0[i+1])));  // Review Focus 5
  // pierwsza pokazana para nie zawiera BYE; gra do końca daje zwycięzcę spośród wybranych
  s.playOut(); ok(keysN(n).slice(0, 16).length >= 1 && s.getState().picked.includes(s.getRolled().key));
}
// poza trybem bez zmian
s.setState({ pickedOnly: false }); s.startTournament(); eq(s.cup().rounds[0].length, 8);
```
Eksport do testów w `__seans`: `cup: () => cup`, `isBye: (x) => x === BYE`, `getRolled: () => rolled`, `playOut()` (klika `pickDuel(0, { instant: true })` aż `cup` = null).

- [ ] **Step 2: Uruchom — FAIL.**

- [ ] **Step 3: Zaimplementuj**
- `openWheel`: rozmiar `state.pickedOnly ? WHEEL_SIZE_PICKED : WHEEL_SIZE`.
- `cupSize(n, pickedOnly)`: poza trybem jak dotąd (8/4/2/0); w trybie `n = min(n, 16)`, najmniejsza potęga 2 ≥ n (n=2 → 2).
- `startTournament` w trybie: wybierz `min(n,16)` tytułów (`sampleWeighted`), potasuj, ustaw jako pary: pierwsze `byes` par = `[tytuł, BYE]`, reszta par tytuł–tytuł, potem potasuj kolejność par (nie wnętrze).
- Pary z `BYE` rozstrzygnij od razu przed pierwszym `renderDuel` (zwycięzca trafia do `rounds[1]`), a `advanceCup` przeskakuje do następnej pary bez `BYE` — wspólny helper `skipByes()`.
- `bracketHtml`: slot `BYE` renderuj jako `<div class="slot bye">wolny los</div>`.

- [ ] **Step 4: Uruchom `check.js`** → OK.

- [ ] **Step 5: Commit** `feat(seans): bigger wheel and tournament with byes for the shortlist`

---

### Task 4: Wersja 1.2.4 i opisy w Discordzie

**Files:**
- Modify: `src/filman_discord/utils/version.py` (`BOT_VERSION = "1.2.4"`, `BOT_RELEASE_DATE = "2026-12-20"`), `src/filman_discord/endpoints/info.py` (lista „ostatnie zmiany” opisuje 1.2.4), `src/filman_discord/utils/seans_command.py` (pole „Jak tego użyć” wspomina ➕ i ✅ Zatwierdź), `src/filman_discord/endpoints/help.py` (opis `/filmweb seans`, jeśli wymienia tryby).
- Test: `pytest -q`

Uwaga: `SEANS_VERSION` w `seans_service.py` opisuje format danych, który się nie zmienia — zostaje `"1.2"` (odstępstwo od specu, decyzja budowniczego).

- [ ] **Step 1: Wprowadź zmiany** (pole embeda ≤ 1024 znaków).
- [ ] **Step 2: `PYTHONPATH=src pytest -q`** → wszystkie PASS.
- [ ] **Step 3: Commit** `feat: bump version to 1.2.4`
- [ ] **Step 4: Push** `git push origin 1.2.4v`.
