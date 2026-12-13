# PDA Next

## TL;DR

To get started quickly with a simple deployment, execute the following commands on a *nix based system
with `bash` and `git` installed:

```
git clone https://github.com/PowerDNS-Admin/pda-next.git
cd pda-next
deployment/setup.sh
```

## Before You Deploy

The application reads its installation settings from `PDA_` environment variables, described in the
[Environment Configuration Guide](../configuration/settings/environment-settings.md). A production
deployment does not start, or answers every request with an error, until these are set:

| Setting | Why |
| --- | --- |
| `PDA_POWERDNS_API_URL`, `PDA_POWERDNS_API_KEY` | The PowerDNS client is built when the code is imported. Without the URL every command fails, `manage.py migrate` and `manage.py check` included. |
| `PDA_ALLOWED_HOSTS` | The production settings parse it as a JSON list, for example `'["pda.example.fi"]'`, and default to an empty list, which answers every request with a 400. |
| `PDA_SECRET_KEY` | Without it the application falls back to a hard-coded insecure key. |
| Database | The SQLite default writes to `/var/lib/pda/pda.db`, a path the container image does not contain. Either set `PDA_DB_ENGINE=postgresql` with the other `PDA_DB_*` variables, set `PDA_DB_URL` to a connection string, or mount a writable volume and point `PDA_DB_PATH` at it. |

### Database Migrations

The container image applies pending migrations on start-up: its entrypoint runs
`python manage.py migrate --noinput` and then execs the web server. Several replicas may start at
once, because Django locks each migration and a second runner finds nothing left to apply.

Set `PDA_SKIP_MIGRATIONS=1` to skip that step, for a deployment that applies migrations from a
separate job instead.

### Background Worker

No background worker is required: the project defines no Celery tasks yet. Celery is wired up and
takes its broker from `PDA_REDIS_URL` when Redis is configured, so a worker only becomes necessary
once a task is added.

When that happens, run one from the same image, skipping the entrypoint's migration step because
the web container already applies migrations:

```
docker run --env PDA_SKIP_MIGRATIONS=1 <image> celery -A pda worker --loglevel info
```

### HTTPS Redirects and Health Checks

The application redirects to HTTPS by default. Behind a TLS proxy that sends `X-Forwarded-Proto`
this is correct, but a probe that reaches the application over plain HTTP, such as a Kubernetes
health check, receives a 301 unless `PDA_SECURE_SSL_REDIRECT=False` is set.

## Deployment Guides

### Bare Metal

If you wish to deploy the application on bare metal, the project contains a plethora of guides for doing so.

Please refer to the
[Bare Metal Deployment Guides](https://github.com/PowerDNS-Admin/pda-next/blob/main/docs/wiki/deployment/bare-metal/README.md)
for an index of currently available guides.

### Docker

The project currently provides a few guides of common Docker deployment methods and templates.

Please refer to the
[Docker Deployment Guides](https://github.com/PowerDNS-Admin/pda-next/blob/main/docs/wiki/deployment/docker/README.md)
for an index of currently available guides.

### Kubernetes

The project currently provides a few guides of common Kubernetes deployment methods and templates.

Please refer to the
[Kubernetes Deployment Guides](https://github.com/PowerDNS-Admin/pda-next/blob/main/docs/wiki/deployment/kubernetes/README.md)
for an index of currently available guides.
