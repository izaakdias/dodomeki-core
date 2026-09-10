"""Branded transactional email templates for Dodomeki."""

from html import escape

INK = "#0b0b0d"
INK_2 = "#131316"
INK_3 = "#1a1a1e"
PAPER = "#ece7d8"
PAPER_DIM = "#a9a394"
PAPER_FAINT = "#6f6a5f"
VERMILION = "#b8382b"
GOLD = "#c9a24b"
GOOD = "#9cb37a"


def _layout(*, eyebrow: str, title: str, content: str, preheader: str = "", cta: str = "") -> str:
    safe_preheader = escape(preheader)
    return f"""<!doctype html>
<html lang="pt-BR">
  <head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <meta name="color-scheme" content="dark">
    <title>{escape(title)}</title>
  </head>
  <body style="margin:0;background:{INK};color:{PAPER};font-family:Arial,Helvetica,sans-serif;">
    <div style="display:none;max-height:0;overflow:hidden;opacity:0;color:transparent;">{safe_preheader}</div>
    <table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0" style="background:{INK};">
      <tr><td align="center" style="padding:36px 16px;">
        <table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0" style="max-width:640px;">
          <tr><td style="padding:0 8px 22px;border-bottom:1px solid rgba(236,231,216,.16);">
            <table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0">
              <tr>
                <td style="color:{PAPER};font-size:13px;font-weight:700;letter-spacing:2px;">
                  <span style="color:{GOLD};font-size:12px;">百々目鬼</span>&nbsp; DODOMEKI
                </td>
                <td align="right" style="color:{PAPER_FAINT};font:10px 'Courier New',monospace;letter-spacing:1.5px;">ML PLATFORM ONLINE</td>
              </tr>
            </table>
          </td></tr>
          <tr><td style="padding:28px 8px 14px;color:{GOLD};font:10px 'Courier New',monospace;letter-spacing:2px;text-transform:uppercase;">{escape(eyebrow)}</td></tr>
          <tr><td style="background:{INK_2};border:1px solid rgba(236,231,216,.14);padding:36px 34px;">
            <h1 style="margin:0 0 18px;color:{PAPER};font-size:30px;line-height:1.08;letter-spacing:-.8px;font-weight:700;">{escape(title)}</h1>
            {content}
            {cta}
          </td></tr>
          <tr><td style="padding:20px 8px 0;color:{PAPER_FAINT};font:10px 'Courier New',monospace;letter-spacing:1px;line-height:1.7;">
            DODOMEKI · MACHINE LEARNING AS A SERVICE<br>
            Se você não solicitou este e-mail, pode ignorá-lo.
          </td></tr>
        </table>
      </td></tr>
    </table>
  </body>
</html>"""


def _paragraph(text: str) -> str:
    return f'<p style="margin:0 0 16px;color:{PAPER_DIM};font-size:15px;line-height:1.65;">{text}</p>'


def _code_block(code: str, *, label: str = "CÓDIGO") -> str:
    return f"""
<div style="margin:26px 0;background:{INK};border:1px solid rgba(201,162,75,.42);padding:22px 18px;text-align:center;">
  <div style="margin-bottom:10px;color:{PAPER_FAINT};font:10px 'Courier New',monospace;letter-spacing:2px;">{escape(label)}</div>
  <div style="color:{GOLD};font:700 30px 'Courier New',monospace;letter-spacing:5px;">{code}</div>
</div>"""


def _cta(label: str, href: str) -> str:
    return f"""
<p style="margin:26px 0 0;">
  <a href="{escape(href, quote=True)}" style="display:inline-block;background:{GOLD};color:{INK};padding:13px 18px;text-decoration:none;font-size:13px;font-weight:700;letter-spacing:.2px;">{escape(label)} &rarr;</a>
</p>"""


