app_name = "meta_capi_settings"
app_title = "Meta CAPI Settings"
app_publisher = "Xsilience"
app_description = "Safe, test-first Meta Conversions API events for Frappe CRM"
app_license = "MIT"

doc_events = {
	"CRM Lead": {
		"after_insert": "meta_capi_settings.events.handle_lead_after_insert",
		"on_update": "meta_capi_settings.events.handle_lead_update",
	},
	"CRM Deal": {"after_insert": "meta_capi_settings.events.handle_deal_after_insert"},
}

scheduler_events = {"hourly": ["meta_capi_settings.events.retry_failed_events"]}

# Runs on public website pages as well as Frappe Web Forms. It only writes
# tracking values when the corresponding hidden Web Form fields are present.
web_include_js = ["/assets/meta_capi_settings/js/meta_capi_web_form_tracking.js"]

fixtures = [
	{
		"dt": "Custom Field",
		"filters": [["name", "in", ["CRM Lead-meta_fbc", "CRM Lead-meta_fbclid"]]],
	}
]

