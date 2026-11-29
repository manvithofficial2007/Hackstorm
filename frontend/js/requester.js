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

function renderBankMatches(banks, selectedHospitalName) {
  const container = document.getElementById('bank-matches');
  if (!banks.length) {
    container.innerHTML = '';
    return;
  }
  const hasGoogleRoadDistance = banks.some(bank =>
    bank.distance_km !== null && bank.distance_km !== undefined
  );

  container.innerHTML = `
    ${selectedHospitalName
      ? `<p class="request-bank-results__hospital">Selected Hospital: ${escapeHtml(selectedHospitalName)}</p>`
      : ''}
    <h3 class="request-bank-results__heading">Matching blood-bank availability</h3>
    ${hasGoogleRoadDistance
      ? '<small class="request-bank-results__attribution" translate="no">Google Maps</small>'
      : ''}
    ${banks.map(bank => {
      const location = [bank.address, bank.pincode, bank.city]
        .filter(Boolean)
        .map(escapeHtml)
        .join(', ');
      const associatedBadge = bank.associated_hospital_name
        ? `<span class="request-bank-match__badge">Associated Blood Bank</span>`
        : '';
      const insideBadge = bank.inside_selected_hospital
        ? `<span class="request-bank-match__badge">Inside selected hospital</span>`
        : '';
      const distance = bank.inside_selected_hospital
        ? ''
        : `<div class="request-bank-match__distance">${
          bank.distance_km !== null &&
          bank.distance_km !== undefined &&
          Number.isFinite(Number(bank.distance_km))
            ? `Distance: ${Number(bank.distance_km).toFixed(1)} km`
            : 'Distance unavailable'
        }</div>`;
      const availability = [
        bank.blood_group ? `Blood group: ${escapeHtml(bank.blood_group)}` : '',
        bank.reported_units !== null &&
        bank.reported_units !== undefined &&
        Number.isFinite(Number(bank.reported_units))
          ? `Available units: ${escapeHtml(bank.reported_units)}`
          : '',
      ].filter(Boolean).join(' · ');
      return `
      <article class="request-bank-match${bank.associated_hospital_name ? ' request-bank-match--associated' : ''}">
        <div class="request-bank-match__main">
          <div class="request-bank-match__name-row">
            <strong class="request-bank-match__name">${escapeHtml(bank.name)}</strong>
            ${associatedBadge}
            ${insideBadge}
          </div>
          ${location ? `<div class="request-bank-match__location">${location}</div>` : ''}
          <div class="request-bank-match__phone">${bank.contact
            ? `Phone: ${escapeHtml(bank.contact)}`
            : 'Phone number not provided'}</div>
          ${availability ? `<div class="request-bank-match__availability">${availability}</div>` : ''}
          ${distance}
        </div>
        <div class="request-bank-match__actions">
          <span class="request-bank-match__status" role="status">Available</span>
          ${bank.contact
            ? `<a class="btn btn-primary btn-sm" href="tel:${escapeHtml(bank.contact)}">Request Blood</a>`
            : ''}
        </div>
      </article>
    `;
    }).join('')}
  `;
}

let emailOtpChallengeId = '';
let emailOtpEmail = '';
let verifiedEmail = '';
let emailOtpIsSending = false;
let emailOtpCountdownTimer = null;
const emailOtpCooldowns = new Map();
let hospitalDirectoryRequest = 0;
let hospitalDirectoryPollTimer = null;
let hospitalDetailsRequest = 0;
let directoryHospitals = [];

function clearHospitalDirectorySelection() {
  document.getElementById('hospital-id').value = '';
  ['hospital-name', 'hospital-address', 'pincode', 'hospital-locality'].forEach(id => {
    document.getElementById(id).value = '';
  });
  document.getElementById('manual-hospital-name').value = '';
  document.getElementById('manual-hospital-name-group').style.display = 'none';
  document.getElementById('manual-hospital-name').required = false;
  document.getElementById('pincode').readOnly = false;
  document.getElementById('hospital-locality').readOnly = false;
  document.getElementById('hospital-phone').readOnly = false;
  document.getElementById('pincode').required = true;
  document.getElementById('pincode').pattern = '[0-9]{6}';
  document.getElementById('hospital-phone').value = '';
  document.getElementById('hospital-website').value = '';
  document.getElementById('hospital-website-group').style.display = 'none';
  document.getElementById('hospital-phone-status').textContent = 'Select a hospital to view its phone number.';
}

