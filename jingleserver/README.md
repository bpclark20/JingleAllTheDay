# jingleserver

Middleman relay + webapp host for JingleAllTheDay remote control. Runs on the
Ubuntu box behind Caddy (TLS) at `jingles.brianpclark.com`; the desktop app
dials **out** to this service, and browsers talk to this service too — the
desktop app is never contacted directly.

## Ubuntu 24.04.4 dependency checklist

- `python3` (3.12, ships with 24.04) and `python3-venv`, `python3-pip`
- `ffmpeg` for lossless-preview conversion for everyone but the admin (WAV/FLAC/AIFF to AAC/M4A)
- Caddy (already installed/managed by you) for TLS + reverse proxy
- systemd (built in) for the `jingleserver.service` unit
- Python packages from `requirements.txt` (installed into a venv, not system-wide):
  `fastapi`, `uvicorn[standard]`, `websockets`, `python-multipart`

```bash
sudo apt update
sudo apt install -y python3 python3-venv python3-pip ffmpeg
```

## First-time server setup

```bash
sudo useradd --system --home /opt/jingleserver --shell /usr/sbin/nologin jingleserver
sudo mkdir -p /opt/jingleserver /var/lib/jingleserver
# copy this jingleserver/ folder (and webclient/) to /opt/jingleserver, e.g.:
#   scp -r jingleserver webclient youruser@host:/tmp/ && sudo mv /tmp/jingleserver/* /tmp/webclient /opt/jingleserver/
sudo chown -R jingleserver:jingleserver /opt/jingleserver /var/lib/jingleserver

# If copied from Windows (e.g. Samba), the `jingleserver` CLI script picks up
# CRLF line endings, which breaks its shebang line. Strip them:
sudo sed -i 's/\r$//' /opt/jingleserver/jingleserver
sudo chmod +x /opt/jingleserver/jingleserver

cd /opt/jingleserver
sudo -u jingleserver python3 -m venv .venv
sudo -u jingleserver .venv/bin/pip install -r requirements.txt

sudo cp deploy/jingleserver.service /etc/systemd/system/jingleserver.service
sudo systemctl daemon-reload
sudo systemctl enable --now jingleserver

# Add deploy/Caddyfile.snippet's block to your Caddyfile, then:
sudo systemctl reload caddy
```

