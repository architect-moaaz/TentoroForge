"""The connectors Forge ships, in the one connector format (`services.connections.connectors`).

Mail, sign-in, maps and Mews serve the needs the app's runtime already has; their tests are Forge's own checks
(`services.connections.checks`). The business systems — Microsoft 365 calendar and Teams, Google Calendar and Meet,
Salesforce, HubSpot, Twilio and DocuSign — are described entirely as data: how to sign in, the harmless test call,
the actions a workflow step performs, what to set at the provider, and what each provider's errors mean.

Each system asks only for what its actions need (the scopes below), and each client registers its own app at the
provider (plan decision 1, default until decided otherwise).
"""
from __future__ import annotations

from services.connections.connectors import (
    EMAIL, MAPS, MEWS, SIGN_IN, SYSTEM, Action, Auth, Connector, ErrorRule, Field, Input, OAuth, Request, SetupItem,
)


def _registry_fields(provider: str, *, extra: tuple[Field, ...] = (), required: tuple[str, ...] = ()) -> tuple[Field, ...]:
    from services.node_config_specs import keys_for_provider
    out = [Field(k.key, k.label, secret=k.kind == "password", required=k.required or k.key in required,
                 help_url=k.help_url, options=tuple(k.options or ())) for k in keys_for_provider(provider)
           if k.key != _FROM.name and not getattr(k, "platform_only", False)]
    names = {f.name for f in out}
    return tuple(out) + tuple(f for f in extra if f.name not in names)


def _obtained(fields: tuple[Field, ...], *names: str) -> tuple[Field, ...]:
    """These fields are filled by the provider sign-in, never typed."""
    from dataclasses import replace
    return tuple(replace(f, obtained=True, required=False) if f.name in names else f for f in fields)


#: The sender's address every mail connector carries: the runtime reads one name for it whichever sends.
_FROM = Field("FORGE_EMAIL_FROM", "Send as (the address people see)", help="For example welcome@yourcompany.com.")

#: The DNS records that let mail from the sender's domain arrive (`services.connections.setup` reads them).
_MAIL_DNS = (
    SetupItem("spf", "dns", "SPF record for the sending domain",
              "A TXT record at the domain naming who may send its mail. Forge reads it and says what to add."),
    SetupItem("dkim", "dns", "DKIM record for the sending domain",
              "The signing key the mail service gives you, as a TXT or CNAME record at the domain."),
    SetupItem("dmarc", "dns", "DMARC record for the sending domain",
              "A TXT record at _dmarc.<domain>, e.g. v=DMARC1; p=none; — receivers trust the mail more with one."),
)

_NET_ERRORS = (
    ErrorRule(r"timed? ?out|timeout", "The service did not answer in time.", "Check the address, then try again in a minute."),
    ErrorRule(r"name or service not known|nodename nor servname|getaddrinfo|cannot find a server",
              "There is no server at that address.", "Check the spelling of the address."),
    ErrorRule(r"connection refused", "The server refused the connection on that port.",
              "Check the port, and that the service accepts connections from the internet."),
)

_OAUTH_ERRORS = (
    ErrorRule(r"invalid_grant", "The sign-in has expired or was withdrawn at the provider.",
              "Press “Sign in” on this connection again."),
    ErrorRule(r"invalid_client|unauthorized_client", "The provider refused the client ID or secret.",
              "Copy both again from the app you registered at the provider; a secret is shown once, when it is made."),
    ErrorRule(r"redirect_uri_mismatch|redirect_uri.*(not|does not) match|AADSTS50011",
              "The provider does not know Forge's sign-in return address yet.",
              "Add the return address shown under Provider setup to the app you registered there."),
)

_HTTP_ERRORS = (
    ErrorRule(r"^401\b", "The service refused the keys.", "Check them, or sign in again."),
    ErrorRule(r"^403\b", "The keys work, but are not allowed to do this.", "Give the app you registered the permission named in Provider setup."),
    ErrorRule(r"^404\b", "The service has no such thing at that address.", "Check the account or record it points at."),
    ErrorRule(r"^429\b", "The service is limiting how often it is called.", "Wait a minute; if it keeps happening, the plan at the provider may be too small."),
    ErrorRule(r"^5\d\d\b", "The service had a fault of its own.", "Try again in a few minutes."),
)


def _sign_in(cid: str, name: str, provider: str, console: str, *, asks_issuer: bool = False, tenant: bool = False,
             errors: tuple[ErrorRule, ...] = (), registers: str = "", how: str = "") -> Connector:
    fields = [Field("client_id", "Client ID", required=True, help=f"From the app you registered with {name}.", help_url=console),
              Field("client_secret", "Client secret", secret=True, required=True, help=f"From the same app at {name}.",
                    help_url=console)]
    if tenant or asks_issuer:
        fields.insert(0, Field("issuer", "Sign-in address (issuer)", required=not tenant,
                               help="Leave empty for any Microsoft account, or your organisation's: "
                                    "https://login.microsoftonline.com/<tenant>/v2.0." if tenant
                               else "The provider's issuer address, e.g. https://accounts.example.com."))
    return Connector(
        cid, f"{name} sign-in", "Sign-in", f"Lets people sign in with their {name} account.", SIGN_IN, tuple(fields),
        sign_in_provider=provider, tags=("sso", "login", "oauth", "openid"),
        setup=(SetupItem("redirects", "callback", "The apps' sign-in return addresses",
                         how or f"Add each address to the app you registered at {name}, as an authorised redirect URI. "
                         "Each app that signs in with this connection has one for Test and one for Live.", console,
                         registers=registers),),
        errors=errors + _OAUTH_ERRORS + _NET_ERRORS, docs_url=console)


