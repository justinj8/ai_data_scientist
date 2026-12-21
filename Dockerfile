# --- Frontend build -----------------------------------------------------------
FROM node:22-alpine AS web
WORKDIR /web
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

# --- Backend runtime ----------------------------------------------------------
FROM python:3.12-slim
COPY --from=ghcr.io/astral-sh/uv:0.9.7 /uv /uvx /bin/
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy PYTHONUNBUFFERED=1
WORKDIR /app

# Dependencies first, for layer caching. Dev tools are included so the egress test runs in the image.
# The source tree is read-only for the app user, so pytest keeps no cache there.
ENV PYTEST_ADDOPTS="-p no:cacheprovider"
COPY backend/pyproject.toml backend/uv.lock backend/README.md backend/.python-version ./backend/
RUN cd backend && uv sync --frozen --no-install-project
COPY backend/ ./backend/
RUN cd backend && uv sync --frozen

ENV PATH="/app/backend/.venv/bin:$PATH"
# UV_COMPILE_BYTECODE covers the installed packages but not the app's own (editable) source, which the app user can't
# write to: without this it would be recompiled in memory on every start of the app and of every analysis kernel.
RUN python -m compileall -q backend/src
COPY sample_data/ ./sample_data/
RUN python sample_data/generate.py

# The sample database: a read-only Postgres with the same retail data, baked into the image. The entrypoint
# starts it on 127.0.0.1 only when ADSCI_DEMO_DB is set; visitors connect to it with one click.
ENV ADSCI_DEMO_PGDATA=/var/lib/adsci-demo-db
RUN mkdir -p /etc/postgresql-common && echo 'create_main_cluster = false' > /etc/postgresql-common/createcluster.conf \
 && apt-get update && apt-get install -y --no-install-recommends postgresql && rm -rf /var/lib/apt/lists/* \
 && PGBIN=$(ls -d /usr/lib/postgresql/*/bin) && ln -s "$PGBIN" /usr/local/lib/adsci-pgbin \
 && mkdir -p "$ADSCI_DEMO_PGDATA" && chown postgres:postgres "$ADSCI_DEMO_PGDATA" \
 && setpriv --reuid=postgres --regid=postgres --init-groups "$PGBIN/initdb" -D "$ADSCI_DEMO_PGDATA" -U postgres \
      --auth-local=peer --auth-host=scram-sha-256 --no-instructions >/dev/null \
 && setpriv --reuid=postgres --regid=postgres --init-groups "$PGBIN/pg_ctl" -D "$ADSCI_DEMO_PGDATA" -w \
      -o "-c listen_addresses='' -c unix_socket_directories=/tmp" start >/dev/null \
 && psql() { setpriv --reuid=postgres --regid=postgres --init-groups "$PGBIN/psql" -h /tmp -U postgres -v ON_ERROR_STOP=1 -q "$@"; } \
 && psql -c "CREATE DATABASE retail" \
 && sed 's#/seed/#/app/sample_data/out/#' sample_data/postgres/init.sql | psql -d retail \
 && psql -c "REVOKE ALL ON DATABASE postgres, template1 FROM PUBLIC" \
      -c "ALTER ROLE analyst SET default_transaction_read_only = on" -c "ALTER ROLE analyst CONNECTION LIMIT 40" \
 && setpriv --reuid=postgres --regid=postgres --init-groups "$PGBIN/pg_ctl" -D "$ADSCI_DEMO_PGDATA" -w stop >/dev/null
COPY --from=web /web/dist ./frontend/dist

ENV ADSCI_HOST=0.0.0.0 \
    ADSCI_DATA_DIR=/app/data \
    ADSCI_SECRET_KEY_FILE=/app/data/secret.key \
    ADSCI_STATIC_DIR=/app/frontend/dist \
    ADSCI_SAMPLE_DIR=/app/sample_data/out
# The app runs as "adsci". Each running analysis kernel gets its own user (kernel0..kernel15) with a private
# group shared only with the app, so kernels can't read /app/data (credentials) or each other's files/processes.
# Kernel users have no persistent home: each kernel's HOME is its fresh session directory.
RUN apt-get update && apt-get install -y --no-install-recommends sudo procps nftables util-linux && rm -rf /var/lib/apt/lists/* \
 && groupadd adsci-kernel \
 && useradd --create-home --uid 1000 adsci \
 && for i in $(seq 0 15); do \
      useradd --no-create-home --home-dir /nonexistent --uid $((2000 + i)) --user-group --groups adsci-kernel kernel$i \
      && usermod --append --groups kernel$i adsci; \
    done \
 && mkdir -p /app/data /tmp/adsci-kernels && chown adsci /app/data /tmp/adsci-kernels \
 && chmod 700 /app/data && chmod 711 /tmp/adsci-kernels \
 && printf '%s\n' \
    'Defaults:adsci !requiretty, env_keep += "ADSCI_INTERNAL_URL ADSCI_SESSION_ID ADSCI_TOKEN ADSCI_PREVIEW_ROWS ADSCI_KERNEL_MEMORY_BYTES HOME IPYTHONDIR MPLCONFIGDIR PYTHONNOUSERSITE TMPDIR TEMP TMP"' \
    'adsci ALL=(%adsci-kernel) NOPASSWD: /app/backend/.venv/bin/python -m ipykernel_launcher -f *, /usr/bin/pkill -KILL -U *, /app/backend/.venv/bin/python -I -m adsci.kernel.tmpclean' \
    > /etc/sudoers.d/adsci-kernel && chmod 440 /etc/sudoers.d/adsci-kernel
ENV ADSCI_KERNEL_USERS='["kernel0","kernel1","kernel2","kernel3","kernel4","kernel5","kernel6","kernel7","kernel8","kernel9","kernel10","kernel11","kernel12","kernel13","kernel14","kernel15"]' \
    ADSCI_KERNEL_WORK_ROOT=/tmp/adsci-kernels
# The entrypoint starts as root to firewall the kernels in public mode, then runs the app as "adsci".
COPY --chmod=755 docker/entrypoint.sh /entrypoint.sh
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health')"
ENTRYPOINT ["/entrypoint.sh"]
CMD ["adsci"]
