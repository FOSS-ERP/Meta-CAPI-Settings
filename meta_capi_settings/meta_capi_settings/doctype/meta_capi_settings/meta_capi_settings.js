frappe.ui.form.on("Meta CAPI Settings", {
	refresh(frm) {
		if (frm.doc.test_mode && frm.doc.enabled) {
			frm.add_custom_button("Queue Lead Event", () => {
				frappe.prompt(
					[{ fieldname: "lead_name", fieldtype: "Link", options: "CRM Lead", label: "Test CRM Lead", reqd: 1 }],
					(values) => frappe.call({
						method: "meta_capi_settings.events.queue_test_lead_event",
						args: values,
						freeze: true,
						callback: () => frappe.show_alert("Lead event queued"),
					}),
					"Queue Test Lead Event",
					"Queue"
				);
			});
		}
	}
});
