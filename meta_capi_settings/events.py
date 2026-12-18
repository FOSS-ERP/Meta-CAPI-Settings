import hashlib
import json
import re
from datetime import timedelta

import frappe
import requests
from frappe.utils import get_datetime, now_datetime


STATUS_EVENTS = {
	"New": ("Lead", "lead"),
	"Contacted": ("Lead", "lead"),
	"Nurture": ("Qualified Lead", "qualified"),
	"Qualified": ("Qualified Lead", "qualified"),
	"Converted": ("Qualified Lead", "qualified"),
	"Junk": ("Bad Lead", "bad"),
	"Unqualified": ("Bad Lead", "bad"),
}
MAX_ATTEMPTS = 5
MAX_EVENT_AGE = timedelta(days=7)


class PayloadValidationError(ValueError):
	"""A lead is missing the identifiers required by the agreed CAPI payload."""


def handle_lead_after_insert(doc, method=None):
	queue_event(doc.name, "Lead", "lead", event_time=doc.creation, crm_status=doc.status)


def handle_lead_update(doc, method=None):
	if not doc.has_value_changed("status"):
		return
	previous = doc.get_doc_before_save()
	previous_status = previous.status if previous else None
	event, should_send = _status_transition(previous_status, doc.status)
	if not event:
		return
	if not should_send:
		queue_event(doc.name, *event, event_time=doc.modified, crm_status=doc.status, send=False,
			response=f"Status changed from {previous_status} to {doc.status}; both map to {event[0]}.")
		return
	queue_event(doc.name, *event, event_time=doc.modified, crm_status=doc.status)


def _status_transition(previous_status, current_status):
	"""Return the mapped event and whether this change should send it to Meta."""
	event = STATUS_EVENTS.get(current_status)
	return event, bool(event and event != STATUS_EVENTS.get(previous_status))


def handle_deal_after_insert(doc, method=None):
	lead_name = next(
		(
			getattr(doc, field, None)
			for field in ("lead", "lead_name", "source_lead")
			if getattr(doc, field, None) and frappe.db.exists("CRM Lead", getattr(doc, field))
		),
		None,
	)
	if lead_name:
		queue_event(lead_name, "Qualified Lead", "qualified", event_time=doc.creation)


def queue_event(
	lead_name, event_name, suffix, event_time=None, crm_status=None, send=True, response=None
):
	"""Create a status-specific log and enqueue sendable Meta events."""
	if not _app_is_installed():
		return None

	lead = frappe.get_doc("CRM Lead", lead_name)
	event_time = get_datetime(event_time or now_datetime())
	transition_key = f"{lead.name}:{crm_status or event_name}:{event_time.isoformat()}"
	event_id = f"crm_{hashlib.sha256(f'{transition_key}:{suffix}'.encode()).hexdigest()}"
	can_send = send and _is_send_allowed(lead_name)
	log_name = frappe.db.get_value("Meta CAPI Event Log", {"event_id": event_id}, "name")
	if not log_name:
		log = frappe.get_doc(
			{
				"doctype": "Meta CAPI Event Log",
				"lead": lead.name,
				"crm_status": crm_status,
				"event_name": event_name,
				"event_id": event_id,
				"event_time": event_time,
				"status": "Queued" if can_send else "Skipped",
				"response": response
				or (
					None
					if can_send
					else "Meta event not sent: integration is disabled or this lead is not allowed."
				),
			}
		).insert(ignore_permissions=True)
		log_name = log.name
	if can_send:
		frappe.enqueue(
			"meta_capi_settings.events.send_event",
			log_name=log_name,
			queue="short",
			enqueue_after_commit=True,
		)
	return log_name


@frappe.whitelist()
def queue_test_lead_event(lead_name):
	"""Manually queue the initial Lead event after a synced Meta test lead is allow-listed."""
	if not frappe.has_permission("Meta CAPI Settings", "write"):
		frappe.throw("Not permitted", frappe.PermissionError)
	settings = frappe.get_single("Meta CAPI Settings")
	if not settings.test_mode:
		frappe.throw("Queue Test Lead Event is available only while Test Mode is enabled.")
	return queue_event(lead_name, "Lead", "lead")


