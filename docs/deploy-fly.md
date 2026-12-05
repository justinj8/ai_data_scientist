# Deploy the public demo on Fly.io

These are your steps, in order. Nothing here is run for you. The app runs in public mode: every visitor gets an isolated workspace and brings their own model API key, so you only pay for the machine (about 4 GB, `shared-cpu-2x`, stopped automatically when idle).

## 1. Pick an app name

The app is named `apollo-ai-data-scientist` (lowercase, since Fly names become a web address: apollo-ai-data-scientist.fly.dev). Fly app names are global; if `fly launch` says it is taken, pick another and change it in these three lines of `fly.toml`, all with the same name:

- `app = "apollo-ai-data-scientist"`
- `ADSCI_ALLOWED_HOSTS = '["apollo-ai-data-scientist.fly.dev"]'`
- `Host = "apollo-ai-data-scientist.fly.dev"` (the health check must send the allowed host)

Alternatively pass `--name` in step 3, then still update the last two lines to match.

## 2. Install the CLI and sign in

```bash
brew install flyctl
fly auth login
```

This opens a browser to create or log into your Fly account. A payment method is required to run machines.

## 3. Create the app (no deploy yet)

```bash
fly launch --no-deploy --copy-config
```

It reads the checked-in `fly.toml`. Answer the prompts with the app name from step 1 and say no to Postgres/Redis. Expect "Your app is ready" and no build.

## 4. Create the data volume

```bash
fly volumes create adsci_data --size 5 --region iad
```

This is the persistent disk mounted at `/app/data`. Expect a volume listed as `adsci_data`.

## 5. Set the secret

```bash
fly secrets set ADSCI_SECRET_KEY=$(python3 -c 'import secrets;print(secrets.token_urlsafe(32))')
```

This generates a random key on your machine and stores it only in Fly, so you never see it and there is nothing to keep. It signs visitors' cookies and encrypts the credential store; never commit it. If it is ever lost or leaked, set a new one with the same command: visitors' cookies reset (they get a fresh workspace) and any stored credentials must be entered again.

## 6. Deploy

```bash
fly deploy
```

Builds the Docker image remotely and starts one machine. The first build takes several minutes. Expect "Visit your newly deployed app at https://<app>.fly.dev/".

Memory: the machine has 4 GB for the app and every analysis kernel together. When it runs out, the Linux OOM killer stops a kernel (each one marks itself first in line), not the app; that visitor's kernel restarts and the variables it held are gone.

## 7. First deploy check

```bash
curl -s -o /dev/null -w "%{http_code}\n" https://<app>.fly.dev/api/workspaces
```

Expect `200`. If you get `403`, Fly's proxy reaches the app from a local-looking address and the app treats visitors as local. Tell the developer: `backend/src/adsci/app/boundary.py` needs a change to treat requests carrying `Fly-Client-IP` as external. Do not share the URL until this answers 200.

## 8. Smoke checks

Replace `<app>` with your app name.

- `curl https://<app>.fly.dev/api/config` returns `{"public":true,"demo_db":true}`.
- `curl -s -o /dev/null -w "%{http_code}\n" https://<app>.fly.dev/api/credentials` prints `404`.
- Open the site in two different browsers (or one normal and one private window): each shows its own, different workspace.
- In one of them, add your own API key, load the sample data and ask: "Use Python to load the orders table with sql() and tell me the median order revenue." The answer should show a Python step that ran without an error. That step reads the data through the kernel's data bridge, so this proves the bridge works behind the firewall (the briefing alone doesn't: it runs inside the app).
- Click **+**, then **Connect a database**, then **Connect sample**. `retail_postgres` appears with three tables:
  the read-only sample Postgres runs inside the same machine, on 127.0.0.1 only.
- In the same sheet, type `10.0.0.5` as the host and click **Test connection**. Expect "a private or local address":
  visitors can connect their own databases, but only ones on the public internet. Their passwords are used while the
  machine is awake and never written to disk; after it sleeps, the source asks for the password again.
- Check the firewall. The tests need the app's port, so they run on a one-off machine from the deployed image
  (the live app keeps serving):

  ```bash
  IMG=$(fly machines list --json | python3 -c "import json,sys;print(json.load(sys.stdin)[0]['config']['image'])")
  fly machine run "$IMG" --name egress-check --vm-memory 2048 --restart no -e ADSCI_PUBLIC=true -e ADSCI_DEMO_DB=true \
    -e ADSCI_EGRESS_TEST=1 \
    --entrypoint /entrypoint.sh -- sh -c "cd /app/backend && .venv/bin/pytest -m egress -q -p no:cacheprovider"
  fly logs --no-tail --machine <the id it printed> | grep passed
  fly machine destroy <the id> --force
  ```

  Expect `10 passed`: kernels get no internet, no DNS, no serving off loopback and no sample database, while the data
  bridge still works; the app itself can't open connections into private networks; the sample database answers and
  refuses writes.

## Deploy on every push to main

`.github/workflows/fly-deploy.yml` deploys main after CI passes on the same commit (or on demand from the Actions
tab). It needs one repository secret, a deploy token scoped to this app only. Create it and store it in GitHub in one
step, so the token never appears on screen:

```bash
fly tokens create deploy --expiry 8760h | gh secret set FLY_API_TOKEN --repo justinj8/ai_data_scientist
```

The token expires in a year; run the same command again to replace it. To pause automatic deploys, disable the
workflow in the Actions tab.

## Logs

```bash
fly logs
```

Streams the app output. Add `-a <app>` if you are outside the project folder.

## Stop or remove it

- Pause without deleting: `fly scale count 0`. Resume with `fly scale count 1`.
- Destroy everything (app, machines, volume and all stored data; this cannot be undone): `fly apps destroy <app>`.

## Cost

You pay only for the machine and the 5 GB volume (the Free plan allows volumes up to 5 GB). With auto-stop the machine sleeps when nobody is using it and wakes on the next request (a short cold start). Model usage is on each visitor's own API key, not yours.
