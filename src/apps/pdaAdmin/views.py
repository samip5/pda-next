import logging
import uuid

from allauth.socialaccount.models import SocialApp
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import Group
from django.core.exceptions import PermissionDenied
from django.http import Http404
from django.core.paginator import Paginator
from django.shortcuts import render, redirect
from django.utils.translation import gettext_lazy as _
from django.views.decorators.http import require_POST
from apps.api.accounts.models import Account
from apps.api.activity.helpers import addActivityLog, mergeActivityDetails, getSingleUserDetails, getFieldDetails, \
    getMemberDetails, getGroupDetails
from apps.api.activity.models import Activity
from apps.api.activity.models.activity import ActionType
from apps.api.dns.helpers import get_zones, get_zone, get_records, create_zone_from_template, delete_zone, \
    recordUpdateHelper, create_record, validate_record, get_dnssec_keys, create_dnssec_key, parse_dnssec_keys, \
    delete_dnssec_key, get_zone_metadata, set_zone_metadata, delete_zone_metadata, get_tsig_keys, create_tsig_key, \
    delete_tsig_key, get_tsig_key
from apps.api.dns.models import Zone, Record
from apps.api.dns.services import PowerDNSService
from django.contrib import messages

from apps.api.templates.models import ZoneTemplate, RecordTemplate, zone_template
from apps.api.dns.runtime_settings import enabled_record_types
from apps.globalSettings.forms import SettingsSectionForm
from apps.globalSettings.registry import registry as settings_registry
from apps.pdaAdmin.forms import ZoneForm, AccountForm, ZoneTemplateForm, RecordTemplateForm, CreateZoneForm, UserForm, \
    UserGroupsForm, GroupForm, SocialAppForm
from apps.rbac import delegation, engine
from apps.rbac.decorators import rbac_required, require
from apps.rbac.views import access_context
from apps.users.models import CustomUser
from config import logger

@rbac_required('admin.dashboard')
def dashboard(request):
    activity_logs = Activity.objects.all() if engine.has_perm(request.user, 'activity.view') else Activity.objects.none()
    new_zone_form = ZoneForm()
    account_create_form = AccountForm()

    stats = {
        "accounts": Account.objects.count(),
        "users": CustomUser.objects.count(),
        "zones": Zone.objects.count(),
    }

    paginator = Paginator(activity_logs, 25)
    page_number = request.GET.get('page')  # get the page number from query params
    page_obj = paginator.get_page(page_number)  # returns a Page object

    return render(
        request,
        "web/app/admin/dashboard.html",
        {
            "active_tab": "admin_dash",
            "page_title": _("Admin"),
            "activity_logs": activity_logs,
            "page_obj": page_obj,
            "new_zone_form": new_zone_form,
            "account_create_form": account_create_form,
            "stats": stats
        },
    )
