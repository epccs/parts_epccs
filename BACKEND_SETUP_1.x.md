# Inventree 1.x on Ubuntu 26.04

This guide will help you Install Inventree 1.x on Ubuntu 26.04 (earlier versions of it were used on 24.04, 25.04 and 25.10).
Last fresh install on `inventree.local`: 2026-12-01, InvenTree 1.7.5 (stable), Docker 29.10.1, Ubuntu 26.04.

- HTTPS: Caddy's internal CA, see 1k (the root certificate must be imported on each client).

## Prerequisite Docker

To install Docker on Ubuntu 26.04 desktop, first update the apt package index to use the official Docker repository (in ca-certificates) to allow apt to use a repository over HTTPS

```bash
# Update the apt package index to use the official Docker repository (in ca-certificates) 
# to allow apt to use a repository over HTTPS
sudo apt-get update
sudo apt install ca-certificates curl apt-transport-https software-properties-common lsb-release
# Add Docker's GPG key:
sudo install -m 0755 -d /etc/apt/keyrings
curl -fsSL https://download.docker.com/linux/ubuntu/gpg | sudo gpg --dearmor -o /etc/apt/keyrings/docker.gpg
# Now, add the Docker repository to your apt sources
printf "deb [arch=%s signed-by=/etc/apt/keyrings/docker.gpg] https://download.docker.com/linux/ubuntu %s stable\n" "$(dpkg --print-architecture)" "$(. /etc/os-release && echo "$VERSION_CODENAME")" | sudo tee /etc/apt/sources.list.d/docker.list > /dev/null
# update the apt package index again
sudo apt-get update
# check the version
apt show docker-ce -a
# now we are cooking, just need to install the official Docker packages
sudo apt install docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
# add user to docker group so docker commands do not need sudo (also lets scripts/Claude run docker over ssh)
sudo usermod -aG docker rsutherland
exit
# log back in so the change takes (check that the docker group is listed)
groups
docker ps
# Verify Docker Installation
docker run --rm hello-world
```

Note: membership in the `docker` group is equivalent to root on the host, fine for a single-admin server.
The rest of this guide runs `docker` without `sudo`.

if somthing is wrong this is how to nuke docker

```bash
apt list --installed docker-ce docker-ce-cli containerd.io
docker version
# the latest atm is 29.10.1
docker container ls
# That should tell you what is going to stop, and this will stop the current Docker.
service docker.socket stop
service docker stop
sudo apt-get purge docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
sudo rm -rf /var/lib/docker
sudo rm -rf /var/lib/containerd
```

Ubuntu (apt) will update these packages the normal way.

## Prerequisite Database Storage and Backup

The computer I have to run this on has an NVM which has two mounts one for the root and the other for Linux EFI images. It also has a HDD. I was thinking of puting the PostgreSQL storage on the HDD but that will make Inventree slow, it would be better to use the HDD for backups, and just operate out of the NVM/SSD.

- Working data (database, media, static) stays on the NVM: the default `INVENTREE_EXT_VOLUME=./inventree-data`
  in `.env` (see 1b). Nothing to create; the containers make it, owned by root (the containers run as root, not UID 1000).
- Backups go to the HDD at `/srv/samba-share/inventree-backup` via a compose override (see 1c), shared by Samba.

```bash
# Make a mount point for the HDD (dev/sda on my setup); it is chown'ed to rsutherland (1000:1000) after it is mounted.
sudo mkdir /srv/samba-share

# instructions for seting up the partition on /dev/sda is not provided here (I used gparted.), but the automount is.
cat /etc/fstab
```

```conf
# /etc/fstab: static file system information.
#
# Use 'blkid' to print the universally unique identifier for a
# device; this may be used with UUID= as a more robust way to name devices
# that works even if disks are added and removed. See fstab(5).
#
# <file system> <mount point>   <type>  <options>       <dump>  <pass>
# / was on /dev/sdb2 during curtin installation
/dev/disk/by-uuid/abd83287-89b8-4edc-9baa-6a14f1f3d5cf / ext4 defaults 0 1
# /boot/efi was on /dev/sdb1 during curtin installation
/dev/disk/by-uuid/F9ED-2F9C /boot/efi vfat defaults 0 1
/swap.img       none    swap    sw      0       0
```

Use an editor to add the HDD mount to the end of fstab. Mount it by **UUID**, not `/dev/sdX`: device names follow
detection order, so a USB stick plugged in at boot can take `sda` and end up mounted (and shared) in its place.

