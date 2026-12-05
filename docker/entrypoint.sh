#!/bin/sh
# Runs as root. In public mode, firewall the analysis kernels (uids 2000-2015, the kernel0..kernel15 users) so
# they reach nothing but the app's data bridge on 127.0.0.1:<app port>, and keep the app itself (uid 1000) off
# private networks, since visitors choose the databases it connects to. Optionally start the sample database.
# Then run the app as "adsci". Fails closed: if the rules can't be installed, the container exits (set -e).
set -eu

KERNEL_UIDS=2000-2015
APP_UID=$(id -u adsci)

# Ask the app's own settings, so "1", "True" etc. count exactly as they do for the app.
config=$(python -c 'from adsci.config import Settings; s = Settings()
print("public" if s.public else "local", s.port, "demo_db" if s.demo_db else "no_demo_db")')
mode=$(echo "$config" | cut -d' ' -f1)
port=$(echo "$config" | cut -d' ' -f2)
demo_db=$(echo "$config" | cut -d' ' -f3)
# Fail closed: anything unexpected here must not skip the firewall or open a rule for the wrong port.
case "$mode" in
    public|local) ;;
    *) echo "entrypoint: could not read the app's mode (got '$mode')" >&2; exit 1 ;;
esac
case "$port" in
    ''|*[!0-9]*) echo "entrypoint: could not read the app's port (got '$port')" >&2; exit 1 ;;
esac
case "$demo_db" in
    demo_db|no_demo_db) ;;
    *) echo "entrypoint: could not read the app's sample database setting (got '$demo_db')" >&2; exit 1 ;;
esac

if [ "$mode" = public ]; then
    dns_rules=""
    for ns in $(awk '$1 == "nameserver" { print $2 }' /etc/resolv.conf); do
        case "$ns" in
            *:*) family=ip6 ;;
            *.*.*.*) family=ip ;;
            *) echo "entrypoint: unexpected nameserver '$ns' in /etc/resolv.conf" >&2; exit 1 ;;
        esac
        dns_rules="$dns_rules        meta skuid $APP_UID $family daddr ${ns%%%*} meta l4proto { tcp, udp } th dport 53 accept
"
    done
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
        # The app: DNS to the configured resolvers, then no new connections into private or link-local ranges
        # (Fly's private network and metadata, the host's LAN). The app checks visitors' hosts itself; this is
        # the backstop. Loopback stays open (kernels, the sample database) and replies to the proxy are untouched.
$dns_rules
        meta skuid $APP_UID ct state new ip daddr { 0.0.0.0/8, 10.0.0.0/8, 100.64.0.0/10, 169.254.0.0/16, 172.16.0.0/12, 192.168.0.0/16 } reject
        meta skuid $APP_UID ct state new ip6 daddr { fc00::/7, fe80::/10 } reject
    }
}
EOF
    echo "entrypoint: public mode; kernels may only reach 127.0.0.1:$port; the app can't reach private networks" >&2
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

# The sample database (visitors connect to it with one click): read-only, on 127.0.0.1 only, small. If it
# doesn't start, the app still serves and the sample database button reports it as unavailable.
if [ "$demo_db" = demo_db ]; then
    if setpriv --reuid=postgres --regid=postgres --init-groups /usr/local/lib/adsci-pgbin/pg_ctl \
        -D "$ADSCI_DEMO_PGDATA" -l "$ADSCI_DEMO_PGDATA/server.log" -w -t 30 -o "-c listen_addresses=127.0.0.1 \
        -c port=5432 -c unix_socket_directories='' -c shared_buffers=16MB -c max_connections=50 -c work_mem=4MB" \
        start >/dev/null; then
        echo "entrypoint: sample database on 127.0.0.1:5432" >&2
    else
        echo "entrypoint: the sample database did not start; see $ADSCI_DEMO_PGDATA/server.log" >&2
    fi
fi

# Docker set HOME for root; the app's home is /home/adsci.
export HOME=/home/adsci
# Nothing the app starts (sudo included) may get NET_ADMIN or NET_RAW back, so no kernel can undo the firewall.
exec setpriv --reuid=adsci --regid=adsci --init-groups --bounding-set -net_admin,-net_raw "$@"