function renderHospitalOptions(selectedId = '') {
  const hospitalSelect = document.getElementById('hospital-directory-select');
  hospitalSelect.replaceChildren(new Option('Select a hospital', ''));
  directoryHospitals.forEach(hospital => {
    hospitalSelect.add(new Option(hospital.hospital_name, String(hospital.id)));
  });
  hospitalSelect.add(new Option('Other', 'other'));
  if (selectedId && directoryHospitals.some(hospital => String(hospital.id) === selectedId)) {
    hospitalSelect.value = selectedId;
  }
  hospitalSelect.disabled = directoryHospitals.length === 0;
}

function renderHospitalDirectoryResult(data, directoryCity) {
  const status = document.getElementById('hospital-directory-status');
  const sync = data.sync || {};
  const selectedId = document.getElementById('hospital-directory-select').value;
  directoryHospitals = [...data.hospitals].sort((left, right) =>
    left.hospital_name.localeCompare(right.hospital_name)
  );
  renderHospitalOptions(selectedId);

  if (sync.status === 'syncing') {
    status.textContent = directoryHospitals.length
      ? `${directoryHospitals.length} hospitals loaded. Updating directory in the background.`
      : `Loading ${directoryCity} hospitals. This may take a short while.`;
  } else if (sync.status === 'failed') {
    status.textContent = directoryHospitals.length
      ? `${directoryHospitals.length} cached hospitals loaded. Latest directory update failed.`
      : 'Could not update the hospital directory.';
  } else if (!directoryHospitals.length) {
    status.textContent =
      'No hospitals are currently listed for this city. You can still enter hospital details manually.';
  } else {
    status.textContent = `${directoryHospitals.length} hospitals available.`;
  }

  return sync.status === 'syncing';
}

function scheduleHospitalDirectoryRefresh(directoryCity, requestId) {
  window.clearTimeout(hospitalDirectoryPollTimer);
  hospitalDirectoryPollTimer = window.setTimeout(async () => {
    if (requestId !== hospitalDirectoryRequest) return;
    const result = await apiGet(`/hospitals?city=${encodeURIComponent(directoryCity)}`);
    if (requestId !== hospitalDirectoryRequest) return;
    if (result.ok && Array.isArray(result.data?.hospitals)) {
      const stillSyncing = renderHospitalDirectoryResult(result.data, directoryCity);
      if (stillSyncing) {
        scheduleHospitalDirectoryRefresh(directoryCity, requestId);
      }
    } else {
      document.getElementById('hospital-directory-status').textContent =
        result.data?.message || 'Could not refresh the hospital directory.';
    }
  }, 2500);
}

async function loadHospitalDirectory() {
  const citySelect = document.getElementById('hospital-city');
  const directoryCity = citySelect.value;
  const status = document.getElementById('hospital-directory-status');
  const requestId = ++hospitalDirectoryRequest;
  hospitalDetailsRequest += 1;
  window.clearTimeout(hospitalDirectoryPollTimer);
  clearHospitalDirectorySelection();
  document.getElementById('hospital-directory-select').replaceChildren(
    new Option('Select a hospital', '')
  );
  document.getElementById('hospital-directory-select').disabled = true;
  directoryHospitals = [];

  if (!directoryCity) {
    status.textContent = 'Select a city to browse hospitals.';
    return;
  }

  status.textContent = 'Loading hospital records…';
  const result = await apiGet(`/hospitals?city=${encodeURIComponent(directoryCity)}`);
  if (requestId !== hospitalDirectoryRequest) return;
  if (!result.ok || !Array.isArray(result.data?.hospitals)) {
    status.textContent = result.data?.message ||
      'Could not load hospitals. Please try again or enter details manually.';
    document.getElementById('hospital-directory-select').replaceChildren(
      new Option('Directory unavailable', '')
    );
    return;
  }

  if (result.data.hospitals.length === 0) {
    status.textContent = result.data.message ||
      'No hospitals found for this city. You can still enter hospital details manually.';
    return;
  }

  if (renderHospitalDirectoryResult(result.data, directoryCity)) {
    scheduleHospitalDirectoryRefresh(directoryCity, requestId);
  }
}

