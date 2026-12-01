# AGENTS.md: working conventions for PDA-Next

For every coding agent (Claude Code, Codex, OpenCode, ...); `CLAUDE.md` imports this file. **Read
this file in full, not the parts that look relevant.** `README.md` and `docs/wiki/` describe what
the project is; `docs/DEVELOPMENT.md` covers the local setup. `docs/` describes what **is** built;
a specification for something not built yet goes into the ticket (see Workflow), never into `docs/`.

## Project status

- Work in progress and **not ready for production** (`README.md`). Say so plainly when a change
  leaves a feature half-built; never describe it as finished.

## Forge

- The origin remote is a self-hosted **Forgejo** (`git.skysolutions.fi`, `kryptonian/pda-next`),
  not GitHub -- never `gh`, GitHub URLs or GitHub terminology for the origin, its pull requests or
  its CI.
- **CLI tools come from mise.** `mise.toml` pins them (`fjo`); run `mise install` once per checkout
  and call them through mise's shims or `mise exec --`. A tool you lack is added to `mise.toml` in a
  commit, never installed by hand for one session.
- **Talk to Forgejo through `fjo`**: `fjo issue list --state all`, `fjo issue view 42 --json
  title,labels`, `fjo pr list`, `fjo pr checks 7`, `fjo api <path>`. It picks the host and
  repository from the `origin` remote; `fjo auth status` checks the sign-in and `fjo auth login
  --host git.skysolutions.fi` renews it.
- **The feature backlog lives upstream** on GitHub, `PowerDNS-Admin/pda-next` (for example #2
  Permissions System, #3 Permissions Manager, #4 User Manager). When the Forgejo repository has no
  ticket for the work, read the upstream issue with `gh issue view <n> -R PowerDNS-Admin/pda-next`
  or `gh api repos/PowerDNS-Admin/pda-next/issues/<n>`. That access is **read-only**: never comment,
  label, open or close anything upstream unless the user asks for that exact action.

## Language

- **Never write an ambiguous Unicode character, anywhere** -- code, docs, comments, commit
  messages, translation strings, and every issue, pull request and comment on the forge. This binds
  every agent and subagent, and a brief that asks a subagent to write anything repeats it.
  Ambiguous means a character that passes for an ASCII one or is invisible, the ones Forgejo
  flags: curly quotes, en and em dashes, the ellipsis, arrows, the non-breaking hyphen, the
  non-breaking and zero-width spaces, the soft hyphen, Cyrillic or Greek lookalike letters. Write
  `'`, `"`, `-` or `--`, `...`, `->` and a plain space. Letters a language really has, such as
  Finnish `ä`, `ö` and `å`, are not ambiguous.
- Everything written into the repository is **English**: docs, code, comments, identifiers, commit
  messages, and issue and pull request titles, descriptions and comments.
- User-visible text goes through Django's i18n (`gettext_lazy as _` in Python, `{% translate %}` in
  templates); new strings are never hard-coded untranslated.

## Architecture rules

- Backend is **Django 5.2** with Django REST Framework, rendered server-side with Django templates,
  Tailwind CSS and Alpine.js. There is no separate SPA.
- **PowerDNS is the source of truth for zones and records.** `apps.api.dns.helpers` (`get_zones`,
  `get_zone`, `get_records`) fetch them on demand and usually return **unsaved** `Zone`/`Record`
  instances; the `Zone` and `Record` tables are a cache (`clear_cache`). Never rely on a zone
  having a primary key; identify it by `name` (with the trailing dot).
- The REST API is versioned by path, `/api/v{n}/`; a new version is registered in
  `apps/api/versions.py`. Authentication is a session or a `UserAPIKey`
  (`Authorization: Api-Key <key>`).
- **Permissions are named capabilities (`zone.edit`, `record.create`), never URL paths, Django
  model permissions or `is_staff`/`is_superuser` checks in a view.** An app declares its
  capabilities in its own `rbac.py`; views check them through `apps.rbac`, which also scopes them
  to a single account, zone or template. `is_superuser` is honoured only inside `apps.rbac`.
