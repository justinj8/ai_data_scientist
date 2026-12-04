#!/bin/sh
# Runs as root. In public mode, firewall the analysis kernels (uids 2000-2015, the kernel0..kernel15 users) so
# they reach nothing but the app's data bridge on 127.0.0.1:<app port>; then run the app as "adsci".
# Fails closed: if a rule can't be installed, the container exits instead of serving.
set -eu

KERNEL_UIDS=2000-2015

# Ask the app's own settings, so "1", "True" etc. count as public exactly as they do for the app.
config=$(python -c 'from adsci.config import Settings; s = Settings(); print("public" if s.public else "local", s.port)')
mode=${config% *}
port=${config#* }

if [ "$mode" = public ]; then
    # -I keeps these ahead of any rule already in the chain.
    iptables -I OUTPUT 1 -o lo -p tcp --dport "$port" -d 127.0.0.1 -m owner --uid-owner "$KERNEL_UIDS" -j ACCEPT
    # Replies to the app's Jupyter connections into the kernel, on loopback only: a kernel listening on another
    # address can't answer anyone (traffic to the container's own address also runs over lo, hence -d).
    iptables -I OUTPUT 2 -o lo -d 127.0.0.1 -m owner --uid-owner "$KERNEL_UIDS" -m conntrack --ctdir REPLY -j ACCEPT
    iptables -I OUTPUT 3 -m owner --uid-owner "$KERNEL_UIDS" -j REJECT
    # Without IPv6 in the kernel there is nothing to block; with it, ip6tables must work or we stop here.
    if [ -e /proc/net/if_inet6 ]; then
        ip6tables -I OUTPUT 1 -o lo -d ::1 -m owner --uid-owner "$KERNEL_UIDS" -m conntrack --ctdir REPLY -j ACCEPT
        ip6tables -I OUTPUT 2 -m owner --uid-owner "$KERNEL_UIDS" -j REJECT
    else
        echo "entrypoint: IPv6 is off in this kernel; no ip6tables rules needed" >&2
    fi
    echo "entrypoint: public mode; kernels may only reach 127.0.0.1:$port" >&2
fi

# A fresh volume mounts over /app/data owned by root; hand it to the app user (the build-time chown is hidden).
chown adsci:adsci /app/data
chmod 700 /app/data

# Docker set HOME for root; the app's home is /home/adsci.
export HOME=/home/adsci
exec setpriv --reuid=adsci --regid=adsci --init-groups "$@"
