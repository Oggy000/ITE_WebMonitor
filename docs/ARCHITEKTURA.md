# Observatory · tým Blue

Funkční webová vizualizace k **KKY/ITE 2026/2027**: český frontend, Python backend,
MQTT odběr všech týmů, SQLite databáze a připravený zákaznický export.

## Rychlé spuštění

Python **3.12+**. Frontend nevyžaduje Node.js ani sestavování.

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
# Jen pokud ještě nemáte .env: cp .env.example .env
.venv/bin/python -m backend --demo
```

Otevřete **http://localhost:8000**. Demo vytvoří 24 hodin simulovaných měření a
automaticky přidává další. Používá samostatný soubor `data/demo.sqlite3`, nikdy
nepublikuje do MQTT a neodesílá data zákazníkovi.

### Skutečná data

**Debian VM `aether209.zcu.cz`: [přesný postup přenosu a spuštění](DEBIAN_VM.md).**
MQTT sběr a vizualizace fungují i bez nastavení zákaznického REST API.

V lokálním `.env` je připraven broker ze zadání a přihlašovací údaje dodané v konverzaci.
Soubor je ignorován Gitem i Docker buildem. V distribuované `.env.example` hesla nejsou.

```bash
.venv/bin/python -m backend
```

Pro kontrolu skutečných zpráv bez publikování a exportů:

```bash
.venv/bin/python -m backend.check_mqtt --seconds 75
```

Nespouštějte demo a živý režim současně na stejném portu. Pro souběh použijte
například `PORT=8001 .venv/bin/python -m backend --demo`.
Při více instalacích nastavte každé **odlišné `MQTT_CLIENT_ID`**, jinak se vzájemně odpojí.

## Co je hotové

| Požadavek vizualizace (3.3) | Implementace |
| --- | --- |
| Identifikátor, poslední platná teplota a čas | Karty všech senzorů; přesný čas v nápovědě a tabulce |
| Aktuální vs. neaktuální senzor | Online / Offline / Čeká na data, podle času měření |
| Překročení teplotního rozsahu | Zvýraznění karty, upozornění, označení hodnot v historii |
| Průměr každého senzoru za 24 hodin a počet platných měření | Každá karta; klouzavé okno podle UTC času měření |
| Automatické obnovování | Výchozí interval 5 s; při nedostupnosti serveru viditelné upozornění |

Navíc: grafy 1 h / 6 h / 24 h / 7 dní, přepínání sérií, stránkovaná historie,
filtr senzorů, CSV export, stav MQTT a exportní fronty, log posledních 500 provozních
událostí (na webu posledních 30), potlačení duplicit a trvalá exportní fronta.
Vlhkost a osvětlení jsou volitelné a zobrazují se v historii, pokud je senzor posílá.

Backend se po ztrátě MQTT spojení automaticky připojuje. Neplatná zpráva nezpůsobí
pád ani export. Platné měření Blue a jeho záznam do exportní fronty se zapisují
v **jedné databázové transakci**. Ostatní týmy se uchovávají pouze lokálně. Po restartu zůstávají statistiky i fronta dostupné.

## Architektura

```text
ite26/blue, green, red, white
            │ MQTT / QoS 1 (odběr)
            ▼
      paho-mqtt vlákno
            │ validace
            ▼
     SQLite (WAL) ──────────► exportní vlákno ──► zákaznické REST API
            │                   trvalá fronta,
            │                   JWT, opakování
            ▼
     Flask + Waitress ───────► HTML / CSS / JavaScript
            REST                  aktualizace po 5 s
