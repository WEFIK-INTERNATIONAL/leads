from wefik.normalize import email_type, extract_emails, extract_phones, normalize_phone, safe_cell


def test_mobile_and_landline():
    m = normalize_phone("098765 43210")
    assert m.valid and m.type == "Mobile" and m.digits10 == "9876543210" and m.display == "+91 98765 43210"
    ll = normalize_phone("020 2553 1234")
    assert ll.valid and ll.type == "Landline"


def test_invalid_numbers_are_not_fixed():
    assert not normalize_phone("99999 99999").valid          # repeated digits
    assert not normalize_phone("12345").valid
    assert not normalize_phone("+1 415 555 0100").valid        # not Indian
    assert normalize_phone("").reason == "No phone"


def test_extract_phone_keeps_exact_snippet():
    html = '<a href="tel:+919876543210">Call</a> or 020-2553-1234'
    got = extract_phones(html)
    assert got[0] == ("+91 98765 43210", 'href="tel:+919876543210"')
    assert any(s == "020-2553-1234" for _, s in got)


def test_emails_filter_junk_and_classify():
    html = '<a href="mailto:Info@Shop.in">x</a> logo@2x.png someone@example.com priya.k@shop.in'
    got = dict(extract_emails(html))
    assert "info@shop.in" in got and "priya.k@shop.in" in got
    assert "someone@example.com" not in got and not any(e.endswith(".png") for e in got)
    assert email_type("info@shop.in") == "Role-based"
    assert email_type("priya.k@shop.in") == "Personal or other"


def test_safe_cell_protects_formula_prefix():
    assert safe_cell("+91 98765 43210") == "'+91 98765 43210"
    assert safe_cell("=HYPERLINK()") == "'=HYPERLINK()"
    assert safe_cell(5) == 5
