from scripts.secret_scan import scan_text


def test_flags_key_shaped_strings_without_echoing_them():
    fake = "gsk_" + "a" * 30
    assert scan_text(f"KEY={fake}") == [(1, "groq key")]


def test_ignores_normal_text():
    assert scan_text("GROQ_API_KEY=\nthe sky is blue") == []
