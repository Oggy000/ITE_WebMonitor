# Jak funguje celý projekt Teploty — tým Blue

Tento dokument popisuje aktuální zdrojový kód projektu k **23. 11. 2026**.
Je určený pro pochopení řešení, provoz na počítači i VM a přípravu k obhajobě.
Nepotvrzuje, že je stejná verze právě spuštěná na VM; po změně kódu je nutné
aktualizovat nasazení.

Repozitář: https://github.com/Oggy000/ITE_WebMonitor

**Základní pravidlo: přijímáme a zobrazujeme všechny týmy, do Aimtec posíláme
pouze vlastní senzor Blue.** To odpovídá upřesnění týmu z 23. 11. 2026.
Hesla ani JWT v tomto dokumentu nejsou.

## Obsah

1. [Co jednotlivé části dělají](#1-co-jednotlivé-části-dělají)
2. [Celý tok jedné zprávy](#2-celý-tok-jedné-zprávy)
3. [MQTT a formát dat](#3-mqtt-a-formát-dat)
4. [Validace, duplicity a čas](#4-validace-duplicity-a-čas)
5. [Kde se co ukládá](#5-kde-se-co-ukládá)
6. [Co přesně obsahuje databáze](#6-co-přesně-obsahuje-databáze)
7. [Statistiky, aktuálnost a upozornění](#7-statistiky-aktuálnost-a-upozornění)
8. [Export Blue do Aimtec](#8-export-blue-do-aimtec)
9. [Fronta, opakování a oprava starších verzí](#9-fronta-opakování-a-oprava-starších-verzí)
10. [Web a jeho HTTP API](#10-web-a-jeho-http-api)
11. [Konfigurace](#11-konfigurace)
12. [Spuštění a vypnutí na počítači](#12-spuštění-a-vypnutí-na-počítači)
13. [Demo režim](#13-demo-režim)
14. [Přenos a nasazení na VM](#14-přenos-a-nasazení-na-vm)
15. [HTTP, HTTPS a health](#15-http-https-a-health)
16. [Ovládání běžící VM](#16-ovládání-běžící-vm)
17. [Kontrola dat a diagnostika](#17-kontrola-dat-a-diagnostika)
18. [Zálohy a zachování dat](#18-zálohy-a-zachování-dat)
19. [Co nastane při chybě](#19-co-nastane-při-chybě)
20. [Školní monitor](#20-školní-monitor)
21. [Testy a omezení záruk](#21-testy-a-omezení-záruk)
22. [Mapa kódu a souvislost se zadáním](#22-mapa-kódu-a-souvislost-se-zadáním)

## 1. Co jednotlivé části dělají

| Část | Úloha | Kde běží |
| --- | --- | --- |
| Fyzické zařízení | Změří hodnoty a publikuje MQTT zprávu | Deska týmu; firmware není v tomto repozitáři |
| Společný MQTT broker | Přeposílá publikované zprávy přihlášeným odběratelům | `147.228.124.47:1883` |
| Náš backend | Přijímá, validuje a ukládá zprávy všech týmů, exportuje Blue | Lokální Python proces nebo kontejner na VM |
| SQLite | Uchovává měření, exportní frontu, počítadla a události | Soubor na disku / Docker volume |
| Náš frontend | Zobrazuje data získaná z našeho backendu | Prohlížeč návštěvníka |
| Caddy | Obslouží HTTPS a předá požadavky backendu | Volitelný druhý kontejner na VM |
| Aimtec EnviServer | Přijímá naše Blue měření a alerty | Externí zákaznické REST API |
| Školní monitor | Nezávisle sleduje MQTT, export a testy | Systém vyučujících na `147.228.124.47` |

```mermaid
flowchart TD
    Devices[Zařízení Blue, Red, Green a testovací White] -->|MQTT| Broker[Společný broker]
    Broker --> Collector[Náš MQTT odběratel]
    Collector --> Validation[Validace zprávy]
    Validation -->|Platná zpráva libovolného týmu| DB[(SQLite: measurements)]
    Validation -->|Neplatná zpráva| Errors[Počítadlo chyb a provozní událost]
    DB -->|Pouze Blue, ve stejné transakci jako zápis| Queue[(SQLite: outbox)]
    Queue --> Exporter[Samostatné exportní vlákno]
    Exporter -->|HTTPS, JWT, měření a případný alert| Aimtec[Aimtec: původní senzory Blue]
    DB --> WebAPI[Naše Flask API + Waitress]
    WebAPI --> Proxy[Volitelný Caddy s HTTPS]
    Proxy --> Browser[Prohlížeč]
    WebAPI -->|Přímý HTTP režim| Browser
```

Sběr pokračuje i při zavřeném prohlížeči. Frontend nic sám nezapisuje do
Aimtec a k brokeru se přímo nepřipojuje. Zavření webu tedy nevypne kolektor.

Backend je **jeden Python proces**: HTTP server Waitress s osmi obslužnými
vlákny, MQTT síťová smyčka a samostatné exportní vlákno. Při výpadku MQTT může
vzniknout také pomocné vlákno obnovy spojení. Více samostatných WSGI procesů
by spustilo více kolektorů a exportérů, proto se takto aplikace nenasazuje.

## 2. Celý tok jedné zprávy

Příklad: Blue změří `24.25 °C` a publikuje zprávu v tématu `ite26/blue`.

1. Broker předá zprávu našemu MQTT klientovi.
2. Callback ověří shodu týmu ve zprávě s MQTT tématem.
3. Parser ověří JSON, identifikátor, datové typy, rozsahy a UTC timestamp.
4. Backend otevře databázovou transakci a vloží platné měření do `measurements`.
5. Je-li už stejná kombinace senzoru, času a teploty uložená, jde o duplicitu:
   nové měření ani exportní úloha nevzniknou.
6. U nového měření se zvýší počítadlo `valid`. Pro Blue se ve stejné transakci
   přidá odkaz na měření do `outbox`.
7. Teprve po úspěšném zápisu se potvrdí MQTT zpráva, pokud má QoS vyžadující ACK.
8. Exportní vlákno později vybere čekající Blue zprávu. Přihlásí se k Aimtec,
   ověří přiřazené cíle a odešle její přítomné veličiny.
9. Je-li teplota Blue mimo alarmový rozsah, odešle také zákaznický alert.
10. Po úspěchu všech těchto požadavků se odstraní jen exportní úloha z `outbox`.
    Měření zůstane v `measurements` a zvýší se počítadlo `exported`.
11. Prohlížeč při další obnově načte aktuální údaje z našeho HTTP API.

Pro Red, Green a White platí příjem, validace, trvalé uložení a zobrazení.
**Nevzniká jim exportní úloha a neposílají se za ně zákaznické alerty.** Jejich
teplotní a offline upozornění se zobrazují na našem webu.

## 3. MQTT a formát dat

| Parametr | Nastavení projektu |
| --- | --- |
| Broker | `147.228.124.47` |
| Port | `1883` |
| Uživatel | `student` |
| Heslo | Pouze v `.env`, proměnná `MQTT_PASSWORD` |
| Témata | `ite26/blue`, `ite26/red`, `ite26/green`, `ite26/white` |
| Publikační perioda | 60 sekund podle dodané specifikace |
| MQTT odběr | QoS 1 |
| Keepalive | 60 sekund |
| Automatické opakování připojení | Prodleva 1–60 sekund |
| Persistentní session | `clean_session=False`; každá instalace potřebuje vlastní client ID |

Příklad platné zprávy:

```json
{
  "team_name": "blue",
  "timestamp": "2026-11-23T10:00:00.123456",
  "temperature": 24.25,
  "humidity": 55.5,
  "illumination": 542
}
```

Povinné jsou `team_name`, `timestamp` a `temperature`. `humidity` a
`illumination` mohou úplně chybět. Pokud ve zprávě přítomné jsou, musí mít
platný typ a hodnotu; `null` není totéž jako chybějící volitelný klíč.

JSON používá dvojité uvozovky. Text ve tvaru Python slovníku s jednoduchými
uvozovkami není platný JSON a parser jej odmítne.

Náš program **do brokeru nic nepublikuje**. Odesílání fyzických měření zajišťuje
firmware zařízení. Společná perioda 60 s neznamená, že každých 60 s vzniká
zpráva i od vypnutého nebo nefunkčního zařízení.

QoS odběru 1 samo nezaručí obnovu úplně všech zmeškaných měření: záleží také na
QoS publikujícího zařízení a nastavení brokeru. Broker není automatický archiv
celé historie. Případná retained zpráva může dodat poslední hodnotu, ne celou
historii za dobu vypnutí našeho backendu.

## 4. Validace, duplicity a čas

### 4.1 Pravidla vstupu

| Položka | Co parser přijme |
| --- | --- |
| Velikost zprávy | Nejvýše 16 384 bajtů pro MQTT payload |
| JSON | Objekt; odmítá se neplatný JSON, pole a jiné kořenové typy |
| Identifikátor | Řetězec odpovídající známému ID v `config/sensors.json` |
| Téma a tým | Například `team_name: "blue"` musí přijít v `ite26/blue` |
| Teplota | Konečné číslo, nejvýše dvě desetinná místa, −55 až 125 °C |
| Vlhkost, pokud existuje | Konečné číslo 0–100 %, nejvýše jedno desetinné místo |
| Osvětlení, pokud existuje | Celé číslo 0 až 2 147 483 647 |
| Timestamp ve výchozím režimu | `YYYY-MM-DDTHH:MM:SS.ffffff`, UTC bez suffixu, přesně šest míst |
| Budoucí timestamp | Nejvýše 30 sekund do budoucnosti podle `FUTURE_TOLERANCE` |
| Nejstarší čas | Nezáporný unixový timestamp; starší historie se jinak nezakazuje |

Booleany a číselné řetězce se nepovažují za čísla. Například `true`, `"24.25"`,
`NaN`, nekonečno nebo vlhkost `105` nejsou platné měření. Neznámé další klíče
parser neukládá; samotná přítomnost dalšího klíče není důvodem odmítnutí.

Fyzikální rozsah −55 až 125 °C je odlišný od alarmového rozsahu. Teplota Blue
`28 °C` je platná, uloží se, exportuje a vytvoří upozornění. Teplota `150 °C`
je odmítnutá a nevstoupí do statistik ani exportu.

Neplatné zprávy se neukládají do `measurements`. Zvýší se `invalid` a do
`events` se zapíše důvod. Původní celé znění odmítnuté zprávy se nearchivuje.

### 4.2 Duplicity

Unikátní kombinace je:

```text
(sensor_id, measured_at, temperature)
```

Stejná kombinace se uloží jednou a další přijetí zvýší `duplicates`. Změna
pouze vlhkosti nebo osvětlení při stejné teplotě a čase se tímto pravidlem
považuje také za duplicitu; už uložený řádek se nedoplňuje.

Rozdílné teploty se stejným časem se lokálně uloží obě. Při hledání posledního
měření vyhraje při shodném čase naposledy vložený řádek. Zákaznické API nemusí
mít totožný model duplicit; nelze z toho odvodit záruku dvou samostatných
zákaznických záznamů pro stejné UUID a timestamp.

### 4.3 Jak se zachází s časem

| Místo | Reprezentace |
| --- | --- |
| MQTT | Naivní UTC text se šesti místy mikrosekund |
| SQLite | Unixové sekundy jako `REAL`, včetně zlomku sekundy |
| Naše JSON API a CSV | UTC text se suffixem `Z`, zobrazený na milisekundy |
| Aimtec export | UTC text se suffixem `Z`, šest míst mikrosekund |
| Web | Zobrazení v časové zóně `Europe/Prague` |

`measured_at` je čas ze senzoru. `received_at` je čas, kdy zprávu přijal náš
backend. Jsou to dvě různá pole a mohou se lišit.

Například 23. 11. 2026 je měření `10:00 UTC` na webu zobrazené jako `11:00`
pražského času. Tím se nemění uložený ani zákazníkovi exportovaný čas.

Přijetí staré zprávy nepřepíše novější poslední hodnotu a neudělá starý senzor
aktuálním. Zpráva v povolené budoucí toleranci se do přehledu a statistik
zahrne až ve chvíli, kdy její čas skutečně nastane.

## 5. Kde se co ukládá

### 5.1 Soubory a místa

| Co | Na počítači | V nasazení Docker na VM |
| --- | --- | --- |
| Zdrojový projekt | `/home/ondrej/School/ITE/semestralka` | Obvykle `/home/ondra/observatory` |
| Skutečné přihlašovací údaje | `<projekt>/.env` | `~/observatory/.env`, načtené při vytvoření kontejneru |
| Šablona bez hesel | `.env.example` | Součást přenesených zdrojů |
| Seznam zdrojů a jejich limity | `config/sensors.json` | Kopie zabudovaná do image v `/app/config/` |
| Přiřazení Aimtec | `config/aimtec_sensors.json` | Kopie zabudovaná do image v `/app/config/` |
| Živá databáze | `data/observatory.sqlite3` | `/app/data/observatory.sqlite3` v pojmenovaném volume |
| Demo databáze | `data/demo.sqlite3` | `/app/data/demo.sqlite3` ve stejném datovém volume |
| Python závislosti | `.venv/` | Nainstalované uvnitř image |
| Frontend a backend | `frontend/`, `backend/` | `/app/frontend/`, `/app/backend/` |
| Balíček pro přenos | `.deploy/observatory.tar.gz` | Po SCP `~/observatory/observatory.tar.gz` |
| HTTPS konfigurace | `deploy/Caddyfile` | Připojená do Caddy na `/etc/caddy/Caddyfile` |
| HTTPS certifikáty a klíče | Lokálně se při běžném startu nevytvářejí | Caddy `/data`, volume `caddy-data` |
| Další stav Caddy | Nepoužívá se | Caddy `/config`, volume `caddy-config` |
| Provozní události aplikace | Tabulka `events` v databázi | Tatáž tabulka v datovém volume |
| Výstup procesu a technické chyby | Terminál | Docker logy, například `docker compose logs` |
| Browser screenshoty z testů | `test-results/` | Při běžném provozu nevznikají |

Relativní cesty pro lokální běh se vztahují ke kořeni projektu. `start.sh`
se do něj před spuštěním přepne. Docker používá pracovní adresář `/app`.

**Kopie zdrojů na VM a databáze v Docker volume jsou dvě samostatné věci.**
Rozbalení nového archivu nepřenáší lokální databázi a nepřepisuje databázi VM.
Databáze PC a VM se automaticky nesynchronizují.

### 5.2 Docker volume není složka projektu

Compose jmenuje datové volume `observatory-data`. Při spuštění z
`~/observatory` s výchozím názvem Compose projektu bývá jeho skutečný název:

```text
observatory_observatory-data
```

Obdobně obvykle vznikají `observatory_caddy-data` a `observatory_caddy-config`.
Jiný název Compose projektu může vytvořit jiná volume, a tím zdánlivě prázdnou
aplikaci. Při aktualizacích proto zachovávejte stejný adresář a název projektu.

Přesné svazky a fyzické umístění zjistíte na VM:

```bash
cd ~/observatory
sudo docker volume ls
sudo docker volume inspect observatory_observatory-data
```

Název v posledním příkazu případně upravte podle skutečného výpisu. Umístění
spravuje Docker; není vhodné předpokládat pevnou hostitelskou cestu. Složka
`~/observatory/data` nemusí být při tomto Compose nasazení vůbec používaná.

### 5.3 Co je jen v paměti

V RAM jsou mimo jiné aktivní MQTT spojení, JWT, stav `connected`, uptime,
vlákna a krátkodobá cache zákaznického registru. Prohlížeč drží poslední načtený
přehled, graf, filtr a stránkování. Nejde o další trvalou databázi v prohlížeči.

Po restartu se spojení a JWT vytvoří znovu. Měření, fronta, počítadla a
provozní události se obnoví ze SQLite. Proto přežije zavření prohlížeče i
restart aplikace historie, ale například uptime začíná znovu.

## 6. Co přesně obsahuje databáze

Používá se SQLite v režimu **WAL**. Každá databázová operace otevírá vlastní
spojení, používá transakci a při dokončení spojení zavře. Jsou zapnuté cizí
klíče a timeout na čekání při souběžném přístupu je 15 s.

### 6.1 `measurements` — platná měření všech týmů

| Sloupec | Typ | Význam |
| --- | --- | --- |
| `id` | `INTEGER PRIMARY KEY` | Interní ID jednoho uloženého měření |
| `sensor_id` | `TEXT NOT NULL` | MQTT identifikátor, například `blue` |
| `temperature` | `REAL NOT NULL` | Teplota ve °C |
| `measured_at` | `REAL NOT NULL` | Čas měření v unixových sekundách |
| `received_at` | `REAL NOT NULL` | Čas přijetí backendem v unixových sekundách |
| `humidity` | `REAL`, může být `NULL` | Přítomná relativní vlhkost v % |
| `illumination` | `INTEGER`, může být `NULL` | Přítomná intenzita osvětlení |

Tabulka má výše popsanou unikátní kombinaci a indexy podle času a podle
senzoru s časem. Neukládá se původní celý MQTT payload ani kompletní HTTP
odpovědi zákazníka; ukládají se rozpoznaná pole měření.

Historie se **automaticky nemaže po 24 hodinách**. Dvacet čtyři hodin je
statistické okno, nikoli doba uchování databáze. Limitem dlouhodobého provozu
je mimo jiné volné místo na disku.

### 6.2 `outbox` — čekající exportní úlohy pouze Blue

| Sloupec | Význam |
| --- | --- |
| `measurement_id` | Primární klíč a odkaz na `measurements.id` |
| `attempts` | Počet neúspěšných pokusů; zpočátku 0 |
| `next_attempt` | Nejbližší povolený čas dalšího pokusu; zpočátku 0 |
| `last_error` | Poslední stručná chyba exportu |

Outbox neduplikuje teplotu a timestamp. Obsahuje odkaz na zdrojový řádek.
Po doručení se odstraní tento odkaz, nikoli zdrojové měření.

Blue se do fronty ukládá i při prázdném `API_URL`. Export je v takovém případě
pozastavený konfigurací, ale po jeho zapnutí je možné doposlat historii.

### 6.3 `counters` — trvalá počítadla

Tabulka obsahuje dvojice `name`, `value`.

| Název | Co počítá |
| --- | --- |
| `valid` | Nová platná uložená měření všech týmů |
| `invalid` | Odmítnuté zprávy včetně nesouladu tématu a týmu |
| `duplicates` | Další přijetí už uložené stejné kombinace |
| `exported` | Dokončené exporty zdrojových zpráv Blue v aktuálním migrovaném rozsahu |
| `export_errors` | Neúspěšné pokusy exportu; jde o kumulativní historii chyb |

`valid` není totéž co `exported + pending`, protože `valid` zahrnuje i ostatní
týmy. Jedna dokončená Blue zpráva může vytvořit až tři měřicí HTTP požadavky
plus případný teplotní alert. Počet HTTP záznamů tedy není počet zpráv.

### 6.4 `events` — provozní události

Sloupce: `id`, `timestamp`, `level`, `category`, `message`. Úrovně jsou například
`info`, `warning`, `error`, kategorie například `mqtt`, `validation`, `export`.
Zpráva je omezená na 500 znaků.

V databázi zůstává posledních **500 událostí**, dashboard vrací posledních
**30**. Nejde o trvalý archiv úplně všech chyb od vzniku projektu. Technické
výpisy a tracebacky jsou navíc v terminálu nebo Docker logu.

### 6.5 `metadata` — pomocný stav přežívající restart

Tabulka obsahuje dvojice `name`, `value`. Používané klíče:

| Klíč | Význam |
| --- | --- |
| `last_export` | Čas posledního úspěšně dokončeného exportu |
| `api_retry_after` | Čas konce společné pauzy po HTTP 429 |
| `canonical_blue_mapping` | Hash cílového přiřazení a rozsahu `blue-only-v1`; brání opakování stejné migrace |
| `last_customer_verification` | Výsledek volitelné kontroly `check_customer --send-one` |

Starší verze mohou mít ještě klíče začínající `aimtec:`. Nový adaptér je
nepoužívá pro rozhodování o cílovém UUID; zdrojem pravdy je konfigurační JSON.

JWT ani hesla se do těchto tabulek neukládají.

## 7. Statistiky, aktuálnost a upozornění

### 7.1 Poslední platná hodnota

Pro každý známý senzor se vybere nejnovější uložené měření s
`measured_at <= aktuální čas`. Při shodném čase rozhoduje vyšší interní ID.

- Žádné měření: `waiting`, na webu „Čeká na data“.
- Stáří posledního měření nejvýše 130 s: `online`, na webu „Aktuální“.
- Stáří větší než 130 s: `offline`, na webu „Neaktuální“.

Po restartu backendu se stará uložená hodnota neomladí. Rozhodující je čas
měření, nikoli čas posledního restartu nebo poslední otevření webu.

### 7.2 Teplotní limity

| Zdroj | Dolní mez | Horní mez | Kam se posílá teplotní alert |
| --- | --- | --- | --- |
| Blue | 17,5 °C | 26,5 °C | Web a Aimtec |
| Red | 18 °C | 27 °C | Jen náš web |
| Green | 19 °C | 25,5 °C | Jen náš web |
| White | 17,5 °C | 26,5 °C | Jen náš web |

Hodnota přesně na mezi alarm nespouští. Alert vzniká při `temperature < min`
nebo `temperature > max`. Neaktuální senzor může zároveň ukazovat poslední
známou teplotu mimo rozsah; web upozorní, že jde o starou hodnotu.

Výchozí meze Blue a White jsou v `TEMPERATURE_MIN/MAX`. Red a Green mají
samostatné meze v `config/sensors.json`; ty mají pro tyto zdroje přednost.
Web i export používají stejnou metodu `Config.temperature_limits()`.

Upozornění na webu se vypočítávají z aktuálního stavu. Nemají vlastní tabulku
historie alarmů. Zákaznický alert Blue je samostatný záznam v Aimtec a vzniká
pro každé exportované platné nadlimitní měření, nejen při prvním překročení.

### 7.3 Posledních 24 hodin a celkový počet

Pro každý senzor se počítá:

```text
okno = měření s measured_at od (nyní − 86 400 sekund) do nyní včetně
průměr = součet teplot v okně / počet měření v okně
počet za 24 h = počet těchto platných uložených měření
počet celkem = všechny platné uložené řádky daného senzoru
```

Duplicitní ani odmítnuté zprávy nezvyšují počet platných měření. Při prázdném
okně je počet 0 a průměr nemá hodnotu; UI zobrazí pomlčku. Není to průměr
přepočítaný podle délky časového intervalu mezi jednotlivými zprávami.

## 8. Export Blue do Aimtec

### 8.1 Které cíle se používají

Přiřazení je výslovně v `config/aimtec_sensors.json`:

| Veličina Blue | Původní zákaznický senzor | UUID |
| --- | --- | --- |
| Teplota | R2-T2 Teploměr | `820ed3e9-a3e1-4ba6-9004-14bfbc8d7eb5` |
| Vlhkost | Yodova Rosnička | `f324252e-101c-4402-8b99-1bacdd967f85` |
| Osvětlení | BB-8 Jasoměr | `244704b9-87ac-4dfc-a62d-9496a3d600eb` |

Jeden MQTT senzor Blue tak používá tři zákaznické záznamy typu senzoru, protože
zákaznické API rozlišuje veličiny. Neznamená to tři MQTT zařízení Blue.

Konfigurace nesmí obsahovat přiřazení jiného zdroje než Blue. Adaptér před
zápisem ověří, že UUID existuje, patří přihlášenému zákaznickému týmu a má
správný typ `TEMPERATURE`, `HUMIDITY` nebo `ILLUMINATION`.

Běžný export registr senzorů jen načítá. **Nevytváří, neupravuje ani nemaže
zákaznické senzory.** Staré nadbytečné senzory vytvořené dřívějšími verzemi
mohou v zákaznickém rozhraní zůstat viditelné. Pouhá aktualizace aplikace je
neodstraní ani nesmaže dříve odeslané cizí týmové záznamy.

### 8.2 Adresy a přihlášení

```text
Kořen:
https://hvow92zgo5.execute-api.eu-central-1.amazonaws.com/enviserver

Přihlášení: POST /api/auth/login
Registr:    GET  /api/sensors
Měření:     POST /api/measurements
Alerty:     POST /api/alerts

OpenAPI:
https://hvow92zgo5.execute-api.eu-central-1.amazonaws.com/v3/api-docs
```

Správně je `/enviserver`. V dřívějším opsaném odkazu byl překlep `/envisever`.

Přihlašovací JSON obsahuje `username` a `password`. Pro nás je uživatel `blue`,
heslo je pouze v `.env`. Odpověď obsahuje `token` a `team.teamUUID`.
Další požadavky používají `Authorization: Bearer <JWT>`.

JWT zůstává v paměti backendu a neposílá se do našeho frontendového JavaScriptu.
Po HTTP 401 se backend znovu přihlásí a původní požadavek jednou zopakuje.
Pokud chyba trvá, zpráva zůstane v exportní frontě.

### 8.3 Měřicí požadavky a alert

Příklad jednoho měřicího požadavku:

```json
{
  "sensorUUID": "820ed3e9-a3e1-4ba6-9004-14bfbc8d7eb5",
  "value": 24.25,
  "timestamp": "2026-11-23T10:00:00.123456Z",
  "status": "OK"
}
```

Teplota se posílá vždy. Vlhkost a osvětlení se posílají každá zvlášť jen tehdy,
když ve zprávě existují a mají přiřazení. Chybějící hodnota se nenahrazuje nulou.
Před prvním měřicím zápisem konkrétní zprávy se ověří všechny její cíle.

Příklad teplotního alertu pro platné měření Blue `28 °C`:

```json
{
  "sensorUUID": "820ed3e9-a3e1-4ba6-9004-14bfbc8d7eb5",
  "value": 28.0,
  "timestamp": "2026-11-23T10:00:00.123456Z"
}
```

Měřicí status zůstává `OK`: nadlimitní teplota je stále platné měření.
Informace o překročení meze je v samostatném alertu. Pro vlhkost a osvětlení
aplikace zákaznické alerty nevytváří.

### 8.4 Proč jiné týmy nemohou projít

Ochrana je na více místech:

1. `Store.ingest()` přidává exportní úlohy jen pro `sensor_id == "blue"`.
2. Při otevření Store se staré úlohy ostatních týmů odstraní z outboxu.
3. Výběrový SQL dotaz exportéru obsahuje `m.sensor_id='blue'`.
4. `Exporter.deliver()` odmítne přímé odeslání jiného zdroje před HTTP voláním.
5. `AimtecAdapter.sensor_uuid()` také odmítne jiný zdroj.
6. Konfigurace nepovolí zákaznické přiřazení Red, Green nebo White.
7. Kontrolní příkaz `check_customer --send-one` vybírá z fronty také jen Blue.

Ostatním týmům zůstává celá lokální vizualizace, historie a statistiky.

## 9. Fronta, opakování a oprava starších verzí

### 9.1 Jak se vybírají čekající zprávy

Exportér vybírá nejvýše 50 splatných zpráv v jednom průchodu. Čekající Blue
měření z posledních pěti minut mají přednost. V rámci skupiny se řadí podle
času dalšího pokusu a interního ID. Starší historie se průběžně doposílá.

Po dokončení průchodu exportní vlákno přibližně sekundu počká. Neznamená to
odeslání 50 zpráv za sekundu: průchod zahrnuje skutečné HTTP požadavky a čekání.

Běžné požadavky adaptéru mají minimální odstup `API_MIN_INTERVAL`, standardně
0,25 s. Přihlašovací požadavky mají vlastní cestu; nejde o striktní globální
omezovač všech požadavků celého účtu včetně jiných aplikací nebo monitoru.

### 9.2 Co znamená úspěch a chyba

Úspěch jedné zdrojové zprávy znamená úspěšné doručení všech jejích přiřazených
přítomných veličin a případného teplotního alertu. Až pak se vyčistí její outbox
řádek. Při chybě zůstává zdrojové měření i úloha uložená.

Běžné opakování používá rostoucí prodlevu 2, 4, 8, 16 … až 300 sekund.
HTTP požadavky mají timeout 10 sekund. Počítadlo chyb roste za neúspěšný pokus;
opakované chyby se do událostí zapisují omezeně, aby rychle nezaplnily celý log.

Při HTTP 429 se respektuje `Retry-After` jako počet sekund nebo HTTP datum.
Pokud není použitelné, používá se nejméně 30 s. Přeruší se aktuální dávka a
pozastaví se celá exportní fronta, ne jen jeden záznam. Konec pauzy se uloží do
`metadata`, takže přežije restart. Prodleva požadovaná serverem může být delší
než běžný 300s limit opakování.

### 9.3 Doručování alespoň jednou

Aplikace používá stabilní UUID, původní timestamp a hlavičku `Idempotency-Key`
odvozenou z těla požadavku. Není však ověřená smluvní záruka, že zákaznické API
tuto hlavičku používá k odstranění duplicit.

Pokud zákazník přijme teplotu, ale následně selže vlhkost nebo alert, další
pokus může poslat teplotu znovu. Stejně tak může zákazník zápis přijmout a
síťové spojení zaniknout před přijetím odpovědi. Výsledek je model **alespoň
jednou**, nikoli záruka přesně jednou.

### 9.4 Jednorázová migrace starších databází

Předchozí verze posílaly také jiné týmy a používaly duplicitní cíle Blue.
Aktuální aktualizace řeší dvě různé věci:

- Otevření Store odstraní z `outbox` úlohy jiných týmů. Jejich `measurements`
  se neodstraňují ani nepovažují za nově úspěšně exportované.
- `requeue_blue()` vrátí uložená Blue měření do fronty pro původní tři UUID.
  Úprava fronty, počítadla a značky migrace proběhne atomicky.

Značka zahrnuje cíle Blue a rozsah `blue-only-v1`. Pokud už odpovídá,
opakovaný start znovu stejnou historii nepřidává. Při potřebné migraci se
`exported` nastaví na 0, protože starý součet zahrnoval jiné týmy; následně
počítá dokončené Blue zprávy. Starší historie provozních chyb se tím nemaže.

Migrace nemění původní teploty ani timestampy a nemaže zákaznické záznamy.
Čekající fronta může po aktualizaci přechodně narůst, než se Blue historie
znovu doručí do správných cílů.

Na VM ji před spuštěním aplikace provede `deploy/start-vm.sh`. Při přímém
lokálním nebo systemd startu ji před spuštěním vláken kontroluje také Runtime.
Samostatný příkaz je:

```bash
.venv/bin/python -m backend.migrate_customer
.venv/bin/python -m backend.migrate_customer --apply
```

Bez `--apply` se pouze vypíše počet Blue zpráv k vrácení; jejich fronta se
nemění. Příkaz ale otevírá Store, a to může vyčistit staré úlohy ostatních týmů
už při inicializaci databáze. S `--apply` spouštějte migraci jen při zastaveném
kolektoru; startovací skript na VM pořadí zajistí.

## 10. Web a jeho HTTP API

### 10.1 Tři záložky

**Přehled** ukazuje každému známému senzoru vlastní kartu: název, ID, poslední
platnou teplotu, čas měření, stáří, aktuálnost, teplotní meze, upozornění,
průměr za 24 h, počet za 24 h a celkový počet. Přítomná vlhkost a osvětlení se
zobrazují také. Odkaz z karty otevře historii daného senzoru.

**Historie** obsahuje graf, filtr zdroje, období 1 h / 6 h / 24 h / 7 dní,
stránkovanou tabulku a stažení CSV. Graf je SVG vykreslené JavaScriptem.
Backend sdružuje body do časových intervalů tak, aby jich bylo přibližně 360
na zdroj; uchovává pro interval průměr, minimum, maximum a počet. Graf tedy
nemusí obsahovat bod pro každý uložený řádek. Delší mezery se vykreslí jako
přerušení čáry, nikoli jako spojitý průběh přes výpadek.

**Stav systému** ukazuje MQTT, počet uložených a odmítnutých zpráv, duplicity,
Blue exportní frontu, dokončené Blue zprávy, chyby a poslední úspěch. Rozbalovací
části obsahují nastavení, tři přiřazené cíle Aimtec a provozní události.

Frontend je obyčejné HTML/CSS/JavaScript, bez Node.js buildu a bez požadavku na
externí CDN. Atomové logo i písmo jsou součástí projektu.

### 10.2 Obnovování a URL

Záložky používají části URL `#overview`, `#history` a `#system`.
Například `/#history?sensor=blue` otevře historii Blue.

Přehled se načítá po přibližně 5 sekundách podle `REFRESH_SECONDS`.
Historie se požaduje jen v záložce Historie. Relativní stáří v UI se aktualizuje
každou sekundu. Při selhání HTTP se zobrazí upozornění, že údaje mohou být staré,
a aplikace se pokouší znovu připojit. Hodnoty v prohlížeči nejsou důkazem, že
backend je právě stále dostupný; rozhoduje také viditelný stav spojení.

### 10.3 Naše HTTP endpointy

| Metoda a cesta | Výsledek |
| --- | --- |
| `GET /` | HTML frontendu |
| `GET /assets/...` | CSS, JavaScript, písmo a další statické soubory |
| `GET /api/dashboard` | Karty, statistiky, limity, systém, Blue export a události |
| `GET /api/history` | Agregované body grafu |
| `GET /api/measurements` | Stránka jednotlivých měření a celkový počet v daném filtru |
| `GET /api/export.csv` | CSV pro uživatele ke stažení |
| `GET /health` | Kontrola backendu a databáze; totéž co `/api/health` |
| `GET /api/health` | Stejná kontrola dostupnosti |
| `POST /api/ingest` | Volitelný autorizovaný testovací vstup |

Historie, tabulka a CSV podporují `hours=1`, `6`, `24` nebo `168` a volitelný
`sensor=blue` / `red` / `green` / `white`. Tabulka navíc přijímá `limit` 1–100 a
`offset` 0–10 000 000. UI používá stránky po 10 řádcích; výchozí limit API je 20.
Neplatný filtr nebo interval vrací HTTP 400.

CSV obsahuje sloupce `team_name`, `temperature_celsius`, `timestamp_utc`.
Stahuje všechny řádky podle filtru, ne jen právě zobrazenou stránku. **CSV
export není odesílání do Aimtec.** Vlhkost a osvětlení jsou v JSON tabulkovém API,
ale současná CSV varianta má jen uvedené tři sloupce.

Čtecí endpointy nemají vlastní přihlášení návštěvníka. Testovací `POST /api/ingest`
je při prázdném `INGEST_TOKEN` vypnutý; jinak vyžaduje Bearer token. Přijímá
stejný JSON a používá stejnou validaci i pravidlo exportu pouze Blue.
Nové měření vrací 201, duplicita 200, odmítnutí 422; chybná autorizace 401,
vypnutý vstup 403 a příliš velký HTTP požadavek 413.

API a health odpovědi se neposílají do HTTP cache. Backend přidává také
bezpečnostní HTTP hlavičky včetně Content-Security-Policy. Hesla ani JWT
nejsou součástí odpovědi dashboardu.

## 11. Konfigurace

### 11.1 Odkud se bere

1. Aplikace má výchozí hodnoty v `backend/config.py`.
2. Čte `<projekt>/.env`; již nastavené proměnné prostředí mají přednost.
3. `Config.from_env()` převede texty na požadované typy.
4. Načte `config/sensors.json` a pro Aimtec také `config/aimtec_sensors.json`.
5. Ověří platnost konfigurace.

`.env.example` je pouze bezpečná šablona, sama se místo `.env` nenačítá.
Reader podporuje jednoduché řádky `KEY=value`, komentáře a krajní uvozovky;
nejde o plný shell skript s expanzí proměnných a příkazů.

Při Docker Compose se `.env` navíc používá pro Compose proměnné a předává
kontejneru přes `env_file`. Položky uvedené přímo v Compose `environment` mají
pro kontejner přednost: zejména interní `HOST`, `PORT`, `DATABASE` a
`DEMO_DATABASE`. Port zvenčí určuje jiná proměnná `HTTP_PORT`.

### 11.2 Přehled nastavení

| Proměnné | Význam |
| --- | --- |
| `HOST`, `PORT` | Lokální HTTP adresa a port; standardně `127.0.0.1:8000` |
| `BIND_ADDRESS`, `HTTP_PORT` | Adresa a port publikované Dockerem na VM |
| `COMPOSE_PROFILES` | Prázdné pro přímé HTTP, `https` pro Caddy |
| `DATABASE` | Živá SQLite DB; lokálně `data/observatory.sqlite3` |
| `DEMO_MODE`, `DEMO_DATABASE` | Režim demo a jeho samostatná DB |
| `MQTT_HOST`, `MQTT_PORT` | Broker a port |
| `MQTT_USERNAME`, `MQTT_PASSWORD` | Přihlášení k brokeru |
| `MQTT_CLIENT_ID` | Vlastní stabilní identifikátor instance |
| `MQTT_TOPICS` | Čárkami oddělený seznam témat |
| `MQTT_TLS`, `MQTT_CA` | Volitelné TLS a certifikační autorita pro MQTT |
| `SENSORS_FILE` | Cesta k seznamu zdrojů, názvů a individuálních mezí |
| `OFFLINE_SECONDS` | Limit stáří; standardně 130 s |
| `TEMPERATURE_MIN`, `TEMPERATURE_MAX` | Výchozí alarmové meze 17.5 / 26.5 |
| `PHYSICAL_MIN`, `PHYSICAL_MAX` | Fyzikální meze −55 / 125 |
| `FUTURE_TOLERANCE` | Povolený předstih časové známky; standardně 30 s |
| `REFRESH_SECONDS` | Perioda požadavků frontendu; standardně 5 s |
| `FIELD_SENSOR`, `FIELD_VALUE`, `FIELD_TIMESTAMP` | Vstupní klíče `team_name`, `temperature`, `timestamp` |
| `TIMESTAMP_FORMAT` | Výchozí `utc_naive`; implementované také `iso`, `unix`, `unix_ms` |
| `API_FORMAT` | Pro zákazníka `aimtec`; alternativně původní adaptér `generic` |
| `API_URL` | Endpoint pro měření; prázdné = exportní vlákno se nespustí |
| `API_SENSORS_URL` | Endpoint registru zákaznických senzorů |
| `API_ALERTS_URL` | Endpoint alertů; při prázdné hodnotě odvozený ze sousedního `/alerts` |
| `API_SENSOR_MAP_FILE` | Explicitní přiřazení Blue; standardně `config/aimtec_sensors.json` |
| `API_MIN_INTERVAL` | Nejmenší odstup běžných požadavků adaptéru; standardně 0.25 s |
| `API_AUTH_URL` | Přihlašovací endpoint |
| `API_USERNAME`, `API_PASSWORD` | Zákaznické přihlášení; účet Blue |
| `API_TOKEN` | Volitelný předaný token; běžné Aimtec nastavení používá automatické přihlášení |
| `API_AUTH_USER_FIELD`, `API_AUTH_PASSWORD_FIELD`, `API_AUTH_TOKEN_FIELD` | Klíče přihlašovacího kontraktu, standardně `username`, `password`, `token` |
| `EXPORT_FIELD_SENSOR`, `EXPORT_FIELD_VALUE`, `EXPORT_FIELD_TIMESTAMP` | Přemapování výstupu pouze v režimu `generic` |
| `EXPORT_TIMESTAMP_FORMAT` | Formát času pro `generic`; nemění pevný Aimtec kontrakt |
| `INGEST_TOKEN` | Volitelný token testovacího HTTP vstupu; prázdný = vstup vypnutý |

Ve výchozí konfiguraci broker používá prosté MQTT TCP na portu 1883.
Zapnutí HTTPS webu samo nezapne TLS na MQTT spojení.

Změna `.env` vyžaduje restart/revytvoření příslušného procesu či kontejneru.
Změna JSON souboru v projektu na VM vyžaduje u Docker nasazení nový build,
protože konfigurace je kopie uvnitř image. Změny se nepromítají pouhou obnovou
stránky v prohlížeči.

## 12. Spuštění a vypnutí na počítači

Vyžaduje se Python 3.12+ a podpora `venv`. Běhové závislosti jsou připnuté:
Flask 3.1.2, Waitress 3.0.2 a paho-mqtt 2.1.0. Pro běh nepotřebujete Node.js,
Docker ani zvláštní databázový server.

```bash
cd /home/ondrej/School/ITE/semestralka
./start.sh
```

Skript připraví `.venv`, případně nainstaluje verze z `requirements.txt` a
spustí jeden Python proces. Pokud `.env` dosud neexistuje, vytvoří jej ze
šablony a v živém režimu vyzve k doplnění brokerového hesla.

Otevřete `http://localhost:8000`. Pokud port používá jiný program:

```bash
PORT=8001 ./start.sh
```

Skript pro lokální běh nastavuje localhost a používá odlišné MQTT client ID
s prefixem `ite26-blue-local-`. Stejné client ID dvou instancí může vést ke
vzájemnému odpojování od brokeru.

Vypnutí: v terminálu, ve kterém aplikace běží, **Ctrl+C**. Zavření pouhé záložky
webu backend nevypne. Při ukončení se zastavují vlákna a MQTT smyčka; pokud
právě probíhá HTTP požadavek, ukončení může chvíli trvat.

Přímé spuštění bez obalového skriptu:

```bash
.venv/bin/python -m backend
```

Při něm se nepoužije ochranné nastavení lokálního hostu a client ID ze skriptu;
platí konfigurace prostředí a `.env`. Neprovozujte současně dva exportéry se
stejnou SQLite databází. Souběžný lokální a VM export do stejného účtu může
také znovu posílat stejná měření.

## 13. Demo režim

```bash
./start.sh --demo
```

Demo používá `data/demo.sqlite3`. Při prázdné DB vytvoří pro čtyři zdroje
historii za 24 hodin po pěti minutách: 288 řádků na zdroj, dohromady 1 152.
Existující demo databázi znovu nevyplňuje. Následně přidává simulovaná měření
přibližně každých 10 sekund.

Demo se nepřipojuje k MQTT a nespouští zákaznický export. Nevznikají mu
exportní úlohy. Je na webu označené. Když aplikaci vypnete a později demo znovu
otevřete, starší uložená historie zůstane, ale v době vypnutí nepřibývala.

Demo ověřuje vzhled a ovládání; nepotvrzuje dostupnost skutečného brokeru,
zákaznického účtu ani správnost nasazení na VM.

## 14. Přenos a nasazení na VM

Cílové přihlášení je `ondra@aether209.zcu.cz`, adresář `~/observatory`.
SSH a případná sudo hesla zadáváte ve vlastním terminálu.

### 14.1 Co obsahuje přenosový balíček

```bash
bash deploy/package.sh
```

Vznikne `.deploy/observatory.tar.gz`. Obsahuje backend, frontend, konfigurace,
deploy skripty, dokumentaci, `requirements.txt`, Dockerfile, Compose, šablonu
`.env.example`, README a `start.sh`.

**Neobsahuje `.env`, databáze, `.venv`, Git metadata ani testovací výsledky.**
Není to záloha naměřených dat. Protože se celý adresář `docs/` balí automaticky,
je součástí balíčku i tento dokument.

### 14.2 První instalace

Na svém počítači:

```bash
cd /home/ondrej/School/ITE/semestralka
bash deploy/package.sh
ssh ondra@aether209.zcu.cz 'mkdir -p ~/observatory && chmod 700 ~/observatory'
scp .deploy/observatory.tar.gz .env ondra@aether209.zcu.cz:~/observatory/
ssh ondra@aether209.zcu.cz
```

Soubor `.env` přenášejte tímto způsobem při prvním nastavování nebo při záměrné
změně přihlašovacích údajů. Při běžné aktualizaci kódu zachovejte existující
konfiguraci na VM.

Na VM:

```bash
cd ~/observatory
chmod 600 .env
tar -xzf observatory.tar.gz
sudo bash deploy/install-docker-debian.sh
bash deploy/start-vm.sh --https
```

Instalátor Dockeru je určen pro Debian 12/13, používá oficiální repozitář a
povoluje Docker službu po restartu VM. Existující konfliktní instalaci
balíčků automaticky nemaže. Pokud Docker a Compose už fungují, použije je.

### 14.3 Aktualizace existující VM

Na svém počítači:

```bash
cd /home/ondrej/School/ITE/semestralka
bash deploy/package.sh
scp .deploy/observatory.tar.gz ondra@aether209.zcu.cz:~/observatory/
ssh ondra@aether209.zcu.cz
```

Na VM:

```bash
cd ~/observatory
tar -xzf observatory.tar.gz
bash deploy/start-vm.sh --https
```

Samotné `git pull`, rozbalení archivu nebo `docker compose restart` nevytvoří
nový image běžícího backendu. Kompletní startovací skript sestaví nový image,
provede potřebnou migraci a spustí aktualizovanou aplikaci.

Skript nastaví živý režim, client ID podle hostname VM, požadovaný profil a
porty. Přihlašovací údaje v existujícím `.env` zachová. Po sestavení zastaví
kolektor, přes nový image spustí jednorázovou migraci a následně služby zapne.
Pokud migrace selže, kolektor může zůstat zastavený: opravte příčinu a spusťte
stejný skript znovu. Databázový volume nepřemisťujte ani nemažte.

## 15. HTTP, HTTPS a health

### 15.1 HTTPS režim

```bash
bash deploy/start-vm.sh --https
```

- Caddy poslouchá na TCP portech 80 a 443.
- HTTP se přesměruje na HTTPS.
- Caddy předává požadavky na `observatory:8000` v Docker síti.
- Backend je pro lokální diagnostiku publikovaný také na `127.0.0.1:8000` VM.
- `COMPOSE_PROFILES=https` se uloží do `.env` pro další Compose operace.
- Certifikáty se uchovávají odděleně od databáze v Caddy volume.

Doména v `deploy/Caddyfile` je `aether209.zcu.cz`. Caddy zajišťuje získání a
obnovování certifikátu. Doména musí správně směřovat na VM a porty 80/443
musí být dostupné pro ověření certifikátu; potřebné je také odchozí spojení.
Případné blokování univerzitní sítí musí řešit správce. Skript firewall nemění.

Běžící kontejner Caddy není sám o sobě důkazem platného certifikátu. Ověření:

```bash
curl -f https://aether209.zcu.cz/health
sudo docker compose logs --tail 80 caddy
```

### 15.2 Přímý HTTP režim

```bash
bash deploy/start-vm.sh 80
```

Skript zastaví Caddy, vyprázdní HTTPS profil a publikuje backend na veřejném
portu 80. Web je pak `http://aether209.zcu.cz/`.

Pro alternativní veřejný port lze použít například `bash deploy/start-vm.sh 8000`; URL pak obsahuje `:8000`. Obsazené porty nebo síťový firewall je nutné
řešit podle skutečné chyby. Skript nevypíná jiné cizí služby, které port drží.

### 15.3 Co přesně říká `/health`

`/health` a `/api/health` jsou dvě cesty na stejnou funkci. Ověří čtení z SQLite
a vrátí například:

```json
{
  "status": "ok",
  "demo": false,
  "mqtt": "connected",
  "mqtt_configured": true,
  "storage": "SQLite · WAL",
  "timestamp_format": "utc_naive"
}
```

Skutečná odpověď obsahuje i uptime, témata a cílový exportní host. HTTP 200 a
`status: ok` znamenají dostupný backend a jeho databázi. Neznamenají samy o
sobě funkční MQTT ani úspěšné doručení všech zpráv do Aimtec. MQTT se kontroluje
v poli `mqtt`, export přes dashboard.

Adresy k registraci u vyučujícího po ověření HTTPS:

```text
Web:     https://aether209.zcu.cz/
Backend: https://aether209.zcu.cz/health
```

Při používání HTTP odpovídajícím způsobem změňte schéma. Registraci v monitoru
neprovádí aplikace sama.

## 16. Ovládání běžící VM

Následující příkazy patří do SSH terminálu na VM:

```bash
cd ~/observatory
```

| Co potřebuji | Příkaz |
| --- | --- |
| Stav všech služeb včetně zastavených | `sudo docker compose --profile https ps -a` |
| Úplně zastavit web, MQTT, export i Caddy | `sudo docker compose --profile https stop` |
| Zastavit jen backend včetně MQTT a exportu | `sudo docker compose stop observatory` |
| Zastavit jen HTTPS proxy | `sudo docker compose --profile https stop caddy` |
| Znovu spustit existující nainstalovanou verzi | `sudo docker compose up -d --wait` |
| Restartovat backend | `sudo docker compose restart observatory` |
| Zobrazit log backendu | `sudo docker compose logs --tail 100 observatory` |
| Průběžně sledovat log backendu | `sudo docker compose logs -f observatory` |
| Log HTTPS a certifikátů | `sudo docker compose logs --tail 80 caddy` |

Po příkazu `logs -f` ukončí Ctrl+C pouze sledování logu; běžící kontejnery
nezastaví. Při přímém lokálním `./start.sh` má Ctrl+C jiný účinek: ukončí tam
samotnou aplikaci.

Compose má `restart: unless-stopped`. Při pádu kontejneru jej Docker obnovuje;
ručně zastavený kontejner zůstane zastavený i po restartu Dockeru. Automatické
obnovení služby závisí také na běžící Docker službě a funkční konfiguraci VM.

`docker compose down` odstraní kontejnery a síť, pojmenované volume standardně
zůstávají. **`docker compose down -v` odstraňuje i pojmenované svazky: tím byste
smazali databázi a HTTPS certifikáty.** Pro běžné vypnutí používejte `stop`.

Zastavení Caddy při HTTPS režimu neukončí sběr dat backendem, ale veřejný web
přestane být přes proxy dostupný. Zastavení backendu vypne sběr a export;
Caddy pak může vracet chybu nedostupného upstreamu.

Alternativní nasazení bez Dockeru je připravené v `deploy/observatory.service`:
pracovní adresář `/opt/observatory`, systémový účet `observatory`, `.env`
ve stejném adresáři a data v `/opt/observatory/data`. V tom případě se služba
ovládá přes `systemctl`, nikoli Compose. Nekombinujte obě varianty jako dva
kolektory nad stejnou databází.

## 17. Kontrola dat a diagnostika

### 17.1 Základní kontrola na VM

```bash
cd ~/observatory
sudo docker compose --profile https ps -a
curl -f https://aether209.zcu.cz/health
curl -f https://aether209.zcu.cz/api/dashboard
```

Zkontrolujte:

- `demo` je `false`.
- `system.mqtt` v dashboardu je `connected`.
- Blue má nové `last_measured_at`; po nových zprávách roste jeho celkový počet.
- `export.configured` je `true` a `export.source` je `blue`.
- `counters.exported` postupně roste a `export.last_success` se obnovuje.
- `export.pending` je počet čekajících Blue zpráv, nikoli všech týmových dat.
- `export.sensor_mapping` obsahuje jen Blue a jeho tři UUID.

Nová zpráva může přijít až při další 60s periodě zařízení. Karta Green může
být bez dat, i když aplikace funguje: tento zdroj musí opravdu publikovat.

Při HTTPS problému ověřte samotný backend zevnitř aplikace:

```bash
sudo docker compose exec -T observatory python -c "import urllib.request; print(urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=5).read().decode())"
```

Pokud funguje tato kontrola a ne veřejné HTTPS, hledejte problém v Caddy,
certifikátu, DNS nebo síťovém přístupu. V HTTPS režimu lze na VM zkontrolovat
také `curl -f http://127.0.0.1:8000/health`.

### 17.2 Broker bez publikování a exportu

Na počítači:

```bash
.venv/bin/python -m backend.check_mqtt --seconds 75
```

Na VM s běžícím backendovým kontejnerem:

```bash
sudo docker compose exec -T observatory python -m backend.check_mqtt --seconds 75
```

Kontrola má vlastní náhodné MQTT client ID, dočasnou databázi a vypnutý export.
Nesdílí trvalou historii s aplikací. Vypíše počty, poslední hodnoty a chyby
validace, po ukončení dočasná data odstraní. Není to příkaz pro doplnění
historie hlavního backendu.

### 17.3 Přihlášení a volitelné ověření jedné Blue teploty

```bash
.venv/bin/python -m backend.check_customer
```

Příkaz ověří přihlášení a dostupnost zákazníka. Na zákazníkovi nevytváří
senzory ani měření. Lokálně ale otevře Store, takže platí jeho inicializační
úklid starých cizích exportních úloh.

Volitelný příkaz při zastaveném kolektoru:

```bash
.venv/bin/python -m backend.check_customer --send-one
```

Odešle pouze teplotu první Blue zprávy ve frontě a kontrolním GET ověří
hodnotu, UUID i čas. Neodešle její další veličiny, neodebere zprávu z fronty a
nezvýší `exported`, protože tím není ověřen kompletní export celé zprávy.
Výsledek zapíše do metadat a událostí. Opakování může ověřovat stejnou teplotu.

Ověřený zákaznický endpoint `/api/measurements/{uuid}/at` má zvláštnost:
pro timestamp je potřeba ponechat přímo dvojtečky, nikoli `%3A`. Kontrolní
příkaz to už ošetřuje; nezpůsobuje to změnu časového pásma.

## 18. Zálohy a zachování dat

### 18.1 Co zálohovat

Pro obnovu potřebujete zdrojový kód, vlastní `.env` a živou databázi.
U Docker nasazení navíc zálohujte Caddy data, pokud chcete zachovat i jeho
certifikáty a stav. Git repozitář ani přenosový archiv neobsahují vaše hesla
nebo naměřenou historii.

SQLite WAL může vytvářet soubory `observatory.sqlite3-wal` a
`observatory.sqlite3-shm`. Při aktivním provozu nemusí být vše jen v hlavním
`.sqlite3` souboru. Nekopírujte za běhu pouze tento jeden soubor jako údajně
úplnou zálohu.

### 18.2 Lokální SQLite backup API

Příklad konzistentní zálohy z kořene projektu:

```bash
.venv/bin/python - <<'PY'
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

Path('backups').mkdir(exist_ok=True)
name = datetime.now(timezone.utc).strftime('backups/observatory-%Y%m%dT%H%M%SZ.sqlite3')
source = sqlite3.connect('file:data/observatory.sqlite3?mode=ro', uri=True)
target = sqlite3.connect(name)
source.backup(target)
result = target.execute('PRAGMA integrity_check').fetchone()[0]
target.close()
source.close()
print(name, result)
PY
```

Tento příklad předpokládá existující živou DB na uvedené cestě. Soubor zálohy
má příponu `.sqlite3`, kterou `.gitignore` vylučuje. Ani zálohy nevkládejte do
repozitáře; obsahují skutečnou historii.

### 18.3 Záloha databáze na VM za běhu

Při běžícím backendovém kontejneru:

```bash
cd ~/observatory
sudo docker compose exec -T observatory python -c "import sqlite3; s=sqlite3.connect('file:/app/data/observatory.sqlite3?mode=ro', uri=True); d=sqlite3.connect('/app/data/backup.sqlite3'); s.backup(d); print(d.execute('PRAGMA integrity_check').fetchone()[0]); d.close(); s.close()"
mkdir -p backups
sudo docker compose cp observatory:/app/data/backup.sqlite3 backups/observatory-backup.sqlite3
```

Poslední příkaz uloží zálohu také do složky projektu na VM, odkud ji můžete
přenést přes SCP na vlastní počítač. Opakování stejného příkladu používá stejné
jméno zálohy; důležité starší zálohy si předem přejmenujte.

Pokud je aplikace zastavená, lze místo spouštění kolektoru udělat zálohu
celého **zastaveného** datového volume přes jednorázový pomocný kontejner.
Je nutné nejprve ověřit skutečný název volume a kopírovat všechny jeho soubory.
Stejný princip platí pro Caddy volume. Samotné zastavení aplikace data nemaže.

Obnova se dělá při zastaveném backendu: uchovejte současnou verzi dat bokem,
obnovte ověřenou databázi do skutečně používaného umístění a zachovejte
oprávnění UID 10001 pro Docker aplikaci. Nemíchejte obnovenou DB s WAL/SHM
soubory jiné verze. Po startu zkontrolujte health, počet měření a frontu.
Obnova starší zálohy může vrátit i již doručené exportní úlohy a vést k jejich
opakování; platí model doručení alespoň jednou.

## 19. Co nastane při chybě

| Situace | Chování |
| --- | --- |
| Chybí teplota nebo má chybný typ | Odmítnutí, počítadlo a událost, žádné měření ani export |
| Chybí volitelná vlhkost/osvětlení | Platná teplotní zpráva, chybějící hodnoty jsou `NULL` |
| Vlhkost je přítomná jako `null` nebo mimo rozsah | Odmítnutí celé zprávy |
| Teplota je mimo alarmové, ale uvnitř fyzikálních mezí | Uložení a upozornění; u Blue také export a zákaznický alert |
| Identická zpráva přijde znovu | Bez dalšího měření/fronty, zvýší se `duplicates` |
| Dojde staré měření | Uložení, případně Blue export; neomladí aktuálnost senzoru |
| MQTT se odpojí | Web a SQLite pokračují, zaznamená se problém, klient opakuje spojení |
| Nejde zapsat SQLite | Zpráva se nepotvrdí, klient se odpojí a zkouší obnovu; nové zápisy nejsou zaručené, dokud se neopraví disk/DB |
| Aimtec vrátí 401 | Nové přihlášení a jeden opakovaný HTTP pokus |
| Aimtec je nedostupný nebo vrátí chybu | Blue úloha zůstane ve frontě, naroste chyba, další pokus později |
| Aimtec vrátí 429 | Pauza celé exportní fronty, stav uložený v DB |
| Je chybné přiřazení UUID | Srozumitelná událost, měření zůstává ve frontě, žádné automatické vytvoření cíle |
| Senzor přestane publikovat | Po překročení 130 s přejde na webu do neaktuálního stavu |
| Prohlížeč ztratí backend | Viditelné upozornění a opakované požadavky; uložená historie na serveru zůstává |
| `no such service: caddy` | Používá se starý nebo jiný `compose.yaml`; ověřte `~/observatory` a přeneste/rozbalte aktuální balíček |
| HTTPS odmítá spojení, HTTP funguje | Ověřit, zda běží Caddy a je otevřený port 443; při HTTP režimu se HTTPS neposkytuje |
| `export.configured` je `false` | API_URL není nastavené nebo jde o demo; kód na GitHubu nepřenáší skutečný `.env` |
| Restart backendu | Obnova DB a fronty, nové MQTT spojení a případně nové JWT |
| Výpadek / zničení disku | Bez dostupné zálohy nelze garantovat obnovu databáze |

Správné ACK po databázovém commitu chrání před ztrátou potvrzené QoS zprávy
při běžné chybě zpracování. Není to záruka u všech typů poruch hardware,
nekvalitního napájení, libovolného nastavení brokeru nebo QoS 0 publikace.

## 20. Školní monitor

Adresa: http://147.228.124.47/#prehled

Je to externí systém vyučujících. Náš web si jeho výsledky nevymýšlí ani je
neukládá jako vlastní hodnocení. Monitor sleduje především MQTT pravidelnost,
platnost zpráv, zaregistrované adresy aplikací, zákaznické záznamy a testy.

Rozlišujte tyto hodnoty:

| Údaj | Co znamená |
| --- | --- |
| Celkem přijatých zpráv na monitoru | Historie, kterou zaznamenal monitor; nemusí začínat zároveň s naší DB |
| `valid` na našem webu | Naše uložená platná měření všech týmů |
| `exported` na našem webu | Dokončené zdrojové Blue zprávy podle současného rozsahu |
| Počet záznamů v Aimtec | Zákaznické veličiny a případná starší data; není to počet MQTT zpráv |
| Procento Aimtec exportu monitoru | Podíl jeho očekávaných Blue teplot, které umí spárovat s Aimtec |
| Zpoždění na monitoru | Souhrnná prodleva podle externího výpočtu monitoru, nikoli obnovovací interval našeho webu |

Monitor načítá zákazníka periodicky a hodnotí posledních 24 hodin s časovou
rezervou pro nejnovější zprávy. Jeho údaj proto nemusí odpovídat právě
provedenému exportu. Přesný serverový algoritmus není součástí tohoto repozitáře.

Při zpětném doposílání historie zůstávají původní timestampy, a prodleva mezi
měřením a zápisem může být velká. U konkrétního zákaznického záznamu lze
porovnat `modifiedOn` a `timestamp`; souhrn monitoru se ale může počítat z
jiného výběru záznamů. Velká prodleva historie sama neznamená špatné UTC.

„Backend/Web: nesledováno“ může znamenat chybějící registraci adres u vyučujícího.
Neznamená to automaticky spadlý backend. „0/8“ bez spuštěných výsledků
kampaně neznamená osm neúspěšných testů. Skutečné výsledky je nutné číst v
konkrétní školní testovací kampani.

## 21. Testy a omezení záruk

### 21.1 Backendové testy

```bash
.venv/bin/python -m unittest discover -v
```

Při poslední opravě prošlo **33 backendových testů**. Pokrývají validaci,
volitelné položky, UTC, fyzikální a alarmové meze, časové okno, duplicity,
perzistenci, MQTT callbacky a ACK, HTTP filtry a CSV, obnovu JWT, částečný
export, alerty, HTTP 429 a migraci starších databází.

Samostatně ověřují, že ostatní týmy zůstanou uložené, ale nevytvoří zákaznický
požadavek — ani přes přímé volání exportéru a přes staré úlohy ve frontě.
Mock testy neposílají zkušební data do společného brokeru ani Aimtec.

### 21.2 Prohlížeč

```bash
.venv/bin/pip install -r requirements-dev.txt
CHROME_PATH=/usr/bin/google-chrome .venv/bin/python tests/browser_smoke.py
```

Playwright používá skutečný Chrome a dočasnou lokální databázi. Kontroluje
karty, historii, filtry, grafy, CSV, různé šířky obrazovky, aktualizaci dat a
obnovu po HTTP chybě. Screenshoty zapisuje do `test-results/`.

Při poslední kompletní kontrole rozhraní test prošel. Tato kontrola nepotvrzuje
platný certifikát na VM ani dostupnost externího zákazníka. Pro běžný provoz
Playwright a Chrome na VM instalovat nepotřebujete.

### 21.3 Co je a není ověřené

Při vývoji bylo ověřeno skutečné čtení MQTT, přihlášení k Aimtec a zpětné načtení
skutečných Blue veličin do původních tří senzorů. Ověřoval se také zákaznický
teplotní alert, sestavení Docker image a izolovaný provoz bez síťových exportů.

To není příslib „failproof“ systému. Výsledky skutečných řízených školních
výpadků, restart celé VM, její síťová dostupnost a vydání HTTPS certifikátu
se ověřují na konkrétním aktuálním nasazení. Nedostupný disk, zničený volume
nebo MQTT zpráva nezachovaná brokerem se samotným opakováním REST exportu
neopraví.

## 22. Mapa kódu a souvislost se zadáním

| Soubor | Odpovědnost |
| --- | --- |
| `backend/__main__.py` | Parametry startu, konfigurace, Store, Runtime, Waitress, ukončení |
| `backend/config.py` | `.env`, datové typy konfigurace, soubory JSON, kontrola nastavení, limity zdrojů |
| `backend/validation.py` | Vstupní JSON, typy, přesnost čísel, UTC a fyzikální meze |
| `backend/store.py` | Schéma SQLite, transakce, příjem, duplicity, fronta Blue, statistiky a dotazy |
| `backend/integrations.py` | MQTT spojení/callbacky, ACK, reconnect, exportér, JWT, HTTP a retry |
| `backend/aimtec.py` | Pouze Blue, ověření existujících UUID a převod zprávy na zákaznické veličiny |
| `backend/migrate_customer.py` | Jednorázová oprava Blue fronty a počítadla při změně přiřazení/rozsahu |
| `backend/app.py` | Flask endpointy, statické soubory, filtry, CSV, health a HTTP hlavičky |
| `backend/demo.py` | Oddělená simulace a naplnění demo databáze |
| `backend/check_mqtt.py` | Dočasná diagnostika skutečného odběru MQTT |
| `backend/check_customer.py` | Přihlášení a volitelná kontrola jedné Blue teploty |
| `frontend/index.html` | HTML a tři záložky včetně atomového loga |
| `frontend/styles.css` | Vzhled a rozložení pro desktop/mobil |
| `frontend/app.js` | Načítání API, karty, limity, graf, tabulka, navigace a chyby spojení |
| `config/sensors.json` | Čtyři zdroje a samostatné meze Red/Green |
| `config/aimtec_sensors.json` | Tři původní UUID Blue |
| `start.sh` | Jednoduché lokální spuštění |
| `Dockerfile`, `compose.yaml` | Image, proces, porty, restart a trvalé svazky |
| `deploy/start-vm.sh` | Nasazení, sestavení, zastavení staré verze, migrace a spuštění |
| `deploy/package.sh` | Archiv s výslovně povoleným obsahem bez hesel/dat |
| `deploy/Caddyfile` | Doména a přesměrování HTTPS proxy na backend |
| `deploy/install-docker-debian.sh` | Instalace Dockeru a Compose na podporovaném Debianu |
| `deploy/observatory.service` | Alternativa systemd bez Dockeru |
| `tests/test_platform.py` | Backend, statistiky, MQTT, HTTP a migrace |
| `tests/test_aimtec.py` | Kontrakt, pouze Blue, fronta, chyby, JWT, alerty a 429 |
| `tests/test_customer_check.py` | Chování diagnostického zákaznického příkazu |
| `tests/browser_smoke.py` | Ovládání webu ve skutečném prohlížeči |

Bod **3.3 Webová vizualizace** je zajištěný kartami senzorů: identifikátor,
poslední platná hodnota a čas, aktuálnost, teplotní upozornění, průměr za 24 h,
počty platných měření a automatické obnovování. Historie a systémová stránka
jsou rozšíření.

Bod **3.2 Backend** pokrývá sběr všech týmů, validaci, trvalou historii,
obnovu spojení a zákaznický export v upřesněném rozsahu pouze Blue. Provoz a
restart je potřeba předvést na aktualizované přidělené VM.

Fyzická deska, MicroPython firmware, Wi-Fi a obnova publikování po restartu
zařízení spadají do bodu **3.1** a nejsou implementované v tomto webovém
repozitáři. Je třeba je předvést samostatně. Tým dále doplní skutečná jména a
odpovědnosti, předá adresy aplikace vyučujícím a projde skutečnými integračními
testy. Automatické testy kódu tyto části odevzdání nenahrazují.
