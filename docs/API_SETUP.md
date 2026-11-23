# Aimtec API – připojení týmu Blue

Přihlášení účtem **blue** bylo ověřeno 23. 11. 2026. API odpovídá verzí
**2.0.3**. Heslo je pouze v ignorovaném lokálním `.env`; JWT se drží jen v paměti.
Dne 23. 11. 2026 bylo ověřeno odeslání jedné skutečné teploty se zpětným
načtením včetně mikrosekund. Následně bylo schváleno a v lokálním `.env`
zapnuto automatické odesílání všech platných čekajících a nových MQTT zpráv,
včetně přítomné vlhkosti a osvětlení. Na skutečném serveru bylo kontrolním
čtením ověřeno uložení všech tří veličin od Blue, Red i White a vyprázdnění
lokální exportní fronty. Ověřen byl také zákaznický alert skutečného měření
Red 31,75 °C v čase 2026-11-23T08:57:13.501150Z. Demo zůstává oddělené a neexportuje se.

## Správné adresy a kontrakt

V dříve opsané adrese byl překlep `/envisever`. Správně je **`/enviserver`**:

- Kořen: `https://hvow92zgo5.execute-api.eu-central-1.amazonaws.com/enviserver`
- Dokumentace: `https://hvow92zgo5.execute-api.eu-central-1.amazonaws.com/enviserver/swagger-ui/index.html`
- OpenAPI: `https://hvow92zgo5.execute-api.eu-central-1.amazonaws.com/v3/api-docs`
- Přihlášení: `POST /api/auth/login` s JSON `username`, `password`.
- Odpověď obsahuje `token` a `team.teamUUID`; JWT platí 24 hodin.
- Další požadavky používají `Authorization: Bearer <token>`.
- Registr senzorů: `GET/POST /api/sensors`.
- Měření: `POST /api/measurements`.
- Teplotní alert: `POST /api/alerts`, pole `sensorUUID`, `value`, `timestamp`.

Tělo jednoho zákaznického měření je **jiné než MQTT zpráva**:

```json
{
  "sensorUUID": "<UUID zákaznického senzoru>",
  "value": 24.25,
  "timestamp": "2026-11-23T08:00:00.123456Z",
  "status": "OK"
}
```

Každá teplota, vlhkost a hodnota osvětlení se exportuje zvlášť. Vstupní volitelné
položky, které chybí, se neposílají. UTC čas zachovává mikrosekundy.

## Oddělení zdrojů

Účet Blue má přístup jen k vlastním zákaznickým senzorům. `AimtecAdapter` proto
používá samostatné senzory pod účtem Blue pro každý MQTT zdroj a veličinu:

- `ITE26 / blue / temperature`
- `ITE26 / red / temperature`
- `ITE26 / green / temperature`
- `ITE26 / white / temperature`

Vlhkost a osvětlení mají stejný princip a vzniknou pouze při prvním skutečném
měření dané veličiny. Zdrojová MQTT data týmů se tak v zákaznických grafech
neslévají. Připravené vzorové senzory zákazníka se nemění ani nemažou.

Při prvním exportu se existující senzor vyhledá podle názvu, typu a vlastníka;
chybějící se vytvoří. Jeho UUID se uloží do SQLite. Po restartu se použije znovu;
po obnově databáze lze UUID opět dohledat na serveru. Při prvním použití po
startu se ověří registr a synchronizují limity pouze našich pojmenovaných
senzorů. Původní vzorové senzory se neupravují. Prefix názvů nastavuje
`API_SENSOR_PREFIX` – neměňte jej bez důvodu, jinak vznikne nová sada senzorů.

## Nastavení

Lokální `.env` obsahuje ověřené přihlašovací údaje a **aktivní `API_URL`**.
Běžné `./start.sh` proto automaticky odesílá skutečná měření. Výchozí
`.env.example` hesla neobsahuje a nechává export vypnutý, dokud se nenastaví.
Při nasazení je nutné bezpečně přenést skutečný `.env`; GitHub jej neobsahuje.

```dotenv
API_FORMAT=aimtec
API_USERNAME=blue
API_PASSWORD=<heslo pouze v lokálním .env>
API_AUTH_URL=https://hvow92zgo5.execute-api.eu-central-1.amazonaws.com/enviserver/api/auth/login
API_SENSORS_URL=https://hvow92zgo5.execute-api.eu-central-1.amazonaws.com/enviserver/api/sensors
API_ALERTS_URL=https://hvow92zgo5.execute-api.eu-central-1.amazonaws.com/enviserver/api/alerts
API_SENSOR_PREFIX=ITE26
API_URL=https://hvow92zgo5.execute-api.eu-central-1.amazonaws.com/enviserver/api/measurements
```