```bash
# find the HDD partition's UUID
lsblk -o NAME,SIZE,FSTYPE,LABEL,UUID
sudo nano /etc/fstab
```

```text
UUID=<uuid of the HDD partition> /srv/samba-share ext4 defaults,nofail 0 0
```

```bash
# next prep systemd and mount it then set premissions (note systemctl will not mount the drive)
sudo systemctl daemon-reload
sudo mount /srv/samba-share
sudo chown -R 1000:1000 /srv/samba-share
sudo chmod -R 0775 /srv/samba-share
sudo chmod 0775 /srv/samba-share   # for the dir itself
# /srv/samba-share is NOT the root of an ext4 filesystem (it's mounted from /dev/sda2, so lost+found is just leftover from mkfs and not needed).
sudo rmdir /srv/samba-share/lost+found
# Create the backup subdirectory (owned by rsutherland; the root-run containers can still write to it,
# and since rsutherland owns the dir, Samba can read/copy/delete the root-owned backup files in it)
mkdir -p /srv/samba-share/inventree-backup
# install samba if not done
sudo apt-get install samba cifs-utils samba-common
# Add and set passwd for user in Samba
sudo smbpasswd -a rsutherland
# remove user with `sudo smbpasswd -x rsutherland`
# on power shell you can list all credentials with `net use` and delete with `net use \\inventree\IPC$ /delete`
# or `net use Y: /delete` but at the end of the day sometimes cached network credentials have to time out.

# [optional:] use samba to make the backup visabl and mounted to this location
mkdir -p ~/samba

# need a user map (see bellow) to map rsutherland -> INVENTREE\rsutherland cleanly
sudo nano /etc/samba/users.map
# and then edit the samba config
sudo nano /etc/samba/smb.conf
```

User map

```conf
rsutherland = INVENTREE\rsutherland
```

Samba config to serve the HDD mount. It forces all files created through Samba to be owned by 1000:1000 (rsutherland) on the server. (The InvenTree containers run as root, so backups they write are root-owned 0644: readable and deletable over Samba, not editable.) No client-side UID/GID config is needed in Windows or Linux, just map the drive with the credential(s) for valid users.

```conf
# modify the workgroup to reduce confusion for the Credential Manager 
# otherwise the full username ends up in a namespace as `MicrosoftAccount\rsutherland` that is causing me problems
# also the "\r" might be interpreted as an escape sequence
[global]
workgroup = INVENTREE
# netbios name max. 15 chars. Only reachable while nmbd runs: Samba 4.23 (Ubuntu 26.04) ships `disable netbios = yes`
# and a conffile merge can add it to an old smb.conf. Map shares by host name (\\inventree), which needs no NetBIOS.
netbios name = INVENTREE-SRV
username map = /etc/samba/users.map
# add this to the very end of the /etc/samba/smb.conf file
[Samba-Inventree]
comment = Inventree Data Share
path = /srv/samba-share
browsable = yes
read only = no
guest ok = no
create mask = 0775
directory mask = 0775
valid users = rsutherland
force user = rsutherland   
force group = rsutherland  
# Forces ownership to UID:GID to 1000:1000 (the first user made when installing)
```

```bash
# restart samba
sudo service smbd restart
# Check for errors
testparm
# Windows can mount \\inventree\Samba-Inventree with credentials (and so can Linux); use the host name, not the
# NetBIOS name (\\INVENTREE-SRV), which stops resolving when nmbd is off:
#   net use Y: \\inventree\Samba-Inventree /user:INVENTREE\rsutherland /persistent:yes
```

The Samba share can be mounted on the local system, and will work simular to how it does from Windows. To delay mounting the CIFS share, you can use the noauto and x-systemd.automount options in your /etc/fstab entry. This will prevent the system from mounting the share at boot and instead use systemd to automatically mount it when it is first accessed. Example /etc/fstab entry assuming gid and uid are 1000:

```bash
# use an editor to mount the cifs device (note the direction of // used on Linux)
sudo nano /etc/fstab
```

```conf
//inventree/Samba-Inventree /home/rsutherland/samba cifs credentials=/etc/samba/samba_credentials.conf,noauto,x-systemd.automount,uid=1000,gid=1000,file_mode=0664,dir_mode=0775 0 0
```

Create a file to store your credentials. A good location is in a secure system location. E.g., /etc/samba/samba_credentials.conf for a system-wide mount.

```bash
# use an editor to add the mount to the end of fstab add rw (CIFS driver ignores rw in fstab if credentials= is present)
sudo nano /etc/samba/samba_credentials.conf
```