```

Jedna aplikace/služba obsluhuje frontend, API i background vlákna. **Spouštějte
jeden proces**; více WSGI procesů by spustilo více MQTT odběrů a exportérů.
Waitress obsluhuje HTTP ve více vláknech. Každá databázová operace má vlastní
spojení a transakci; WAL umožňuje souběžné čtení a zápis.

### Formát MQTT

Publikovaná specifikace: broker `147.228.124.47:1883`, témata `ite26/<team_name>`,
perioda **60 s**, týmy `blue`, `green`, `red`, `white`. Jsme tým **Blue**.

Platná zpráva je standardní **JSON** (dvojité uvozovky):

```json
{
  "team_name": "blue",
  "timestamp": "2026-11-16T09:26:05.336974",
  "temperature": 25.72,
  "humidity": 64.5,
  "illumination": 1043
}
```

`humidity` a `illumination` mohou zcela chybět. `null` je pro přítomné měřené položky
neplatný typ. Čas je **UTC bez suffixu**, přesně šest míst mikrosekund podle
`%Y-%m-%dT%H:%M:%S.%f`. Není interpretován jako lokální čas serveru.
Web zobrazuje čas v **Europe/Prague**, API a CSV čas v UTC.

Validace zahrnuje známý tým, shodu týmu s MQTT tématem, číselnou konečnou teplotu
s nejvýše dvěma desetinnými místy, vlhkost 0–100 % s nejvýše jedním desetinným
místem a nezáporné celé osvětlení. Číselné řetězce a booleany jsou odmítnuty.
Zprávy nad 16 KiB a neplatný JSON jsou odmítnuty. Budoucí čas má nastavitelnou
toleranci 30 s. Starší validní zprávy jsou uloženy, ale neomladí senzor ani
nepřepíší novější měření. Budoucí zpráva v toleranci se ve statistikách projeví,
až její čas nastane. Výchozí fyzikální rozsah DS18B20 je −55 až 125 °C.

**Pravidla:** Blue a White **17,5–26,5 °C**, Red **18–27 °C**, Green
**19–25,5 °C** podle ověřených nastavení zákazníka a školního monitoru,
offline při stáří měření **větším než 130 s** podle veřejného školního monitoru. Teplota mimo alarmové limity, ale uvnitř fyzikálního
rozsahu, je platné měření; pro Blue se exportuje, ostatní zdroje se uchovají lokálně. Hodnoty přesně na limitech alarm
nespouštějí. Počty za 24 h nezahrnují odmítnuté ani duplicitní zprávy.

Duplicitní kombinace `(sensor_id, measured_at, temperature)` se ukládá jednou.
Rozdílná teplota ve stejný čas se uchová; při shodném čase je poslední vložená
hodnota zobrazena jako poslední měření. Doplnění pouze vlhkosti/osvětlení do již
existujícího měření se považuje za duplicitu.

### Zákaznické API – Aimtec EnviServer v2

Přihlášení účtem Blue a odeslání jedné skutečné teploty se zpětným načtením jsou ověřené; automatický export platných zpráv Blue je připravený v lokálním `.env`. Správný prefix URL je `/enviserver`.
`API_FORMAT=aimtec` používá kontrakt `sensorUUID`, `value`, UTC `timestamp`
a `status`. Podle upřesnění týmu se exportují pouze měření Blue do původních
tří zákaznických senzorů. Přesné UUID jsou v `config/aimtec_sensors.json`.
Export nikdy nevytváří ani neupravuje senzory a odmítne jiný zdroj než Blue.
Všechna data ostatních týmů zůstávají v lokální databázi a na webu.

JWT se obnovuje po HTTP 401. Export používá trvalou frontu a opakování,
neblokuje MQTT sběr a odstraňuje původní měření až po odeslání všech přiřazených veličin a případného
teplotního alertu. Čerstvá měření (posledních 5 minut) mají přednost před starší
frontou, která se průběžně doposílá.
Požadavky jsou omezené na nejvýše čtyři za sekundu; HTTP 429 pozastaví
celou frontu s trvalou prodlevou. Při přechodu z původních duplicitních cílů
startovací skript jednorázově vrátí historii Blue do fronty pro správné UUID.
Doručení je alespoň jednou; skutečná podpora idempotence závisí na zákazníkovi.

**Skutečný lokální `.env` má nastavené `API_URL` a automatický export je zapnutý.**
Na VM je třeba přenést konfiguraci odděleně od zdrojového kódu. `.env.example`
je bezpečná šablona bez hesel s prázdným `API_URL`.
Přesný postup a omezení: **[API_SETUP.md](API_SETUP.md)**.
Režim `API_FORMAT=generic` zachovává původní přemapovatelný JSON adaptér.

## Konfigurace

Zkopírujte `.env.example` na `.env`, pokud lokální `.env` ještě neexistuje.
Proměnné prostředí mají před `.env` přednost. Relativní cesty se vyhodnocují
v kořeni projektu, odkud se aplikace spouští. `.env` nepatří do repozitáře.

| Proměnná | Význam / výchozí hodnota |
| --- | --- |
| `HOST`, `PORT` | `127.0.0.1`, `8000` |
| `DATABASE` | `data/observatory.sqlite3` |
| `DEMO_MODE`, `DEMO_DATABASE` | `false`, `data/demo.sqlite3`; také přepínač `--demo` |
| `MQTT_HOST`, `MQTT_PORT` | Broker, port 1883 |
| `MQTT_USERNAME`, `MQTT_PASSWORD` | Pouze serverové přihlašovací údaje |
| `MQTT_CLIENT_ID` | Unikátní stabilní ID pro persistentní session |
| `MQTT_TOPICS` | Seznam témat oddělených čárkou |
| `MQTT_TLS`, `MQTT_CA` | TLS a volitelný CA soubor; dodaný broker používá TCP 1883 |
| `OFFLINE_SECONDS` | `130`, školní specifikace |
| `TEMPERATURE_MIN`, `TEMPERATURE_MAX` | `17.5`, `26.5`, limity Blue |
| `PHYSICAL_MIN`, `PHYSICAL_MAX` | `-55`, `125` |
| `FUTURE_TOLERANCE`, `REFRESH_SECONDS` | `30`, `5` sekund |
| `SENSORS_FILE` | `config/sensors.json`: identifikátory, týmy, názvy a popisy |
| `FIELD_SENSOR`, `FIELD_VALUE`, `FIELD_TIMESTAMP` | `team_name`, `temperature`, `timestamp` |
| `TIMESTAMP_FORMAT` | `utc_naive`; také `iso` s pásmem, `unix`, `unix_ms` |
| `API_FORMAT`, `API_SENSORS_URL`, `API_SENSOR_MAP_FILE` | Reálný Aimtec adaptér nebo generic; registr a explicitní přiřazení UUID |
| `API_MIN_INTERVAL` | `0.25` s mezi HTTP požadavky |
| `API_ALERTS_URL` | Aimtec POST endpoint pro teplotní alerty; odvozený z API_URL, není-li vyplněn |
| `API_URL`, `API_TOKEN` | Měřicí POST endpoint a volitelný pevný JWT |
| `API_AUTH_URL`, `API_USERNAME`, `API_PASSWORD` | Automatické JSON přihlášení |
| `API_AUTH_USER_FIELD`, `API_AUTH_PASSWORD_FIELD`, `API_AUTH_TOKEN_FIELD` | Klíče přihlašovacího požadavku a odpovědi |
| `EXPORT_FIELD_SENSOR`, `EXPORT_FIELD_VALUE`, `EXPORT_FIELD_TIMESTAMP` | Přemapování exportních polí |
| `EXPORT_TIMESTAMP_FORMAT` | `utc_naive`, `iso`, `unix`, `unix_ms` |
| `INGEST_TOKEN` | Volitelný Bearer token pro testovací HTTP vstup; prázdné = endpoint vypnutý |

## HTTP API

| Metoda a cesta | Výsledek |
| --- | --- |
| `GET /api/dashboard` | Senzory, 24h statistiky, limity, systém, fronta, události |
| `GET /api/history?hours=24&sensor=blue` | Agregované body s průměrem, minimem, maximem a počtem |
| `GET /api/measurements?hours=24&sensor=blue&limit=20&offset=0` | Stránkovaná platná měření |
| `GET /api/export.csv?hours=24&sensor=blue` | Stream CSV, bez omezení na jednu stránku |
| `GET /health`, `GET /api/health` | Stejná kontrola dostupnosti webu a databáze; MQTT stav je samostatná položka |
| `POST /api/ingest` | Volitelný autorizovaný testovací příjem stejného JSON jako v MQTT |

`hours` může být 1, 6, 24 nebo 168. `sensor` je volitelný. `limit` je 1–100.
Graf zobrazuje přibližně maximálně 360 agregovaných bodů na senzor, zatímco
statistiky vycházejí ze všech platných měření. Čáry grafu se při delších výpadcích
přeruší. Agregace nemění uložená data. Úvodní souhrnný průměr je vážen počtem
měření; samostatné karty obsahují požadované průměry jednotlivých senzorů.

## Nasazení na VM

### Docker Compose (doporučeno)

```bash
# Doplňte .env na serveru včetně hesel.
docker compose up -d --build
docker compose logs -f
```

Port 8000 je standardně dostupný jen na localhostu VM; pro veřejný přístup
pro HTTPS použijte `bash deploy/start-vm.sh --https`: zapne volitelnou službu
Caddy s doménou `aether209.zcu.cz`, porty 80/443 a trvalým úložištěm certifikátů.
Postup včetně podmínek vystavení certifikátu je v [DEBIAN_VM.md](DEBIAN_VM.md).
Pro přímé zpřístupnění na přiděleném síťovém rozhraní lze nastavit
`BIND_ADDRESS=0.0.0.0` v `.env` podle podmínek VM.
Kontejner běží jako neprivilegovaný uživatel a automaticky se restartuje.
Databáze je v persistentním Docker volume `observatory-data`.
**Nepoužívejte `docker compose down -v`, chcete-li data zachovat.**

### systemd bez Dockeru

1. Umístěte projekt do `/opt/observatory`, vytvořte účet `observatory` a virtuální
   prostředí `.venv`, nainstalujte `requirements.txt`.
2. Vytvořte `/opt/observatory/data` se zápisem pro uživatele `observatory`.
   Nastavte `.env`, oprávnění např. `640`, vlastník `root:observatory`.
3. Zkopírujte `deploy/observatory.service` do `/etc/systemd/system/`.
4. Aktivujte službu:

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now observatory
sudo journalctl -u observatory -f
```