Kontrola přihlášení a dostupnosti, **bez vytváření senzorů a odesílání měření**:

```bash
.venv/bin/python -m backend.check_customer
```

Provozní export je již schválený a lokálně nakonfigurovaný. Při zastavené
aplikaci lze samostatně ověřit jednu skutečnou teplotu:

```bash
.venv/bin/python -m backend.check_customer --send-one
```

Tento příkaz odešle pouze jednu teplotu z první MQTT zprávy ve frontě
a kontrolním GET ověří hodnotu i přesný čas. Vlhkost ani osvětlení neposílá.
Původní MQTT zprávu neodstraňuje z fronty a nezapočítává ji jako kompletně
exportovanou: další veličiny mohou stále čekat. Výsledek se uloží lokálně
do metadat a provozních událostí. Opakované spuštění může ověřovat stejnou
teplotu. Příkaz nevytváří smyšlená měření.

Automatický export zůstane vypnutý, pokud měřicí URL předáte jen dočasně
pro tento jeden příkaz a soubor `.env` ponecháte s prázdným `API_URL`.
Trvalé nastavení `API_URL` v `.env` a následné `./start.sh` naopak zapne
odesílání všech čekajících zpráv a nových MQTT dat.
**Aktivace se vztahuje i na již čekající historická měření.** Neměňte souběžně
jednu frontu ručním testem a běžícím exportním vláknem.

## Výpadky a záruky

Při HTTP 401 se aplikace znovu přihlásí a zopakuje požadavek. Při jiném selhání
zůstává původní MQTT měření v trvalé frontě s prodlevou dalších pokusů 2–300 s.
Pokud měření obsahuje více veličin, z fronty se odstraní až po úspěchu všech.
Teplota mimo 17,5–26,5 °C vyžaduje navíc úspěšné odeslání alertu se stejným
UUID, časem a hodnotou. Chyba alertu ponechá původní zprávu ve frontě.
Čerstvá měření z posledních 5 minut mají přednost před staršími záznamy, aby
velká historická fronta nezdržovala aktuální provoz; historie se doposílá dále.
Počet úspěšných exportů na webu počítá původní MQTT měření, nikoli počet
jednotlivých zákaznických HTTP záznamů.

Po částečném selhání se mohou úspěšné veličiny poslat znovu se stejným UUID,
časem a `Idempotency-Key`. Jde o doručování **alespoň jednou**, nikoli záruku
přesně jednou; OpenAPI výslovně negarantuje podporu této hlavičky. Opakování se
nesmí zaměňovat za úspěšný export, dokud neprojdou všechny veličiny.

Testy v `tests/test_aimtec.py` ověřují skutečný kontrakt, oddělení týmových
zdrojů, obnovu JWT, perzistenci UUID a zachování fronty po částečném selhání.
Používají lokální mock a neposílají data na zákaznický server.

## Zjištění z reálného ověření

Endpoint `/api/measurements/{sensorUUID}/at` na ověřené verzi serveru
neudělá URL dekódování časové známky: dvojtečky zakódované jako `%3A` vedou
k HTTP 400. Kontrolní příkaz proto používá v UTC časové známce legální
přímo zapsané dvojtečky. Nejde o změnu měřeného času; hodnota i všech šest
desetinných míst mikrosekund byly při zpětném čtení ověřeny.

## Školní hodnoticí monitor

Veřejný monitor je http://147.228.124.47/#prehled, specifikace `/api/spec`.
Vyhodnocuje posledních 24 hodin s přibližně desetiminutovou rezervou a vlastním
intervalem načítání Aimtec. Po krátkém lokálním exportu tedy nízké procento
neznamená chybnou hodnotu. Při kontrole šesti Blue měření byly hodnoty a časy
přesné; původní varování zmizelo po započtení odpovídajících záznamů.
Monitor agreguje teplotní senzory účtu včetně dalších MQTT zdrojů, které se
nesmějí přepisovat na Blue. Úspěch potvrzuje spárování konkrétních Blue zpráv,
nikoli pouhá existence libovolného měření v zákaznickém účtu.

Stav 0/8 neznamenal osm neúspěšných zkoušek: kontrolní kampaně ještě nebyly
spuštěny. Skutečné testy výpadků musí proběhnout na aktualizované VM.
