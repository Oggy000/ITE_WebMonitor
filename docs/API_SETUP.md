# Aimtec API – připojení týmu Blue

Backend přijímá MQTT všech týmů a ukládá všechny platné přítomné veličiny.
Povinný export podle bodu 3.2 zadání zahrnuje teploty Blue, Red a Green;
White je navíc testovací zdroj. Vlhkost a osvětlení Blue se exportují jako bonus.
Vlhkost a osvětlení ostatních zdrojů zůstávají v lokální historii.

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
| Red / teplota | existující ITE26 / red / temperature | `ad6540f5-1dab-4464-8d59-a7118631d240` |
| Green / teplota | předem připravený ITE26 / green / temperature | `be4142b5-e08b-4621-ba17-de85b7bc7080` |
| White / teplota | existující ITE26 / white / temperature | `3e0433c4-5182-46b5-b3af-61aeed63b480` |

Účet Blue může zapisovat jen do vlastních senzorů. Teploty dalších zdrojů mají
proto vlastní teplotní cíl v tomto účtu; jejich hodnoty se nepřepisují na Blue.
Green je připraven předem i pro případ, že dosud nic nepublikuje. Šest používaných
cílů znamená čtyři oddělené teploty a dvě bonusové veličiny Blue, nikoli šest
fyzických zařízení. PDF přesný počet ani UUID zákaznických senzorů nepředepisuje.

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
atomickou migraci přes `backend.migrate_customer --apply`. Uložená měření Blue
se vrátí do fronty pro původní tři zákaznické senzory, včetně historie. Časy a
hodnoty zůstávají původní, zdrojová databáze se nemaže. Opakované spuštění se
stejným přiřazením je bez dalšího přidávání. Počítadlo dokončených exportů se
při vrácení zpráv do fronty upraví, aby jednu zprávu nepočítalo dvakrát.

Na VM použijte celý startovací skript, ne pouze `docker compose restart`.
Existující `.env` na VM zachovejte. Při úplně novém nasazení jsou potřeba hesla
samostatně. Podrobný postup: [DEBIAN_VM.md](DEBIAN_VM.md).

## Kontroly a výpadky

Kontrola přihlášení bez změny senzorů a měření:

```bash
.venv/bin/python -m backend.check_customer
```

Příkaz `--send-one` je volitelné ověření jedné skutečné teploty z fronty se
zpětným čtením. Původní zprávu neodstraňuje a nepočítá ji jako kompletní export.
Spouštějte jej pouze při zastaveném kolektoru. Demo nic neexportuje.

Přijatá zpráva a fronta se ukládají atomicky. Z fronty se zpráva odstraní až po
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
