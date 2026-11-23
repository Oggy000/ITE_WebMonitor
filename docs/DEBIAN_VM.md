# Nasazení na ondra@aether209.zcu.cz

Pro běžné zobrazení skutečných dat **není nutné zákaznické REST API**. Web si
data odebírá ze společného MQTT brokeru. Zákaznický export může zůstat vypnutý.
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
přes SSH a obsahuje již vyplněné přihlášení ke společnému brokeru.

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
V odpovědi dashboardu musí být `demo: false` a `system.mqtt: connected`.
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
Při aktualizaci vytvořte a přeneste nový archiv do stejného adresáře, rozbalte ho
a spusťte `sudo docker compose up -d --build --wait`. `.env` nepřepisujte kopií
z počítače, pokud už obsahuje nastavení pro VM. Archiv sám `.env` neobsahuje.
