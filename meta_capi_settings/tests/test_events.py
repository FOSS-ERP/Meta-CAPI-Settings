from meta_capi_settings.events import (
	STATUS_EVENTS,
	_status_event_for_transition,
	_normalise_city,
	_normalise_country,
	_normalise_email,
	_normalise_name,
	_normalise_phone,
	_sha256,
)


def test_status_mapping():
	assert STATUS_EVENTS["New"] == ("Lead", "lead")
	assert STATUS_EVENTS["Contacted"] == ("Lead", "lead")
	assert STATUS_EVENTS["Nurture"] == ("Qualified Lead", "qualified")
	assert STATUS_EVENTS["Qualified"] == ("Qualified Lead", "qualified")
	assert STATUS_EVENTS["Converted"] == ("Qualified Lead", "qualified")
	assert STATUS_EVENTS["Junk"] == ("Bad Lead", "bad")
	assert STATUS_EVENTS["Unqualified"] == ("Bad Lead", "bad")


def test_same_meta_classification_does_not_emit_another_event():
	assert _status_event_for_transition("New", "Contacted") is None
	assert _status_event_for_transition("Nurture", "Qualified") is None
	assert _status_event_for_transition("Qualified", "Converted") is None
	assert _status_event_for_transition("Junk", "Unqualified") is None


def test_crossing_meta_classifications_emits_new_event():
	assert _status_event_for_transition("Contacted", "Nurture") == ("Qualified Lead", "qualified")
	assert _status_event_for_transition("Converted", "Junk") == ("Bad Lead", "bad")
	assert _status_event_for_transition("New", "Unqualified") == ("Bad Lead", "bad")


def test_requested_status_sequence_sends_one_event_per_classification():
	assert STATUS_EVENTS["New"] == ("Lead", "lead")
	assert _status_event_for_transition("New", "Contacted") is None
	assert _status_event_for_transition("Contacted", "Nurture") == (
		"Qualified Lead",
		"qualified",
	)
	assert _status_event_for_transition("Nurture", "Qualified") is None
	assert _status_event_for_transition("Qualified", "Converted") is None
	assert _status_event_for_transition("Converted", "Junk") == ("Bad Lead", "bad")


def test_customer_data_normalisation():
	assert _normalise_email("  Test@Example.COM ") == "test@example.com"
	assert _normalise_phone("+91 98765-43210") == "919876543210"
	assert _normalise_phone("98765 43210") == "919876543210"
	assert _normalise_phone("+44 20 7946 0018") == "442079460018"
	assert _normalise_name(" Anne-Marie O'Neil ") == "annemarie oneil"
	assert _normalise_city("New Delhi") == "newdelhi"
	assert _normalise_country("IN") == "in"
	assert _normalise_country("India") is None
	assert _sha256("test@example.com") == "973dfe463ec85785f5f95af5ba3906eedb2d931c24e69824a89ea65dba4e813b"