def render_waitlist_confirmation() -> tuple[str, str, str]:
    subject = "Dodomeki — recebemos seu pedido"
    html = _layout(
        eyebrow="WAITLIST / REQUEST RECEIVED",
        title="Seu pedido foi recebido.",
        preheader="Recebemos seu pedido para entrar na lista de espera do Dodomeki.",
        content=(
            _paragraph("Recebemos seu pedido para entrar na lista de espera do <strong style=\"color:#ece7d8;\">Dodomeki</strong>.")
            + _paragraph("Avisaremos quando uma vaga do piloto estiver disponível.")
        ),
    )
    text = (
        "Seu pedido foi recebido.\n\n"
        "Recebemos seu pedido para entrar na lista de espera do Dodomeki. "
        "Avisaremos quando uma vaga do piloto estiver disponível.\n\n"
        "Se você não solicitou isso, pode ignorar este e-mail."
    )
    return subject, html, text


def render_welcome(app_url: str) -> tuple[str, str, str]:
    subject = "Dodomeki — seu workspace está pronto"
    html = _layout(
        eyebrow="ACCESS / CONFIRMED",
        title="Bem-vindo ao Dodomeki.",
        preheader="Seu e-mail foi confirmado e seu acesso está pronto.",
        content=(
            _paragraph("Seu e-mail foi confirmado. O workspace está pronto para receber seus primeiros sinais.")
            + _paragraph("Conecte eventos, configure outcomes e acompanhe as previsões pelo painel.")
        ),
        cta=_cta("Abrir o Dodomeki", app_url),
    )
    text = (
        "Bem-vindo ao Dodomeki.\n\n"
        "Seu e-mail foi confirmado e seu workspace está pronto.\n\n"
        f"Abrir o Dodomeki: {app_url}"
    )
    return subject, html, text


def render_cognito_message(
    trigger_source: str,
    code_parameter: str,
    username_parameter: str = "",
) -> tuple[str, str]:
    code = escape(code_parameter or "{####}")
    username = escape(username_parameter or "{username}")

    if trigger_source in {"CustomMessage_SignUp", "CustomMessage_ResendCode"}:
        subject = "Dodomeki — confirme seu e-mail"
        title = "Confirme seu e-mail."
        eyebrow = "ACCESS / EMAIL CONFIRMATION"
        message = _paragraph("Use o código abaixo para confirmar seu e-mail e continuar para o seu workspace.")
        code_block = _code_block(code)
    elif trigger_source == "CustomMessage_ForgotPassword":
        subject = "Dodomeki — redefina sua senha"
        title = "Redefina sua senha."
        eyebrow = "ACCESS / PASSWORD RESET"
        message = _paragraph("Recebemos um pedido para redefinir sua senha. Use o código abaixo para continuar.")
        code_block = _code_block(code)
    elif trigger_source == "CustomMessage_AdminCreateUser":
        subject = "Dodomeki — seu acesso está pronto"
        title = "Seu acesso está pronto."
        eyebrow = "ACCESS / INVITATION"
        message = _paragraph(f"Use <strong style=\"color:{PAPER};\">{username}</strong> e o código temporário abaixo para entrar pela primeira vez.")
        code_block = _code_block(code, label="CÓDIGO TEMPORÁRIO")
    elif trigger_source in {"CustomMessage_UpdateUserAttribute", "CustomMessage_VerifyUserAttribute"}:
        subject = "Dodomeki — confirme a alteração"
        title = "Confirme a alteração."
        eyebrow = "ACCESS / ATTRIBUTE UPDATE"
        message = _paragraph("Use o código abaixo para confirmar a alteração do seu e-mail.")
        code_block = _code_block(code)
    else:
        subject = "Dodomeki — seu código de acesso"
        title = "Seu código de acesso."
        eyebrow = "ACCESS / SECURITY CODE"
        message = _paragraph("Use o código abaixo para concluir esta etapa com segurança.")
        code_block = _code_block(code)

    html = _layout(eyebrow=eyebrow, title=title, content=message + code_block, preheader=subject)
    return subject, html