- Installation configuration is the pydantic `AppSettings` in `src/config/__init__.py`
  (environment variables with the `PDA_` prefix), read at start-up and never stored in the
  database. Runtime settings an administrator edits are declared by each app in its
  `runtime_settings.py` (`apps.globalSettings.registry.Setting`) and read with
  `apps.globalSettings.utils.get_setting(key)`; an env var may pin one. See
  `docs/wiki/configuration/settings/runtime-settings.md`.
- Secrets never belong in the repository; use environment variables or the gitignored `.env`
  files.
- Every create, update and delete an operator performs is written to the activity log
  (`apps.api.activity.helpers.addActivityLog`) with an `ActionType`.

## Repository layout

```
src/manage.py          Django entry point (run from src/)
src/config/            AppSettings and the settings modules (base, dev, prod)
src/pda/               project package: urls, middleware, asgi/wsgi, celery
src/apps/api/          REST API: accounts, activity, dns, templates (each a Django app)
src/apps/rbac/         capability registry, roles, policies and their evaluation
src/apps/pdaAdmin/     admin area views (/admin/)
src/apps/pdadns/       operator zone and record views (/dns/)
src/apps/users/        custom user model, profile, API keys
src/apps/globalSettings/  runtime settings registry, storage and API
src/templates/         Django templates
src/assets/, src/static/  frontend sources and built assets
deployment/            bare-metal, Docker and Caddy deployment
docs/                  wiki and announcements
```

## Naming

- Python: PEP 8 -- `snake_case` functions and variables, `CamelCase` classes. Older helpers such as
  `addActivityLog` keep their names; new code does not copy that style.
- Database tables carry an explicit `db_table` with the `pda_` prefix in new models.
- Capability keys: `area.action` (e.g. `zone.view`, `record.delete`, `user.manage_access`).

## Comments

A comment says what the code cannot: a non-obvious invariant, an outside constraint (a protocol,
PowerDNS behaviour) or why an unusual choice was made -- in one or two lines; a public docstring
states its contract in a sentence or two. A comment never restates the next lines, narrates history
("used to", "#N changed this") or argues with an alternative nobody wrote; background goes to the
ticket and the comment links to it in one line. Code that needs a long comment wants clearer
names, smaller functions or a type instead. No commented-out code in a commit.

## Commands

Run Django commands from `src/`. The settings module is chosen by `PDA_ENV` (`development` loads
`config/settings/dev.py` with SQLite in `src/db_dev.sqlite3`); every other value is a `PDA_`
environment variable (`docs/DEVELOPMENT.md`).

- Dependencies: the root `requirements.txt` is current; `src/requirements.txt` and
  `src/requirements/` are stale. `python-ldap` compiles against the OpenLDAP client headers
  (`lber.h`), which the host must provide.
- Checks: `python manage.py check` and `python manage.py makemigrations --check --dry-run`.
- Tests: `python manage.py test --noinput` (`PDA_ENV=development`, plus a dummy
  `PDA_POWERDNS_API_URL` and `PDA_POWERDNS_API_KEY`, because importing the views builds a
  PowerDNS client). Tests never reach a real PowerDNS; mock `apps.api.dns.helpers` instead.
- Migrations: a model change ships with the migration `makemigrations` writes, in the same commit.
  Never edit an applied migration; add a new one.

## Workflow

### Specifications, docs and commits

- **Specifications live in the ticket, not in the repository.** A feature's specification
  (behaviour, model, endpoints, acceptance criteria) goes into the issue. No design document in
  `docs/`; the stale copy is the one somebody finds later.
- `docs/` records the shape that **exists**, written by the change that builds it. A change that
  contradicts `docs/` or `README.md` is not finished until they change with it, in the same commit
  or branch.