@rbac_required('settings.view')
def settings(request):
    social_app_form = SocialAppForm()
    tsig_key = None
    section_forms = [
        SettingsSectionForm(section, members, request.user, prefix=section.key)
        for section, members in settings_registry.grouped()
    ]
    if request.method == "POST":
        form_type = request.POST.get('form_type', '')
        if form_type.startswith('section:'):
            index = next((i for i, f in enumerate(section_forms) if f.section.key == form_type[8:]), None)
            if index is None:
                raise Http404
            form = SettingsSectionForm(section_forms[index].section,
                                       [state.setting for state in section_forms[index].states.values()],
                                       request.user, request.POST, prefix=section_forms[index].section.key)
            if not form.editable:
                raise PermissionDenied('Nothing in this section can be changed by you.')
            if form.is_valid():
                changes = form.save()
                if changes:
                    addActivityLog(ActionType.APP_SETTING_CHANGE, f"Settings: {form.section.label}",
                                   "\n".join(changes), request.user)
                if not form.errors:
                    messages.add_message(request, messages.SUCCESS, _("Settings saved.") if changes
                                         else _("Nothing changed."))
                    return redirect(f"{request.path}?tab={form.section.key}")
            section_forms[index] = form
        else:
            require(request, SETTINGS_FORMS.get(form_type, 'settings.edit'))
        if form_type == "social":
            try:
                social_app_form = SocialAppForm(request.POST)
                if SocialApp.objects.filter(provider=request.POST.get('provider')).exists():
                    messages.add_message(request, messages.ERROR, f"A social app with provider '{request.POST.get('provider')}' already exists.")
                elif social_app_form.is_valid():
                    social_app_form.clean()
                    inst = social_app_form.save()
                    messages.add_message(request, messages.SUCCESS, f"Added {social_app_form.fields['name']}")
                    social_app_form = SocialAppForm()
                else:
                    messages.add_message(request, messages.WARNING, f"{social_app_form.errors.as_data()}")
            except Exception as e:
                messages.add_message(request, messages.ERROR, f"{e}")
        if form_type == "create_tsig":
            try:
                tsig_name = request.POST.get("tsig_name")
                tsig_key = request.POST.get("tsig_key")
                tsig_algorithm = request.POST.get("tsig_algorithm")
                create_tsig_key(tsig_name, tsig_key, tsig_algorithm)
            except Exception as e:
                messages.add_message(request, messages.ERROR, f"{e}")

        if form_type == "delete_tsig":
            try:
                tsig_key_id = request.POST.get("tsig_key_delete")
                delete_tsig_key(tsig_key_id)
            except Exception as e:
                messages.add_message(request, messages.ERROR, f"{e}")
        if form_type == "get_tsig":
            try:
                tsig_key_id = request.POST.get("tsig_key_id")
                logger.info(tsig_key_id)
                tsig_key = get_tsig_key(tsig_key_id)
                logger.info(tsig_key)
            except Exception as e:
                messages.add_message(request, messages.ERROR, f"{e}")


    social_apps = SocialApp.objects.all()

    tsig_keys = get_tsig_keys()
    if tsig_keys is False:
        messages.add_message(request, messages.WARNING, _("PowerDNS could not be reached; TSIG keys are not shown."))
        tsig_keys = []
    return render(
        request,
        "web/app/admin/settings.html",
        {
            "active_tab": "pda_settings",
            "page_title": _("Settings"),
            "section_forms": section_forms,
            "social_app_form": social_app_form,
            "social_apps": social_apps,
            "tsig_keys": tsig_keys,
            "tsig_key": tsig_key,
        },
    )

@rbac_required('account.delete', obj=lambda request, id: _account(id))
@require_POST
def delete_account_view(request, id):
    account_instance = _account(id)
    account_instance.delete()
    details_fields = {
        "name": account_instance.name,
        "mail": account_instance.mail,
        "owner": account_instance.owner
    }
    details = mergeActivityDetails(getFieldDetails(details_fields))
    addActivityLog(ActionType.ACCOUNT_DELETE, f"{account_instance.name}", details, request.user)

    return redirect('pdaAdmin:accounts')

@rbac_required('account.view')
def accounts(request):
    if request.method == "POST":
        require(request, 'account.create')
        account_create_form = AccountForm(request.POST)
        if account_create_form.is_valid():
            account_instance = account_create_form.save()  # creates and saves a new Account
            new_members = set(account_instance.members.values_list("id", flat=True))
            new_fields = {
                "name": account_instance.name,
                "mail": account_instance.mail,
                "contact": account_instance.contact,
                "description": account_instance.description
            }
            new_owner = account_instance.owner
            print(f"new_owner: {new_owner}")
            details = mergeActivityDetails(
                getFieldDetails(new_fields),
                getSingleUserDetails("Owner", new_owner.id),
                getMemberDetails(new_members)
            )
            addActivityLog(ActionType.ACCOUNT_CREATE, f"{account_create_form.data['name']}", details, request.user)
    else:
        account_create_form = AccountForm()
    accountList = Account.objects.all()
    zone_instances = get_zones()
    zone_counts = []
    member_counts = []
    for account in accountList:
        zone_counts.append({
            "account_id": account.id,
            "count": zone_instances.filter(account=account).count()
        })
        member_counts.append({
            "account_id": account.id,
            "count": account.members.count()
        })
    return render(
        request,
        "web/app/admin/accounts/index.html",
        {
            "active_tab": "pda_accounts",
            "page_title": _("Accounts"),
            "accounts": accountList,
            "zone_counts": zone_counts,
            "member_counts": member_counts,
            "account_create_form": account_create_form
        },
    )

