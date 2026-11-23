# Kontrola proti KKY_ITE_zadani_SP_2026.pdf

Kontrola provedena 23. 11. 2026 podle celého šestistránkového PDF a veřejné
technické specifikace http://147.228.124.47/api/spec. PDF odkazuje na další
specifikaci rozhraní; přesný počet ani UUID zákaznických senzorů samo neurčuje.
OpenAPI zákazníka určuje formát a oprávnění, registr poskytuje existující UUID.

## 3.2 Backend — strana 2 PDF

| Požadavek | Řešení | Ověření |
| --- | --- | --- |
| MQTT všech tří týmů | Blue, Red, Green; navíc testovací White | Test subscription a oddělených zdrojů |
| Identifikátor, hodnota, timestamp | `backend/validation.py`, UTC se šesti místy mikrosekund | Formát, typy a časové hranice |
| Odmítnutí chybných zpráv bez pádu | Validace před zápisem, počítadlo chyb, události | Neplatné JSON/typy/rozsahy a následná platná zpráva |
| Trvalá data pro statistiky | SQLite WAL, samostatné transakce | Opětovné otevření databáze |
| Platná měření do REST API | Explicitní UUID pro teploty všech zdrojů; bonusové veličiny Blue | Kontrakt, vlastník, typ a oddělení zdrojů; reálné Blue zpětně načtené |
| Obnova po MQTT/API výpadku | Reconnect, ACK po commitu, outbox, opakování, JWT refresh, HTTP 429 pauza | Mock výpadků, restart fronty, rate limit |
| VM a automatický restart | Docker Compose `restart: unless-stopped`, persistentní volume | Nová verze vyžaduje aktualizaci VM; řízený restart VM musí předvést tým |

## 3.3 Webová vizualizace — strany 2–3 PDF

| Požadavek | Kde je vidět | Ověření |
| --- | --- | --- |
| ID každého senzoru, poslední platná teplota a čas | Přehled, každá karta | Backend statistiky a skutečný Chrome |
| Aktuální a neaktuální senzor | Stav Aktuální / Neaktuální / Čeká na data | Hranice 130 s; starší došlá zpráva neomladí senzor |
| Upozornění mimo stanovený rozsah | Karta, souhrn upozornění, historie | Hraniční hodnoty a samostatné limity zdrojů |
| Průměr za posledních 24 h a počet platných měření | Každá karta: průměr, počet za 24 h, počet celkem | Klouzavé UTC okno, duplicity, rozdíl mezi historií a celkovým počtem |
| Automatické obnovování | Každých 5 s, viditelné selhání a obnova spojení | Prohlížeč: nové měření, HTTP výpadek, zotavení |

Historie, grafy, CSV, systémové události, vlhkost a osvětlení jsou nadstavby.
Atomové logo zůstalo zachované. Školní hodnoticí monitor se nereplikuje: jeho
výsledky spravují vyučující podle bodu 4 PDF.

## Opravy při této kontrole

- Export nepoužívá duplicitní zákaznické cíle Blue; používá původní R2-T2,
  Yodovu Rosničku a BB-8. Povinné teploty ostatních zdrojů mají oddělené cíle.
- Běžný export nikdy nevytváří, neupravuje ani nemaže zákaznické senzory.
  Cíle jsou předem uvedené v `config/aimtec_sensors.json`; chybná konfigurace
  ponechá měření ve frontě. Staré cache toto přiřazení nepřepíšou.
- Teplotní limity odpovídají jednotlivým zdrojům: Blue a White 17,5–26,5 °C,
  Red 18–27 °C, Green 19–25,5 °C. Offline limit je 130 s.
- Nadlimitní platná teplota vytvoří měření a alert. Při chybě alertu není zpráva
  označena za úspěšně exportovanou.
- Fronta respektuje HTTP 429 a prodlevu zákazníka. Historie nezablokuje nové zprávy.
- Jednorázová migrace vrací uložené Blue zprávy do fronty pro správné cíle,
  zachovává data a neupravuje jejich původní hodnoty ani timestampy.
- Karty zobrazují také celkový počet platných měření, nikoli pouze počet za 24 h.

## Původní nadbytečné zákaznické cíle

Po nasazení této opravy se následujících sedm cílů přestane používat:

| Senzor | UUID |
| --- | --- |
| ITE26 / blue / temperature | `59d31156-6978-4b89-aa26-25cf2e188b6c` |
| ITE26 / blue / humidity | `26d1e370-dcf6-4e11-9051-a0b097e3b08b` |
| ITE26 / blue / illumination | `5d8fdb89-3d69-4bdf-be20-98eaf3e6e5cb` |
| ITE26 / red / humidity | `ad6345fd-175e-4f18-9a1a-b06304fe986c` |
| ITE26 / red / illumination | `70783ad4-5d76-4ba5-b09b-bac662b75f65` |
| ITE26 / white / humidity | `26143cf9-3ed5-406a-b53a-7d942f5674c8` |
| ITE26 / white / illumination | `4aa5150d-ea04-4481-baaa-fa999fa3d806` |

Nejsou automaticky smazané. Nejdříve je potřeba nasadit opravu, doposlat historii
Blue do původních senzorů a ověřit ji. Mazání zákaznických senzorů může odstranit
jejich historii; případný úklid vyžaduje samostatně odsouhlasený postup a zálohu.
Aktuálně se používá šest cílů: čtyři teploty a dvě volitelné veličiny Blue.

## Co nelze označit za splněné pouhou kontrolou kódu

- Fyzický senzor, MicroPython firmware, restart zařízení a návrat po Wi-Fi výpadku
  (bod 3.1) nejsou součástí tohoto webového repozitáře; tým je předvede samostatně.
- Všech osm školních testovacích scénářů se musí skutečně spustit. Lokální testy
  neznamenají automatický výsledek 8/8 ve školním monitoru.
- Adresy webu a `/health` musí mít vyučující zaregistrované v monitoru.
- Tým musí ověřit restart aktualizované VM, dostupnost HTTPS a získání certifikátu.
- Je třeba doplnit skutečná jména členů a jimi potvrzené odpovědnosti v ODEVZDANI.md.
