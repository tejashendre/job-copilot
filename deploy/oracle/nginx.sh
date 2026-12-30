#!/usr/bin/env bash
# Puts Job Copilot behind the VPS's existing Nginx under one hostname, so the Cloudflare DNS record for it
# reaches the site. Safe to run again. Usage: sudo bash deploy/oracle/nginx.sh jobs.<your domain>
#
# Cloudflare connects to the VPS on port 443 when the zone's SSL mode is Full or Full (strict), the usual
# setting when the trading dashboard already serves 443. A site that only listens on 80 is then never
# reached: Nginx hands the request to the dashboard's 443 server instead. So this script also writes a
# 443 server, reusing the certificate the existing Nginx sites already use (a Cloudflare origin
# certificate covers every hostname of the zone). If no certificate is found it writes port 80 only and
# says so.
set -euo pipefail

HOST="${1:-}"
case "$HOST" in
  ""|*[!A-Za-z0-9.-]*) echo "usage: sudo bash deploy/oracle/nginx.sh <hostname> (letters, digits, dots, hyphens)"; exit 2;;
esac

SITES_AVAILABLE="${NGINX_SITES_AVAILABLE:-/etc/nginx/sites-available}"
SITES_ENABLED="${NGINX_SITES_ENABLED:-/etc/nginx/sites-enabled}"
CONF="$SITES_AVAILABLE/jobcopilot"

# First certificate pair used by another enabled site (never our own file).
CERT=""; KEY=""
for f in "$SITES_ENABLED"/* /etc/nginx/conf.d/*.conf; do
  [ -f "$f" ] || continue
  case "$(readlink -f "$f")" in "$(readlink -f "$CONF" 2>/dev/null || echo "$CONF")") continue;; esac
  c=$(grep -hE '^\s*ssl_certificate\s' "$f" | head -n1 | awk '{print $2}' | tr -d ';' || true)
  k=$(grep -hE '^\s*ssl_certificate_key\s' "$f" | head -n1 | awk '{print $2}' | tr -d ';' || true)
  if [ -n "$c" ] && [ -n "$k" ]; then CERT="$c"; KEY="$k"; break; fi
done

LOCATION='    client_max_body_size 1m;

    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_read_timeout 60s;
    }'

{
  echo "# Written by deploy/oracle/nginx.sh for $HOST. Run the script again instead of editing by hand."
  echo "server {"
  echo "    listen 80;"
  echo "    listen [::]:80;"
  echo "    server_name $HOST;"
  echo
  echo "$LOCATION"
  echo "}"
  if [ -n "$CERT" ]; then
    echo
    echo "server {"
    echo "    listen 443 ssl;"
    echo "    listen [::]:443 ssl;"
    echo "    server_name $HOST;"
    echo "    ssl_certificate $CERT;"
    echo "    ssl_certificate_key $KEY;"
    echo
    echo "$LOCATION"
    echo "}"
  fi
} > "$CONF.new"
mv "$CONF.new" "$CONF"
ln -sf "$CONF" "$SITES_ENABLED/jobcopilot"

if [ -n "$CERT" ]; then
  echo "nginx: $HOST on ports 80 and 443 (certificate $CERT)"
else
  echo "nginx: $HOST on port 80 only: no certificate found in the other Nginx sites."
  echo "  Cloudflare reaches it only with SSL mode Flexible, or add a Cloudflare origin certificate and run again."
fi

# Remembered for later deploys run without a hostname (deploy-oracle.yml reads it back).
if [ -d "${JC_HOME:-/srv/jobcopilot}" ]; then echo "$HOST" > "${JC_HOME:-/srv/jobcopilot}/hostname"; fi

if [ "${NGINX_SKIP_RELOAD:-}" != "1" ]; then
  if ! nginx -t; then
    # Never leave a broken file enabled: the VPS serves other sites, and their next reload would fail too.
    rm -f "$SITES_ENABLED/jobcopilot"
    echo "nginx -t failed with the Job Copilot site: it was disabled again, the other sites are untouched"
    exit 1
  fi
  systemctl reload nginx
fi
