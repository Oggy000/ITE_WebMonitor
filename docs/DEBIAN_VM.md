# Nasazení na ondra@aether209.zcu.cz

Pro běžné zobrazení skutečných dat **není nutné zákaznické REST API**. Web si
data odebírá ze společného MQTT brokeru. **Aktuální skutečný `.env` už má
zapnutý automatický export do Aimtec.** Při přenosu tohoto souboru bude VM
odesílat i dříve uloženou frontu a nová platná měření.
Tento postup používá Docker, takže není nutné instalovat správnou verzi Pythonu
nebo samostatný databázový server na Debian.

SSH server byl dosažitelný, ale z vývojové relace nebylo dostupné platné
přihlášení. Následující příkazy spusťte ve vlastním terminálu; SSH a sudo si
případná hesla vyžádají tam. Nesdílejte heslo ani soukromý SSH klíč v repozitáři.

## 1. Na svém počítači přeneste projekt

```bash
cd /home/ondrej/School/ITE/semestralka
bash deploy/package.sh
ssh ondra@aether209.zcu.cz 'mkdir -p ~/observatory && chmod 700 ~/observatory'
scp .deploy/observatory.tar.gz .env ondra@aether209.zcu.cz:~/observatory/
ssh ondra@aether209.zcu.cz
```

Archiv obsahuje pouze aplikaci a podklady k nasazení; neobsahuje hesla,
databáze, `.venv` ani lokální konfigurační adresáře. `.env` se přenáší zvlášť
přes SSH a obsahuje již vyplněné přihlášení k brokeru i Aimtec a aktivní
`API_URL`. **Pouhý Git pull nepřenese hesla ani nezapne export.**

## 2. Na Debian VM nainstalujte a spusťte

```bash
cd ~/observatory
chmod 600 .env
tar -xzf observatory.tar.gz
sudo bash deploy/install-docker-debian.sh
bash deploy/start-vm.sh 80
```

Instalátor podporuje Debian 12 a 13 a používá oficiální Docker Apt repozitář.
Pokud je Docker s Compose již dostupný, použije existující instalaci.
Při nalezení konfliktní starší instalace balíčky automaticky neodstraňuje a
vypíše odkaz pro její ruční posouzení.
Oficiální postup: https://docs.docker.com/engine/install/debian/.

Startovací skript nastaví **DEMO_MODE=false**, unikátní MQTT client ID podle
jména VM a zpřístupnění HTTP na portu 80. Ostatní údaje v `.env` zachová.
Backend, frontend a SQLite databáze se spouštějí společně v jednom kontejneru.
Web pak otevřete na:

**http://aether209.zcu.cz/**

Pokud port 80 již používá jiná služba, skript ji nevypíná. Použijte např.:

```bash
bash deploy/start-vm.sh 8000
```

Potom otevřete **http://aether209.zcu.cz:8000/**. Síťová pravidla VM/univerzity
musí umožnit přístup na zvolený port; při přístupu jen přes školní síť použijte
školní VPN. Pro připojení k brokeru musí VM dosáhnout na `147.228.124.47:1883`.

Pokud má zůstat web dostupný pouze přes již existující reverse proxy, nastavte
`BIND_ADDRESS=127.0.0.1` a `HTTP_PORT=8000` v `.env` a spusťte
`sudo docker compose up -d --build`. Příklad HTTPS proxy je v `deploy/Caddyfile`;
přímé zpřístupnění na portu 80 v tomto postupu používá HTTP.

## 3. Ověření skutečných dat

```bash
sudo docker compose ps
curl -fsS http://127.0.0.1/api/dashboard
sudo docker compose exec -T observatory python -m backend.check_mqtt --seconds 75
```