_MS_ERRORS = (
    ErrorRule(r"AADSTS50011", "Microsoft doesn't know this app's address yet.",
              "In Entra → App registrations → your app → Authentication, add the redirect address shown under Provider setup."),
    ErrorRule(r"AADSTS7000215", "Microsoft refused the client secret.", "Make a new secret in Entra (Certificates & secrets) and paste its Value, not its ID."),
    ErrorRule(r"AADSTS700016", "Microsoft has no app with that client ID in this directory.",
              "Copy the Application (client) ID again, and check the tenant."),
    ErrorRule(r"AADSTS90002", "Microsoft has no directory (tenant) with that name.", "Check the tenant ID or domain."),
    ErrorRule(r"AADSTS50194", "This Microsoft app is for one organisation's accounts only.",
              "Enter that organisation's tenant in the issuer, or let the app accept accounts in any organisation."),
    ErrorRule(r"AADSTS65001", "Nobody has agreed to the app's permissions yet.", "An admin of the Microsoft directory grants consent in Entra → API permissions."),
)


def _mail() -> tuple[Connector, ...]:
    smtp_errors = (
        ErrorRule(r"535 5\.7\.139", "Microsoft 365 turned off mail-server sign-in (SMTP AUTH) for this mailbox.",
                  "Connect “Microsoft 365 mail” instead, or ask the mailbox admin to turn on Authenticated SMTP for it."),
        ErrorRule(r"535|authentication (unsuccessful|failed)|username and password not accepted",
                  "The mail server refused the user name or password.",
                  "Check both. With Google or Microsoft mail, an app password may be needed."),
        ErrorRule(r"550 5\.7\.60|not allowed to send as|send as denied",
                  "The mailbox is not allowed to send as the “Send as” address.",
                  "Use the mailbox's own address, or give it Send As permission for that address."),
        ErrorRule(r"starttls|ssl|wrong version number", "The mail server and Forge disagree on encryption.",
                  "Use port 587 (STARTTLS) or 465 (SSL)."),
    )
    return (
        Connector("smtp", "Your mail server", "Email", "Sends the app's email through your own mail server.", EMAIL,
                  _registry_fields("smtp", extra=(_FROM,), required=("SMTP_HOST",)), legacy_provider="smtp",
                  tags=("mail", "smtp", "email"), setup=_MAIL_DNS, errors=smtp_errors + _NET_ERRORS),
        Connector("msgraph", "Microsoft 365 mail", "Email", "Sends the app's email from a Microsoft 365 mailbox.", EMAIL,
                  _obtained(_registry_fields("msgraph", extra=(_FROM,)), "MSGRAPH_REFRESH_TOKEN", "MSGRAPH_REFRESH_TOKEN_ISSUED_AT"),
                  legacy_provider="msgraph",
                  # The mailbox signs in for itself (delegated Mail.Send), which needs no Global Administrator:
                  # `services.msgraph_sign_in` says why. The app refreshes with what this keeps.
                  oauth=OAuth("https://login.microsoftonline.com/{{key.MSGRAPH_TENANT_ID|url}}/oauth2/v2.0/authorize",
                              "https://login.microsoftonline.com/{{key.MSGRAPH_TENANT_ID|url}}/oauth2/v2.0/token",
                              scopes=("offline_access", "https://graph.microsoft.com/Mail.Send"),
                              client_id_field="MSGRAPH_CLIENT_ID", client_secret_field="MSGRAPH_CLIENT_SECRET",
                              store=(("refresh_token", "MSGRAPH_REFRESH_TOKEN"), ("issued_at", "MSGRAPH_REFRESH_TOKEN_ISSUED_AT"))),
                  tags=("outlook", "office", "exchange", "email"),
                  setup=(SetupItem("mail_send", "permission", "Mail.Send permission, with admin consent",
                                   "In Entra → App registrations → your app → API permissions, add Microsoft Graph "
                                   "Mail.Send and grant admin consent.",
                                   "https://entra.microsoft.com/#view/Microsoft_AAD_RegisteredApps/ApplicationsListBlade"),
                         _forge_redirect("Microsoft", "Entra → your app → Authentication → Web", ""),
                         *_MAIL_DNS),
                  errors=_MS_ERRORS + (
                      ErrorRule(r"ErrorAccessDenied|Access is denied", "Microsoft refused to send from that mailbox.",
                                "Grant Mail.Send with admin consent, and check the mailbox exists and is licensed."),
                      ErrorRule(r"ErrorSendAsDenied", "The mailbox is not allowed to send as the “Send as” address.",
                                "Use the mailbox's own address, or give it Send As permission."),
                  ) + _NET_ERRORS),
        Connector("resend", "Resend", "Email", "Sends the app's email through Resend.", EMAIL,
                  _registry_fields("resend", extra=(_FROM,), required=("RESEND_API_KEY",)), legacy_provider="resend",
                  tags=("email",), base_url="https://api.resend.com", auth=Auth("bearer", token="RESEND_API_KEY"),
                  test=Request("GET", "/domains"),
                  setup=(SetupItem("domain", "dns", "The sending domain, verified at Resend",
                                   "In Resend → Domains, add the domain of the “Send as” address and add the records it "
                                   "shows at your DNS provider.", "https://resend.com/domains"),),
                  errors=(ErrorRule(r"^401|api key is invalid", "Resend refused the API key.", "Make a new key at resend.com/api-keys."),
                          ErrorRule(r"domain is not verified|not verified", "The “Send as” address's domain is not verified at Resend.",
                                    "Verify the domain in Resend → Domains."),
                          ErrorRule(r"^403\b.*restricted|only send testing emails", "This Resend key may only send test mail.",
                                    "Make a key with full sending access."),) + _HTTP_ERRORS + _NET_ERRORS),
    )