async function selectDirectoryHospital() {
  const hospitalSelect = document.getElementById('hospital-directory-select');
  const id = hospitalSelect.value;
  if (!id) {
    clearHospitalDirectorySelection();
    return;
  }
  if (id === 'other') {
    clearHospitalDirectorySelection();
    hospitalSelect.value = 'other';
    document.getElementById('manual-hospital-name-group').style.display = '';
    document.getElementById('manual-hospital-name').required = true;
    document.getElementById('pincode').readOnly = false;
    document.getElementById('hospital-locality').readOnly = false;
    document.getElementById('hospital-phone').readOnly = false;
    document.getElementById('pincode').required = true;
    document.getElementById('hospital-directory-status').textContent =
      'Enter the hospital details manually.';
    document.getElementById('manual-hospital-name').focus();
    return;
  }

  const requestId = ++hospitalDetailsRequest;
  const result = await apiGet(`/hospitals/${encodeURIComponent(id)}`);
  if (requestId !== hospitalDetailsRequest || hospitalSelect.value !== id) return;
  if (!result.ok || !result.data?.id) {
    clearHospitalDirectorySelection();
    document.getElementById('hospital-directory-status').textContent =
      result.data?.message || 'Could not load this hospital. Select another one or enter details manually.';
    return;
  }

  const hospital = result.data;
  document.getElementById('hospital-id').value = String(hospital.id);
  document.getElementById('hospital-name').value = hospital.hospital_name || '';
  document.getElementById('hospital-address').value = hospital.address || '';
  document.getElementById('pincode').value = hospital.pincode || '';
  document.getElementById('hospital-locality').value = hospital.locality || '';
  document.getElementById('hospital-phone').value = hospital.phone || '';
  document.getElementById('hospital-website').value = hospital.website || '';
  document.getElementById('hospital-phone-group').style.display = '';
  document.getElementById('hospital-phone-status').textContent =
    hospital.phone ? '' : 'Phone number unavailable.';
  document.getElementById('hospital-website-group').style.display =
    hospital.website ? '' : 'none';
  document.getElementById('pincode').required = false;
  document.getElementById('pincode').pattern = '';
  document.getElementById('pincode').readOnly = true;
  document.getElementById('hospital-locality').readOnly = true;
  document.getElementById('hospital-phone').readOnly = true;
  document.getElementById('manual-hospital-name-group').style.display = 'none';

  const status = document.getElementById('hospital-directory-status');
  status.textContent = 'Hospital details loaded.';
}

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
  const hasBankMatch = fulfillmentPath === 'blood_bank' && bankMatches.length > 0;
  let message;
  if (hasBankMatch) {
    message = '';
  } else if (donorCount > 0) {
    message = 'No matching blood-bank stock was found. Your request was sent to eligible donors. If a donor accepts, we’ll email you an update.';
  } else {
    message = 'No matching blood-bank stock was found, and no eligible donors were available to notify.';
  }

  document.getElementById('success-message').textContent = message;
  document.getElementById('request-success-summary').style.display = hasBankMatch
    ? 'none'
    : 'block';
  document.getElementById('track-request-link').style.display = donorCount > 0
    ? ''
    : 'none';
  renderBankMatches(bankMatches, payload.hospital_name);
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
  document.getElementById('hospital-city')?.addEventListener(
    'change', loadHospitalDirectory
  );
  document.getElementById('hospital-directory-select')?.addEventListener(
    'change', selectDirectoryHospital
  );
  document.getElementById('manual-hospital-name')?.addEventListener('input', event => {
    document.getElementById('hospital-name').value = event.currentTarget.value.trim();
  });
  form?.addEventListener('submit', submitGuestBloodRequest);
  updateSendEmailOtpButton();
});