@rbac_required('account.view', obj=lambda request, id: _account(id))
def account(request, id):
    account_instance = _account(id)
    if request.method == "POST":
        require(request, 'account.edit', account_instance)
        account_edit_form = AccountForm(request.POST, instance=account_instance)
        old_members = set(account_instance.members.values_list("id", flat=True))
        old_fields = {
            "name": account_instance.name,
            "mail": account_instance.mail,
            "contact": account_instance.contact,
            "description": account_instance.description
        }
        old_owner = account_instance.owner
        if account_edit_form.is_valid():
            account_edit_form.save()
            new_members = set(account_instance.members.values_list("id", flat=True))
            new_fields = {
                "name": account_instance.name,
                "mail": account_instance.mail,
                "contact": account_instance.contact,
                "description": account_instance.description
            }
            new_owner = account_instance.owner

            details = mergeActivityDetails(
                getFieldDetails(new_fields, old_fields),
                getSingleUserDetails("Owner", new_owner.id, old_owner.id),
                getMemberDetails(new_members, old_members))
            addActivityLog(ActionType.ACCOUNT_UPDATE, f"{id}", details, request.user)
    else:
        account_edit_form = AccountForm(instance=account_instance)
    zone_instances = get_zones()
    filtered_zones = zone_instances.filter(account=account_instance)
    members = account_instance.members.all()
    return render(
        request,
        "web/app/admin/accounts/edit.html",
        {
            "active_tab": "pda_account",
            "page_title": _("Account"),
            "zones": filtered_zones,
            "account": account_instance,
            "members": members,
            "account_edit_form": account_edit_form
        },
    )

@rbac_required('zone.view')
def zones(request):
    accountList = Account.objects.all()

    if request.method == 'POST':
        new_zone_form = CreateZoneForm(request.POST)
        if new_zone_form.is_valid():
            new_zone = new_zone_form.save(commit=False)
            require(request, 'zone.create', new_zone.account)
            new_zone.dnssec = False
            try:
                new_fields = {
                    "name": new_zone.name,
                    "account": new_zone.account,
                    "dnssec": new_zone.dnssec,
                    "template": new_zone_form.data["template"]
                }
                details = mergeActivityDetails(getFieldDetails(new_fields))
                addActivityLog(ActionType.ZONE_CREATE, f"{new_zone.name} - {new_zone.account}", details, request.user)

                if new_zone_form.data["template"] != "":
                    create_zone_from_template(new_zone, template=new_zone_form.data["template"])
                    messages.add_message(request, messages.SUCCESS, f"Zone {new_zone.name} created")
                else :
                    create_zone_from_template(new_zone, template=None)
                    messages.add_message(request, messages.SUCCESS, f"Zone {new_zone.name} created")
            except Exception as e:
                messages.add_message(request, messages.WARNING, f"{e}")
    new_zone_form = CreateZoneForm()
    zone_instances = get_zones()

    return render(
        request,
        "web/app/admin/zones/index.html",
        {
            "active_tab": "admin_zones",
            "page_title": _("Zones"),
            "zones":zone_instances,
            "accounts": accountList,
            "new_zone_form":new_zone_form
        },
    )

@rbac_required('zone.delete', obj=lambda request, id: get_zone(id))
@require_POST
def delete_zone_view(request, id):
    zone = get_zone(id)
    if not delete_zone(zone_name=zone.name):
        messages.add_message(request, messages.ERROR, _("PowerDNS did not delete the zone."))
        return redirect('pdaAdmin:zone', id)
    details_fields = {
        "name": zone.name,
        "account": zone.account
    }
    details = mergeActivityDetails(getFieldDetails(details_fields))
    addActivityLog(ActionType.ZONE_DELETE, f"{zone.name} - {zone.account}", details, request.user)
    return redirect('pdaAdmin:zones')