def _sign_ins() -> tuple[Connector, ...]:
    return (
        _sign_in("google", "Google", "google", "https://console.cloud.google.com/apis/credentials", errors=(
            ErrorRule(r"deleted_client", "Google says this client was deleted.", "Make a new OAuth client in Google Cloud → Credentials."),
            ErrorRule(r"org_internal", "This Google app only accepts accounts of one Google Workspace.",
                      "In the OAuth consent screen, make the app External, or sign in with that Workspace's accounts."),
        )),
        _sign_in("microsoft", "Microsoft", "microsoft", "https://entra.microsoft.com/#view/Microsoft_AAD_RegisteredApps/ApplicationsListBlade",
                 tenant=True, errors=_MS_ERRORS, registers="microsoft_graph",
                 how="Add each address in Entra → App registrations → your app → Authentication, as a Web redirect URI. "
                     "Or let Forge add them: give the app the Microsoft Graph application permission "
                     "Application.ReadWrite.OwnedBy (with the app an owner of itself) or Application.ReadWrite.All, grant "
                     "admin consent, put your directory in the sign-in address, then press “Add them for me”."),
        _sign_in("linkedin", "LinkedIn", "linkedin", "https://www.linkedin.com/developers/apps", errors=(
            ErrorRule(r"unauthorized_scope_error|scope.*not authorized", "LinkedIn has not given the app sign-in.",
                      "In the LinkedIn developer portal → Products, add “Sign In with LinkedIn using OpenID Connect”."),
        )),
        _sign_in("oidc", "Other OpenID", "oidc", "", asks_issuer=True),
        _saml(),
    )


def _saml() -> Connector:
    """Your organisation's own identity provider over SAML (Okta, Entra, ADFS, Ping, OneLogin …), through the
    platform's SAML bridge: the identity provider's metadata is typed; the bridge's client ID and secret are
    obtained by registering it, once for every app that signs in with the connection."""
    fields = (
        Field("metadata_url", "Identity provider metadata address",
              help="The URL of your identity provider's SAML metadata (federation metadata). Or paste the file below."),
        Field("metadata_xml", "Identity provider metadata (the file's contents)",
              help="Only when there is no metadata address: paste the whole XML file.", long=True),
        Field("issuer", "Bridge address", obtained=True),
        Field("client_id", "Bridge client ID", obtained=True),
        Field("client_secret", "Bridge client secret", secret=True, obtained=True),
    )
    return Connector(
        "saml", "Your company's SAML sign-in", "Sign-in",
        "Lets people sign in through your organisation's own identity provider (Okta, Entra, ADFS, Ping, OneLogin …).",
        SIGN_IN, fields, sign_in_provider="saml", tags=("sso", "saml", "login", "okta", "adfs", "identity provider"),
        setup=(
            SetupItem("saml_sp", "address", "Forge's sign-in details, for your identity provider",
                      "In your identity provider, add an application (SAML) with these values: where people are sent "
                      "back (ACS URL), and its identifier (Entity ID / audience). Most providers also take the metadata "
                      "address instead."),
            SetupItem("redirects", "callback", "The apps' sign-in return addresses",
                      "Forge allows these at its SAML bridge itself, on every Test and before an address change: "
                      "nothing to do at your identity provider.", registers="saml_bridge"),
        ),
        errors=(
            ErrorRule(r"no entityID|not SAML", "That is not SAML identity-provider metadata.",
                      "Copy the identity provider's metadata address again: it ends in .xml or says “federation metadata”."),
            ErrorRule(r"bridge is not hosted", "This platform does not host its SAML bridge yet.",
                      "The platform's operator sets JACKSON_URL and JACKSON_API_KEY (docker compose --profile sso)."),
        ) + _NET_ERRORS)


def _maps_and_mews() -> tuple[Connector, ...]:
    return (
        Connector("google_maps", "Google Maps", "Maps", "Shows maps and finds addresses in the app.", MAPS,
                  _registry_fields("google_maps", required=("GOOGLE_MAPS_API_KEY",)), legacy_provider="google_maps",
                  tags=("map", "places", "address"), base_url="https://maps.googleapis.com/maps/api",
                  test=Request("GET", "/geocode/json", query=(("address", "London"), ("key", "{{key.GOOGLE_MAPS_API_KEY}}"))),
                  setup=(SetupItem("apis", "permission", "Maps APIs turned on, with billing",
                                   "In Google Cloud → APIs & Services, enable Maps JavaScript, Geocoding, Places, Routes and "
                                   "Directions, and attach a billing account.", "https://console.cloud.google.com/google/maps-apis"),),
                  errors=(ErrorRule(r"not authorized to use this API|API project is not authorized",
                                    "The key's Google project has not turned on this Maps API.",
                                    "Enable Geocoding, Places and Routes in Google Cloud → APIs & Services."),
                          ErrorRule(r"referer restrictions", "The key only works from named websites, and Forge checks it from its server.",
                                    "Allow the app's addresses and leave server use unrestricted, or use a second key without referrer limits."),
                          ErrorRule(r"billing", "Google Maps needs a billing account on the key's project.",
                                    "Attach one in Google Cloud → Billing."),
                          ErrorRule(r"API key is invalid|INVALID_REQUEST.*key|REQUEST_DENIED", "Google refused the key.",
                                    "Copy it again from Google Cloud → Credentials."),) + _NET_ERRORS),
        Connector("mews", "Mews", "Business systems", "Reads and changes hotel bookings in Mews.", MEWS,
                  _registry_fields("mews"), legacy_provider="mews", tags=("hotel", "pms", "booking"),
                  errors=(ErrorRule(r"invalid (client|access) ?token|^401|^403", "Mews refused the tokens.",
                                    "Copy the client token and the property's access token again. Demo tokens only work with "
                                    "Environment “demo”."),) + _HTTP_ERRORS + _NET_ERRORS),
    )