Při použití portu 8000 upravte URL na `http://127.0.0.1:8000/api/dashboard`.
V odpovědi dashboardu musí být `demo: false`, `system.mqtt: connected`
a `export.configured: true`. Při úspěšném exportu roste `counters.exported`
a aktualizuje se `export.last_success`; fronta je v `export.pending`.
Na webu je vše dostupné v záložce **Stav systému**.
Při prvním zapnutí se posílá i starší fronta z VM; podle její velikosti může
zpracování trvat delší dobu, zatímco sběr nových zpráv pokračuje. Čerstvá
měření mají při exportu přednost, takže nečekají za celou historickou frontou.
Diagnostika pouze odebírá zprávy do dočasné databáze, nic nepublikuje ani
neexportuje a používá jiné MQTT client ID, takže neodpojí hlavní aplikaci.
Vypíše počty a teploty jednotlivých týmů i důvody případného odmítnutí zpráv.

Publikační perioda je 60 s, proto po prvním startu počkejte na další měření.
Dashboard se obnovuje každých 5 s. **Dříve odeslaná MQTT zpráva nemusí být
na brokeru dostupná zpětně.** Případná retained zpráva může dodat poslední hodnotu,
ale celá 24hodinová historie se začne vytvářet až sběrem této aplikace.
Už uložená historie zůstane dostupná po restartu a aktualizaci kontejneru.

Pokud Blue publikuje, ale na webu zůstává bez dat, otevřete **Stav systému**:
události obsahují odmítnutí zpráv. Zkontrolujte téma `ite26/blue`, JSON
`team_name: "blue"`, číselnou teplotu s nejvýše dvěma desetinnými místy a
UTC timestamp `YYYY-MM-DDTHH:MM:SS.ffffff` bez suffixu podle dodané specifikace.

Pokud web funguje přímo na VM, ale nejde z vašeho počítače, problém je v
dostupnosti adresy, VPN nebo příchozího HTTP portu. Pro dočasný přístup přes SSH
můžete ze svého počítače použít:

```bash
ssh -L 8080:127.0.0.1:80 ondra@aether209.zcu.cz
```

Pak otevřete `http://localhost:8080`. Pokud běží aplikace na portu 8000,
změňte tunel na `-L 8080:127.0.0.1:8000`.

## Provoz a aktualizace

```bash
cd ~/observatory
sudo docker compose logs --tail 100 -f
sudo docker compose restart
```

Compose má `restart: unless-stopped` a Docker služba je povolena po startu VM.
Databáze je v pojmenovaném volume. **`docker compose down -v` smaže data.**
Při aktualizaci vytvořte a přeneste nový archiv do stejného adresáře.
Při prvním zapnutí Aimtec přeneste i aktuální skutečný `.env` z počítače,
rozbalte archiv a spusťte `bash deploy/start-vm.sh 80`. Skript obnoví správné
nastavení adresy, portu a MQTT client ID pro VM a API údaje zachová.
Databáze zůstane v existujícím Docker volume. Archiv sám `.env` neobsahuje.
Při pozdějších aktualizacích pouze kódu stačí přenést archiv a spustit
`sudo docker compose up -d --build --wait`; konfiguraci není nutné měnit.
Nenechávejte současně lokální i VM aplikaci odebírat stejné zprávy a exportovat
je do stejného účtu, pokud zrovna neprovádíte řízený test.

## Školní monitor a testování

Monitor http://147.228.124.47/#prehled hodnotí export za posledních 24 hodin
a nejnovější zprávy započítává se zpožděním. Po zapnutí sledujte v aplikaci
`export.configured`, `counters.exported`, `export.pending` a `export.last_success`.
Nízké procento monitoru samo o sobě neurčuje příčinu problému.

Při ověření 23. 11. 2026 neměl Blue ve školním monitoru vyplněné adresy
backendu a webu. Po nasazení předejte vyučujícím pro registraci:

- web: `http://aether209.zcu.cz/`
- health endpoint: `http://aether209.zcu.cz/api/health`

Před řízenými testy ověřte, že jsou adresy ve školní síti dostupné a zapsané.
Výchozí offline limit je 130 s; teplotní alarmové limity Blue jsou 17,5–26,5 °C.
Lokální automatické testy nenahrazují skutečnou školní kampaň výpadků.