@rbac_required('zone.view', obj=lambda request, id: get_zone(id))
def zone(request, id):
    zone_name = id
    setting_record_types = enabled_record_types(zone_name)

    if not zone_name.endswith('.'):
        zone_name = f"{zone_name}."

    service = PowerDNSService()
    zzone = get_zone(zone_name)
    accountList = Account.objects.all()

    for account in accountList:
        account.id_str = str(account.id)

    if request.method == "POST":
        form_type = request.POST.get('form_type')
        require(request, ZONE_FORMS.get(form_type, 'zone.edit'), zzone)
        if form_type == 'zone':
            zone_account = None
            zone_account_id = None
            if _is_valid_uuid(request.POST.get('account', '')):
                zone_account = Account.objects.filter(id=request.POST.get('account', '')).first()
                zone_account_id = str(zone_account.id)
                if zone_account.pk != zzone.account_id:
                    # Moving a zone puts it under another account's control.
                    require(request, 'zone.create', zone_account)

            updated_zone = Zone(
                name=zzone.name,
                account=zone_account,
                nameservers=zzone.nameservers,
                dnssec=zzone.dnssec
            )
            try:
                service.update_zone(zone_name=zone_name, account=zone_account_id,
                                    nameservers=updated_zone.nameservers,
                                    dnssec=updated_zone.dnssec)
                details_fields = {
                    "name": zzone.name,
                    "updated_name": updated_zone.name,
                    "account": zzone.account,
                    "updated_account": updated_zone.account,
                    "dnssec": zzone.dnssec,
                    "updated_dnssec": updated_zone.dnssec
                }
                details = mergeActivityDetails(getFieldDetails(details_fields))
                addActivityLog(ActionType.ZONE_UPDATE, f"{zone_name} - {updated_zone.account}", details, request.user)
                zzone = updated_zone
            except Exception as e:
                messages.add_message(request, messages.WARNING, f"{e}")
        if form_type == "recordEdit":
            newRecord = Record(
                zone=zzone,
                name=request.POST.get('name'),
                record_type=request.POST.get('record_type'),
                content=request.POST.get('content'),
                ttl=request.POST.get('ttl', '3600'),
                disabled=False,
            )
            oldRecord = Record(
                zone=zzone,
                name=request.POST.get('old_name'),
                record_type=request.POST.get('old_record_type'),
                content=request.POST.get('old_content'),
                ttl=request.POST.get('old_ttl', '3600'),
                disabled=False,
            )
            try:
                if newRecord.record_type in ["A", "AAAA", "CNAME", "NS"]:
                    validate_record(newRecord)

                updated = recordUpdateHelper(zzone.name, oldRecord, newRecord)
                details_fields = {
                    "zone": zzone.name,
                    "old_name": oldRecord.name,
                    "new_name": newRecord.name,
                    "old_type": oldRecord.record_type,
                    "new_type": newRecord.record_type,
                    "old_content": oldRecord.content,
                    "new_content": newRecord.content,
                    "old_ttl": oldRecord.ttl,
                    "new_ttl": newRecord.ttl,
                }
                details = mergeActivityDetails(getFieldDetails(details_fields))
                addActivityLog(ActionType.RECORD_UPDATE, f"({newRecord.record_type}) {newRecord.name} - {zzone.name} updated", details, request.user)
                messages.add_message(request, messages.SUCCESS, f"{updated}")
            except Exception as e:
                messages.add_message(request, messages.WARNING, f"{e}")
        if form_type == "recordCreate":
            recordCreate = Record(
                zone=zzone,
                name=request.POST.get('name'),
                record_type=request.POST.get('record_type'),
                content=request.POST.get('content'),
                ttl=request.POST.get('ttl', '3600'),
                disabled=False,
            )
            new_record_name = recordCreate.name
            if recordCreate.name == "@":
                new_record_name = zzone.name

            try:
                recordCreate.full_clean()
                if recordCreate.record_type in ["A", "AAAA", "CNAME", "NS"]:
                    validate_record(recordCreate)

                details_fields = {
                    "zone": zzone.name,
                    "name": recordCreate.name,
                    "type": recordCreate.record_type,
                    "content": recordCreate.content,
                    "ttl": recordCreate.ttl,
                }

                details = mergeActivityDetails(getFieldDetails(details_fields))
                addActivityLog(ActionType.RECORD_CREATE, f"({recordCreate.record_type}) {recordCreate.name} - {zzone.name} created", details, request.user)
                create_record(zzone, new_record_name, recordCreate.record_type, recordCreate.content, recordCreate.ttl)
            except Exception as e:
                messages.add_message(request, messages.WARNING, f"{e}")

        if form_type == "add_dns_sec_key":
            try:
                create_dnssec_key(zone_name)
            except Exception as e:
                messages.add_message(request, messages.WARNING, f"{e}")
        if form_type == "delete_dns_sec_key":
            try:
                delete_dnssec_key(zone_name, request.POST.get('dnsssec_key_id'))
            except Exception as e:
                messages.add_message(request, messages.WARNING, f"{e}")

        if form_type == "soa_edit_api":
            try:
                value = request.POST.get("soa_edit_api", "")
                service.update_zone(zone_name=zzone.name, soa_edit_api=value)
            except Exception as e:
                messages.add_message(request, messages.WARNING, f"{e}")

        if form_type == "set_axfr_tsig":
            try:
                value = request.POST.getlist("metadata_tsigkey", [])
                service.update_zone(zone_name=zzone.name, master_tsig_key_ids=value)
            except Exception as e:
                messages.add_message(request, messages.WARNING, f"{e}")

        if form_type == "set_metadata":
            kind = request.POST.get("metadata_kind")
            if kind in ("ALLOW-AXFR-FROM", "ALSO-NOTIFY"):
                raw = request.POST.get("metadata_iplist", "")
                values = [line.strip() for line in raw.splitlines() if line.strip()]
            elif kind in ("TSIG-ALLOW-AXFR", "AXFR-MASTER-TSIG"):
                key = request.POST.get("metadata_tsigkey", "")
                values = [key] if key else []
            else:
                values = []
            try:
                set_zone_metadata(zone_name, values, kind)
            except Exception as e:
                messages.add_message(request, messages.WARNING, f"{e}")

        if form_type == "delete_metadata":
            kind = request.POST.get("metadata_type")
            try:
                delete_zone_metadata(zone_name, kind)
            except Exception as e:
                messages.add_message(request, messages.WARNING, f"{e}")

    record_instances = get_records(zone_name)
    dnssec_keys = get_dnssec_keys(zone_name)
    processed_keys = parse_dnssec_keys(dnssec_keys)

    zone_metadata = get_zone_metadata(zone_name)
    metadata_by_kind = {m["kind"]: m["metadata"] for m in zone_metadata}
    allow_axfr_from_initial = "\n".join(metadata_by_kind.get("ALLOW-AXFR-FROM", []))
    also_notify_initial = "\n".join(metadata_by_kind.get("ALSO-NOTIFY", []))
    tsig_allow_axfr_initial = metadata_by_kind.get("TSIG-ALLOW-AXFR", [])
    soa_edit_api_initial = next(iter(metadata_by_kind.get("SOA-EDIT-API", [])), "")

    tsig_keys = get_tsig_keys() or []

    return render(
        request,
        "web/app/admin/zones/edit.html",
        {
            "active_tab": "admin_zone",
            "page_title": _("Zone"),
            "zone":zzone,
            "setting_record_types": setting_record_types,
            "records": record_instances,
            "accounts":accountList,
            "dnssec_keys": processed_keys,
            "allow_axfr_from_initial": allow_axfr_from_initial,
            "also_notify_initial": also_notify_initial,
            "tsig_allow_axfr_initial": tsig_allow_axfr_initial,
            "soa_edit_api_initial": soa_edit_api_initial,
            "tsig_keys": tsig_keys,
            "can": {
                key.replace('.', '_'): engine.has_perm(request.user, key, zzone)
                for key in ('zone.edit', 'zone.dnssec_view', 'zone.metadata_view', 'record.view',
                            'record.create', 'record.edit', 'record.delete')
            },
        },
    )

