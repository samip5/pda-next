# PDA-Next

A PowerDNS web interface.

***WARNING: This project is a work in progress and is NOT ready for production use!***



## Features
- Provides forward and reverse zone management (forward zones should be working)
- Provides zone templating features (Should be working needs testing)
- Provides user management with role based access control: roles and allow/deny policies for users,
  groups and API keys, limited to an account, zone or template when needed (needs testing)
- Provides zone specific access control (Should be working)
- Provides activity logging (WIP Basic done but want more verbose)
- Authentication:
    - Local User Support (✅)
    - SAML Support
    - LDAP Support: (✅)
    - OAuth Support: Google / GitHub / Azure / OpenID
- Two-factor authentication support (TOTP)
- PowerDNS server configuration & statistics monitoring
- DynDNS2 protocol support
- Easy IPv6 PTR record editing
- Provides an API for zone and record management among other features
- Provides full IDN/Punycode support

For additional information on features, please see the
[Project Features](https://github.com/PowerDNS-Admin/pda-next/blob/main/docs/wiki/project/features.md) document.


## License

This project is released under the MIT license. For additional
information, [see the full license](https://github.com/PowerDNS-Admin/pda-next/blob/main/LICENSE).