def _forge_redirect(provider: str, where: str, url: str) -> SetupItem:
    return SetupItem("forge_redirect", "callback", "Forge's sign-in return address",
                     f"Add it to the app you registered at {provider} ({where}).", url)


def _when(prefix: str = "") -> tuple[Input, ...]:
    return (Input("start", "Starts", "datetime", True, "Date and time, e.g. 2026-12-21T15:00"),
            Input("end", "Ends", "datetime", True),
            Input("time_zone", "Time zone", "text", False, "e.g. Asia/Dubai. Empty: UTC."))


def _systems() -> tuple[Connector, ...]:
    m365_fields = (
        Field("tenant", "Directory (tenant)", help="Your organisation's tenant ID or domain; empty for “common”.",
              help_url="https://entra.microsoft.com/#view/Microsoft_AAD_IAM/TenantOverview.ReactView"),
        Field("client_id", "Application (client) ID", required=True,
              help_url="https://entra.microsoft.com/#view/Microsoft_AAD_RegisteredApps/ApplicationsListBlade"),
        Field("client_secret", "Client secret", secret=True, required=True, help="Its Value, from Certificates & secrets."),
        Field("access_token", "Access token", secret=True, obtained=True),
        Field("refresh_token", "Refresh token", secret=True, obtained=True),
        Field("expires_at", "Expires", obtained=True),
    )
    event_body = {
        "subject": "{{in.subject}}", "body": {"contentType": "HTML", "content": "{{in.notes}}"},
        "start": {"dateTime": "{{in.start}}", "timeZone": "{{in.time_zone|or:UTC}}"},
        "end": {"dateTime": "{{in.end}}", "timeZone": "{{in.time_zone|or:UTC}}"},
        "attendees": [{"emailAddress": {"address": "{{in.attendee_email}}", "name": "{{in.attendee_name}}"}, "type": "required"}],
    }
    people = (Input("attendee_email", "Invite (email)", "email", True), Input("attendee_name", "Their name", "text"))
    microsoft365 = Connector(
        "microsoft365", "Microsoft 365 calendar and Teams", "Business systems",
        "Books meetings in Outlook calendars, with a Teams link.", SYSTEM, m365_fields,
        tags=("outlook", "teams", "calendar", "meeting", "office", "interview"),
        base_url="https://graph.microsoft.com/v1.0", auth=Auth("oauth2"),
        oauth=OAuth("https://login.microsoftonline.com/{{key.tenant|or:common}}/oauth2/v2.0/authorize",
                    "https://login.microsoftonline.com/{{key.tenant|or:common}}/oauth2/v2.0/token",
                    scopes=("offline_access", "User.Read", "Calendars.ReadWrite", "OnlineMeetings.ReadWrite")),
        test=Request("GET", "/me"),
        actions=(
            Action("create_teams_meeting", "Book a Teams meeting", "Puts a meeting with a Teams link in the signed-in calendar and invites someone.",
                   (Input("subject", "Title", "text", True), *_when(), *people, Input("notes", "Message", "long_text")),
                   Request("POST", "/me/events", body={**event_body, "isOnlineMeeting": True, "onlineMeetingProvider": "teamsForBusiness"}),
                   (("event_id", "id"), ("join_url", "onlineMeeting.joinUrl"), ("calendar_link", "webLink"))),
            Action("create_event", "Add a calendar event", "Puts an event in the signed-in Outlook calendar and invites someone.",
                   (Input("subject", "Title", "text", True), *_when(), *people, Input("notes", "Message", "long_text")),
                   Request("POST", "/me/events", body=event_body), (("event_id", "id"), ("calendar_link", "webLink"))),
        ),
        setup=(SetupItem("permissions", "permission", "Calendar and meeting permissions",
                         "In Entra → your app → API permissions, add delegated Microsoft Graph Calendars.ReadWrite, "
                         "OnlineMeetings.ReadWrite, User.Read and offline_access.",
                         "https://entra.microsoft.com/#view/Microsoft_AAD_RegisteredApps/ApplicationsListBlade"),
               _forge_redirect("Microsoft", "Entra → your app → Authentication → Web", "")),
        errors=_MS_ERRORS + (ErrorRule(r"ErrorAccessDenied|Access is denied", "Microsoft refused: the account may not use calendars or Teams.",
                                       "Check the signed-in account has an Exchange and Teams licence, and the permissions under Provider setup."),)
        + _OAUTH_ERRORS + _HTTP_ERRORS + _NET_ERRORS,
        docs_url="https://learn.microsoft.com/graph/api/user-post-events")

    google_fields = (
        Field("client_id", "OAuth client ID", required=True, help_url="https://console.cloud.google.com/apis/credentials"),
        Field("client_secret", "OAuth client secret", secret=True, required=True),
        Field("access_token", "Access token", secret=True, obtained=True),
        Field("refresh_token", "Refresh token", secret=True, obtained=True),
        Field("expires_at", "Expires", obtained=True),
    )
    google_calendar = Connector(
        "google_calendar", "Google Calendar and Meet", "Business systems",
        "Books meetings in Google Calendar, with a Meet link.", SYSTEM, google_fields,
        tags=("gmail", "calendar", "meet", "meeting", "workspace", "interview"),
        base_url="https://www.googleapis.com/calendar/v3", auth=Auth("oauth2"),
        oauth=OAuth("https://accounts.google.com/o/oauth2/v2/auth", "https://oauth2.googleapis.com/token",
                    scopes=("https://www.googleapis.com/auth/calendar.events",),
                    params=(("access_type", "offline"), ("prompt", "consent"))),
        test=Request("GET", "/calendars/primary/events", query=(("maxResults", "1"),)),
        actions=(
            Action("create_meet_event", "Book a Google Meet", "Puts a meeting with a Meet link in the signed-in calendar and invites someone.",
                   (Input("summary", "Title", "text", True), *_when(), Input("attendee_email", "Invite (email)", "email", True),
                    Input("description", "Message", "long_text")),
                   Request("POST", "/calendars/primary/events", query=(("conferenceDataVersion", "1"), ("sendUpdates", "all")),
                           body={"summary": "{{in.summary}}", "description": "{{in.description}}",
                                 "start": {"dateTime": "{{in.start}}", "timeZone": "{{in.time_zone|or:UTC}}"},
                                 "end": {"dateTime": "{{in.end}}", "timeZone": "{{in.time_zone|or:UTC}}"},
                                 "attendees": [{"email": "{{in.attendee_email}}"}],
                                 "conferenceData": {"createRequest": {"requestId": "{{uuid}}",
                                                                      "conferenceSolutionKey": {"type": "hangoutsMeet"}}}}),
                   (("event_id", "id"), ("meet_link", "hangoutLink"), ("calendar_link", "htmlLink"))),
        ),
        setup=(SetupItem("api", "permission", "Google Calendar API turned on",
                         "In Google Cloud → APIs & Services → Library, enable the Google Calendar API, and add the calendar.events "
                         "scope on the OAuth consent screen.", "https://console.cloud.google.com/apis/library/calendar-json.googleapis.com"),
               _forge_redirect("Google", "Google Cloud → Credentials → your OAuth client → Authorised redirect URIs", "")),
        errors=(ErrorRule(r"accessNotConfigured|has not been used in project|is disabled", "The Google Calendar API is off in the client's Google project.",
                          "Enable it under Provider setup."),
                ErrorRule(r"insufficient(Permissions)?|ACCESS_TOKEN_SCOPE_INSUFFICIENT", "The sign-in did not allow calendar changes.",
                          "Sign in again and allow access to the calendar."),) + _OAUTH_ERRORS + _HTTP_ERRORS + _NET_ERRORS,
        docs_url="https://developers.google.com/calendar/api/v3/reference/events/insert")

    salesforce = Connector(
        "salesforce", "Salesforce", "Business systems", "Adds and finds contacts and leads in Salesforce.", SYSTEM,
        (Field("login_url", "Sign-in address", help="https://login.salesforce.com, or https://test.salesforce.com for a sandbox.",
               options=("https://login.salesforce.com", "https://test.salesforce.com")),
         Field("client_id", "Consumer key", required=True, help="From your Connected App (Setup → App Manager).",
               help_url="https://help.salesforce.com/s/articleView?id=sf.connected_app_create.htm"),
         Field("client_secret", "Consumer secret", secret=True, required=True),
         Field("access_token", "Access token", secret=True, obtained=True),
         Field("refresh_token", "Refresh token", secret=True, obtained=True),
         Field("instance_url", "Your Salesforce address", obtained=True),
         Field("expires_at", "Expires", obtained=True)),
        tags=("crm", "contact", "lead", "account", "hire"),
        base_url="{{key.instance_url}}/services/data/v60.0", auth=Auth("oauth2"),
        oauth=OAuth("{{key.login_url|or:https://login.salesforce.com}}/services/oauth2/authorize",
                    "{{key.login_url|or:https://login.salesforce.com}}/services/oauth2/token",
                    scopes=("api", "refresh_token"), keep=("instance_url",)),
        test=Request("GET", "/limits"),
        actions=(
            Action("create_contact", "Add a contact", "Adds a contact to Salesforce.",
                   (Input("first_name", "First name"), Input("last_name", "Last name", required=True),
                    Input("email", "Email", "email"), Input("phone", "Phone", "phone"), Input("title", "Job title")),
                   Request("POST", "/sobjects/Contact", body={"FirstName": "{{in.first_name}}", "LastName": "{{in.last_name}}",
                                                              "Email": "{{in.email}}", "Phone": "{{in.phone}}", "Title": "{{in.title}}"}),
                   (("contact_id", "id"),)),
            Action("create_lead", "Add a lead", "Adds a lead to Salesforce.",
                   (Input("first_name", "First name"), Input("last_name", "Last name", required=True),
                    Input("company", "Company", required=True), Input("email", "Email", "email")),
                   Request("POST", "/sobjects/Lead", body={"FirstName": "{{in.first_name}}", "LastName": "{{in.last_name}}",
                                                           "Company": "{{in.company}}", "Email": "{{in.email}}"}),
                   (("lead_id", "id"),)),
            Action("find_contact", "Find a contact by email", "Looks a contact up in Salesforce by email.",
                   (Input("email", "Email", "email", True),),
                   Request("GET", "/query", query=(("q", "SELECT Id, Name, Email FROM Contact WHERE Email = '{{in.email|soql}}' LIMIT 1"),)),
                   (("contact_id", "records.0.Id"), ("name", "records.0.Name"), ("found", "totalSize")), writes=False),
        ),
        setup=(_forge_redirect("Salesforce", "Setup → App Manager → your Connected App → Callback URL", ""),
               SetupItem("scopes", "permission", "OAuth scopes", "In the Connected App, select the scopes “api” and “refresh_token, offline_access”.")),
        errors=(ErrorRule(r"INVALID_SESSION_ID", "The Salesforce sign-in has expired.", "Press “Sign in” on this connection again."),
                ErrorRule(r"API_DISABLED_FOR_ORG|API is not enabled", "This Salesforce edition does not allow API access.",
                          "API access needs Enterprise, Unlimited, Developer or Performance edition, or the API add-on."),
                ErrorRule(r"INSUFFICIENT_ACCESS", "The signed-in Salesforce user may not do this.", "Sign in as a user with access to these records."),
                ErrorRule(r"REQUIRED_FIELD_MISSING", "Salesforce needs a field the step left empty.", "Fill every required input of the step."),
                ErrorRule(r"INVALID_FIELD|INVALID_TYPE", "Salesforce does not have a field or record type the step names.",
                          "Check the step's inputs against your Salesforce setup."),
                ErrorRule(r"DUPLICATES_DETECTED", "Salesforce found this record already.", "Find the contact first, or change Salesforce's duplicate rules."),)
        + _OAUTH_ERRORS + _HTTP_ERRORS + _NET_ERRORS,
        docs_url="https://developer.salesforce.com/docs/atlas.en-us.api_rest.meta/api_rest/")

    hubspot = Connector(
        "hubspot", "HubSpot", "Business systems", "Adds and finds contacts and deals in HubSpot.", SYSTEM,
        (Field("access_token", "Private app access token", secret=True, required=True,
               help="HubSpot → Settings → Integrations → Private apps → your app → Access token.",
               help_url="https://developers.hubspot.com/docs/api/private-apps"),),
        tags=("crm", "contact", "deal", "marketing"),
        base_url="https://api.hubapi.com", auth=Auth("bearer", token="access_token"),
        test=Request("GET", "/crm/v3/objects/contacts", query=(("limit", "1"),)),
        actions=(
            Action("create_contact", "Add a contact", "Adds a contact to HubSpot.",
                   (Input("email", "Email", "email", True), Input("first_name", "First name"), Input("last_name", "Last name"),
                    Input("phone", "Phone", "phone"), Input("company", "Company")),
                   Request("POST", "/crm/v3/objects/contacts", body={"properties": {
                       "email": "{{in.email}}", "firstname": "{{in.first_name}}", "lastname": "{{in.last_name}}",
                       "phone": "{{in.phone}}", "company": "{{in.company}}"}}),
                   (("contact_id", "id"),)),
            Action("create_deal", "Add a deal", "Adds a deal to HubSpot's default pipeline.",
                   (Input("name", "Deal name", required=True), Input("amount", "Amount", "number"),
                    Input("stage", "Stage", help="A stage's internal name, e.g. appointmentscheduled. Empty: the first stage.")),
                   Request("POST", "/crm/v3/objects/deals", body={"properties": {
                       "dealname": "{{in.name}}", "amount": "{{in.amount}}", "pipeline": "default",
                       "dealstage": "{{in.stage|or:appointmentscheduled}}"}}),
                   (("deal_id", "id"),)),
            Action("find_contact", "Find a contact by email", "Looks a contact up in HubSpot by email.",
                   (Input("email", "Email", "email", True),),
                   Request("POST", "/crm/v3/objects/contacts/search", body={
                       "filterGroups": [{"filters": [{"propertyName": "email", "operator": "EQ", "value": "{{in.email}}"}]}], "limit": 1}),
                   (("contact_id", "results.0.id"), ("found", "total")), writes=False),
        ),
        setup=(SetupItem("scopes", "permission", "Private app scopes",
                         "In the private app's Scopes, tick crm.objects.contacts.read and .write, and crm.objects.deals.read and .write."),),
        errors=(ErrorRule(r"MISSING_SCOPES|missing.*scope", "The HubSpot private app was not given this permission.",
                          "Add the scopes under Provider setup to the private app, then copy its token again."),
                ErrorRule(r"^401|expired|invalid.*token", "HubSpot refused the access token.", "Copy the private app's token again."),
                ErrorRule(r"^409|already exists", "HubSpot has this contact already.", "Find the contact by email first."),)
        + _HTTP_ERRORS + _NET_ERRORS,
        docs_url="https://developers.hubspot.com/docs/api/crm/contacts")

    twilio = Connector(
        "twilio", "Twilio", "Business systems", "Sends text messages and WhatsApp messages.", SYSTEM,
        (Field("account_sid", "Account SID", required=True, help="Twilio console → Account info. Starts with AC.",
               help_url="https://console.twilio.com/"),
         Field("auth_token", "Auth token", secret=True, required=True),
         Field("from_number", "Send texts from", help="A Twilio phone number in +44… form."),
         Field("whatsapp_from", "Send WhatsApp from", help="Your approved WhatsApp sender in +44… form.")),
        tags=("sms", "text", "whatsapp", "phone", "message"),
        base_url="https://api.twilio.com/2010-04-01/Accounts/{{key.account_sid}}",
        auth=Auth("basic", user="account_sid", password="auth_token"),
        test=Request("GET", ".json"),
        actions=(
            Action("send_sms", "Send a text message", "Sends an SMS to a phone number.",
                   (Input("to", "To (phone)", "phone", True, "In +44… form."), Input("message", "Message", "long_text", True)),
                   Request("POST", "/Messages.json", body={"To": "{{in.to}}", "From": "{{key.from_number}}", "Body": "{{in.message}}"},
                           body_type="form"),
                   (("message_id", "sid"), ("status", "status"))),
            Action("send_whatsapp", "Send a WhatsApp message", "Sends a WhatsApp message to a phone number.",
                   (Input("to", "To (phone)", "phone", True, "In +44… form."), Input("message", "Message", "long_text", True)),
                   Request("POST", "/Messages.json", body={"To": "whatsapp:{{in.to}}", "From": "whatsapp:{{key.whatsapp_from}}",
                                                           "Body": "{{in.message}}"}, body_type="form"),
                   (("message_id", "sid"), ("status", "status"))),
        ),
        setup=(SetupItem("sender", "note", "A sending number, and a WhatsApp sender",
                         "Buy a number in Twilio → Phone numbers; WhatsApp needs a sender approved in Twilio → Messaging → Senders.",
                         "https://console.twilio.com/us1/develop/phone-numbers/manage/incoming"),),
        errors=(ErrorRule(r"\b20003\b|authenticate", "Twilio refused the Account SID or auth token.", "Copy both again from the Twilio console."),
                ErrorRule(r"\b21211\b|not a valid phone number", "The number to send to is not a valid phone number.", "Use +country form, e.g. +971501234567."),
                ErrorRule(r"\b21608\b|unverified", "A Twilio trial account can only text numbers verified in the console.",
                          "Verify the number, or upgrade the Twilio account."),
                ErrorRule(r"\b21606\b|21659|is not a valid.*From|not a Twilio phone number", "The “send from” number is not one of this Twilio account's.",
                          "Use a number from Twilio → Phone numbers."),
                ErrorRule(r"\b63007\b|\b63016\b|whatsapp", "WhatsApp refused the message.",
                          "Check the WhatsApp sender is approved; outside a 24-hour reply window WhatsApp needs an approved template."),)
        + _HTTP_ERRORS + _NET_ERRORS,
        docs_url="https://www.twilio.com/docs/messaging/api/message-resource")

    docusign = Connector(
        "docusign", "DocuSign", "Business systems", "Sends documents for e-signature from your DocuSign templates.", SYSTEM,
        (Field("auth_host", "DocuSign environment", help="account-d.docusign.com for the developer (demo) account; account.docusign.com live.",
               options=("account-d.docusign.com", "account.docusign.com")),
         Field("client_id", "Integration key", required=True, help="DocuSign → Settings → Apps and Keys.",
               help_url="https://admindemo.docusign.com/apps-and-keys"),
         Field("client_secret", "Secret key", secret=True, required=True),
         Field("access_token", "Access token", secret=True, obtained=True),
         Field("refresh_token", "Refresh token", secret=True, obtained=True),
         Field("account_id", "Account", obtained=True),
         Field("base_uri", "Account address", obtained=True),
         Field("expires_at", "Expires", obtained=True)),
        tags=("signature", "esign", "contract", "offer", "sign"),
        base_url="{{key.base_uri}}/restapi/v2.1/accounts/{{key.account_id}}", auth=Auth("oauth2"),
        oauth=OAuth("https://{{key.auth_host|or:account-d.docusign.com}}/oauth/auth",
                    "https://{{key.auth_host|or:account-d.docusign.com}}/oauth/token", scopes=("signature", "extended"),
                    account_url="https://{{key.auth_host|or:account-d.docusign.com}}/oauth/userinfo",
                    account=(("account_id", "accounts.0.account_id"), ("base_uri", "accounts.0.base_uri")),
                    secret_in_body=False),
        test=Request("GET", ""),
        actions=(
            Action("send_template", "Send a document to sign", "Sends a DocuSign template to one person to sign.",
                   (Input("template_id", "Template ID", required=True, help="DocuSign → Templates → the template → its ID."),
                    Input("role", "Signer's role in the template", required=True, help="As named in the template, e.g. Candidate."),
                    Input("email", "Signer's email", "email", True), Input("name", "Signer's name", required=True),
                    Input("subject", "Email subject")),
                   Request("POST", "/envelopes", body={"templateId": "{{in.template_id}}", "status": "sent",
                                                       "emailSubject": "{{in.subject|or:Please sign}}",
                                                       "templateRoles": [{"email": "{{in.email}}", "name": "{{in.name}}",
                                                                          "roleName": "{{in.role}}"}]}),
                   (("envelope_id", "envelopeId"), ("status", "status"))),
        ),
        setup=(_forge_redirect("DocuSign", "Settings → Apps and Keys → your app → Redirect URIs", ""),),
        errors=(ErrorRule(r"consent_required", "DocuSign needs the account to agree to the app first.", "Press “Sign in” on this connection and allow it."),
                ErrorRule(r"PARTNER_AUTHENTICATION_FAILED|invalid_client", "DocuSign refused the integration key or secret.",
                          "Copy them again from Apps and Keys; a demo key only works with the demo environment."),
                ErrorRule(r"TEMPLATE_ID_INVALID|TEMPLATE_NOT_FOUND", "DocuSign has no template with that ID in this account.", "Copy the template's ID again."),
                ErrorRule(r"INVALID_EMAIL_ADDRESS", "The signer's email is not a valid address.", "Check the step's email input."),
                ErrorRule(r"USER_AUTHENTICATION_FAILED|AUTHORIZATION_INVALID_TOKEN", "The DocuSign sign-in has expired.", "Press “Sign in” again."),)
        + _OAUTH_ERRORS + _HTTP_ERRORS + _NET_ERRORS,
        docs_url="https://developers.docusign.com/docs/esign-rest-api/reference/envelopes/envelopes/create/")

    return (microsoft365, google_calendar, salesforce, hubspot, twilio, docusign)