```conf
username=rsutherland
password=your_password
domain=INVENTREE
```

```bash
# save and then secure so only the root user can look at it
sudo chmod 600 /etc/samba/samba_credentials.conf
# next restart things (how many differet ways are available?)
sudo systemctl restart smbd nmbd
sudo systemctl daemon-reload
# systemd automatically translates the mount point path (/home/rsutherland/samba) into the unit name (home-rsutherland-samba.mount). For the automount unit, it appends .automount to the name.
sudo systemctl start home-rsutherland-samba.automount
# check samba logs
sudo journalctl -u smbd
# the backup dir is then also visible locally through the samba mount
ls ~/samba/inventree-backup
```

Sometime it works sometimes not so much

<https://grok.com/share/c2hhcmQtMw%3D%3D_271e147c-f067-4113-a87f-baa94c98a35f>

## 1. Install Inventree's Docker Backend Files

### a. Clone from Github

```bash
cd ~
mkdir ~/git
git clone --branch stable https://github.com/inventree/InvenTree.git ~/git/InvenTree
```

Docker packages will lag Github a little, just make sure the tag you are using is available

- <https://hub.docker.com/r/inventree/inventree/tags>
- <https://docs.inventree.org/en/stable/releases/release_notes/#stable-branch>

### b. Update the .env file

```bash
cd ~/git/InvenTree/contrib/container/
nano .env
```

```conf
# ...
# InvenTree server URL - update this to match your server URL.
INVENTREE_SITE_URL="https://inventree.local"  # https: see 1k
INVENTREE_SESSION_COOKIE_SECURE=True  # cookies only over https (1k)
# ...
# InvenTree superuser account details
# Un-comment (and complete) these lines to auto-create an admin account
INVENTREE_ADMIN_USER=admin  #<<<change_me
INVENTREE_ADMIN_PASSWORD=lol123ok!  #<<<change_me @GitGuardian this is on your Banned Lists so do not bitch about it as an example
INVENTREE_ADMIN_EMAIL=your_google_email@gmail.com

# email setup
INVENTREE_EMAIL_BACKEND=django.core.mail.backends.smtp.EmailBackend
INVENTREE_EMAIL_HOST=smtp.gmail.com
INVENTREE_EMAIL_PORT=587
INVENTREE_EMAIL_USERNAME=your_google_email@gmail.com
INVENTREE_EMAIL_PASSWORD=not-a-real-password  # @GitGuardian this is an example
INVENTREE_EMAIL_TLS=True
INVENTREE_EMAIL_SSL=False
INVENTREE_EMAIL_SENDER=your_google_email@gmail.com
# ...
# Database credentials !!!SHOULD BE!!! changed from the default values!
# ...
INVENTREE_DB_USER=pguser #<<<change_me
INVENTREE_DB_PASSWORD=not-a-real-password  # @GitGuardian this is an example
# ...
```

Notes on `.env`:

- `.env` is tracked in the InvenTree repo, so your edits show as a local modification and can conflict when upstream
  changes the template (see Update). Keep a copy outside the repo, e.g. `cp .env ~/inventree.env.bak`.
- The default `INVENTREE_EXT_VOLUME=./inventree-data` puts all persistent data (pgdb, media, static, caddy, backup,
  config.yaml, secret_key.txt) in `~/git/InvenTree/contrib/container/inventree-data/` on the NVM, owned by root.
  Backups are redirected to the HDD by the override in 1c.

InvenTree requires email settings for notifications (e.g., user invites, alerts). Configure these in the `.env` file.
Prod sends through a Google Workspace account (gmail SMTP, STARTTLS on 587); working since 2026-12-03.

Important:

- The variable names are `INVENTREE_EMAIL_TLS` / `INVENTREE_EMAIL_SSL` (not `..._USE_TLS` / `..._USE_SSL`; unknown
  names are silently ignored, which left both False and gmail refused the login: that was the old "SMTP fail").
  Port 587 needs TLS=True, SSL=False (SSL=True goes with port 465). Check what InvenTree reads in
  `src/backend/InvenTree/InvenTree/settings.py` (region email) inside the server container.
- `INVENTREE_EMAIL_BACKEND` is optional (smtp is the default). InvenTree always sets Django's `EMAIL_BACKEND` to its
  own `InvenTreeMailLoggingBackend`, which logs each mail and passes it to the backend named here.