- Commit messages follow **Conventional Commits**:

  ```text
  <type>[optional scope]: <description>

  [optional body]

  [optional footer(s)]
  ```

  Types: `feat`, `fix`, `docs`, `style`, `refactor`, `perf`, `test`, `build`, `ci`, `chore`,
  `revert`. Add `!` after the type or scope for a breaking change, or a `BREAKING CHANGE:` footer.
- **A commit message is short.** The description is imperative, lowercase, without a trailing
  period, and the subject is at most 72 characters. The body is optional; when present it is at
  most about five lines saying *why*, and names the ticket in a footer (`Refs: #12`, or
  `Refs: PowerDNS-Admin/pda-next#2` for an upstream issue). Never in a commit: test output, file
  lists, per-file walk-throughs or session narrative.
- **Attribution**: an AI agent discloses the tool and model it used in an `Assisted-by` footer:

  ```text
  Assisted-by: [Model Name] via [Tool Name]
  ```

  For example `Assisted-by: GLM 4.6 via Claude Code`.
- **Commit as the forge account the host is signed in as**: author and committer are that
  account's name and one of its addresses, never the `name@host` git guesses or a fixture's
  address.
- Small commits, one concern each. Work happens on a branch from current `origin/main` (`git fetch
  origin` first), never directly on `main`, and reaches `main` through a pull request.
- Never force-push `main`. **An agent never stashes**: uncommitted work goes into a commit on its
  own branch.
- Commit or push only when the user asks.

### Pull requests

- A pull request has a clear description (problem, solution, what a reader should look at; at most
  about 1500 characters) and references every related issue, on Forgejo or upstream.
- A UI change adds screenshots to the pull request. Never commit a screenshot.

### Shared development state

- **Never `pkill` by pattern**; kill only pids your own session started.
- **Bind a port of your own** for a dev server instead of assuming `:8000` is free.
- Never point a test run at a database somebody else uses; the test runner creates its own.

### Before calling work finished

- `python manage.py check`, `makemigrations --check --dry-run` and the tests of the apps you
  touched pass. State plainly which checks ran and which could not, with the reason.
- **Look at what the session left running:** `ps -u $USER -o pid,etimes,cmd --sort=-etimes`. For
  every process of yours (dev server, background wait, loop, build): useless -> kill it and say
  so; still needed -> the work is not finished. **Bound every wait**: a loop waiting for another
  process carries a deadline or an iteration limit.
- **Never block on a report; verify the state that matters.** A subagent can finish its work and
  stop without reporting; every wait for another agent ends in a check of the real state (the
  branch, the issue, the file).

## Token economy

Every session and subagent is paid per token. These rules bind the orchestrating session and every
subagent alike.

- **Read narrowly.** `sed -n`, `grep -n`, `head`, `tail`, `git diff --stat`, `git log --oneline`.
  Never `cat` a file you will only skim; never print generated or vendored files (lockfiles,
  `src/static/css/main.css`, `node_modules/`, migrations you do not need). Read a file once; do not
  re-read to verify a good edit.
- **Quiet commands.** `manage.py test 2>&1 | tail -n 40`; open a log only for a failing step.
- **Brief a subagent, do not narrate.** At most about 15 lines: the reference (issue number or a
  two-line summary), the exact paths it may touch, the checks it must leave green, the shape and
  cap of the answer.
- **A subagent's answer is a verdict, not a log.** Answer first, at most about 300 words; point
  with `file:line`, never paste file contents or command output back.
- **Do not double up.** Do not repeat checks a subagent ran or re-read files it reported on. Spawn
  a subagent only for a real detour; a lookup you can name is one command you run yourself.
- **Written for humans, capped.** Messages to the user lead with the answer and stay under about
  200 words unless detail was asked for; do not restate the work tool call by tool call.
- **Context hygiene.** Do not re-establish state that `git status --short` and `git log --oneline
  -5` give in a few lines.

_This file is consulted by the repository's tooling. Keep it up to date as the project evolves._
