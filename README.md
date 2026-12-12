# Teploty · Web monitor (tým Blue)

Jednoduchá IoT aplikace pro KKY/ITE: sbírá MQTT měření teploty (DS18B20) všech
týmů ze školního brokru, ukládá je do SQLite, zobrazuje je na webu a vlastní
měření týmu Blue exportuje do zákaznického REST API (Aimtec EnviServer).

Provoz na školní VM: **https://aether209.zcu.cz/**

```text
Senzory → MQTT broker → validace → SQLite → Flask → prohlížeč
                                     │
                                fronta Blue → Aimtec REST API
```

## Jak aplikace funguje

Celé řešení běží v jednom Python procesu (Flask + waitress + paho-mqtt):

1. **Sběr.** MQTT klient se přihlásí ke školnímu brokeru a odposlouchává témata
   `ite26/blue`, `ite26/red`, `ite26/green`, `ite26/white` (QoS 1, automatický
   reconnect po výpadku).
2. **Validace.** Každá zpráva se před uložením zkontroluje: platný JSON,
   `team_name` se shoduje s tématem, teplota je číslo s nejvýše dvěma
   desetinnými místy, volitelná vlhkost 0–100 % (jedno desetinné místo) a
   osvětlení (nezáporné celé číslo), čas v přesném formátu UTC. Neplatná
   zpráva se odmítne, zapíše se do událostí a sběr dál běží.
3. **Ukládání.** Platná měření jdou do SQLite (režim WAL). Duplicity potlačí
   UNIQUE omezení a `INSERT OR IGNORE`. U týmu Blue se ve stejné transakci
   založí i exportní úloha, takže se stane nemožné, aby byla zpráva potvrzena
   MQTT bez exportní úlohy.
4. **Export.** Samostatné vlákno bere Blue úlohy z trvalé fronty (*outbox*)
   a odesílá je zákaznickému API; teplota, vlhkost a osvětlení mají každá
   vlastní zákaznický senzor (UUID). Hodnota mimo zákaznické meze jde navíc
   na endpoint alertů. Při chybě se odeslání opakuje s rostoucí prodlevou
   (2 s až 300 s), HTTP 429 pozastaví celou frontu podle `Retry-After`.
   Fronta i data přežijí restart. Přihlášení používá JWT, které se při
   HTTP 401 jednou obnoví.
5. **Web.** Flask servíruje statickou stránku; JavaScript si každých 5 s
   vyzvedne `/api/dashboard` a `/api/history` a vykreslí karty senzorů a
   SVG grafy teplot za 24 hodin. Senzor bez měření staršího než 130 s se
   označí jako neaktuální, hodnota mimo teplotní limit dostane upozornění.

Zákazníkovi se posílá **pouze tým Blue** do tří existujících senzorů. Red,
Green a testovací White se pouze sbírají, ukládají a zobrazují na webu.

Webové teplotní limity: Blue/White 17,5–26,5 °C, Red 18–27 °C,
Green 19–25,5 °C.

## Struktura projektu

| Složka / soubor | Obsah |
| --- | --- |
| `backend/__main__.py` | Start: konfigurace, databáze, MQTT, web |
| `backend/config.py` | Načtení `.env` a JSON konfigurací |
| `backend/validation.py` | Kontrola jedné MQTT zprávy |
| `backend/store.py` | SQLite: ukládání, statistiky, exportní fronta |
| `backend/integrations.py` | MQTT příjem a exportní vlákno |
| `backend/aimtec.py` | Převod dat do formátu zákaznického API, alerty |
| `backend/app.py` | HTTP adresy pro prohlížeč |
| `frontend/` | `index.html`, `app.js`, `styles.css` – bez frameworku a buildu |
| `config/sensors.json` | Týmy a jejich teplotní limity pro web |
| `config/aimtec_sensors.json` | Zákaznická UUID senzorů Blue |
| `tests/` | unittest testy a prohlížečová kontrola |
| `deploy/` | Skripty pro VM (Docker, Caddy, systemd) |
| `Dockerfile`, `compose.yaml` | Kontejnerová aplikace + Caddy (HTTPS) |
| `start.sh` | Lokální spuštění |

