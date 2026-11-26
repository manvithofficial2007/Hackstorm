window.lucide?.createIcons({ attrs: { 'aria-hidden': 'true' } });

function escapeHtml(value) {
  return String(value ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

function showRequestAlert(message, type = 'danger') {
  const alert = document.getElementById('request-alert');
  alert.className = `alert alert-${type}`;
  alert.textContent = message;
  alert.style.display = 'flex';
}

function renderBankMatches(banks) {
  const container = document.getElementById('bank-matches');
  if (!banks.length) {
    container.innerHTML = '';
    return;
  }

  container.innerHTML = `
    <h3 style="margin:12px 0;">Recent matching blood-bank stock reports</h3>
    <p class="text-muted" style="font-size:13px;">These reports have not been confirmed by the blood bank. Call to confirm current availability before travelling. Donors were not notified while matching stock is reported.</p>
    ${banks.map(bank => `
      <article class="form-card" style="padding:16px; margin:12px 0;">
        <strong>${escapeHtml(bank.name)}</strong>
        <div>${escapeHtml(bank.address)}${bank.pincode ? `, ${escapeHtml(bank.pincode)}` : ''}, ${escapeHtml(bank.city)}</div>
        <div>${escapeHtml(bank.blood_group)} · ${escapeHtml(bank.reported_units)} unit(s) reported</div>
        <div style="font-size:13px; margin-top:4px;">
          Recent report; availability is unconfirmed
          ${bank.updated_at ? ` · Last update: ${escapeHtml(new Date(bank.updated_at).toLocaleString())}` : ''}
        </div>
        ${bank.contact ? `<a class="btn btn-primary btn-sm" style="margin-top:10px;" href="tel:${escapeHtml(bank.contact)}">Call to confirm</a>` : ''}
      </article>
    `).join('')}
  `;
}

let emailOtpChallengeId = '';
let emailOtpEmail = '';
let verifiedEmail = '';
let emailOtpIsSending = false;
let emailOtpCountdownTimer = null;
const emailOtpCooldowns = new Map();

function requiredDetailsBeforeEmailAreValid() {
  const form = document.getElementById('blood-request-form');
  const emailInput = document.getElementById('attender-email');
  const controls = Array.from(form.elements);
  const emailIndex = controls.indexOf(emailInput);
  if (emailIndex < 0) return false;

  const requiredBeforeEmail = controls
    .slice(0, emailIndex)
    .filter(control => control.required && !control.disabled);
  return requiredBeforeEmail.every(control => control.validity.valid) &&
    emailInput.validity.valid;
}

function updateSendEmailOtpButton() {
  const button = document.getElementById('send-email-otp');
  const email = document.getElementById('attender-email').value.trim().toLowerCase();
  if (!button) return;

  const remaining = Math.max(
    0,
    Math.ceil(((emailOtpCooldowns.get(email) || 0) - Date.now()) / 1000)
  );
  if (emailOtpIsSending) {
    button.disabled = true;
    button.textContent = 'Sending...';
  } else if (remaining > 0) {
    button.disabled = true;
    button.textContent = `Resend in ${remaining}s`;
  } else {
    button.disabled = !requiredDetailsBeforeEmailAreValid();
    button.textContent = emailOtpChallengeId && emailOtpEmail === email
      ? 'Resend code'
      : 'Send code';
  }
}

function startEmailOtpCooldown(email, seconds) {
  const duration = Number(seconds);
  if (!Number.isFinite(duration) || duration <= 0) return;
  emailOtpCooldowns.set(email, Date.now() + duration * 1000);
  updateSendEmailOtpButton();

  if (emailOtpCountdownTimer !== null) return;
  emailOtpCountdownTimer = window.setInterval(() => {
    const now = Date.now();
    for (const [address, expiresAt] of emailOtpCooldowns) {
      if (expiresAt <= now) emailOtpCooldowns.delete(address);
    }
    updateSendEmailOtpButton();
    if (emailOtpCooldowns.size === 0) {
      window.clearInterval(emailOtpCountdownTimer);
      emailOtpCountdownTimer = null;
    }
  }, 1000);
}

function resetEmailVerification() {
  emailOtpChallengeId = '';
  emailOtpEmail = '';
  verifiedEmail = '';
  document.getElementById('email-otp-challenge-id').value = '';
  document.getElementById('email-verification-code').value = '';
  document.getElementById('email-verification-panel').style.display = 'none';
  document.getElementById('email-verification-status').textContent = '';
  document.getElementById('email-verification-status').style.color = '';
  document.getElementById('email-verified-message').style.display = 'none';
  document.getElementById('submit-request').disabled = true;
  updateSendEmailOtpButton();
}

async function sendEmailVerificationCode() {
  const emailInput = document.getElementById('attender-email');
  if (!requiredDetailsBeforeEmailAreValid()) {
    const form = document.getElementById('blood-request-form');
    const controls = Array.from(form.elements);
    const emailIndex = controls.indexOf(emailInput);
    const invalidBeforeEmail = controls
      .slice(0, emailIndex)
      .find(control => control.required && !control.disabled && !control.validity.valid);
    (invalidBeforeEmail || emailInput).reportValidity();
    return;
  }

  const email = emailInput.value.trim().toLowerCase();
  emailOtpIsSending = true;
  resetEmailVerification();
  document.getElementById('submit-request').disabled = true;
  document.getElementById('request-alert').style.display = 'none';

  const website = document.getElementById('website').value;
  const result = await apiSendBloodRequestEmailOtp(email, website);
  emailOtpIsSending = false;

  if (!result.ok) {
    if (result.status === 429 && result.retryAfter) {
      startEmailOtpCooldown(email, result.retryAfter);
    } else if (result.status === 503) {
      startEmailOtpCooldown(email, 60);
    }
    updateSendEmailOtpButton();
    document.getElementById('submit-request').disabled = !(
      emailOtpChallengeId && verifiedEmail === email
    );
    showRequestAlert(
      result.data?.message || 'Could not send a verification code. Please try again.'
    );
    return;
  }

  startEmailOtpCooldown(email, result.data?.resend_after || 60);
  const challengeId = result.data?.challenge_id;
  if (!challengeId) {
    document.getElementById('submit-request').disabled = true;
    showRequestAlert('The email service returned an invalid verification response. Try again.');
    return;
  }

  if (emailInput.value.trim().toLowerCase() !== email) {
    resetEmailVerification();
    showRequestAlert('The email changed while the code was being sent. Send a new code.');
    return;
  }

  emailOtpChallengeId = challengeId;
  emailOtpEmail = email;
  verifiedEmail = '';
  document.getElementById('email-otp-challenge-id').value = emailOtpChallengeId;
  document.getElementById('email-verification-code').value = '';
  document.getElementById('email-verification-panel').style.display = 'block';
  document.getElementById('email-verification-status').textContent =
    `A code was sent to ${email}. Check your inbox and spam folder. The code expires in 10 minutes.`;
  document.getElementById('email-verification-status').style.color = '';
  document.getElementById('email-verified-message').style.display = 'none';
  document.getElementById('submit-request').disabled = true;
  updateSendEmailOtpButton();
}

async function verifyRequestEmail() {
  const email = document.getElementById('attender-email').value.trim().toLowerCase();
  const codeInput = document.getElementById('email-verification-code');
  const code = codeInput.value.trim();
  if (!emailOtpChallengeId || emailOtpEmail !== email) {
    showRequestAlert('Send a new verification code to this email address.');
    return;
  }
  if (!/^\d{6}$/.test(code)) {
    codeInput.setCustomValidity('Enter the six-digit code sent to your email.');
    codeInput.reportValidity();
    codeInput.setCustomValidity('');
    return;
  }

  const button = document.getElementById('verify-email-otp');
  const oldText = button.textContent;
  const challengeId = emailOtpChallengeId;
  button.disabled = true;
  button.textContent = 'Verifying...';
  const result = await apiVerifyBloodRequestEmailOtp(email, challengeId, code);
  button.disabled = false;
  button.textContent = oldText;

  if (emailOtpChallengeId !== challengeId ||
      document.getElementById('attender-email').value.trim().toLowerCase() !== email) {
    return;
  }

  if (!result.ok) {
    const message = result.data?.message ||
      'Could not verify this email. Check the code and try again.';
    const status = document.getElementById('email-verification-status');
    const incorrectOtp =
      /(?:that )?verification code is incorrect|wrong verification code/i.test(message);
    status.textContent = incorrectOtp
      ? 'Incorrect OTP. Try again.'
      : message;
    status.style.color = 'var(--color-danger)';
    if (!incorrectOtp) showRequestAlert(message);
    return;
  }

  verifiedEmail = email;
  const status = document.getElementById('email-verification-status');
  status.textContent = 'Email verified.';
  status.style.color = 'var(--color-success)';
  document.getElementById('email-verification-panel').style.display = 'none';
  document.getElementById('email-verified-message').textContent = 'Email verified.';
  document.getElementById('email-verified-message').style.display = 'block';
  document.getElementById('submit-request').disabled = false;
  document.getElementById('request-alert').style.display = 'none';
}

async function submitGuestBloodRequest(event) {
  event.preventDefault();
  const form = event.currentTarget;
  const alert = document.getElementById('request-alert');
  alert.style.display = 'none';

  const email = document.getElementById('attender-email').value.trim().toLowerCase();
  if (!emailOtpChallengeId || verifiedEmail !== email) {
    showRequestAlert('Verify your email address before submitting the request.');
    return;
  }
  if (!form.reportValidity()) return;

  const button = document.getElementById('submit-request');
  const oldText = button.textContent;
  button.disabled = true;
  button.textContent = 'Submitting…';
  const payload = Object.fromEntries(new FormData(form).entries());
  payload.email_otp_challenge_id = emailOtpChallengeId;

  const result = await apiSubmitBloodRequest(payload);
  button.textContent = oldText;

  if (!result.ok) {
    if (result.status === 403) {
      resetEmailVerification();
    } else {
      button.disabled = !(
        emailOtpChallengeId && verifiedEmail ===
        document.getElementById('attender-email').value.trim().toLowerCase()
      );
    }
    showRequestAlert(
      result.data?.message || 'Could not submit the request. Please try again.'
    );
    return;
  }

  const bankMatches = result.data?.blood_bank_matches || [];
  const donorCount = Number(result.data?.donor_notifications || 0);
  const fulfillmentPath = result.data?.fulfillment_path ||
    (bankMatches.length ? 'blood_bank' : 'donors');
  let message;
  if (fulfillmentPath === 'blood_bank' && bankMatches.length) {
    message = 'Matching blood-bank stock was reported. Please contact the bank to confirm availability.';
  } else if (donorCount > 0) {
    message = 'No matching blood-bank stock was found. Your request was sent to eligible donors. If a donor accepts, we’ll email you an update.';
  } else {
    message = 'No matching blood-bank stock was found, and no eligible donors were available to notify.';
  }

  document.getElementById('success-message').textContent = message;
  renderBankMatches(bankMatches);
  form.style.display = 'none';
  document.getElementById('request-success').style.display = 'block';
}

document.addEventListener('DOMContentLoaded', () => {
  const form = document.getElementById('blood-request-form');
  const dateInput = document.getElementById('required-by');
  const emailInput = document.getElementById('attender-email');
  const controls = form ? Array.from(form.elements) : [];
  const emailIndex = controls.indexOf(emailInput);
  if (dateInput) {
    const now = new Date();
    dateInput.min = `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, '0')}-${String(now.getDate()).padStart(2, '0')}`;
  }
  document.getElementById('send-email-otp')?.addEventListener(
    'click', sendEmailVerificationCode
  );
  document.getElementById('verify-email-otp')?.addEventListener(
    'click', verifyRequestEmail
  );
  document.getElementById('attender-email')?.addEventListener('input', event => {
    const currentEmail = event.currentTarget.value.trim().toLowerCase();
    if (emailOtpChallengeId && currentEmail !== emailOtpEmail) {
      resetEmailVerification();
    }
    updateSendEmailOtpButton();
  });
  if (emailIndex >= 0) {
    controls.slice(0, emailIndex).forEach(control => {
      control.addEventListener('input', updateSendEmailOtpButton);
      control.addEventListener('change', updateSendEmailOtpButton);
    });
  }
  document.getElementById('email-verification-code')?.addEventListener('input', () => {
    const status = document.getElementById('email-verification-status');
    status.textContent = '';
    status.style.color = '';
  });
  form?.addEventListener('submit', submitGuestBloodRequest);
  document.getElementById('new-request')?.addEventListener('click', () => {
    form.reset();
    resetEmailVerification();
    form.style.display = 'block';
    document.getElementById('request-success').style.display = 'none';
    if (dateInput) {
      const now = new Date();
      dateInput.min = `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, '0')}-${String(now.getDate()).padStart(2, '0')}`;
    }
    updateSendEmailOtpButton();
  });
  updateSendEmailOtpButton();
});
