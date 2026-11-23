# Teploty · Tým Blue

Repozitář: https://github.com/Oggy000/ITE_WebMonitor

**Kompletní popis v jednom souboru: [Jak celý projekt funguje](docs/JAK_TO_FUNGUJE.md).**

Jednoduchá webová vizualizace pro KKY/ITE. **Lokálně stačí jeden příkaz.**
Python backend odebírá skutečná MQTT data a ukládá je do SQLite. Frontend nemá
build ani závislosti na Node.js. Pro lokální spuštění není potřeba Docker.

## Spuštění na tomto počítači

V terminálu v adresáři projektu:

```bash
./start.sh
```

Otevřete **http://localhost:8000**. Ukončení: **Ctrl+C**.
Skript při prvním spuštění připraví Python prostředí a potřebné knihovny.
Existující `.env` obsahuje konfiguraci dodaného brokeru; přihlašovací údaje se
neukládají do Gitu. Lokální MQTT client ID je jiné než na VM.

Pokud je port obsazený: `PORT=8001 ./start.sh` a otevřete `http://localhost:8001`.

Bez dostupného brokeru lze vyzkoušet rozhraní na simulovaných datech:

```bash
./start.sh --demo
```

Demo má viditelné označení, používá vlastní databázi a neodesílá nic do MQTT
ani k zákazníkovi. V běžném režimu se žádná ukázková data nepřidávají.

## Co najdete v aplikaci

- **Přehled:** každý senzor, poslední platná teplota a přesný čas měření, stav
  aktuální/neaktuální/čeká na data, teplotní upozornění, vlastní průměr za 24 h
  a počet platných měření za 24 h i celkem. Vlhkost a osvětlení, pokud je senzor posílá.
- **Historie:** graf a jednotlivá měření za 1 h, 6 h, 24 h nebo 7 dní, výběr
  senzoru, stránkování a CSV. Odkaz z karty senzoru otevře rovnou jeho historii.
- **Stav systému:** MQTT připojení, databáze, validace, exportní fronta a
  rozbalovací podrobnosti připojení a provozních událostí.

Zobrazení se obnovuje samo, standardně po **5 s**. Senzory publikují po **60 s**,
proto po spuštění počkejte na další zprávu. Historie se vytváří průběžným sběrem;
starší zprávy z brokeru se automaticky nedotáhnou. Uložená měření přetrvají restart.

## Nastavení a splnění zadání

V `.env` lze nastavit broker, přihlášení, limity a exportní API. Alarmový rozsah Blue
**17,5–26,5 °C** odpovídá zákaznickému API a offline limit **130 s** veřejné
specifikaci školního monitoru. Vstup odpovídá dodané technické specifikaci:
`ite26/blue`, `ite26/red`, `ite26/green`, `ite26/white`; `team_name`, UTC čas
se šesti místy mikrosekund a číselná `temperature`. Ostatní měřené položky jsou
volitelné. Chybné zprávy se odmítnou, duplicity se nezapočítávají.

Všechny požadavky **3.3 Webová vizualizace** jsou na kartě Přehled; historie
je oddělená. Backend obsahuje validaci, trvalé ukládání, obnovení MQTT spojení
po výpadku a trvalou frontu s opakováním zákaznického exportu.

**Automatické odesílání do Aimtec je v lokálním `.env` zapnuté.**
Do Aimtec se posílají **pouze měření vlastního senzoru Blue**: teplota a případná
vlhkost/osvětlení, do původních tří zákaznických senzorů. Red, Green a testovací
White se sbírají, ukládají a zobrazují pouze lokálně.
Přiřazení UUID je v `config/aimtec_sensors.json`; běžný export žádné senzory
nezakládá ani neupravuje. Simulovaná data se neposílají. Při překročení teplotních limitů odešle i zákaznický alert.
Při výpadku zůstávají zprávy ve frontě. Čerstvá měření mají přednost před
starší historií, která se postupně doposílá.
Při nasazení na VM přeneste také `.env` přes SSH; hesla na GitHubu nejsou.
Samotné stažení zdrojového kódu export na existující VM nezapne.
Nastavení, mapování senzorů a ověření: [docs/API_SETUP.md](docs/API_SETUP.md).
Hardware a MicroPython firmware nejsou součástí této webové aplikace.

Školní monitor hodnotí posledních 24 hodin s časovou rezervou; jeho procento
exportu není totožné s počítadlem úspěšných exportů v aplikaci.

## Testování

```bash
.venv/bin/python -m unittest discover -v
```

Pro test rozhraní ve skutečném Chrome:

```bash
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python tests/browser_smoke.py
```

Kontrola skutečných MQTT zpráv bez publikování a zákaznického exportu:

```bash
.venv/bin/python -m backend.check_mqtt --seconds 75
```

Kontrola zákaznického přihlášení bez odesílání měření:

```bash
.venv/bin/python -m backend.check_customer
```

## Soubory a další dokumentace

- `frontend/` – HTML, CSS a JavaScript se třemi záložkami.
- `backend/` – HTTP API, validace, SQLite, MQTT a exportní fronta.
- `data/observatory.sqlite3` – skutečná data; `data/demo.sqlite3` – samostatné demo.
- [Technický popis a konfigurace](docs/ARCHITEKTURA.md).
- [Kontrola požadavků původního PDF a opravy](docs/KONTROLA_ZADANI.md).
- [Podklady k odevzdání](docs/ODEVZDANI.md).
- [Nasazení na Debian VM a zapnutí HTTPS](docs/DEBIAN_VM.md).

Hesla, `.env`, databáze a virtuální prostředí nepatří do Gitu.
