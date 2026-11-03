#!/bin/sh
# Host firewall template (ufw). Run once as root after deployment approval:
#   sh deploy/host/firewall.sh 203.0.113.10/32
# SSH is allowed only from the operator CIDR; 80/443 are public for Caddy.
# Docker-published ports bypass ufw, so the release Compose file publishes only
# Caddy's 80/443; database and API stay on internal networks. Keep it that way.
set -eu
operator="${1:-}"
case "$operator" in
  ""|0.0.0.0/0|::/0)
    echo "Give the operator's own IP/CIDR; refusing to open SSH to everyone." >&2
    exit 2 ;;
esac
command -v ufw >/dev/null || { echo "Install ufw first (apt install ufw)." >&2; exit 2; }
ufw --force reset
ufw default deny incoming
ufw default allow outgoing
ufw limit from "$operator" to any port 22 proto tcp
ufw allow 80/tcp
ufw allow 443/tcp
ufw --force enable
ufw status verbose