@rbac_required('template.delete', obj=lambda request, id: _template(id))
@require_POST
def delete_template_view(request, id):
    template_instance = _template(id)
    template_instance.delete()
    details_fields = {
        "name": template_instance.name,
    }
    details = mergeActivityDetails(getFieldDetails(details_fields))
    addActivityLog(ActionType.TEMPLATE_DELETE, f"{template_instance.name}", details, request.user)

    return redirect('pdaAdmin:templates')

@rbac_required('template.view')
def templates(request):
    if request.method == "POST":
        require(request, 'template.create')
        zone_template_form = ZoneTemplateForm(request.POST)
        if zone_template_form.is_valid():
            new_template = zone_template_form.save()

            details_fields = {
                "name": new_template.name,
                "kind": new_template.kind,
                "nameservers": new_template.nameservers,
            }
            details = mergeActivityDetails(getFieldDetails(details_fields))
            addActivityLog(ActionType.TEMPLATE_CREATE, f"{zone_template_form.data['name']}", details, request.user)

    else:
        zone_template_form = ZoneTemplateForm()
    zone_templates = ZoneTemplate.objects.all()
    return render(
        request,
        "web/app/admin/templates/index.html",
        {
            "active_tab": "templates",
            "page_title": _("Templates"),
            "templates": zone_templates,
            "zone_template_form":zone_template_form
        },
    )

