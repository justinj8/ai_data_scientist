#!/bin/sh
# Runs as root. In public mode, firewall the analysis kernels (uids 2000-2015, the kernel0..kernel15 users) so
# they reach nothing but the app's data bridge on 127.0.0.1:<app port>; then run the app as "adsci".
# Fails closed: if the rules can't be installed, the container exits instead of serving (set -e).
set -eu

KERNEL_UIDS=2000-2015

# Ask the app's own settings, so "1", "True" etc. count as public exactly as they do for the app.
config=$(python -c 'from adsci.config import Settings; s = Settings(); print("public" if s.public else "local", s.port)')
mode=${config% *}
port=${config#* }
# Fail closed: anything unexpected here must not skip the firewall or open a rule for the wrong port.
case "$mode" in
    public|local) ;;
    *) echo "entrypoint: could not read the app's mode (got '$mode')" >&2; exit 1 ;;
esac
case "$port" in
    ''|*[!0-9]*) echo "entrypoint: could not read the app's port (got '$port')" >&2; exit 1 ;;
esac

if [ "$mode" = public ]; then
    # nftables matches the sending user natively (meta skuid). iptables' "-m owner" needs a kernel module that
    # Fly's kernel doesn't have. One inet table covers IPv4 and IPv6; nft -f loads it atomically or not at all.
    nft -f - <<EOF
table inet adsci_kernels {
    chain output {
        type filter hook output priority filter; policy accept;
        # The data bridge: the app's own port on loopback.
        meta skuid $KERNEL_UIDS oifname "lo" ip daddr 127.0.0.1 tcp dport $port accept
        # Replies to the app's Jupyter connections into the kernel, on loopback only: a kernel listening on another
        # address can't answer anyone (traffic to the machine's own address also runs over lo, hence daddr).
        meta skuid $KERNEL_UIDS oifname "lo" ip daddr 127.0.0.1 ct direction reply accept
        meta skuid $KERNEL_UIDS oifname "lo" ip6 daddr ::1 ct direction reply accept
        # Everything else a kernel sends, IPv4 or IPv6.
        meta skuid $KERNEL_UIDS reject
    }
}
EOF
    echo "entrypoint: public mode; kernels may only reach 127.0.0.1:$port" >&2
fi

# A fresh volume mounts over /app/data owned by root; hand it to the app user (the build-time chown is hidden).
chown adsci:adsci /app/data
chmod 700 /app/data

# When memory runs out, the kernel goes first, not the app: the app gives up some of its OOM score here (children
# inherit it) and each kernel raises its own to the maximum. Lowering it needs CAP_SYS_RESOURCE, which a Fly
# machine's root has and plain Docker's doesn't; without it the app keeps the default score.
if ! { echo -500 > /proc/self/oom_score_adj; } 2>/dev/null; then
    echo "entrypoint: could not lower the app's OOM score; kernels still raise theirs" >&2
fi

# Docker set HOME for root; the app's home is /home/adsci.
export HOME=/home/adsci
# Nothing the app starts (sudo included) may get NET_ADMIN or NET_RAW back, so no kernel can undo the firewall.
exec setpriv --reuid=adsci --regid=adsci --init-groups --bounding-set -net_admin,-net_raw "$@"
