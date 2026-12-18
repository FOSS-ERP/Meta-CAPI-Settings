import hashlib
import json
import re
from datetime import timedelta
from zoneinfo import ZoneInfo

import frappe
import requests
from frappe.utils import get_datetime, get_system_timezone, now_datetime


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
EVENT_LOG = "Meta CAPI Event Log"


class PayloadValidationError(ValueError):
	"""A lead is missing the identifiers required by the agreed CAPI payload."""


def handle_lead_after_insert(doc, method=None):
	if event := STATUS_EVENTS.get(doc.status):
		queue_event(doc.name, *event, event_time=doc.creation, crm_status=doc.status)


def handle_lead_update(doc, method=None):
	if doc.flags.in_insert or not doc.has_value_changed("status"):
		return
	previous = doc.get_doc_before_save()
	previous_status = previous.status if previous else None
	event = STATUS_EVENTS.get(doc.status)
	if not event:
		_log_status_change(
			doc,
			("Status Change", "status"),
			previous_status,
			"No Meta classification is configured for this CRM status.",
		)
		return
	if event == STATUS_EVENTS.get(previous_status):
		_log_status_change(
			doc,
			event,
			previous_status,
			f"Duplicate {event[0]} event suppressed; both statuses map to the same Meta classification.",
		)
		return
	log_name = queue_event(doc.name, *event, event_time=doc.modified, crm_status=doc.status)
	if not log_name:
		_log_status_change(
			doc,
			event,
			previous_status,
			f"A {event[0]} event was already logged for this lead; duplicate Meta event suppressed.",
		)


def _status_event_for_transition(previous_status, current_status):
	"""Return an event only when a status change crosses Meta classifications."""
	current_event = STATUS_EVENTS.get(current_status)
	if current_event and current_event != STATUS_EVENTS.get(previous_status):
		return current_event
	return None


def _log_status_change(doc, event, previous_status, reason):
	"""Record a CRM status transition without queuing a duplicate Meta event."""
	if not _app_is_installed():
		return None
	event_time = get_datetime(doc.modified or now_datetime())
	transition = f"{doc.name}:{previous_status}:{doc.status}:{event_time.isoformat()}"
	transition_id = hashlib.sha256(transition.encode()).hexdigest()
	event_id = f"status_{transition_id}"
	if frappe.db.exists(EVENT_LOG, {"event_id": event_id}):
		return frappe.db.get_value(EVENT_LOG, {"event_id": event_id}, "name")
	return frappe.get_doc(
		{
			"doctype": EVENT_LOG,
			"lead": doc.name,
			"crm_status": doc.status,
			"event_name": event[0],
			"event_id": event_id,
			"event_time": event_time,
			"status": "Logged",
			"response": f"CRM status changed from {previous_status or 'unset'} to {doc.status}. {reason}",
		}
	).insert(ignore_permissions=True).name


def handle_deal_after_insert(doc, method=None):
	if doc.lead:
		queue_event(doc.lead, "Qualified Lead", "qualified", event_time=doc.creation)


def queue_event(
	lead_name, event_name, suffix, event_time=None, crm_status=None, send=True, response=None
):
	"""Create a status-specific log and enqueue sendable Meta events."""
	if not _app_is_installed():
		return None

	lead = frappe.get_doc("CRM Lead", lead_name, for_update=True)
	event_id = f"{lead.facebook_lead_id or lead.name}_{suffix}"
	# Also find an existing stage if the Meta ID was populated after it was queued.
	if frappe.db.get_value(EVENT_LOG, {"lead": lead.name, "event_name": event_name}, for_update=True):
		return None

	log = frappe.get_doc(
		{
			"doctype": EVENT_LOG,
			"lead": lead.name,
			"crm_status": crm_status,
			"event_name": event_name,
			"event_id": event_id,
			"event_time": get_datetime(event_time or now_datetime()),
			"status": "Queued",
		}
	)
	frappe.db.savepoint("meta_capi_insert")
	try:
		log.insert(ignore_permissions=True)
	except frappe.UniqueValidationError:
		frappe.db.rollback(save_point="meta_capi_insert")
		return None
	_enqueue_event(log.name)
	return log.name


def _enqueue_event(log_name):
	frappe.enqueue(
		"meta_capi_settings.events.send_event",
		log_name=log_name,
		queue="short",
		enqueue_after_commit=True,
		job_id=f"meta-capi-{log_name}",
		deduplicate=True,
	)


@frappe.whitelist()
def queue_test_lead_event(lead_name):
	"""Manually queue the initial Lead event after a synced Meta test lead is allow-listed."""
	if not frappe.has_permission("Meta CAPI Settings", "write"):
		frappe.throw("Not permitted", frappe.PermissionError)
	settings = frappe.get_single("Meta CAPI Settings")
	if not settings.test_mode:
		frappe.throw("Queue Test Lead Event is available only while Test Mode is enabled.")
	creation = frappe.db.get_value("CRM Lead", lead_name, "creation")
	return queue_event(lead_name, "Lead", "lead", event_time=creation)