@rbac_required('template.view', obj=lambda request, id: _template(id))
def edit_template(request, id):
    setting_record_types = enabled_record_types('')
    template = _template(id)
    template_records = RecordTemplate.objects.filter(zone_template=template)
    if request.method == "POST":
        require(request, 'template.edit', template)
        record_template_form = RecordTemplateForm(request.POST)
        zone_template_form = ZoneTemplateForm(request.POST, instance=template)

        if record_template_form.is_valid():
            record_template = record_template_form.save(commit=False)
            record_template.zone_template = template
            record_template.save()

            details_fields = {
                "template": template.name,
                "name": record_template.name,
                "type": record_template.record_type,
                "content": record_template.content,
                "ttl": record_template.ttl,
            }
            details = mergeActivityDetails(getFieldDetails(details_fields))
            addActivityLog(ActionType.TEMPLATE_RECORD_CREATE, f"({record_template.record_type}) {record_template.name} - {template.name} created", details, request.user)

            return redirect("pdaAdmin:edit_template", id)
        if zone_template_form.is_valid():
            new_template = zone_template_form.save()
            details_fields = {
                "old_name": template.name,
                "new_name": new_template.name,
                "old_kind": template.kind,
                "new_kind": new_template.kind,
                "old_nameservers": template.nameservers,
                "new_nameservers": new_template.nameservers,
            }
            details = mergeActivityDetails(getFieldDetails(details_fields))
            addActivityLog(ActionType.TEMPLATE_UPDATE, f"{zone_template_form.data['name']}", details, request.user)
            return redirect("pdaAdmin:edit_template", id)

    else:
        record_template_form = RecordTemplateForm()
        zone_template_form = ZoneTemplateForm(instance=template)

    return render(
        request,
        "web/app/admin/templates/edit.html",
        {
            "active_tab": "templates_create",
            "page_title": _("Zone"),
            "template":template,
            "setting_record_types":setting_record_types,
            "template_records":template_records,
            "zone_template_form": zone_template_form,
            "record_template_form": record_template_form
        },
    )

@rbac_required('cache.flush')
@require_POST
def clear_cache(request):
    Zone.objects.all().delete()
    Record.objects.all().delete()
    addActivityLog(ActionType.CLEAR_CACHE, f"Clearing Zone and Record Cache's", "Cache Cleared", request.user)
    return redirect('pdaAdmin:dashboard')

