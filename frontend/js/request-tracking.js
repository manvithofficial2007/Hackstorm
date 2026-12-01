window.lucide?.createIcons({ attrs: { 'aria-hidden': 'true' } });
sessionStorage.removeItem('bb_request_tracking_token');

function trackingEscape(value) {
  return String(value ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

let trackingChallengeId = '';
let trackingChallengePhone = '';
let trackingToken = '';
let trackingOtpTimer = null;
const trackingReraiseKeys = new Map();

function showTrackingAlert(message, type = 'danger') {
  const alert = document.getElementById('tracking-alert');
  alert.className = `alert alert-${type}`;
  alert.textContent = message;
  alert.style.display = 'flex';
}

function hideTrackingAlert() {
  document.getElementById('tracking-alert').style.display = 'none';
}

function setTrackingOtpCooldown(seconds) {
  const button = document.getElementById('tracking-send-code');
  const remaining = Math.max(0, Math.ceil(Number(seconds) || 0));
  button.disabled = remaining > 0;
  if (trackingOtpTimer !== null) {
    window.clearInterval(trackingOtpTimer);
    trackingOtpTimer = null;
  }
  if (!remaining) {
    button.textContent = 'Send code';
    return;
  }

  let timeLeft = remaining;
  button.textContent = `Resend in ${timeLeft}s`;
  trackingOtpTimer = window.setInterval(() => {
    timeLeft -= 1;
    if (timeLeft <= 0) {
      window.clearInterval(trackingOtpTimer);
      trackingOtpTimer = null;
      button.disabled = false;
      button.textContent = 'Resend code';
      return;
    }
    button.textContent = `Resend in ${timeLeft}s`;
  }, 1000);
}

function requestTrackingIdempotencyKey() {
  if (window.crypto?.getRandomValues) {
    const bytes = new Uint8Array(24);
    window.crypto.getRandomValues(bytes);
    return Array.from(bytes, byte => byte.toString(16).padStart(2, '0')).join('');
  }
  return `${Date.now()}-${Math.random().toString(36).slice(2)}-${Math.random().toString(36).slice(2)}`;
}

function trackingStatusLabel(status) {
  const labels = {
    pending: 'Pending',
    accepted: 'Accepted',
    completed: 'Completed',
    cancelled: 'Cancelled',
    satisfied: 'Satisfied',
    not_donated: 'Not donated',
    not_eligible: 'Not eligible',
  };
  return labels[status] || String(status || 'Unknown');
}

function trackingStatusClass(status) {
  const classes = {
    pending: 'pending',
    accepted: 'accepted',
    completed: 'completed',
    cancelled: 'cancelled',
    satisfied: 'completed',
    not_donated: 'not-donated',
    not_eligible: 'not-eligible',
  };
  return classes[status] || 'unknown';
}

function trackingPurposeLabel(purpose) {
  const labels = {
    surgery: 'Surgery',
    accident_emergency: 'Accident / Emergency',
    medical_treatment: 'Medical treatment',
    delivery: 'Delivery',
    others: 'Other',
  };
  return labels[purpose] || 'Not specified';
}

function formatTrackingLocation(record) {
  const address = String(record.hospital_address || '').trim();
  const city = String(record.city || '').trim();
  const normalize = value => value.toLowerCase().replace(/[^a-z0-9]+/g, ' ').trim();
  const normalizedCity = normalize(city);
  const addressIncludesCity = normalizedCity &&
    (` ${normalize(address)} `).includes(` ${normalizedCity} `);
  const location = [address, addressIncludesCity ? '' : city]
    .filter(Boolean)
    .map(trackingEscape)
    .join(', ');

  return `${location}${record.pincode ? ` · ${trackingEscape(record.pincode)}` : ''}`;
}

function renderTrackedRequests(requests) {
  const list = document.getElementById('tracking-request-list');
  if (!requests.length) {
    list.innerHTML = `
      <div class="tracking-empty-state">
        <span class="tracking-empty-icon"><i data-lucide="clipboard-list" aria-hidden="true"></i></span>
        <h3>No requests found</h3>
        <p>No blood requests are linked to this phone number and verified email.</p>
        <a class="btn btn-primary" href="blood-request.html">Request blood</a>
      </div>
    `;
    window.lucide?.createIcons();
    return;
  }

  list.innerHTML = requests.map(record => {
    const donors = (record.accepted_donors || []).map(donor => `
      <article class="tracking-donor-card">
        <div class="tracking-donor-info">
          <div class="tracking-donor-heading">
            <strong>${trackingEscape(donor.name)}</strong>
            <span class="tracking-status tracking-status-${trackingStatusClass(donor.status)}">${trackingEscape(trackingStatusLabel(donor.status))}</span>
          </div>
          <p>${trackingEscape(donor.blood_group)} donor</p>
          ${donor.phone ? `<a class="tracking-donor-phone" href="tel:${trackingEscape(donor.phone)}"><i data-lucide="phone" aria-hidden="true"></i>${trackingEscape(donor.phone)}</a>` : ''}
        </div>
        ${donor.status === 'accepted' ? `
          <div style="display:flex; gap:8px; flex-wrap:wrap;">
            <button type="button" class="btn btn-outline btn-sm tracking-complete-donation"
              data-request-id="${trackingEscape(record.id)}" data-donor-id="${trackingEscape(donor.donor_id)}"
              aria-label="Mark donation by ${trackingEscape(donor.name)} as completed">Mark donation completed</button>
            <button type="button" class="btn btn-primary btn-sm tracking-reraise"
              data-request-id="${trackingEscape(record.id)}" data-donor-id="${trackingEscape(donor.donor_id)}"
              aria-label="Raise the request again without this donor">Raise request again</button>
          </div>
        ` : ''}
      </article>
    `).join('');
    // When a blood bank had stock at request time, donor raise/cancel actions
    // are not applicable — the patient should contact the blood bank directly.
    const fulfilledByBank = record.fulfillment_path === 'blood_bank';
    const canReraise = !fulfilledByBank &&
      !['completed', 'cancelled', 'satisfied'].includes(record.status) &&
      Number(record.remaining_units) > 0;
    const hasAcceptedDonor = (record.accepted_donors || []).some(donor =>
      ['accepted', 'completed', 'not_eligible'].includes(donor.status)
    );
    const canCancel = !fulfilledByBank && record.status === 'pending' && !hasAcceptedDonor;
    const requestedUnits = Math.max(0, Number(record.units) || 0);
    const completedUnits = Math.max(0, Number(record.successful_units) || 0);
    const remainingUnits = Math.max(0, Number(record.remaining_units) || 0);
    const completionPercent = requestedUnits
      ? Math.min(100, Math.round((completedUnits / requestedUnits) * 100))
      : 0;
    const gender = record.patient_gender
      ? ` <span>· ${trackingEscape(record.patient_gender)}</span>`
      : '';
    const notes = record.notes
      ? `<section class="tracking-notes"><h4>Additional notes</h4><p>${trackingEscape(record.notes)}</p></section>`
      : '';
    const donorSection = donors
      ? `<section class="tracking-donors" aria-label="Donor updates">
          <h4 class="tracking-subsection-title">Donor updates</h4>
          <div class="tracking-donor-list">${donors}</div>
        </section>`
      : `<div class="tracking-no-donors"><i data-lucide="info" aria-hidden="true"></i><span>No donor has accepted this request yet.</span></div>`;

    return `
      <article class="tracking-request-card">
        <header class="tracking-request-header">
          <div class="tracking-request-title">
            <h3>${trackingEscape(record.patient)}</h3>
            <span class="tracking-blood-group">${trackingEscape(record.blood_group)}</span>
          </div>
          <span class="tracking-status tracking-status-${trackingStatusClass(record.status)}">${trackingEscape(trackingStatusLabel(record.status))}</span>
        </header>

        ${!fulfilledByBank ? `
        <section class="tracking-progress" aria-label="Donation progress">
          <div class="tracking-progress-heading">
            <strong>${completedUnits} of ${requestedUnits} unit(s) completed</strong>
            <span>${remainingUnits} remaining</span>
          </div>
          <div class="tracking-progress-track" role="progressbar"
            aria-label="Donation completion" aria-valuemin="0"
            aria-valuemax="${requestedUnits}" aria-valuenow="${completedUnits}">
            <span style="width:${completionPercent}%;"></span>
          </div>
        </section>
        ` : ''}

        <section class="tracking-request-details" aria-label="Request details">
          <h4 class="tracking-subsection-title">Request details</h4>
          <dl class="tracking-detail-grid">
            <div><dt>Patient</dt><dd>${trackingEscape(record.patient)} (${trackingEscape(record.age)} years${gender})</dd></div>
            <div><dt>Blood group</dt><dd>${trackingEscape(record.blood_group)}</dd></div>
            <div><dt>Hospital</dt><dd>${trackingEscape(record.hospital)}</dd></div>
            <div><dt>Location</dt><dd>${formatTrackingLocation(record)}</dd></div>
            <div><dt>Required by</dt><dd>${trackingEscape(record.required_by || 'Not specified')}</dd></div>
            <div><dt>Purpose</dt><dd>${trackingEscape(trackingPurposeLabel(record.purpose))}</dd></div>
          </dl>
          ${notes}
        </section>

        ${!fulfilledByBank ? donorSection : ''}

        ${fulfilledByBank ? `
          <div class="tracking-bank-notice">
            <i data-lucide="building-2" aria-hidden="true"></i>
            <span>Blood bank availability was found for this request. Please contact the blood bank directly.</span>
          </div>
        ` : canCancel ? `
          <footer class="tracking-request-actions">
            <button type="button" class="btn btn-danger tracking-cancel" data-request-id="${trackingEscape(record.id)}">Cancel request</button>
          </footer>
        ` : ''}
      </article>
    `;
  }).join('');

  list.querySelectorAll('.tracking-reraise').forEach(button => {
    button.addEventListener('click', () => reraiseTrackedRequest(button));
  });
  list.querySelectorAll('.tracking-complete-donation').forEach(button => {
    button.addEventListener('click', () => confirmTrackedDonation(button));
  });
  list.querySelectorAll('.tracking-cancel').forEach(button => {
    button.addEventListener('click', () => cancelTrackedRequest(button));
  });
  window.lucide?.createIcons();
}

async function loadTrackedRequests() {
  const result = await apiGetTrackedRequests(trackingToken);
  if (!result.ok) {
    if (result.status === 401) {
      trackingToken = '';
      document.getElementById('tracking-phone-form').style.display = 'block';
      document.getElementById('tracking-otp-form').style.display = 'none';
      document.getElementById('tracking-verification').style.display = 'block';
      document.getElementById('tracking-results').style.display = 'none';
    }
    showTrackingAlert(result.data?.message || 'Could not load your blood requests.');
    return false;
  }
  document.getElementById('tracking-verification').style.display = 'none';
  document.getElementById('tracking-phone-form').style.display = 'none';
  document.getElementById('tracking-otp-form').style.display = 'none';
  document.getElementById('tracking-results').style.display = 'block';
  renderTrackedRequests(result.data || []);
  return true;
}

async function sendTrackingCode(event) {
  event.preventDefault();
  const form = event.currentTarget;
  if (!form.reportValidity()) return;
  const phone = document.getElementById('tracking-phone').value.trim();
  const button = document.getElementById('tracking-send-code');
  button.disabled = true;
  button.textContent = 'Sending...';
  hideTrackingAlert();
  const result = await apiSendRequestTrackingOtp(phone);
  button.disabled = false;
  button.textContent = 'Send code';
  if (!result.ok) {
    if (result.retryAfter) setTrackingOtpCooldown(result.retryAfter);
    showTrackingAlert(result.data?.message || 'Could not send a verification code.');
    return;
  }

  trackingChallengeId = result.data?.challenge_id || '';
  trackingChallengePhone = phone;
  document.getElementById('tracking-otp-form').style.display = 'block';
  document.getElementById('tracking-code').value = '';
  document.getElementById('tracking-code-hint').textContent = result.data?.message ||
    'If a request matches this phone number, a code has been emailed to you.';
  document.getElementById('tracking-code').focus();
  setTrackingOtpCooldown(result.data?.resend_after);
  showTrackingAlert(result.data?.message || 'Check the email used on your request for a code.', 'success');
}

async function verifyTrackingCode(event) {
  event.preventDefault();
  const form = event.currentTarget;
  if (!form.reportValidity()) return;
  const phone = document.getElementById('tracking-phone').value.trim();
  const code = document.getElementById('tracking-code').value.trim();
  if (!trackingChallengeId || phone !== trackingChallengePhone) {
    showTrackingAlert('Send a new verification code for this phone number.');
    return;
  }
  const button = document.getElementById('tracking-verify-code');
  button.disabled = true;
  button.textContent = 'Verifying...';
  hideTrackingAlert();
  const result = await apiVerifyRequestTrackingOtp(phone, trackingChallengeId, code);
  button.disabled = false;
  button.textContent = 'Verify & view';
  if (!result.ok) {
    showTrackingAlert(result.data?.message || 'Could not verify this code.');
    return;
  }
  trackingToken = result.data.access_token;
  await loadTrackedRequests();
}

async function reraiseTrackedRequest(button) {
  const requestId = button.dataset.requestId;
  const donorId = button.dataset.donorId;
  let key = trackingReraiseKeys.get(requestId);
  if (!key) {
    key = requestTrackingIdempotencyKey();
    trackingReraiseKeys.set(requestId, key);
  }
  button.disabled = true;
  button.textContent = 'Raising...';
  const result = await apiReraiseTrackedRequest(trackingToken, requestId, donorId, key);
  if (!result.ok) {
    button.disabled = false;
    button.textContent = 'Raise this request again';
    showTrackingAlert(result.data?.message || 'Could not raise this request again.');
    return;
  }
  trackingReraiseKeys.delete(requestId);
  showTrackingAlert(
    `${result.data.message} ${result.data.notification_count} eligible donor(s) notified.`,
    'success'
  );
  await loadTrackedRequests();
}

async function confirmTrackedDonation(button) {
  if (!window.confirm('Confirm that this donor completed the donation?')) return;
  const requestId = button.dataset.requestId;
  const donorId = button.dataset.donorId;
  button.disabled = true;
  button.textContent = 'Saving...';
  const result = await apiConfirmTrackedDonation(trackingToken, requestId, donorId);
  if (!result.ok) {
    button.disabled = false;
    button.textContent = 'Mark donation completed';
    showTrackingAlert(result.data?.message || 'Could not confirm this donation.');
    return;
  }
  showTrackingAlert(result.data?.message || 'Donation completion confirmed.', 'success');
  await loadTrackedRequests();
}

async function cancelTrackedRequest(button) {
  if (!window.confirm('Cancel this blood request?')) return;
  button.disabled = true;
  button.textContent = 'Cancelling...';
  const result = await apiCancelTrackedRequest(trackingToken, button.dataset.requestId);
  if (!result.ok) {
    button.disabled = false;
    button.textContent = 'Cancel request';
    showTrackingAlert(result.data?.message || 'Could not cancel this request.');
    return;
  }
  showTrackingAlert(result.data?.message || 'Blood request cancelled.', 'success');
  await loadTrackedRequests();
}

document.addEventListener('DOMContentLoaded', () => {
  document.getElementById('tracking-phone-form')
    ?.addEventListener('submit', sendTrackingCode);
  document.getElementById('tracking-otp-form')
    ?.addEventListener('submit', verifyTrackingCode);
  document.getElementById('tracking-phone')?.addEventListener('input', () => {
    const phone = document.getElementById('tracking-phone').value.trim();
    if (trackingChallengeId && phone !== trackingChallengePhone) {
      trackingChallengeId = '';
      trackingChallengePhone = '';
      document.getElementById('tracking-otp-form').style.display = 'none';
    }
  });

});
