# PDA Next

## Configuration Guide

### Runtime Configuration Guide

Runtime settings change how features behave while the application runs. Administrators edit them
under **Admin area > Settings** or through the API at `/api/v1/settings/`. Everything needed to
start the application (database, secret key, paths, server) is environment configuration instead;
see the [Environment Configuration Guide](environment-settings.md).

#### How a value is chosen

1. **Environment:** if the variable listed for a setting is set (in the environment, the `.env`
   file or the YAML config file), it wins, and the setting is read-only in the UI and API.
2. **Database:** otherwise a value saved in the UI or API applies.
3. **Default:** otherwise the default below applies. Restoring a default deletes the stored value.

A change reaches every worker within two seconds, without a restart. Every change is written to the
activity log; secrets are logged as "secret changed", never with their value.

#### Who may change what

Reading settings needs the `settings.view` capability. Changing one needs the capability listed
for it: `settings.edit` or `settings.auth`.

#### Secrets

Secret settings are write-only: the UI and API only say whether a value is stored. In the UI, leave
the field empty to keep the stored value, or tick "Clear the stored value".

#### Settings

##### General

| Key | Variable | Type | Default | Capability |
|---|---|---|---|---|
| `ui.disable_landing_page` | `PDA_DISABLE_LANDING_PAGE` | bool | `false` | `settings.edit` |

`ui.disable_landing_page` sends visitors who are not signed in straight to the sign-in page.

##### Record types

| Key | Variable | Type | Default | Capability |
|---|---|---|---|---|
| `dns.record_types` | `PDA_RECORD_TYPES` | map of record type to bool | A, AAAA, ALIAS, CAA, CNAME, LOC, MX, NS, PTR, SPF, SRV, TXT | `settings.edit` |
| `dns.reverse_record_types` | `PDA_REVERSE_RECORD_TYPES` | map of record type to bool | LOC, NS, PTR, TXT | `settings.edit` |

These choose which record types can be created and are shown: `dns.reverse_record_types` applies
to `in-addr.arpa` and `ip6.arpa` zones, `dns.record_types` to every other zone. Types left out of a
value are off. The variables take JSON, for example `PDA_RECORD_TYPES='{"A": true, "TXT": true}'`.

##### LDAP sign-in

| Key | Variable | Type | Default | Capability |
|---|---|---|---|---|
| `auth.ldap.enabled` | `PDA_LDAP_ENABLE` | bool | `false` | `settings.auth` |
| `auth.ldap.server_uri` | `PDA_AUTH_LDAP_SERVER_URI` | string | empty | `settings.auth` |
| `auth.ldap.start_tls` | `PDA_AUTH_LDAP_START_TLS` | bool | `false` | `settings.auth` |
| `auth.ldap.bind_dn` | `PDA_AUTH_LDAP_BIND_DN` | string | empty (anonymous bind) | `settings.auth` |
| `auth.ldap.bind_password` | `PDA_AUTH_LDAP_BIND_PASSWORD` | string, secret | empty | `settings.auth` |
| `auth.ldap.user_search_base` | `PDA_AUTH_LDAP_USER_SEARCH_BASE` | string | empty | `settings.auth` |
| `auth.ldap.user_search_filter` | `PDA_AUTH_LDAP_USER_SEARCH_FILTER` | string | `(uid=%(user)s)` | `settings.auth` |
| `auth.ldap.create_users` | `PDA_AUTH_LDAP_CREATE_USERS` | bool | `true` | `settings.auth` |

LDAP sign-in is tried before local accounts once `auth.ldap.enabled` is on and a server URI is set.
When `auth.ldap.create_users` is off, only users who already exist can sign in through LDAP.

#### Adding a setting

An app declares its settings in its own `runtime_settings.py` with
`apps.globalSettings.registry.Setting` (key, type, default, label, help, section, capability, and
the `secret`, `restart_required` and `env` options) and reads them with
`apps.globalSettings.utils.get_setting(key)`. A setting pinned from the environment also needs a
matching field, defaulting to `None`, in `config.AppSettings`. Add it to the tables above.
