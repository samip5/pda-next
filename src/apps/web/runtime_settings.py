from apps.globalSettings.registry import Setting, register, section

section('general', 'General', order=10)

register(Setting(
    key='ui.disable_landing_page',
    value_type=bool,
    default=False,
    label='Disable the landing page',
    help='Send visitors who are not signed in straight to the sign-in page.',
    section='general',
    env='disable_landing_page',
    widget='checkbox',
))