def _channels() -> tuple[Connector, ...]:
    """A Teams or Slack channel Forge posts into (Data Studio alerts), by the channel's incoming-webhook address.
    The address is the key: anyone holding it can post there, so it is sealed like a password. Its test posts one
    short message, the only harmless call a webhook has."""
    teams_card = {"type": "message", "attachments": [{"contentType": "application/vnd.microsoft.card.adaptive", "content": {
        "type": "AdaptiveCard", "version": "1.4", "$schema": "http://adaptivecards.io/schemas/adaptive-card.json",
        "body": [{"type": "TextBlock", "text": "{{in.text}}", "wrap": True}]}}]}
    hook = ErrorRule(r"404|not found|invalid_token|no_service|channel_not_found",
                     "The channel no longer takes messages at that address.",
                     "Make a new incoming webhook for the channel and paste its address here.")
    teams = Connector(
        "teams_channel", "Teams channel", "Messages", "Posts Data Studio alerts into a Microsoft Teams channel.", SYSTEM,
        (Field("webhook_url", "Webhook address", secret=True, required=True,
               help="In Teams: the channel → Workflows → “Post to a channel when a webhook request is received”; "
                    "copy the address it gives."),),
        tags=("teams", "microsoft", "alert", "channel"), base_url="{{key.webhook_url}}",
        test=Request("POST", "", body={**teams_card, "attachments": [{**teams_card["attachments"][0], "content": {
            **teams_card["attachments"][0]["content"], "body": [{"type": "TextBlock", "text": "Forge is connected to this channel."}]}}]}),
        actions=(Action("post_message", "Post a message", "Posts a message in the channel.",
                        (Input("text", "Message", "long_text", True),), Request("POST", "", body=teams_card)),),
        errors=(hook,))
    slack = Connector(
        "slack_channel", "Slack channel", "Messages", "Posts Data Studio alerts into a Slack channel.", SYSTEM,
        (Field("webhook_url", "Webhook address", secret=True, required=True,
               help="In Slack: your app → Incoming Webhooks → Add New Webhook to Workspace, pick the channel, "
                    "copy the address.", help_url="https://api.slack.com/messaging/webhooks"),),
        tags=("slack", "alert", "channel"), base_url="{{key.webhook_url}}",
        test=Request("POST", "", body={"text": "Forge is connected to this channel."}),
        actions=(Action("post_message", "Post a message", "Posts a message in the channel.",
                        (Input("text", "Message", "long_text", True),), Request("POST", "", body={"text": "{{in.text}}"})),),
        errors=(hook,))
    return (teams, slack)