## Spuštění

```bash
./start.sh --demo    # simulovaná data, vlastní databáze, nic neodesílá ven
./start.sh           # skutečný sběr podle .env
```

Otevřete **http://localhost:8000**, ukončení Ctrl+C. Skript sám vytvoří
Python venv a nainstaluje závislosti. Jiný port: `PORT=8001 ./start.sh`.
Senzory publikují po 60 s, proto nová data nemusí přijít hned.

## Konfigurace

Vše je v `.env` (v repozitáři je jen `.env.example` se vzorovými hodnotami).
`start.sh` soubor `.env` při prvním spuštění automaticky vytvoří. Proměnné
prostředí mají před `.env` přednost. Hlavní položky:

| Proměnná | Význam |
| --- | --- |
| `HOST`, `PORT` | Web na `127.0.0.1:8000` |
| `DATABASE` | Cesta k SQLite, výchozí `data/observatory.sqlite3` |
| `MQTT_HOST`, `MQTT_PORT` | Školní broker, port 1883 |
| `MQTT_USERNAME`, `MQTT_PASSWORD` | Přihlášení k brokeru |
| `MQTT_CLIENT_ID` | Jedinečné ID instalace |
| `MQTT_TOPICS` | `ite26/blue,ite26/green,ite26/red,ite26/white` |
| `OFFLINE_SECONDS`, `REFRESH_SECONDS` | 130 s / 5 s |
| `SENSORS_FILE` | `config/sensors.json` |
| `API_URL` | POST měření Aimtec; **prázdná hodnota export vypne** |
| `API_AUTH_URL`, `API_USERNAME`, `API_PASSWORD` | Přihlášení pro JWT |
| `API_SENSORS_URL`, `API_ALERTS_URL` | Registr senzorů a alerty |
| `API_SENSOR_MAP_FILE` | `config/aimtec_sensors.json` |
| `INGEST_TOKEN` | Volitelný autorizovaný HTTP příjem; prázdný = vypnuto |

## Testy

```bash
.venv/bin/python -m unittest discover -v
```

Kontrola ve skutečném Chrome (vyžaduje vývojové závislosti):

```bash
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python tests/browser_smoke.py
```

Testy používají dočasné databáze a simulované zákaznické API, nic neodesílají.

## Nasazení na VM

```bash
bash deploy/package.sh        # na svém počítači – vytvoří archiv
scp .deploy/observatory.tar.gz ondra@aether209.zcu.cz:~/observatory/
# na VM:
tar -xzf observatory.tar.gz && bash deploy/start-vm.sh
```

Caddy obsluhuje porty 80/443, přesměruje HTTP na HTTPS a předává požadavky
do aplikace v Docker síti. Databáze je v pojmenovaném Docker volume,
`restart: unless-stopped` obnoví službu po restartu VM. Bez Dockeru lze
použít `deploy/observatory.service` (systemd). Adresy pro školní monitor:
web `https://aether209.zcu.cz/`, health `https://aether209.zcu.cz/health`
(vrací HTTP 200 a JSON `{"status":"ok"}`).

## HTTP API

| Adresa | Obsah |
| --- | --- |
| `GET /` | Webová stránka |
| `GET /api/dashboard` | Senzory, statistiky za 24 h, limity, stav systému |
| `GET /api/history?hours=24&sensor=blue` | Body grafu (průměr/min/max za 4 minuty) |
| `GET /api/measurements?hours=24` | Jednotlivá měření |
| `GET /api/export.csv?hours=24` | CSV export měření |
| `GET /health` | `{"status":"ok"}` po kontrole databáze |
| `POST /api/ingest` | Testovací vstup, `Authorization: Bearer <INGEST_TOKEN>` |

## Poznámky

- Hardware (ESP + DS18B20) a MicroPython firmware nejsou součástí tohoto
  repozitáře; desku předvádí tým samostatně.
- Hesla, `.env`, databáze a virtuální prostředí do Gitu nepatří
  (viz `.gitignore`).
