"""The optional server template carries no key or password field."""

from jinja2 import Environment, FileSystemLoader

from app.services.emergency_kit_service import SHARED, TEMPLATE_DIR


def test_kit_template_explains_passkeys_and_keeps_the_key_placeholder():
    env = Environment(loader=FileSystemLoader([TEMPLATE_DIR, SHARED]), autoescape=True)
    html = env.get_template("emergency_kit.html").render(
        email="operator@example.test",
        signin_url="https://tod.example.test",
        date="2026-12-28",
        secret_key_placeholder="<browser placeholder>",
    )
    for part in (
        "operator@example.test",
        "https://tod.example.test",
        "&lt;browser placeholder&gt;",
        "Keep your password separate",
        "MFA recovery code",
        "replace a lost passkey",
        "cannot unlock",
        "phone sign-in",
    ):
        assert part in html
    assert "write-line" not in html
    assert "only way to recover" not in html
    assert "no reset mechanism" not in html


async def test_service_copy_cannot_be_mistaken_for_a_completed_kit(monkeypatch):
    import sys
    from types import SimpleNamespace

    from app.services.emergency_kit_service import generate_emergency_kit_template

    def renderer(*, string, base_url):
        return SimpleNamespace(write_pdf=lambda: string.encode())

    monkeypatch.setitem(sys.modules, "weasyprint", SimpleNamespace(HTML=renderer))
    page = await generate_emergency_kit_template("operator@example.test")
    assert b"Template only" in page
    assert b"Save the complete kit" in page
    assert b"will be inserted" not in page
