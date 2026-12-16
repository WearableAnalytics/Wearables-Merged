import nodemailer, { type Transporter } from 'nodemailer';
import config from '../config.js';
import { logger } from '../logger.js';

type Sender = { name: string; email: string };

const shouldLogOnly = !config.emailDeliveryEnabled;

let smtpTransporter: Transporter | undefined;

function getSmtpTransporter(): Transporter {
  if (!config.smtp) {
    throw new Error('SMTP is not configured.');
  }
  if (!smtpTransporter) {
    smtpTransporter = nodemailer.createTransport({
      host: config.smtp.host,
      port: config.smtp.port,
      secure: config.smtp.secure,
      auth:
        config.smtp.user && config.smtp.pass
          ? { user: config.smtp.user, pass: config.smtp.pass }
          : undefined,
      connectionTimeout: 5000,
      greetingTimeout: 5000,
      socketTimeout: 10000,
    });
  }
  return smtpTransporter;
}

function getBackendUrl(): string {
  return config.backendUrl;
}

function getFrontendUrl(): string {
  return config.frontendRedirectUrl;
}

function buildMagicLink(token: string, redirect?: string): string {
  const baseUrl = getBackendUrl();
  const params = new URLSearchParams({ token });
  if (redirect) {
    params.set('redirect', redirect);
  }
  return `${baseUrl}${config.apiPrefix}/verify-magiclink?${params.toString()}`;
}

function formatMagicLinkValidity(seconds: number): string {
  if (seconds % 3600 === 0) {
    const hours = seconds / 3600;
    return `${hours} hour${hours === 1 ? '' : 's'}`;
  }
  if (seconds % 60 === 0) {
    const minutes = seconds / 60;
    return `${minutes} minute${minutes === 1 ? '' : 's'}`;
  }
  return `${seconds} second${seconds === 1 ? '' : 's'}`;
}

async function sendEmail(to: string, subject: string, htmlContent: string) {
  if (shouldLogOnly || to.includes('@example.com')) {
    return;
  }

  const sender: Sender = {
    name: config.mailerFromName!,
    email: config.mailerFromEmail!,
  };

  if (config.smtp) {
    await getSmtpTransporter().sendMail({
      from: { name: sender.name, address: sender.email },
      to,
      subject,
      html: htmlContent,
    });
    return;
  }

  const response = await fetch('https://api.brevo.com/v3/smtp/email', {
    method: 'POST',
    signal: AbortSignal.timeout(5000),
    headers: {
      'Content-Type': 'application/json',
      accept: 'application/json',
      'api-key': config.brevoApiKey ?? '',
    },
    body: JSON.stringify({
      to: [{ email: to }],
      sender,
      subject,
      htmlContent,
    }),
  });

  if (!response.ok) {
    const body = await response.text();
    throw new Error(`Brevo send failed: ${response.status} ${body}`);
  }
}

export async function sendMagicLinkEmail(
  email: string,
  token: string,
  options: { isRegistration?: boolean; redirect?: string } = {},
) {
  const magicLink = buildMagicLink(token, options.redirect);
  const magicLinkValidity = formatMagicLinkValidity(
    config.magicLinkExpirySeconds,
  );
  const isNewUser = Boolean(options.isRegistration);
  const subject = isNewUser
    ? 'Complete your Wearables registration'
    : 'Your Wearables login link';

  if (config.operatorMagicLinkLogging) {
    // Deliberate operator-only credential delivery, independent of normal log filtering.
    console.log(JSON.stringify({
      timestamp: new Date().toISOString(), service: 'wearables-bff',
      message: 'mail.magic_link.operator', loginUrl: magicLink,
      expiresInSeconds: config.magicLinkExpirySeconds,
    }));
    return;
  }
  if (shouldLogOnly) {
    logger.info('mail.magic_link.suppressed');
    return;
  }

  const heading = isNewUser
    ? 'Complete your registration'
    : 'Sign in to Wearables';
  const introText = isNewUser
    ? 'Click the button below to complete your registration.'
    : 'Click the button below to securely access your account.';
  const buttonLabel = isNewUser ? 'Complete registration' : 'Log in';

  const bodyHtml = `
    <p style="margin:0 0 24px 0;font-size:15px;line-height:1.6;color:#334155;">
      ${introText}
    </p>
    ${renderActionButton(magicLink, buttonLabel)}
    <p style="margin:24px 0 0 0;font-size:13px;line-height:1.6;color:#64748B;">
      This link is valid for ${magicLinkValidity} and can only be used once.
      If you did not request this ${isNewUser ? 'registration' : 'login'}, you can ignore this email.
    </p>
  `;

  await sendEmail(email, subject, renderEmailLayout(heading, bodyHtml));
}

