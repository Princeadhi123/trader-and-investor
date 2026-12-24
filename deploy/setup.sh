#!/bin/bash
# Prepares an Ubuntu server and starts the engine there. It can be run again at any time.
#
#   sudo bash deploy/setup.sh https://203.0.113.10          a server of its own
#   sudo bash deploy/setup.sh https://203.0.113.10:8443     next to another program that has port 443 already
#
# The port above has to be open in the firewall, and port 80 for the free certificate. If the server has a certificate for the
# address already, from another program, that one is used and port 80 is left alone.
set -euo pipefail

address="${1:-}"
if [[ ! "$address" =~ ^https://([a-z0-9.-]+)(:([0-9]{1,5}))?$ ]]; then
    echo "Say the address you will type into the browser:  sudo bash deploy/setup.sh https://203.0.113.10"; exit 1
fi
name="${BASH_REMATCH[1]}"; port="${BASH_REMATCH[3]:-443}"
user="${SUDO_USER:-}"
if [[ $EUID -ne 0 || -z "$user" || "$user" == root ]]; then
    echo "Run this with sudo, as the normal user the engine will belong to."; exit 1
fi
folder="$(cd "$(dirname "$0")/.." && pwd)"
cert="/etc/letsencrypt/live/$name"
fill() { sed -e "s|@USER@|$user|g" -e "s|@FOLDER@|$folder|g" -e "s|@NAME@|$name|g" -e "s|@PORT@|$port|g" -e "s|@CERT@|$cert|g" -e "s|@ADDRESS@|$address|g" "$folder/deploy/$1"; }

echo "== What is here already"
if ! python3 -c 'import sys; sys.exit(not (3, 11) <= sys.version_info[:2] <= (3, 13))'; then
    echo "This server has $(python3 --version), but the engine needs 3.11 to 3.13 (Ubuntu 24.04 has 3.12). Nothing was changed."; exit 1
fi
free() {                                               # free PORT, or taken only by the program named second
    local by; by="$(ss -ltnpH "sport = :$1" | grep -v "\"$2\"" || true)"
    if [[ -n "$by" ]]; then echo "Port $1 is used by another program, so nothing was changed:"; echo "$by"; exit 1; fi
}
certificate() {                                        # the folder of a valid certificate for this address, if there is one
    local file kind=-checkhost; if [[ "$name" =~ ^[0-9.]+$ ]]; then kind=-checkip; fi
    for file in /etc/letsencrypt/live/*/fullchain.pem; do
        if [[ -f "$file" ]] && openssl x509 -in "$file" -noout -checkend 0 > /dev/null && openssl x509 -in "$file" -noout "$kind" "$name" | grep -q 'does match'; then
            dirname "$file"; return
        fi
    done
}
found="$(certificate)"
if [[ -n "$found" ]]; then cert="$found"; echo "Using the certificate in $cert"; else free 80 nginx; fi
free "$port" nginx
if ! systemctl is-active -q trader; then free 8010 none; fi
others="$(grep -lE "^\s*listen\s+([^;]*:)?$port\b" /etc/nginx/sites-enabled/* /etc/nginx/conf.d/* 2>/dev/null | grep -vE '/(trader|default)$' || true)"
if [[ -n "$others" ]]; then
    echo "Another website on this server has port $port, so nothing was changed: $others"
    echo "Choose another port and open it in the firewall:  sudo bash deploy/setup.sh https://$name:8443"; exit 1
fi

echo "== Packages"
apt-get update -q
# SUSPEND: without it Ubuntu may restart services of other programs after an installation
DEBIAN_FRONTEND=noninteractive NEEDRESTART_SUSPEND=1 apt-get install -y -q python3-venv libgomp1 nginx fail2ban

echo "== Python libraries"
cd "$folder/backend"
[[ -x venv/bin/python ]] || sudo -u "$user" python3 -m venv venv
sudo -u "$user" venv/bin/python -m pip install -q -r requirements.txt

echo "== Settings"
sudo -u "$user" mkdir -p data
[[ -f .env ]] || sudo -u "$user" cp .env.example .env
grep -q '^PUBLIC_ADDRESS=' .env || printf '\nPUBLIC_ADDRESS=\n' >> .env
sed -i "s|^PUBLIC_ADDRESS=.*|PUBLIC_ADDRESS=$address|" .env
chown "$user:$user" .env
chmod 600 .env
chmod 700 . data

if command -v ufw > /dev/null && ufw status | grep -q '^Status: active'; then
    ufw allow 80/tcp > /dev/null; ufw allow "$port/tcp" > /dev/null
fi

echo "== Certificate"
mkdir -p /var/www/letsencrypt
shipped="$(dpkg-query -W -f='${Conffiles}' nginx-common | awk '$1 == "/etc/nginx/sites-available/default" {print $2}')"
if [[ -e /etc/nginx/sites-enabled/default && "$(md5sum < /etc/nginx/sites-enabled/default | cut -d' ' -f1)" == "$shipped" ]]; then
    rm /etc/nginx/sites-enabled/default                # Ubuntu's example page, but never a page of yours
fi
if [[ -z "$found" ]] && ! grep -lE '^\s*listen\s+(\[::\]:)?80\b' /etc/nginx/sites-enabled/* 2>/dev/null | grep -qv '/trader-port80$'; then
    fill nginx-port80.conf > /etc/nginx/sites-available/trader-port80
    ln -sf /etc/nginx/sites-available/trader-port80 /etc/nginx/sites-enabled/trader-port80
fi
nginx -t -q
systemctl enable -q nginx
systemctl reload-or-restart nginx
if [[ -z "$found" ]]; then
    command -v certbot > /dev/null || snap install --classic certbot
    if [[ "$name" =~ ^[0-9.]+$ ]]; then what=(--preferred-profile shortlived --ip-address "$name"); else what=(-d "$name"); fi
    # It asks for your e-mail address and whether you accept the terms of Let's Encrypt
    certbot certonly --webroot -w /var/www/letsencrypt "${what[@]}" --cert-name "$name"
fi
# After every renewal, whoever asked for the certificate, the web server has to read the new one
mkdir -p /etc/letsencrypt/renewal-hooks/deploy
printf '#!/bin/sh\nexec /usr/bin/systemctl reload nginx\n' > /etc/letsencrypt/renewal-hooks/deploy/trader
chmod 755 /etc/letsencrypt/renewal-hooks/deploy/trader

echo "== Web server, login guard and engine"
fill nginx.conf > /etc/nginx/sites-available/trader
ln -sf /etc/nginx/sites-available/trader /etc/nginx/sites-enabled/trader
nginx -t -q
systemctl reload nginx
touch /var/log/nginx/trader.log
fill fail2ban-filter.conf > /etc/fail2ban/filter.d/trader-login.conf
fill fail2ban-jail.conf > /etc/fail2ban/jail.d/trader.conf
systemctl enable -q fail2ban
systemctl restart fail2ban
fill trader.service > /etc/systemd/system/trader.service
systemctl daemon-reload
if systemctl is-active -q trader; then systemctl restart trader; fi

echo
echo "Ready. What is left, in $folder/backend:"
echo "  1. your keys:      deploy/keys.ps1 on your own computer, or: nano .env"
echo "  2. your accounts:  venv/bin/python main.py --unpack ~/accounts.zip"
echo "  3. a password:     venv/bin/python main.py --set-password"
echo "  4. start it:       sudo systemctl enable --now trader"
echo "Then open $address"