- INVENTREE_EMAIL_PASSWORD: not the account password but a Google App Password. Sign in as the sending account, turn
  on 2-Step Verification (<https://myaccount.google.com/security>), then open <https://myaccount.google.com/apppasswords>
  directly (often not linked from the menus), name it e.g. `inventree-prod`, and paste the 16 characters
  **without the spaces** Google shows. If that page says the setting is not available, a Workspace admin must allow
  2-Step Verification (admin.google.com > Security > Authentication > 2-Step Verification).
- INVENTREE_EMAIL_USERNAME and INVENTREE_EMAIL_SENDER: use the same address (the sender may also be an alias of
  that account).
- After editing `.env` run `docker compose up -d` (a `restart` does not re-read `.env`); InvenTree's `send_email`
  queues mail for the worker, so the worker needs the settings too (`up -d` recreates both).
- Recipients: InvenTree mails a user at the email of their InvenTree account (user settings, or admin), not at the
  sender. `INVENTREE_ADMIN_EMAIL` is only read when the admin user is created (database init). On prod mail is sent
  from rons@epccs.com and the admin user `rons` receives at a gmail address (changed 2026-12-03).
- Every mail is logged with status (`S` sent, `F` failed) and the SMTP error, e.g. the old failure was
  `SMTP AUTH extension not supported by server.` (no TLS). Read the log in the shell below with:
  `from common.models import EmailMessage as M; [print(m.timestamp, m.to, m.status, m.error_message) for m in M.objects.order_by("-timestamp")[:5]]`

Test from the server container (prints the settings in use, then `sent: 1` if gmail accepted it):

```bash
cd ~/git/InvenTree/contrib/container
docker compose exec -T inventree-server sh -c "cd /home/inventree/src/backend/InvenTree && python manage.py shell" <<EOF
from django.conf import settings as s
print(s.EMAIL_HOST, s.EMAIL_PORT, "tls", s.EMAIL_USE_TLS, "ssl", s.EMAIL_USE_SSL, "from", s.DEFAULT_FROM_EMAIL)
from django.core.mail import send_mail
print("sent:", send_mail("InvenTree test email", "Test from inventree.local", None, ["you@example.com"]))
EOF
```

### c. Backups on the HDD (compose override)

By default `invoke backup` (also run by `invoke update`) writes to `INVENTREE_BACKUP_DIR=/home/inventree/data/backup`
inside the container, i.e. `inventree-data/backup` on the NVM. A `docker-compose.override.yml` next to
`docker-compose.yml` (docker compose loads it automatically) points it at the HDD. Being untracked, it is not touched
by `git reset --hard` and does not conflict on updates the way `.env` does. Both server and worker get it, since
scheduled backups run in the worker.

```bash
cd ~/git/InvenTree/contrib/container/
cat > docker-compose.override.yml <<EOF
# Local override (untracked): put InvenTree backups on the HDD shared by Samba.
services:
  inventree-server:
    environment:
      INVENTREE_BACKUP_DIR: /home/inventree/backup
    volumes:
      - /srv/samba-share/inventree-backup:/home/inventree/backup:z
  inventree-worker:
    environment:
      INVENTREE_BACKUP_DIR: /home/inventree/backup
    volumes:
      - /srv/samba-share/inventree-backup:/home/inventree/backup:z
EOF
docker compose config -q
# if the containers are already running, recreate them and test:
docker compose up -d
docker compose exec inventree-server invoke backup
ls -la /srv/samba-share/inventree-backup
```

Backups are then at `\\inventree\Samba-Inventree\inventree-backup` (restore with `invoke restore`).
Caveat: fstab mounts the HDD with `nofail`; if it is not mounted, backups silently land in the empty
`/srv/samba-share` dir on the NVM, so check the share is populated after a reboot.

### d. mDNS Setup (not needed, remove after more testing)

```bash
sudo apt update
sudo apt install avahi-daemon
sudo systemctl enable avahi-daemon
sudo systemctl start avahi-daemon
sudo nano /etc/avahi/services/inventree.service
```

```xml
<?xml version="1.0" standalone='no'?>
<!DOCTYPE service-group SYSTEM "avahi-service.dtd">
<service-group>
    <name>InvenTree</name>
    <service>
        <type>_http._tcp</type>
        <port>80</port>
        <host-name>inventree.local</host-name>
    </service>
</service-group>
```

```bash
sudo systemctl restart avahi-daemon
```

### e. Compose container is used to setup the Databse

```bash
cd ~/git/InvenTree/contrib/container/
docker compose pull
docker compose up -d inventree-db inventree-cache
# wait until postgres accepts connections
until docker compose exec inventree-db pg_isready >/dev/null 2>&1; do sleep 2; done
# with .env set up init the database (migrations, static files, plugins, admin user from .env).
# Takes ~5-10 min on this box; --rm cleans up the temporary container.
docker compose run --rm inventree-server invoke update
```

### f. Start Containers

```bash
docker compose up -d
docker compose ps
# the API root reports the running version (needs Caddy's root certificate trusted, see k.)
curl -s https://inventree.local/api/ | head -c 200
```

### g. Update Containers

Back up first, then update the repo (compose file, Caddyfile, `.env` template) before pulling images.

```bash
cd ~/git/InvenTree/contrib/container/
docker compose exec inventree-server invoke backup
cp .env ~/inventree.env.bak
cd ~/git/InvenTree
# upstream rebuilds the stable branch, so `git pull` fails with "diverged"; reset to it instead
git stash
git fetch
git reset --hard origin/stable
git stash pop
# if .env conflicts: keep your values (site URL, admin, email, DB), keep new upstream settings,
# remove the <<<<<<< ======= >>>>>>> markers, then:
#   git restore --staged contrib/container/.env && git stash drop
cd contrib/container
# check the postgres image did not change major version (e.g. postgres:17 -> 18);
# if it did, the old pgdb data dir will not load: backup/restore (invoke export-records/import-records) or nuke.
grep -nE "image:|INVENTREE_TAG" docker-compose.yml .env
docker compose pull
docker compose down
docker compose up -d inventree-db inventree-cache
until docker compose exec inventree-db pg_isready >/dev/null 2>&1; do sleep 2; done
docker compose run --rm inventree-server invoke update
docker compose up -d
curl -s https://inventree.local/api/ | head -c 200
```

### h. Stop Containers

```bash
docker compose down
```

### i. Nuke Containers

Development progresses in stages, from time to time a fresh install is needed (done 2026-12-01 going from 1.2.3 to 1.7.5,
since the instance only had demo data; parts are re-pushed from dev with the `api/` scripts).

```bash
cd ~/git/InvenTree/contrib/container
cp .env ~/inventree.env.bak
# Removes containers, images and associated volumes
docker compose down --volumes --rmi all --remove-orphans
# Clear the persistent data dir (root owned, so delete it from inside a throwaway container instead of sudo)
docker run --rm -v "$PWD":/w alpine rm -rf /w/inventree-data
docker volume prune -f
docker system prune -af
# update the InvenTree repository (see Update for the stash/reset/.env conflict steps)
cd ~/git/InvenTree
git stash && git fetch && git reset --hard origin/stable && git stash pop
# then back to e. (init database) and f. (start); the override in c. and the HDD backups survive
# the Caddy CA in inventree-data/caddy is gone too: re-import the new root on the clients (k.)
```

### j. Nightly Backups (cron)

Policy: a backup every night at 03:00, keep the **last 7 daily backups**, and keep **Sunday backups for 26 weeks**
(about 6 months). At steady state that is about 7 + 26 = 33 backups (about 1 MB each with the data of
2026-12-02, so about 33 MB). Installed on inventree.local 2026-12-02.

InvenTree's own automatic backup (global setting `INVENTREE_BACKUP_ENABLE`) is left **off**. It runs about once a
day at no settable time, and its retention is only "keep the last N" (`INVENTREE_BACKUP_KEEP_COUNT`). Instead, a cron
job for rsutherland (in the `docker` group, so no sudo) runs `invoke backup` and then prunes. `invoke backup` without
`--clean` deletes nothing, so the script does all the pruning.

Each backup writes three files into the HDD backup dir, named with the UTC time:
`InvenTree-db-<date>-<time>.psql.bin.gz`, the same name plus `.metadata`, and `InvenTree-media-<date>-<time>.tar.gz`.
The script groups the files by their local date (file mtime, America/Phoenix), so the db and media files of one run
are always kept or deleted together. More than one backup on a day (e.g. from an update) counts as that one day.

Pruning is by count, not by age: if backups stop for a while, the old ones are not pruned away. The script also
prunes nothing if that night's backup failed or the HDD is not mounted.

```bash
cat > ~/bin/inventree-backup.sh <<'EOF'
#!/bin/bash
# inventree-backup.sh: nightly InvenTree backup + prune (see BACKEND_SETUP_1.x.md, j.)
# Keeps the backups of the last 7 days that have one, plus the last 26 Sundays.
# On failure it mails INVENTREE_ADMIN_EMAIL with the INVENTREE_EMAIL_* settings from the InvenTree .env.
#   inventree-backup.sh              back up, then prune
#   inventree-backup.sh --dry-run    no backup; list what the prune would delete
#   inventree-backup.sh --test-mail  send a test failure mail, nothing else
set -u
COMPOSE_DIR="$HOME/git/InvenTree/contrib/container"
ENV_FILE="$COMPOSE_DIR/.env"
LOG_FILE="$HOME/inventree-backup.log"   # where cron appends this script's output
MOUNT=/srv/samba-share
BACKUP_DIR="$MOUNT/inventree-backup"
KEEP_DAILY=7
KEEP_SUNDAYS=26
DRY=0; [ "${1:-}" = "--dry-run" ] && DRY=1

log() { echo "$(date '+%F %T') $*"; }

# mail the subject + the end of the log; sent from the host (not the InvenTree container, which may be down)
mail_failure() {
    python3 - "$ENV_FILE" "$1" "$2" <<'PY'
import smtplib, ssl, socket, sys
from email.message import EmailMessage
env_file, subject, body = sys.argv[1:4]
env = {}
for line in open(env_file, encoding="utf-8"):
    line = line.strip()
    if not line or line.startswith("#") or "=" not in line:
        continue
    k, v = line.split("=", 1)
    v = v.split(" #", 1)[0].strip().strip("\"'")
    env[k.strip()] = v
host = env["INVENTREE_EMAIL_HOST"]
port = int(env.get("INVENTREE_EMAIL_PORT", "587"))
user = env["INVENTREE_EMAIL_USERNAME"]
msg = EmailMessage()
msg["From"] = env.get("INVENTREE_EMAIL_SENDER") or user
msg["To"] = env["INVENTREE_ADMIN_EMAIL"]
msg["Subject"] = f"[{socket.gethostname()}] {subject}"
msg.set_content(body)
if env.get("INVENTREE_EMAIL_SSL", "").lower() in ("true", "1", "yes"):
    s = smtplib.SMTP_SSL(host, port, timeout=60, context=ssl.create_default_context())
else:
    s = smtplib.SMTP(host, port, timeout=60)
    if env.get("INVENTREE_EMAIL_TLS", "").lower() in ("true", "1", "yes"):
        s.starttls(context=ssl.create_default_context())
with s:
    s.login(user, env["INVENTREE_EMAIL_PASSWORD"])
    s.send_message(msg)
print("mail sent to", msg["To"])
PY
}

# log the error, mail it (with the last log lines), and stop; nothing is pruned
fail() {
    log "ERROR: $*"
    body="$(log "ERROR: $*")"$'\n\n'"Last lines of $LOG_FILE:"$'\n'"$(tail -n 30 "$LOG_FILE" 2>/dev/null)"
    mail_failure "InvenTree backup FAILED" "$body" 2>&1 | while read -r l; do log "mail: $l"; done
    exit 1
}

if [ "${1:-}" = "--test-mail" ]; then
    mail_failure "InvenTree backup mail test" "Test of the failure mail from inventree-backup.sh; no backup was made." \
        2>&1 | while read -r l; do log "mail: $l"; done
    exit 0
fi

# fstab mounts the HDD with nofail; if it is missing, the backup would land on the NVM
mountpoint -q "$MOUNT" || fail "$MOUNT is not mounted; no backup, nothing pruned"
cd "$BACKUP_DIR" || fail "cannot cd to $BACKUP_DIR"

if [ $DRY = 0 ]; then
    log "backup start"
    if ! (cd "$COMPOSE_DIR" && docker compose exec -T inventree-server invoke backup); then
        fail "invoke backup failed; nothing pruned"
    fi
    # both files of this run must be there (written in the last hour)
    if [ -z "$(find . -maxdepth 1 -name 'InvenTree-db-*.psql.bin.gz' -mmin -60)" ] ||
       [ -z "$(find . -maxdepth 1 -name 'InvenTree-media-*.tar.gz' -mmin -60)" ]; then
        fail "no new backup files in $BACKUP_DIR; nothing pruned"
    fi
    log "backup done"
fi

# local dates that have a backup, newest first
mapfile -t days < <(for f in InvenTree-*; do [ -e "$f" ] && date -r "$f" +%F; done | sort -ru)
keep=" "
for d in "${days[@]:0:KEEP_DAILY}"; do keep+="$d "; done
n=0
for d in "${days[@]}"; do
    if [ "$(date -d "$d" +%u)" = 7 ] && [ $n -lt $KEEP_SUNDAYS ]; then keep+="$d "; n=$((n + 1)); fi
done

deleted=0
for f in InvenTree-*; do
    [ -e "$f" ] || continue
    case "$keep" in *" $(date -r "$f" +%F) "*) continue ;; esac
    if [ $DRY = 1 ]; then
        log "would delete $f"
    else
        rm -f -- "$f" && log "deleted $f"
    fi
    deleted=$((deleted + 1))
done
log "prune: ${#days[@]} days with backups, kept:${keep}, $deleted files $([ $DRY = 1 ] && echo 'would be ')deleted"
EOF
chmod +x ~/bin/inventree-backup.sh

# try it: a test mail, the dry run lists what would be pruned (nothing yet), then one real run
~/bin/inventree-backup.sh --test-mail
~/bin/inventree-backup.sh --dry-run
~/bin/inventree-backup.sh
ls -la /srv/samba-share/inventree-backup

# install the cron entry (03:00 every day; appends to any existing crontab, no editor needed)
(crontab -l 2>/dev/null; echo '0 3 * * * $HOME/bin/inventree-backup.sh >> $HOME/inventree-backup.log 2>&1') | crontab -
crontab -l

# check after a night or two
tail -n 20 ~/inventree-backup.log
```

Notes:

- The backup files are root-owned, but the backup dir is owned by rsutherland, so the script can delete them
  without sudo (and so can Samba).
- Failure mail (since 2026-12-03): every error path (HDD not mounted, backup dir missing, `invoke backup` failed,
  no new backup files) logs the error, mails it with the last 30 log lines to `INVENTREE_ADMIN_EMAIL`, and exits
  without pruning. The mail is sent from the host by `python3` (`smtplib`) with the `INVENTREE_EMAIL_*` settings
  read from the InvenTree `.env` (see 1b), not through InvenTree, so it still works when InvenTree is down.
  The mail result is logged as `mail: ...` (a Python traceback there means the mail failed too).
- No mail is sent when the backup works, and none if the script never runs (machine off, cron entry gone), so
  still look at the log now and then, and check the share holds a backup from last night.
- `docker compose exec` needs the stack running. If InvenTree is down at 03:00 (e.g. mid-update), that night is
  logged as a failed backup (and mailed) and nothing is pruned.
- Remove the schedule with `crontab -l | grep -v inventree-backup.sh | crontab -`.
### k. HTTPS (Caddy internal CA)

Why: on plain http the browser login (password, session cookie) and the API token cross the LAN in the clear, where
a compromised router or switch can read them. Caddy (the `inventree-proxy` container) does the TLS; InvenTree
itself still talks plain http inside the docker network.

How it works: Caddy only enables TLS for a site address that starts with `https://`. With
`INVENTREE_SITE_URL="http://inventree.local"` it listened on 443 without TLS, so https handshakes failed (log:
`server is listening only on the HTTP port, so no automatic HTTPS will be applied`). For `.local` names (also
`localhost`, IPs, `.internal`, `.home.arpa`) Caddy can't get a public certificate, so it makes its own local CA
(root valid ~10 years, intermediate and the server certificate renewed automatically) and redirects http to https.
Each client must trust that root once. Alternative not used: a real domain with a Let's Encrypt certificate via the
DNS-01 challenge (no CA to install, but needs a custom Caddy build with a DNS-provider plugin and an API token).

1. `.env`: switch the site URL to https and mark the cookies secure (only sent over https):

    ```conf
    INVENTREE_SITE_URL="https://inventree.local"
    INVENTREE_SESSION_COOKIE_SECURE=True
    ```

    `INVENTREE_USE_X_FORWARDED_PROTO=True` (already in the template) lets Django see that the request came in by
    https. CSRF trusted origins come from the site URL, so nothing else is needed.

2. Recreate the containers (`up -d` re-reads `.env`; the proxy picks up the new site URL) and check Caddy:

    ```bash
    cd ~/git/InvenTree/contrib/container
    docker compose up -d
    docker compose logs --tail 40 inventree-proxy | grep -iE "tls|certificate|pki|error"
    ```

    Expect lines about the local CA (`pki`) and a certificate obtained for `inventree.local`. A warning that Caddy
    could not install its root into the container's trust store is harmless.

3. Export the root certificate (public; the private key `root.key` stays on the server in the root-owned
   `inventree-data/caddy/pki/authorities/local/`):

    ```bash
    docker compose cp inventree-proxy:/data/caddy/pki/authorities/local/root.crt ~/caddy-inventree-root.crt
    openssl x509 -in ~/caddy-inventree-root.crt -noout -subject -enddate   # name and expiry (~10 years)
    # keep a copy on the HDD share
    cp ~/caddy-inventree-root.crt /srv/samba-share/inventree-backup/
    ```

    The CA lives only in `inventree-data/caddy/` (not in the nightly InvenTree backup). If it is lost (e.g. the nuke
    in i.) Caddy makes a new CA and every client has to import the new root.

4. Trust the root on Ubuntu (each machine that runs the `api/` scripts against prod; Ubuntu's `python3-requests`
   uses the system store `/etc/ssl/certs/ca-certificates.crt`, so no `REQUESTS_CA_BUNDLE` is needed).
   `sudo` asks for a password, so run it from a terminal, not from a script (`-t` gives ssh a terminal):

    ```bash
    ssh -t rsutherland@inventree.local 'sudo cp ~/caddy-inventree-root.crt /usr/local/share/ca-certificates/caddy-inventree.crt && sudo update-ca-certificates'
    # should end with "1 added, 0 removed; done."
    ```

    On another Ubuntu machine (e.g. dev, if scripts there push to prod), copy the file first, then the same two `sudo`
    commands there:

    ```bash
    scp rsutherland@inventree.local:caddy-inventree-root.crt ~/
    ```

    Write down the thumbprints of the root on the Linux side; they are what Windows must show in step 5. A file
    copied over the network can't vouch for itself, so compare against this output (read on the server):

    ```bash
    # SHA-256 (no colons, the format PowerShell prints in step 5)
    openssl x509 -in ~/caddy-inventree-root.crt -noout -fingerprint -sha256 | cut -d= -f2 | tr -d :
    # SHA-1 (the "Thumbprint" in the Windows security warning and in certmgr.msc)
    openssl x509 -in ~/caddy-inventree-root.crt -noout -fingerprint -sha1 | cut -d= -f2 | tr -d :
    ```

    Check: `. ~/.profile` then the python line in step 7 prints `200` (before the import it fails with
    `CERTIFICATE_VERIFY_FAILED`). Undo: `sudo rm /usr/local/share/ca-certificates/caddy-inventree.crt &&
    sudo update-ca-certificates --fresh`.

5. Trust the root on Windows, in PowerShell (current user store, no admin needed):

    ```powershell
    scp rsutherland@inventree.local:caddy-inventree-root.crt $HOME\Downloads\
    # must match the SHA-256 from step 4
    (New-Object System.Security.Cryptography.X509Certificates.X509Certificate2 "$HOME\Downloads\caddy-inventree-root.crt").GetCertHashString('SHA256')
    Import-Certificate -FilePath $HOME\Downloads\caddy-inventree-root.crt -CertStoreLocation Cert:\CurrentUser\Root
    ```

    `Import-Certificate` pops up a security warning naming "Caddy Local Authority - <year> ECC Root" with a
    Thumbprint (sha1); it must match the SHA-1 from step 4, then click Yes. Restart the browser and open
    `https://inventree.local` (the padlock's certificate viewer shows the same issuer).

    Edge and Chrome use the Windows store. Firefox does too when `security.enterprise_roots.enabled` is true
    (`about:config`); otherwise import it in Firefox settings > Certificates. List it with
    `Get-ChildItem Cert:\CurrentUser\Root | Where-Object Subject -like '*Caddy*'`; remove it with
    `... | Remove-Item` (or `certmgr.msc`, Trusted Root Certification Authorities).
    Note: a trusted root is trusted for any site name, so the `root.key` on prod must stay private.
    Done on the owner's Windows PC 2026-12-04.

6. Point the scripts at https (`~/.profile` on prod; on plain http the token is sent before the redirect):

    ```bash
    export INVENTREE_URL='https://inventree.local/'
    ```

7. Test (no `-k`, so certificate checks are on):

    ```bash
    curl -s https://inventree.local/api/ | head -c 200       # API root over https
    curl -sI http://inventree.local/ | head -3               # 308 redirect to https
    . ~/.profile && python3 -c "import os,requests; print(requests.get(os.environ['INVENTREE_URL']+'api/user/me/', headers={'Authorization':'Token '+os.environ['INVENTREE_TOKEN']}).status_code)"   # 200
    ```

8. Change the admin password and make a new API token (both have crossed the LAN in the clear); put the new token
   in `~/.profile` and delete the old one (admin > Users > API tokens, or the user settings page).

Undo: set the site URL back to `http://inventree.local`, remove `INVENTREE_SESSION_COOKIE_SECURE`, `docker compose up -d`.
