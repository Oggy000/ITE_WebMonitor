# Aimtec API – připojení týmu Blue

Backend přijímá MQTT všech týmů a ukládá všechny platné přítomné veličiny.
**Podle upřesnění týmu z 23. 11. 2026 se do Aimtec posílá jen vlastní senzor
Blue**, včetně jeho případné vlhkosti a osvětlení. Red, Green a testovací White
zůstávají v lokální historii, statistikách a vizualizaci. Jejich teplotní a offline
upozornění jsou pouze na našem webu.

## Přesné přiřazení zákaznických senzorů

Zdroj pravdy je verzovaný soubor **`config/aimtec_sensors.json`**. Během
běžného exportu se registr zákazníka pouze čte: žádné POST/PATCH/DELETE na
senzory, žádné dohledávání podle podobného názvu, žádné automatické zakládání.
Staré UUID cache v SQLite nemohou přepsat toto přiřazení.

| MQTT zdroj / veličina | Cíl pod účtem Blue | UUID |
| --- | --- | --- |
| Blue / teplota | původní R2-T2 Teploměr | `820ed3e9-a3e1-4ba6-9004-14bfbc8d7eb5` |
| Blue / vlhkost | původní Yodova Rosnička | `f324252e-101c-4402-8b99-1bacdd967f85` |
| Blue / osvětlení | původní BB-8 Jasoměr | `244704b9-87ac-4dfc-a62d-9496a3d600eb` |
Používají se jen původní tři cíle Blue. Další senzory se nezakládají. Konfigurace
odmítá přiřazení jiného zdroje, do fronty vstupuje jen Blue a přímé volání
exportéru pro jiný tým selže před jakýmkoli HTTP požadavkem.

Před zápisem se ověří vlastník a typ všech cílů konkrétní zprávy. Chybějící nebo
nesprávné přiřazení ponechá zprávu ve frontě a zapíše srozumitelnou událost.
K opravě konfigurace tak nedochází vytvářením dalších senzorů.

## Adresy a konfigurace

Správný prefix URL je **`/enviserver`**:

```dotenv
API_FORMAT=aimtec
API_USERNAME=blue
API_PASSWORD=<heslo pouze v .env>
API_AUTH_URL=https://hvow92zgo5.execute-api.eu-central-1.amazonaws.com/enviserver/api/auth/login
API_SENSORS_URL=https://hvow92zgo5.execute-api.eu-central-1.amazonaws.com/enviserver/api/sensors
API_ALERTS_URL=https://hvow92zgo5.execute-api.eu-central-1.amazonaws.com/enviserver/api/alerts
API_URL=https://hvow92zgo5.execute-api.eu-central-1.amazonaws.com/enviserver/api/measurements
API_SENSOR_MAP_FILE=config/aimtec_sensors.json
API_MIN_INTERVAL=0.25
```

Přihlášení `POST /api/auth/login` s `username`, `password` vrací JWT a tým.
Token zůstává v paměti a po HTTP 401 se obnoví. API má ověřenou verzi 2.0.3.
OpenAPI: https://hvow92zgo5.execute-api.eu-central-1.amazonaws.com/v3/api-docs.
Hesla nejsou v GitHubu ani v distribučním archivu. Prázdné `API_URL` vypne export.

Příklad `POST /api/measurements`:

```json
{
  "sensorUUID": "820ed3e9-a3e1-4ba6-9004-14bfbc8d7eb5",
  "value": 24.25,
  "timestamp": "2026-11-23T08:00:00.123456Z",
  "status": "OK"
}
```

Čas z MQTT je UTC a zachová se všech šest míst mikrosekund. Chybějící volitelné
veličiny se nenahrazují nulou. Při překročení teplotních mezí konkrétního zdroje
se odešle také `POST /api/alerts` se stejným `sensorUUID`, `value`, `timestamp`.
Limity jsou v `config/sensors.json`, Blue a White používají výchozí `.env`:
Blue/White 17,5–26,5 °C, Red 18–27 °C, Green 19–25,5 °C.

## Oprava předchozího exportu

Předchozí verze vytvořila zvláštní cíle pro každou veličinu všech aktivních
zdrojů. Tyto senzory ani jejich měření se při aktualizaci automaticky nemažou.
Nová verze používá výše uvedené explicitní přiřazení. Nepoužívané cíle jsou
vypsané v [kontrole zadání](KONTROLA_ZADANI.md).

`deploy/start-vm.sh` sestaví nový image, zastaví kolektor a provede jednorázovou
atomickou migraci přes `backend.migrate_customer --apply`. Staré exportní úlohy Red, Green a White se vyřadí; jejich měření se nemažou.
Uložená měření Blue se vrátí do fronty pro původní tři zákaznické senzory, včetně historie. Časy a
hodnoty zůstávají původní, zdrojová databáze se nemaže. Opakované spuštění se
stejným přiřazením je bez dalšího přidávání. Počítadlo dokončených exportů začne znovu od nuly pro Blue, protože dřívější
celkový počet zahrnoval také ostatní týmy. Poté počítá pouze dokončené Blue zprávy.

Na VM použijte celý startovací skript, ne pouze `docker compose restart`.
Existující `.env` na VM zachovejte. Při přímém lokálním nebo systemd startu provede stejnou idempotentní kontrolu
Runtime před spuštěním vláken. Při úplně novém nasazení jsou potřeba hesla
samostatně. Podrobný postup: [DEBIAN_VM.md](DEBIAN_VM.md).

## Kontroly a výpadky

Kontrola přihlášení bez změny senzorů a měření:

```bash
.venv/bin/python -m backend.check_customer
```

Příkaz `--send-one` je volitelné ověření jedné skutečné teploty z fronty se
zpětným čtením. Původní zprávu neodstraňuje a nepočítá ji jako kompletní export.
Spouštějte jej pouze při zastaveném kolektoru. Demo nic neexportuje.

Platná Blue zpráva a její exportní úloha se ukládají atomicky; ostatní týmy se
pouze ukládají pro web. Z fronty se zpráva odstraní až po
úspěchu všech přiřazených veličin a případného alertu. Chyba vede k opakování
2–300 s. HTTP 429 pozastaví celou frontu podle `Retry-After` místo zkoušení
každé další zprávy; tato pauza přetrvá restart. Požadavky jsou standardně
oddělené nejméně 0,25 s. Čerstvá měření z posledních pěti minut mají přednost
před starší historií, takže velká fronta nezablokuje aktuální provoz.

Doručení je **alespoň jednou**. Po částečné chybě se některá veličina může
odeslat znovu se stejným UUID, časem a Idempotency-Key. OpenAPI výslovně
negarantuje podporu této hlavičky, proto nelze slíbit přesně jednou.

Při kontrolním GET `/api/measurements/{uuid}/at` je nutné ponechat v čase
přímo zapsané dvojtečky: ověřený server nedekóduje `%3A`. Nemění se tím čas.

## Školní monitor

http://147.228.124.47/#prehled hodnotí posledních 24 hodin, načítá Aimtec
periodicky a nejnovější zprávy započítává s časovou rezervou. Celkový počet
zákaznických záznamů není počet spárovaných teplot Blue. Zpětné doposílání
historie přirozeně zvyšuje vykazovanou latenci; nejde o posun časového pásma.

Chybějící adresy backendu/webu musí vyučující registrovat. Stav 0/8 bez výsledků
kampaně znamená neprovedené testy. Lokální testy nejsou potvrzením školní kampaně.