Nobody can sign in until [Sign in with Discord](#sign-in-with-discord) is set up.

## Sign in with Discord

There are no passwords: members of one Discord server sign in with their Discord account,
and their account here is created the first time they do. Their role is decided at each
sign-in, in this order:

| Role | Who | Can do |
|---|---|---|
| Admin | The one account in `JINGLESERVER_DISCORD_ADMIN_USER_ID` | Everything. Modes: **Live** and **Preview** switch the jingle machine; **Preview - Browser** plays in the browser and leaves the jingle machine alone |
| Poet Laureate | Members with the server role in `JINGLESERVER_DISCORD_POET_ROLE_ID` | Previews in the browser; can switch to Live and control the jingle machine only while it is in Live mode |
| Read Only | Every other member of the server | Browse, search and preview in the browser. Never affects the jingle machine |

Each setting takes exactly one numeric ID (anything else is ignored, with an error in the
log). No Discord role can grant admin.

**Discord Developer Portal** (<https://discord.com/developers/applications>), once:

1. **New Application**, named e.g. `JingleAllTheDay Remote`. The name and icon are what people
   see on Discord's "Authorize" screen.
2. **OAuth2** page:
   - Copy the **Client ID**. Press **Reset Secret** and copy the **Client Secret** (shown once).
   - Under **Redirects**, add `https://jingles.brianpclark.com/auth/discord/callback` and, for
     local testing, `http://127.0.0.1:47030/auth/discord/callback`, then save. They must
     match exactly.
   - Leave **Public Client** off. No bot, intents, or OAuth2 URL Generator are needed; the app
     asks for the `identify` and `guilds.members.read` scopes itself.
3. **Installation** page (optional): set **Install Link** to **None**.

**IDs from Discord** (in the Discord app: User Settings, Advanced, turn on **Developer Mode**):

- Right-click the server, **Copy Server ID**.
- Right-click the admin's name, **Copy User ID**.
- Server Settings, Roles: right-click the Poet Laureate role, **Copy Role ID**.

**On the server**, put them in a root-only file the service reads at start:

```bash
sudo mkdir -p /etc/jingleserver
sudo install -m 600 -o root -g root /dev/null /etc/jingleserver/discord.env
sudo nano /etc/jingleserver/discord.env
```

```ini
JINGLESERVER_DISCORD_CLIENT_ID=123456789012345678
JINGLESERVER_DISCORD_CLIENT_SECRET=the-client-secret
JINGLESERVER_DISCORD_GUILD_ID=123456789012345678
JINGLESERVER_DISCORD_ADMIN_USER_ID=123456789012345678
JINGLESERVER_DISCORD_POET_ROLE_ID=123456789012345678
```

The redirect URI is set in the systemd unit. Then `sudo systemctl restart jingleserver`.

**Changing someone's role:** give or remove the Poet Laureate role in Discord. It applies at
their next sign-in (sessions last a week); `sudo ./jingleserver deluser <name>` signs them out
right away so it applies sooner. To lock someone out, remove them from the Discord server,
then run `deluser`. Changing the admin ID takes a service restart, which also demotes the
previous admin.

### Upgrading from username/password accounts

The first start of the new version **deletes the old accounts** and signs everyone out. Device
tokens are kept, so the desktop app reconnects by itself. Before the first deploy, create
`discord.env` as above. Then, during the deploy below, while the service is stopped:

```bash
# Needed if you ever roll back: the old version can't read the new accounts table.
sudo cp -p /var/lib/jingleserver/jingleserver.db /var/lib/jingleserver/jingleserver.db.pre-discord

# After the rsync steps, install the updated unit file.
sudo cp /opt/jingleserver/deploy/jingleserver.service /etc/systemd/system/jingleserver.service
sudo systemctl daemon-reload
```

To roll back, restore the code as described in the next section and, before starting the
service, the database too:

```bash
sudo cp -p /var/lib/jingleserver/jingleserver.db.pre-discord /var/lib/jingleserver/jingleserver.db
```

## Ongoing Deploys From Windows via Samba

Copy the updated repository `jingleserver/` and `webclient/` folders from
Windows to a Samba share mounted on Ubuntu. Use a staging folder that is not
`/opt/jingleserver`; for example, `/srv/samba/jatd-stage/` containing:

```text
/srv/samba/jatd-stage/jingleserver/
/srv/samba/jatd-stage/webclient/
```

After the copy finishes, SSH to Ubuntu and set `STAGE` to that folder. These
commands preserve `/var/lib/jingleserver`, which holds the SQLite database and
offline audio cache.

```bash
STAGE=/srv/samba/jatd-stage

# Confirm the expected staged files are present before changing the live service.
find "$STAGE/jingleserver" -maxdepth 2 -type f | sort | head -50
find "$STAGE/webclient" -maxdepth 1 -type f | sort

sudo systemctl stop jingleserver

# Keep the previous code as a rollback copy. The virtual environment stays in
# the live directory and is deliberately excluded from source deployment.
sudo rm -rf /opt/jingleserver.previous
sudo mkdir -p /opt/jingleserver.previous
sudo rsync -a --exclude='.venv/' /opt/jingleserver/ /opt/jingleserver.previous/
sudo rsync -a --delete --exclude='.venv/' "$STAGE/jingleserver/" /opt/jingleserver/
sudo rsync -a --delete "$STAGE/webclient/" /opt/jingleserver/webclient/

# Windows line endings are harmless in Python source, but break executable
# shebang scripts on Ubuntu. Normalize the server CLI and retain its execute bit.
sudo sed -i 's/\r$//' /opt/jingleserver/jingleserver /opt/jingleserver/deploy/duckdns-update.sh
sudo chmod 755 /opt/jingleserver/jingleserver /opt/jingleserver/deploy/duckdns-update.sh
sudo chown -R jingleserver:jingleserver /opt/jingleserver

# Run this only when requirements.txt changed, or when deploying for the first time.
sudo -u jingleserver /opt/jingleserver/.venv/bin/pip install -r /opt/jingleserver/requirements.txt

sudo systemctl start jingleserver
sudo systemctl status jingleserver --no-pager
sudo journalctl -u jingleserver -n 100 --no-pager
curl --fail --silent --show-error --output /dev/null https://jingles.brianpclark.com/api/session
```

Everyone but the admin receives a cached 96 kbps AAC/M4A version of lossless
cached jingles for faster mobile preview. The admin always receives the original
file. Confirm the server can create those previews after deployment:

```bash
ffmpeg -version
sudo journalctl -u jingleserver -n 100 --no-pager | grep -i 'compressed preview'
```

The final `curl` normally returns HTTP 200 with an unauthenticated JSON response;
it verifies the public TLS/proxy path without printing session data. `Caddy` does
not need a reload for application or webclient changes. Reload it only after
changing its site block, then validate before applying it:

```bash
sudo caddy validate --config /etc/caddy/Caddyfile
sudo systemctl reload caddy
```

If the service fails after deployment, restore the previous code while keeping
the data directory and virtual environment intact:

```bash
sudo systemctl stop jingleserver
sudo rsync -a --delete --exclude='.venv/' /opt/jingleserver.previous/ /opt/jingleserver/
sudo chown -R jingleserver:jingleserver /opt/jingleserver
sudo systemctl start jingleserver
sudo journalctl -u jingleserver -n 100 --no-pager
```

## ISP failover (dual-WAN dynamic DNS)

`jingles.brianpclark.com` is a CNAME to a DuckDNS name. For the site to survive a
failover from the primary ISP to the backup, that **one** DuckDNS name has to
follow whichever WAN is active. Do not use a second hostname: the certificate,
Caddy site block, session cookies and the desktop app's Server Address all stay
on `jingles.brianpclark.com`.

**Prerequisite, either way:** the UniFi port forwards for 80 and 443 to this box
must apply to **both** WANs (set the forward's WAN interface to Both/All). Without
them, DNS resolves to the backup IP during an outage but connections are refused.

### Option A — router DDNS (simplest)

In UniFi, point the Dynamic DNS entry for **both** WAN1 and WAN2 at the same
DuckDNS hostname and token. When WAN1 is down it cannot reach DuckDNS, so only
WAN2's updates land.

Watch for flapping. In failover mode the backup WAN is usually still "up", and
its DDNS client may keep overwriting the record with the backup IP while the
primary is healthy. Check with `dig +short jingles.brianpclark.com` a few times
over 10–15 minutes while WAN1 is up. If you ever see WAN2's address, use Option B.

### Option B — update from this server (robust)

Remove the DuckDNS entries from the router, then let this box update the record.
The update is sent **without** an IP, so DuckDNS records the address the request
came from, which is always the WAN currently carrying traffic.

```bash
sudo mkdir -p /etc/jingleserver
# DUCKDNS_DOMAIN is the subdomain only (no ".duckdns.org"); no trailing comments
# on these lines, because systemd would include them in the value.
sudo tee /etc/jingleserver/duckdns.env >/dev/null <<'EOF'
DUCKDNS_DOMAIN=yoursubdomain
DUCKDNS_TOKEN=your-duckdns-token
EOF
sudo chmod 600 /etc/jingleserver/duckdns.env

sudo sed -i 's/\r$//' /opt/jingleserver/deploy/duckdns-update.sh
sudo chmod 755 /opt/jingleserver/deploy/duckdns-update.sh
sudo cp /opt/jingleserver/deploy/duckdns-update.service /opt/jingleserver/deploy/duckdns-update.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now duckdns-update.timer

# Verify
sudo systemctl start duckdns-update.service
sudo journalctl -u duckdns-update -n 5 --no-pager    # expect "duckdns: OK"
dig +short jingles.brianpclark.com                    # expect the active WAN's IP
```

DuckDNS records use a 60 s TTL and the timer runs every 2 minutes, so after a
failover (or fail-back) the hostname follows within about 3 minutes. Open
webapp sessions reconnect on their own, and the desktop agent redials the same
hostname.

## CLI reference

Run from `/opt/jingleserver`, prefixed with `sudo` (simplest option if your
account already has sudo — no polkit/sudoers rule needed):

```bash
sudo ./jingleserver start|stop|restart|status     # wraps systemctl
sudo ./jingleserver listusers                     # who has signed in with Discord, their ID and role
sudo ./jingleserver deluser <name|discord-id>     # sign them out (they can sign in again while in the server)
sudo ./jingleserver adddevice "<label>"           # prints a device token once — paste into
                                                   # the desktop app's Options > Device Token field
sudo ./jingleserver listdevices
sudo ./jingleserver deldevice "<label>"
```

`start`/`stop`/`restart`/`status` control a system-level systemd unit, which
always requires root — `sudo` satisfies that with no extra setup. The
account-management subcommands (`deluser`/`adddevice`/`deldevice`) write directly to the SQLite DB; when run as root
via `sudo`, the CLI automatically hands ownership of the data directory back
to the unprivileged `jingleserver` service account afterward, so the running
systemd unit (which runs as that account, not root) never loses access to
its own database. `listusers`/`listdevices` are read-only and work as any
user with read access to the DB file.

## Data locations (override via environment variables, see `jsrv/config.py`)

- `JINGLESERVER_DATA_DIR` (default `/var/lib/jingleserver`) — SQLite DB lives here
- `JINGLESERVER_CACHE_DIR` (default `<data dir>/cache`) — offline jingle cache (audio files + `library_cache.json`)
- `JINGLESERVER_WEBCLIENT_DIR` (default `../webclient` next to this folder) — static webapp files
- `JINGLESERVER_PORT` (default `47030`) — bind port for Caddy to reverse-proxy to
- `JINGLESERVER_AGENT_AUDIO_TIMEOUT` (default `20.0`) — maximum seconds to wait for the desktop agent to begin or continue a live audio transfer
- `JINGLESERVER_SESSION_TTL_HOURS` (default `168`, one week)
- `JINGLESERVER_SECURE_COOKIES` (default `1`; set `0` only for local testing over plain http)
- `JINGLESERVER_DISCORD_CLIENT_ID`, `_CLIENT_SECRET`, `_REDIRECT_URI`, `_GUILD_ID`, `_ADMIN_USER_ID`, `_POET_ROLE_ID` — see [Sign in with Discord](#sign-in-with-discord)

## Running it locally for testing (Windows)

From the repository root. Open `http://127.0.0.1:47030` exactly (not `localhost`), so the
browser keeps its cookies through Discord and back:

```powershell
$env:JINGLESERVER_DATA_DIR = "$env:TEMP\jingleserver-test"; $env:JINGLESERVER_SECURE_COOKIES = "0"
$env:JINGLESERVER_DISCORD_CLIENT_ID = "..."; $env:JINGLESERVER_DISCORD_CLIENT_SECRET = "..."
$env:JINGLESERVER_DISCORD_GUILD_ID = "..."; $env:JINGLESERVER_DISCORD_ADMIN_USER_ID = "..."
$env:JINGLESERVER_DISCORD_POET_ROLE_ID = "..."
$env:JINGLESERVER_DISCORD_REDIRECT_URI = "http://127.0.0.1:47030/auth/discord/callback"
cd jingleserver
python -m uvicorn jsrv.web:app --port 47030
```

Automated tests: `python -m unittest jingleserver.test_auth jingleserver.test_cache`