def send_event(log_name):
	log = frappe.get_doc("Meta CAPI Event Log", log_name)
	if log.status == "Succeeded":
		return
	if get_datetime(log.event_time) < now_datetime() - MAX_EVENT_AGE:
		_update_log(log, "Skipped", response="Event is older than Meta's seven-day acceptance window.")
		return

	settings = frappe.get_single("Meta CAPI Settings")
	try:
		payload = _build_payload(log, settings)
		endpoint = f"https://graph.facebook.com/{settings.api_version}/{settings.dataset_id}/events"
		response = requests.post(
			endpoint,
			params={"access_token": settings.get_password("access_token", raise_exception=False)},
			json=payload,
			timeout=20,
		)
		response.raise_for_status()
		body = response.json()
		if not body.get("events_received"):
			raise ValueError(f"Meta did not accept the event: {body}")
		_update_log(log, "Succeeded", response=json.dumps(body), http_status=response.status_code, payload=payload)
	except PayloadValidationError as exc:
		# This cannot be resolved by a retry. The CRM user must add the missing
		# customer identifiers before manually queuing a fresh event.
		_update_log(log, "Skipped", response=str(exc), payload=locals().get("payload"))
	except Exception as exc:
		response = getattr(exc, "response", None)
		body = response.text if response is not None else str(exc)
		_update_log(
			log,
			"Failed",
			response=body,
			http_status=getattr(response, "status_code", None),
			payload=locals().get("payload"),
		)


def retry_failed_events():
	if not _app_is_installed():
		return
	cutoff = now_datetime() - MAX_EVENT_AGE
	for name in frappe.get_all(
		"Meta CAPI Event Log",
		filters={"status": "Failed", "event_time": (">=", cutoff), "attempts": ("<", MAX_ATTEMPTS)},
		pluck="name",
	):
		frappe.enqueue("meta_capi_settings.events.send_event", log_name=name, queue="short")


def _build_payload(log, settings):
	lead = frappe.get_doc("CRM Lead", log.lead)
	user_data = {"external_id": [lead.name]}
	if lead.facebook_lead_id:
		user_data["lead_id"] = int(lead.facebook_lead_id)

	email = _normalise_email(getattr(lead, "email", None))
	phone = _normalise_phone(getattr(lead, "mobile_no", None) or getattr(lead, "phone", None))
	# The agreed payload specification requires both email and phone for leads
	# which did not originate from a Meta Instant Form.
	if not lead.facebook_lead_id and not (email and phone):
		raise PayloadValidationError(
			"Website lead requires both a valid email address and phone number before it can be sent to Meta."
		)
	if email:
		user_data["em"] = [_sha256(email)]
	if phone:
		user_data["ph"] = [_sha256(phone)]

	for field, key, normalizer in (
		("first_name", "fn", _normalise_name),
		("last_name", "ln", _normalise_name),
		("custom_city", "ct", _normalise_city),
		("country", "country", _normalise_country),
	):
		if value := normalizer(getattr(lead, field, None)):
			user_data[key] = [_sha256(value)]
	if fbc := _normalise_fbc(getattr(lead, "meta_fbc", None) or getattr(lead, "fbc", None)):
		user_data["fbc"] = fbc
	payload = {
		"data": [
			{
				"event_name": log.event_name,
				"event_time": int(get_datetime(log.event_time).timestamp()),
				"event_id": log.event_id,
				"action_source": "system_generated",
				"user_data": user_data,
				"custom_data": {"event_source": "crm", "lead_event_source": "Frappe CRM"},
			}
		]
	}
	if settings.test_mode and settings.test_event_code:
		payload["test_event_code"] = settings.test_event_code
	return payload


def _update_log(log, status, response, http_status=None, payload=None):
	log.status = status
	log.attempts = (log.attempts or 0) + 1
	log.http_status = http_status
	log.response = response
	if payload is not None:
		log.payload = json.dumps(payload, sort_keys=True)
	log.save(ignore_permissions=True)


def _is_send_allowed(lead_name):
	settings = frappe.get_single("Meta CAPI Settings")
	if not settings.enabled or not settings.dataset_id or not settings.get_password("access_token", raise_exception=False):
		return False
	return not settings.test_mode or any(row.lead == lead_name and row.enabled for row in settings.test_leads)


def _app_is_installed():
	return frappe.db.exists("DocType", "Meta CAPI Settings")


def _normalise_email(value):
	return value.strip().lower() if value else None


def _normalise_phone(value):
	digits = re.sub(r"\D", "", value or "")
	if not digits:
		return None
	if digits.startswith("00"):
		digits = digits[2:]
	# Existing CRM phone numbers are Indian. A bare ten-digit value is therefore
	# completed with India's country code; an explicit international code is kept.
	return f"91{digits}" if len(digits) == 10 else digits


def _normalise_name(value):
	value = re.sub(r"[^\w\s]", "", value or "", flags=re.UNICODE)
	value = re.sub(r"\s+", " ", value).strip().lower()
	return value or None


def _normalise_city(value):
	value = re.sub(r"\s+", "", value or "").lower()
	return value or None


def _normalise_country(value):
	value = (value or "").strip().lower()
	return value if len(value) == 2 and value.isalpha() else None


def _normalise_fbc(value):
	value = (value or "").strip()
	return value or None


def _sha256(value):
	return hashlib.sha256(value.encode()).hexdigest()