Na VM běží starší verze; přenos a spuštění aktuální verze provádí tým podle
[DEBIAN_VM.md](DEBIAN_VM.md). Backend je připraven na automatický start přes Compose/systemd.
Automatický zákaznický export vyžaduje aktuální skutečný `.env` s API_URL a přihlašovacími údaji; samotné zdrojové kódy jej na VM nezapnou.

### Zálohování

Pro běžný lokální provoz lze po zastavení služby zkopírovat celý adresář `data/`.
Pro zálohu za běhu používejte SQLite backup API (nekopírujte samostatný DB soubor
bez WAL):

```bash
.venv/bin/python -c "import sqlite3; s=sqlite3.connect('data/observatory.sqlite3'); d=sqlite3.connect('backup.sqlite3'); s.backup(d); d.close(); s.close()"
```

Historie měření se automaticky nemaže. Exportní fronta se čistí po úspěšném
odeslání. Na dlouhodobě běžící VM sledujte volné místo a velikost databáze.

## Testy

```bash
.venv/bin/python -m unittest discover -v
node --check frontend/app.js  # volitelná kontrola syntaxe, Node není potřeba k běhu
```

33 backend testů ověřuje všechny týmy, volitelné položky, chybné typy/JSON,
mikrosekundový UTC formát, limity, zastaralá měření, 24h okno, duplicity,
restart/persistenci, filtry/CSV/autorizaci, MQTT odběry/obnovu připojení,
potvrzení zprávy až po zápisu a chyby exportu včetně obnovy JWT.