#: Where a channel's webhook may point: the provider's own hosts, never an address someone typed to reach elsewhere.
CHANNEL_HOSTS = {"slack_channel": ("hooks.slack.com",),
                 "teams_channel": (".webhook.office.com", ".logic.azure.com", ".environment.api.powerplatform.com")}


def _bi_tools() -> tuple[Connector, ...]:
    """Outside BI tools Data Studio manages (`services.data_studio.powerbi`). Their calls are the adapter's own, not
    actions: what they do is decided in Data Studio's Tools page, never by a workflow."""
    powerbi = Connector(
        "powerbi", "Power BI", "BI tools",
        "Lets Data Studio list a Power BI workspace's reports and models, refresh them after each copy, and show its "
        "reports on boards.", SYSTEM,
        (Field("tenant_id", "Tenant (directory) ID", required=True,
               help="Microsoft Entra admin center → the app registration → Overview."),
         Field("client_id", "App (client) ID", required=True),
         Field("client_secret", "Client secret", secret=True, required=True,
               help="The app registration → Certificates & secrets → New client secret; copy its Value."),
         Field("workspace_id", "Workspace ID", required=True,
               help="Open the workspace in Power BI: the id is in the address, app.powerbi.com/groups/<id>/…")),
        tags=("power bi", "powerbi", "microsoft", "bi", "fabric"),
        setup=(),
        docs_url="https://learn.microsoft.com/power-bi/developer/embedded/embed-service-principal")
    return (powerbi,)


BUILT_IN: tuple[Connector, ...] = _mail() + _sign_ins() + _maps_and_mews() + _systems() + _channels() + _bi_tools()
