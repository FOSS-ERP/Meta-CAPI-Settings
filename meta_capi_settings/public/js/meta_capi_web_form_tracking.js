/*
 * Website lead attribution for Frappe Web Forms.
 *
 * Add the hidden CRM Lead fields `meta_fbc` and `meta_fbclid` to a CRM Lead
 * Web Form. This script deliberately does nothing for forms that do not have
 * those fields. It never creates a click ID: it only uses Meta's `_fbc` cookie
 * or a real `fbclid` present in the landing-page URL.
 */
(function () {
	"use strict";

	const FBC_FIELD = "meta_fbc";
	const FBCLID_FIELD = "meta_fbclid";

	function readCookie(name) {
		const prefix = `${name}=`;
		return document.cookie
			.split(";")
			.map((item) => item.trim())
			.find((item) => item.startsWith(prefix))
			?.slice(prefix.length) || null;
	}

	function trackingValues() {
		const fbclid = new URLSearchParams(window.location.search).get("fbclid");
		const cookieFbc = readCookie("_fbc");
		// Meta documents this format for a value derived from an actual fbclid.
		// It is intentionally not made when the URL did not contain a click ID.
		const fbc = cookieFbc || (fbclid ? `fb.1.${Date.now()}.${fbclid}` : null);
		return { fbclid, fbc };
	}

	function setWebFormValue(fieldname, value) {
		if (!value || !window.frappe?.web_form?.fields_dict?.[fieldname]) {
			return false;
		}
		window.frappe.web_form.set_value(fieldname, value);
		return true;
	}

	function initialise() {
		// Frappe creates web_form after the page shell has loaded. Retry briefly
		// rather than registering values on ordinary website pages.
		let attempts = 0;
		const interval = window.setInterval(() => {
			attempts += 1;
			const { fbclid, fbc } = trackingValues();
			const captured =
				setWebFormValue(FBC_FIELD, fbc) ||
				setWebFormValue(FBCLID_FIELD, fbclid);
			if (captured || attempts >= 20) {
				window.clearInterval(interval);
			}
		}, 250);
	}

	if (document.readyState === "loading") {
		document.addEventListener("DOMContentLoaded", initialise, { once: true });
	} else {
		initialise();
	}
})();
