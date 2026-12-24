#!/bin/sh
# The container's own identity is made once and kept in /keys, so the office computer can
# recognise it after every restart.
set -e
[ -f /keys/ssh_host_ed25519_key ] || ssh-keygen -q -t ed25519 -N '' -f /keys/ssh_host_ed25519_key
touch /keys/authorized_keys
chown root:root /keys /keys/authorized_keys
chmod 755 /keys
chmod 644 /keys/authorized_keys
exec /usr/sbin/sshd -D -e
