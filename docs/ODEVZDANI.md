# Podklady k odevzdání

## Odkazy – doplní tým

- Git repozitář: **https://github.com/Oggy000/ITE_WebMonitor**.
- Adresa běžícího webu na přidělené VM: **http://aether209.zcu.cz/** (na VM je zatím starší verze rozhraní).
- Členové týmu Blue: **DOPLNIT obě jména**.

## Odpovědnosti – doplní a potvrdí členové

Níže je pouze návrh rozdělení, nikoli tvrzení o skutečném autorství.
Oba členové musí rozumět návaznostem celého řešení.

| Člen | Navržená oblast | Soubory |
| --- | --- | --- |
| DOPLNIT jméno 1 | Příjem dat, validace, ukládání, MQTT a export | `backend/config.py`, `backend/validation.py`, `backend/store.py`, `backend/integrations.py`, `backend/aimtec.py` |
| DOPLNIT jméno 2 | Webové API, frontend, vizualizace a nasazení | `backend/app.py`, `frontend/`, `Dockerfile`, `compose.yaml`, `deploy/` |

Odpovědnost za hardware, testy a společné moduly přiřaďte podle skutečné práce.
Před obhajobou samostatně vyzkoušejte drobnou změnu ve své oblasti.

## Konkrétní řešené technické problémy

1. **UTC čas bez časového pásma ve zprávách.** Běžné parsování na serveru
   s lokálním pásmem by posouvalo měření a zkreslovalo offline stav i 24h okno.
   Parser explicitně přiřazuje UTC, zachovává mikrosekundy a UI převádí pouze
   zobrazení do Europe/Prague. Kontrolují to testy formátu i statistického okna.
2. **Dočasná nedostupnost zákaznického API a restart backendu.** Samotný HTTP
   požadavek v MQTT callbacku by zablokoval sběr a při chybě ztratil export.
   Měření i outbox se zapisují atomicky, export běží samostatně a opakuje se
   s prodlevou. Test obnoví Store/Exporter po chybě a ověří doručení i vyčištění fronty.
3. **Neplatné a neúplné zprávy.** Chybějící volitelná vlhkost/osvětlení je
   povolena, zatímco chybějící teplota, boolean místo čísla, chybný timestamp
   či teplota mimo fyzikální rozsah se odmítnou a zaznamenají bez pádu sběru.

Podrobná kontrola každého bodu PDF: [KONTROLA_ZADANI.md](KONTROLA_ZADANI.md).

## Co ještě dokončit mimo implementaci webu

- Automatický export je schválený a lokálně nakonfigurovaný; lokální služba je nyní zastavená pro předání VM. Při aktualizaci VM přenést také skutečný `.env` a ověřit export tam; zbývají řízené testy reálných výpadků (viz `API_SETUP.md`).
- Použít ověřené limity: Blue 17,5–26,5 °C, offline po 130 s. Export alertu skutečné nadlimitní teploty byl ověřen zpětným čtením.
- Aktualizovat přidělenou VM, předat vyučujícím URL webu a `/health` (také `/api/health`) pro registraci v monitoru a ověřit restart služby/stroje.
- Zapojit a předvést vlastní fyzický senzor; firmware nebyl součástí tohoto požadavku.
- Doplnit skutečná jména, odpovědnosti a Git odkaz.