Skutečný prohlížeč (použije nainstalovaný Google Chrome):

```bash
.venv/bin/pip install -r requirements-dev.txt
CHROME_PATH=/usr/bin/google-chrome .venv/bin/python tests/browser_smoke.py
```

Browser test vytváří vlastní dočasnou databázi a lokální WSGI server. Ověřuje
online/offline/čekající senzory, alerty, navigaci, graf, filtry, stránkování, stažení
CSV, mobilní layout, automatickou aktualizaci a obnovu po chybě HTTP spojení.
Screenshoty ukládá do ignorovaného adresáře `test-results/`.
Neodesílá nic na společný broker ani zákaznické API.

Při vývoji bylo ověřeno skutečné read-only připojení ke společnému brokeru a
přijetí platného měření týmu White. Zákaznický export je zatím testován mockem,
nikoli skutečnými výpadky API; na skutečném API bylo zpětným čtením ověřeno
přihlášení, přesné uložení veličin do původních Blue senzorů a alert skutečné
nadlimitní teploty. Docker image byl sestaven a otestován v izolovaném demo
režimu včetně neprivilegovaného účtu a zachování databáze při restartu kontejneru.

## Orientace v kódu a podklady k odevzdání

- `backend/config.py`: konfigurace, environment, seznam senzorů.
- `backend/validation.py`: validace zpráv a časových známek.
- `backend/store.py`: schéma SQLite, příjem, statistiky, historie, události.
- `backend/integrations.py`: MQTT připojení, potvrzování po commitu, exportní fronta, JWT.
- `backend/aimtec.py`: skutečný zákaznický kontrakt a mapování zdrojů na vlastní senzory.
- `backend/check_customer.py`: kontrola přihlášení a případně jednoho skutečného exportu.
- `backend/app.py`: HTTP endpointy a statický frontend.
- `backend/__main__.py`: spuštění a ukončení celé služby.
- `backend/demo.py`: izolovaná simulace.
- `frontend/`: české uživatelské rozhraní bez frameworku a externích CDN.
- `tests/`: backend a browser integrační kontroly.

Fyzický MicroPython senzor není součástí této implementace webu. Je třeba jej
zapojit/předvést samostatně pro splnění hardwarové části projektu.
Rozdělení odpovědností mezi dva členy týmu doplňte do
**[docs/ODEVZDANI.md](ODEVZDANI.md)** a před obhajobou si projděte příslušné moduly.
Písmo Inter je distribuováno s licencí v `frontend/fonts/LICENSE.txt`.