@rbac_required('user.delete')
@require_POST
def delete_user_view(request, id):
    user_instance = CustomUser.objects.filter(id=id).first()
    if user_instance is None:
        raise Http404
    _protect_superuser(request, user_instance)

    if user_instance.id == 1:
        messages.add_message(request, messages.ERROR, f"Cannot Delete system user")
    elif user_instance.id == request.user.id:
        messages.add_message(request, messages.ERROR, f"Cannot Delete yourself")
    else:
        user_instance = CustomUser.objects.filter(id=id).first()
        user_instance.delete()
        details_fields = {
            "username": user_instance.username,
            "email": user_instance.email,
            "first_name": user_instance.first_name,
            "last_name": user_instance.last_name,
            "is_superuser": user_instance.is_superuser,
        }
        details = mergeActivityDetails(getFieldDetails(details_fields))
        addActivityLog(ActionType.USER_DELETE, f"{user_instance.username} ({user_instance.email})", details, request.user)
    return redirect('pdaAdmin:users')

@rbac_required('user.view')
def users(request):
    if request.method == "POST":
        require(request, 'user.create')
        user_form = UserForm(request.POST)
        _restrict_superuser_field(request, user_form)
        if user_form.is_valid():
            new_user = user_form.save()  # creates and saves a new Account
            details_fields = {
                "username": new_user.username,
                "email": new_user.email,
                "first_name": new_user.first_name,
                "last_name": new_user.last_name,
                "is_superuser": new_user.is_superuser,
                "is_active": new_user.is_active,
            }
            details = mergeActivityDetails(getFieldDetails(details_fields))
            addActivityLog(ActionType.USER_CREATE, f"{new_user.username} ({new_user.email})", details, request.user)
    else:
        user_form = UserForm()
        _restrict_superuser_field(request, user_form)
    users = CustomUser.objects.all()

    return render(
        request,
        "web/app/admin/users/index.html",
        {
            "active_tab": "pda_users",
            "page_title": _("Accounts"),
            "users": users,
            "user_form": user_form
        },
    )

@rbac_required('user.view')
def user(request, id):
    _user = CustomUser.objects.filter(id=id).first()
    if _user is None:
        raise Http404
    user_form = UserForm(instance=_user)
    _restrict_superuser_field(request, user_form)
    user_groups_form = UserGroupsForm(instance=_user)

    if request.method == "POST":
        form_type = request.POST.get('form_type')
        if form_type == 'user':
            require(request, 'user.edit')
            _protect_superuser(request, _user)
            user_form = UserForm(request.POST, instance=_user)
            _restrict_superuser_field(request, user_form)
            if user_form.is_valid():
                updated_user = user_form.save()
                details_fields = {
                    "username": updated_user.username,
                    "email": updated_user.email,
                    "first_name": updated_user.first_name,
                    "last_name": updated_user.last_name,
                    "is_superuser": updated_user.is_superuser,
                    "is_active": updated_user.is_active,
                }
                details = mergeActivityDetails(getFieldDetails(details_fields))
                addActivityLog(ActionType.USER_UPDATE, f"{updated_user.username} ({updated_user.email})", details, request.user)
                return redirect("pdaAdmin:user", id)
        elif form_type == 'groups':
            require(request, 'user.manage_access')
            _protect_superuser(request, _user)
            user_groups_form = UserGroupsForm(request.POST, instance=_user)
            if user_groups_form.is_valid():
                old_groups = set(_user.groups.values_list('id', flat=True))
                new_groups = {g.id for g in user_groups_form.cleaned_data.get('groups', [])}
                gaps = []
                for added in Group.objects.filter(id__in=new_groups - old_groups):
                    gaps += delegation.missing_for_group(request.user, added)
                if gaps:
                    messages.error(request, delegation.refusal(sorted(set(gaps))))
                    return redirect("pdaAdmin:user", id)
                user_groups_form.save()
                details = mergeActivityDetails(getGroupDetails(new_groups, old_groups))
                addActivityLog(ActionType.USER_UPDATE, f"Groups updated for {_user.username}", details, request.user)
                return redirect("pdaAdmin:user", id)

    return render(
        request,
        "web/app/admin/users/edit.html",
        {
            "active_tab": "pda_user",
            "page_title": _("User"),
            "user": _user,
            "user_form": user_form,
            "user_groups_form": user_groups_form,
            **access_context(request, 'user', _user),
        },
    )

