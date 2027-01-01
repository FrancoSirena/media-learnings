#!/usr/bin/env bash
# Grant passwordless sudo for pi's coding agent, scoped to apt/apt-get/systemctl.
# Run as root:  sudo bash ~/pi-agent-sudo-setup.sh
set -euo pipefail

FILE=/etc/sudoers.d/franco_sirena-pi-agent

cat > "$FILE" <<'EOF'
franco_sirena ALL=(ALL) NOPASSWD: /usr/bin/apt, /usr/bin/apt-get, /usr/bin/systemctl
EOF

chmod 440 "$FILE"
visudo -c

echo
echo "Done. Verify with:  sudo -n -l"
