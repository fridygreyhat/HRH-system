# Running HRH Pay on the live server

One Linux server runs everything in Docker: the app, the database (PostgreSQL 18), the SMS worker, the web server,
HTTPS (Caddy, with a free Let's Encrypt certificate) and a daily backup.

## What the server needs

- Ubuntu 22.04 or 24.04 (or another Linux with Docker), 4+ CPU cores, 8+ GB memory, 50+ GB disk.
- Ports **80** and **443** open to the internet (Caddy needs both to get the certificate).
- An account that can use `sudo`.

## First installation

```sh
# 1. Docker
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker "$USER"   # then sign out and in again

# 2. The code (into /opt/hrh)
sudo mkdir -p /opt/hrh && sudo chown "$USER" /opt/hrh
#    copy the repository here (git clone, or rsync from a developer machine), then:
cd /opt/hrh

# 3. Settings
cp deploy/env.production.example .env && chmod 600 .env
#    fill in .env: SITE_ADDRESS, SECRET_KEY and POSTGRES_PASSWORD (openssl rand -hex 32), ADMIN_PASSWORD,
#    and the three VODACOM_ values.

# 4. Start
docker compose -f docker-compose.prod.yml up -d --build
docker compose -f docker-compose.prod.yml ps        # all running; "migrate" exited (0)
```

Open `https://SITE_ADDRESS` and sign in as `admin` with ADMIN_PASSWORD. The system asks for a new password at once.

**Before there is a domain**, use the server's address as an sslip.io name: for 197.250.35.89,
`SITE_ADDRESS=197-250-35-89.sslip.io`. It is a real HTTPS address, so phones can install the app and use GPS.

**When the domain is ready**, point its DNS (an A record) to the server, set `SITE_ADDRESS=hrh.example.org` in `.env`
and run `docker compose -f docker-compose.prod.yml up -d`. Caddy gets the new certificate by itself.
Installed phones must open the new address once and install again.

## Everyday operation

| Task | Command (in /opt/hrh) |
|---|---|
| See what is running | `docker compose -f docker-compose.prod.yml ps` |
| Logs of the app / SMS worker / HTTPS | `docker compose -f docker-compose.prod.yml logs --tail 100 backend` (or `worker`, `caddy`) |
| Restart everything | `docker compose -f docker-compose.prod.yml restart` |
| Update to a new version | copy the new code in, then `docker compose -f docker-compose.prod.yml up -d --build` |

Everything starts again by itself after the server reboots.

## Backups

Every day the `backup` service writes the database (`hrh-db-*.dump`) and the payment proofs (`hrh-uploads-*.tar.gz`)
to `/opt/hrh/backups`, and keeps 14 days. **Copy them off the server regularly** (for example
`scp server:/opt/hrh/backups/hrh-db-*.dump .`): a backup on the same disk is lost with the server.

Restore a database backup (this replaces everything in the database):

```sh
docker compose -f docker-compose.prod.yml stop backend worker
docker compose -f docker-compose.prod.yml exec -T db pg_restore -U hrh_user -d hrh_db --clean --if-exists < backups/hrh-db-YYYYMMDD-HHMM.dump
docker compose -f docker-compose.prod.yml start backend worker
```

## Notes

- Only ports 80 and 443 are open; the database and the app are reachable only inside Docker.
- `.env` holds the keys to everything. Keep it on the server only, readable by its owner (`chmod 600`).
- Run **one** `worker`: two would send each reminder twice.
- The app runs `WEB_CONCURRENCY` processes (about one per CPU core). Each may use 20 database connections;
  the database allows 200.
