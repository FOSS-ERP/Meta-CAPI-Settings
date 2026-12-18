from meta_capi_settings.events import (
	STATUS_EVENTS,
	_status_transition,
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


def test_same_classification_is_logged_without_sending():
	assert _status_transition("New", "Contacted") == (("Lead", "lead"), False)
	assert _status_transition("Nurture", "Qualified") == (("Qualified Lead", "qualified"), False)
	assert _status_transition("Junk", "Unqualified") == (("Bad Lead", "bad"), False)


def test_cross_classification_transition_is_sendable():
	assert _status_transition("Contacted", "Nurture") == (("Qualified Lead", "qualified"), True)
	assert _status_transition("Qualified", "Junk") == (("Bad Lead", "bad"), True)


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