@rbac_required('group.delete')
@require_POST
def delete_group_view(request, id):
    group_instance = Group.objects.filter(id=id).first() if str(id).isdigit() else None
    if group_instance is None:
        raise Http404
    group_instance.delete()
    details_fields = {
        "name": group_instance.name,
    }
    details = mergeActivityDetails(getFieldDetails(details_fields))
    addActivityLog(ActionType.GROUP_DELETE, f"{group_instance.name}", details, request.user)

    return redirect('pdaAdmin:groups')

@rbac_required('group.view')
def groups(request):
    if request.method == "POST":
        require(request, 'group.create')
        group_form = GroupForm(request.POST)
        if group_form.is_valid():
            new_group = group_form.save()  # creates and saves a new Account
            details_fields = {
                "name": new_group.name,
            }
            details = mergeActivityDetails(getFieldDetails(details_fields))

            addActivityLog(ActionType.GROUP_CREATE, f"{group_form.data['name']}", details, request.user)
    else:
        group_form = GroupForm()
    _groups = Group.objects.all()

    return render(
        request,
        "web/app/admin/groups/index.html",
        {
            "active_tab": "pda_groups",
            "page_title": _("Accounts"),
            "groups": _groups,
            "group_form": group_form
        },
    )

@rbac_required('group.view')
def group(request, id):
    _group = Group.objects.filter(id=id).first()
    if _group is None:
        raise Http404
    group_form = GroupForm(instance=_group)
    if request.method == "POST" and request.POST.get('form_type') == 'group':
        require(request, 'group.edit')
        group_form = GroupForm(request.POST, instance=_group)
        old_name = _group.name
        if group_form.is_valid():
            new_group = group_form.save()
            details_fields = {
                "old_name": old_name,
                "new_name": new_group.name,
            }
            details = mergeActivityDetails(getFieldDetails(details_fields))
            addActivityLog(ActionType.GROUP_UPDATE, f"{old_name}", details, request.user)
            return redirect("pdaAdmin:group", id)

    return render(
        request,
        "web/app/admin/groups/edit.html",
        {
            "active_tab": "pda_group",
            "page_title": _("Group"),
            "group": _group,
            "group_form": group_form,
            "members": _group.user_set.order_by('username'),
            **access_context(request, 'group', _group),
        },
    )


SETTINGS_FORMS = {
    'social': 'settings.auth',
    'create_tsig': 'settings.tsig',
    'delete_tsig': 'settings.tsig',
    'get_tsig': 'settings.tsig',
}

ZONE_FORMS = {
    'zone': 'zone.edit',
    'recordEdit': 'record.edit',
    'recordCreate': 'record.create',
    'add_dns_sec_key': 'zone.dnssec_edit',
    'delete_dns_sec_key': 'zone.dnssec_edit',
    'soa_edit_api': 'zone.soa_edit',
    'set_axfr_tsig': 'zone.metadata_edit',
    'set_metadata': 'zone.metadata_edit',
    'delete_metadata': 'zone.metadata_edit',
}


def _account(id):
    account = Account.objects.filter(id=id).first() if _is_valid_uuid(id) else None
    if account is None:
        raise Http404
    return account


def _template(id):
    template = ZoneTemplate.objects.filter(id=id).first() if str(id).isdigit() else None
    if template is None:
        raise Http404
    return template


def _protect_superuser(request, target):
    """Only a superuser may change or delete a superuser account."""
    if target.is_superuser and not request.user.is_superuser:
        raise PermissionDenied('Only a superuser can change a superuser account.')


def _restrict_superuser_field(request, form):
    if not request.user.is_superuser:
        form.fields.pop('is_superuser', None)


def _is_valid_uuid(value):
    try:
        uuid_obj = uuid.UUID(str(value))
        return True
    except ValueError:
        return False