def send_event(log_name):
	log = frappe.get_doc(EVENT_LOG, log_name, for_update=True)
	if log.status not in ("Queued", "Failed"):
		return
	now = now_datetime()
	if get_datetime(log.event_time) < now - MAX_EVENT_AGE:
		_update_log(log, "Skipped", response="Event is older than Meta's seven-day acceptance window.")
		return
	if not _is_due(log, now):
		return

	settings = frappe.get_single("Meta CAPI Settings")
	if not _is_send_allowed(log.lead, settings):
		return

	try:
		payload = _build_payload(log, settings)
	except PayloadValidationError as exc:
		_update_log(log, "Skipped", response=str(exc))
		return

	token = settings.get_password("access_token")
	endpoint = f"https://graph.facebook.com/{settings.api_version}/{settings.dataset_id}/events"
	try:
		response = requests.post(
			endpoint,
			params={"access_token": token},
			json=payload,
			timeout=20,
			allow_redirects=False,
		)
	except requests.RequestException as exc:
		# Request exceptions may include the token-bearing URL.
		_update_log(log, "Failed", response=type(exc).__name__, payload=payload)
		return

	try:
		body = response.json()
	except ValueError:
		body = None
	accepted = (
		200 <= response.status_code < 300
		and isinstance(body, dict)
		and body.get("events_received") == 1
	)
	_update_log(
		log,
		"Succeeded" if accepted else "Failed",
		response=response.text.replace(token, "[redacted]"),
		http_status=response.status_code,
		payload=payload,
	)


def _is_due(log, now):
	if log.status == "Queued":
		return True
	attempts = log.attempts or 0
	return attempts < MAX_ATTEMPTS and now >= get_datetime(log.modified) + timedelta(
		hours=2 ** max(0, attempts - 1)
	)


def retry_failed_events():
	if not _app_is_installed():
		return
	now = now_datetime()
	for log in frappe.get_all(
		EVENT_LOG,
		filters={"status": ("in", ("Queued", "Failed")), "attempts": ("<", MAX_ATTEMPTS)},
		fields=["name", "status", "attempts", "modified", "event_time"],
	):
		if get_datetime(log.event_time) < now - MAX_EVENT_AGE or _is_due(log, now):
			_enqueue_event(log.name)



def _build_payload(log, settings):
	lead = frappe.get_doc("CRM Lead", log.lead)
	user_data = {"external_id": [lead.name]}

	if lead.facebook_lead_id:
		facebook_lead_id = str(lead.facebook_lead_id).strip()
		if not re.fullmatch(r"[0-9]{15,17}", facebook_lead_id):
			raise PayloadValidationError(
				"Meta Lead ID must contain 15 to 17 digits."
			)
		user_data["lead_id"] = int(facebook_lead_id)

	# Email is optional.
	email = _normalise_email(lead.get("email"))

	# Read phone from available CRM fields.
	phone_fields = [
		"mobile_no",
		"phone",
		"mobile",
		"phone_number",
	]

	phone = next(
		(
			normalized
			for field in phone_fields
			if (normalized := _normalise_phone(lead.get(field)))
		),
		None,
	)

	# Website leads require a valid phone number.
	# Email is optional.
	if not lead.facebook_lead_id and not phone:
		raise PayloadValidationError(
			"Website lead requires a valid phone number before it can be sent to Meta."
		)

	# Include email only when available.
	if email:
		user_data["em"] = [_sha256(email)]

	# Include phone when available.
	if phone:
		user_data["ph"] = [_sha256(phone)]

	for field, key, normalizer in (
		("first_name", "fn", _normalise_name),
		("last_name", "ln", _normalise_name),
		("city", "ct", _normalise_city),
		("country", "country", _normalise_country),
	):
		if value := normalizer(
			lead.get(field) or lead.get(f"custom_{field}")
		):
			user_data[key] = [_sha256(value)]

	if fbc := _normalise_fbc(
		getattr(lead, "meta_fbc", None) or getattr(lead, "fbc", None)
	):
		user_data["fbc"] = fbc

	payload = {
		"data": [
			{
				"event_name": log.event_name,
				"event_time": int(
					get_datetime(log.event_time)
					.replace(tzinfo=ZoneInfo(get_system_timezone()))
					.timestamp()
				),
				"event_id": log.event_id,
				"action_source": "system_generated",
				"user_data": user_data,
				"custom_data": {
					"event_source": "crm",
					"lead_event_source": "Frappe CRM",
				},
			}
		]
	}

	if settings.test_mode and settings.test_event_code:
		payload["test_event_code"] = settings.test_event_code.strip()

	return payload



def _update_log(log, status, response, http_status=None, payload=None):
	log.status = status
	log.attempts = (log.attempts or 0) + 1
	log.http_status = http_status
	log.response = response
	if payload is not None:
		log.payload = json.dumps(payload, sort_keys=True)
	log.save(ignore_permissions=True)


def _is_send_allowed(lead_name, settings=None):
	settings = settings or frappe.get_single("Meta CAPI Settings")
	if not settings.enabled or not settings.dataset_id or not settings.get_password("access_token", raise_exception=False):
		return False
	return not settings.test_mode or (
		bool((settings.test_event_code or "").strip())
		and any(row.lead == lead_name and row.enabled for row in settings.test_leads)
	)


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
