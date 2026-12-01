from apps.globalSettings.registry import Setting, register, section

section('ldap', 'LDAP sign-in', order=30)

LDAP = dict(section='ldap', capability='settings.auth')

register(Setting(key='auth.ldap.enabled', value_type=bool, default=False, label='Enable LDAP sign-in',
                 env='ldap_enable', widget='checkbox', order=10, **LDAP))
register(Setting(key='auth.ldap.server_uri', value_type=str, default='', label='Server URI',
                 help='For example ldaps://ldap.example.com:636.', env='auth_ldap_server_uri', order=20, **LDAP))
register(Setting(key='auth.ldap.start_tls', value_type=bool, default=False, label='Use STARTTLS',
                 help='Upgrade an ldap:// connection to TLS before binding.', env='auth_ldap_start_tls',
                 widget='checkbox', order=30, **LDAP))
register(Setting(key='auth.ldap.bind_dn', value_type=str, default='', label='Bind DN',
                 help='Account used to search for users; leave empty to bind anonymously.',
                 env='auth_ldap_bind_dn', order=40, **LDAP))
register(Setting(key='auth.ldap.bind_password', value_type=str, default='', label='Bind password',
                 env='auth_ldap_bind_password', widget='password', secret=True, order=50, **LDAP))
register(Setting(key='auth.ldap.user_search_base', value_type=str, default='', label='User search base',
                 help='For example ou=people,dc=example,dc=com.', env='auth_ldap_user_search_base', order=60, **LDAP))
register(Setting(key='auth.ldap.user_search_filter', value_type=str, default='(uid=%(user)s)',
                 label='User search filter', help='%(user)s is replaced with the name typed at sign-in.',
                 env='auth_ldap_user_search_filter', widget='textarea', order=70, **LDAP))
register(Setting(key='auth.ldap.create_users', value_type=bool, default=True, label='Create users on first sign-in',
                 help='When off, only users who already exist here can sign in through LDAP.',
                 env='auth_ldap_create_users', widget='checkbox', order=80, **LDAP))
