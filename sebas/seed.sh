#!/bin/sh
# Runs as root at boot (s6-overlay cont-init, before the image's own 01-hermes-setup).
# /opt/data is a tmpfs, so it starts empty on every boot. Copy the git-tracked config into it:
# Hermes rewrites config.yaml in place (atomic rename), which a read-only bind mount refuses.
# Then hand the two persistent mount points (memories, WhatsApp pairing) to the hermes user.
set -eu

uid=$(id -u hermes)
gid=$(id -g hermes)

install -o "$uid" -g "$gid" -m 0640 /etc/sebas/config.yaml /opt/data/config.yaml
install -o "$uid" -g "$gid" -m 0644 /etc/sebas/SOUL.md /opt/data/SOUL.md

# Docker creates the volume mount points (and their parents) as root.
for d in /opt/data/memories /opt/data/whatsapp /opt/data/whatsapp/session; do
  install -d -o "$uid" -g "$gid" -m 0700 "$d"
done

echo "[sebas] seeded config.yaml and SOUL.md from /etc/sebas"