export async function sendApprovalEmail(email: string) {
  const loginUrl = `${getFrontendUrl()}/login`;
  const subject = 'Your Wearables account is approved';

  if (shouldLogOnly) {
    logger.info('mail.approval.suppressed');
    return;
  }

  const bodyHtml = `
    <p style="margin:0 0 24px 0;font-size:15px;line-height:1.6;color:#334155;">
      Your Wearables account has been approved. You can now sign in using your email.
    </p>
    ${renderActionButton(loginUrl, 'Go to login')}
    <p style="margin:24px 0 0 0;font-size:13px;line-height:1.6;color:#64748B;">
      If you did not request access, you can ignore this email.
    </p>
  `;

  await sendEmail(
    email,
    subject,
    renderEmailLayout('Your account is approved', bodyHtml),
  );
}

function renderActionButton(href: string, label: string): string {
  return `
    <table role="presentation" cellpadding="0" cellspacing="0" border="0" style="margin:0 auto;">
      <tr>
        <td align="center" bgcolor="#1A3F6E" style="border-radius:8px;">
          <a href="${href}"
             target="_blank"
             style="display:inline-block;padding:13px 28px;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Arial,sans-serif;font-size:15px;font-weight:600;color:#FFFFFF;text-decoration:none;border-radius:8px;">
            ${label}
          </a>
        </td>
      </tr>
    </table>
  `;
}

function renderEmailLayout(heading: string, bodyHtml: string): string {
  const portalUrl = getFrontendUrl();
  return `<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <meta name="color-scheme" content="light dark">
  <title>${heading}</title>
</head>
<body style="Margin:0;padding:0;background-color:#F1F5F9;">
  <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="background-color:#F1F5F9;">
    <tr>
      <td align="center" style="padding:36px 16px;">
        <table role="presentation" width="560" cellpadding="0" cellspacing="0" border="0" style="width:560px;max-width:100%;background-color:#FFFFFF;border:1px solid #E2E8F0;border-radius:12px;overflow:hidden;">
          <tr>
            <td height="4" bgcolor="#1A3F6E" style="font-size:0;line-height:0;">&nbsp;</td>
          </tr>
          <tr>
            <td style="padding:28px 36px 20px 36px;border-bottom:1px solid #F1F5F9;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Arial,sans-serif;">
              <div style="font-size:18px;font-weight:700;color:#1A3F6E;letter-spacing:-0.01em;">
                Wearables Platform
              </div>
              <div style="margin-top:4px;font-size:12px;color:#64748B;">
                Charit&eacute; - Universit&auml;tsmedizin Berlin
              </div>
            </td>
          </tr>
          <tr>
            <td style="padding:28px 36px 32px 36px;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Arial,sans-serif;">
              <h1 style="margin:0 0 14px 0;font-size:21px;font-weight:600;color:#0F172A;line-height:1.3;">
                ${heading}
              </h1>
              ${bodyHtml}
            </td>
          </tr>
          <tr>
            <td style="padding:18px 36px;background-color:#F8FAFC;border-top:1px solid #E2E8F0;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Arial,sans-serif;font-size:12px;color:#64748B;">
              Wearables Platform &middot; Charit&eacute; - Universit&auml;tsmedizin Berlin &middot;
              <a href="${portalUrl}" style="color:#1A3F6E;text-decoration:none;">${portalUrl.replace(/^https?:\/\//, '')}</a>
            </td>
          </tr>
        </table>
      </td>
    </tr>
  </table>
</body>
</html>`;
}
