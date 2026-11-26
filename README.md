# Meta CAPI Settings

Frappe custom app for sending `Lead`, `Qualified Lead`, and `Bad Lead` events from
Frappe CRM to Meta Conversions API.

## Safety defaults

- The integration is disabled by default.
- Test mode is enabled by default.
- In test mode, only CRM Leads explicitly added to **Meta CAPI Settings > Test Leads** can send.
- Meta Instant Form leads use their stored Meta Lead ID. Website leads require both email and phone; the app hashes all available matching fields (email, phone, first name, last name, city and country).
- To improve website attribution, the app adds a hidden `meta_fbc` CRM Lead field. The website-lead integration must populate it from the landing page's `_fbc` cookie or a formatted value built from `fbclid` at capture time (`fb.1.<observed timestamp in milliseconds>.<fbclid>`); it is sent to Meta un-hashed when present.
- A successful `event_id` is never resent.
- The hourly scheduler recovers queued events and retries failed deliveries after 1, 2, 4, and 8 hours, for up to five delivery attempts within seven days of the event.

## Install

```bash
cd /path/to/frappe-bench
bench get-app https://github.com/FOSS-ERP/Meta-CAPI-Settings.git
bench install-app meta_capi_settings
bench migrate
```

Install this app on the same site as Frappe CRM. The native Meta Lead Ads sync stores the Instant Form IDs in `CRM Lead.facebook_lead_id` and `CRM Lead.facebook_form_id`. Deal conversion links back through `CRM Deal.lead`.

## Configure the test run

1. Create a lead in Meta's Lead Ads Testing Tool and let Frappe sync it. Do not use a made-up Meta Lead ID.
2. Open **Meta CAPI Settings** and enter the Dataset ID, Graph API version, a server-side access token, and Meta's test event code. The handover specifies dataset `1110078744828611` and Graph API version `v26.0`.
3. Keep **Enabled** off until the test lead is explicitly added to the **Test Leads** table.
4. Add that CRM Lead to the table, enable the integration, and use **Queue Lead Event** in the Settings form for the initial `Lead` event.
5. Change the test lead to `Qualified`; use another permitted test lead and change it to `Junk` or `Unqualified`.
6. Confirm all three events in Meta Events Manager > Test Events.

Remove the test event code, turn off Test Mode, and get approval before production activation.

## Event mapping

| Frappe CRM condition | Meta event |
| --- | --- |
| New lead | `Lead` |
| `Qualified` or a CRM Deal is created | `Qualified Lead` |
| `Junk` or `Unqualified` | `Bad Lead` |
| `Contacted` / `Nurture` | No event |

Tokens are stored in a Password field and are never committed to this repository.

