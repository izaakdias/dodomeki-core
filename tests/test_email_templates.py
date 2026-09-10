from services.cloud.email_templates import (
    render_cognito_message,
    render_waitlist_confirmation,
)
from services.cognito_triggers import lambda_handler as trigger_module


def test_waitlist_template_matches_dodomeki_identity() -> None:
    subject, html, text = render_waitlist_confirmation()

    assert subject == "Dodomeki — recebemos seu pedido"
    assert "百々目鬼" in html
    assert "#c9a24b" in html
    assert "lista de espera" in text


def test_cognito_confirmation_template_preserves_code_placeholder() -> None:
    subject, html = render_cognito_message("CustomMessage_SignUp", "{####}")

    assert subject == "Dodomeki — confirme seu e-mail"
    assert "{####}" in html
    assert "Confirme seu e-mail." in html


def test_admin_invitation_template_preserves_username_and_code_placeholders() -> None:
    _, html = render_cognito_message("CustomMessage_AdminCreateUser", "{####}", "{username}")

    assert "{username}" in html
    assert "{####}" in html


def test_post_confirmation_sends_branded_welcome(monkeypatch) -> None:
    sent: list[tuple[str, str, str, str]] = []

    class FakeEmailClient:
        def send_message(self, recipient: str, *, subject: str, html_body: str, text_body: str) -> None:
            sent.append((recipient, subject, html_body, text_body))

    monkeypatch.setattr(trigger_module, "_email_client", lambda: FakeEmailClient())
    event = {
        "triggerSource": "PostConfirmation_ConfirmSignUp",
        "request": {"userAttributes": {"email": "Pilot@Example.com"}},
    }

    result = trigger_module.handler(event, None)

    assert result == event
    assert sent[0][0] == "pilot@example.com"
    assert sent[0][1] == "Dodomeki — seu workspace está pronto"
    assert "Bem-vindo ao Dodomeki." in sent[0][2]
    assert "http://localhost:3000" in sent[0][3]


def test_post_confirmation_does_not_send_welcome_after_password_reset(monkeypatch) -> None:
    sent = []

    class FakeEmailClient:
        def send_message(self, *args, **kwargs) -> None:
            sent.append((args, kwargs))

    monkeypatch.setattr(trigger_module, "_email_client", lambda: FakeEmailClient())

    trigger_module.handler(
        {
            "triggerSource": "PostConfirmation_ConfirmForgotPassword",
            "request": {"userAttributes": {"email": "pilot@example.com"}},
        },
        None,
    )

    assert sent == []
