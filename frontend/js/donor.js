/* ============================================================
   Blood Bridge – donor.js
   Donor dashboard and registration form logic.
   ============================================================ */

// ── Utility ───────────────────────────────────────────────
function escHtml(str) {
  return String(str ?? '').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;');
}

// ── Donor Registration Form ────────────────────────────────
async function initDonorRegisterForm() {
  const form = document.getElementById('donor-register-form');
  if (!form) return;

  const isCorrection = new URLSearchParams(window.location.search).get('mode') === 'correction';
  const user = isLoggedIn() ? getCurrentUser() : null;
  if (user) {
    const nameInput = document.getElementById('dr-name');
    const emailInput = document.getElementById('dr-email');
    const phoneInput = document.getElementById('dr-phone');
    if (nameInput) nameInput.value = user.name || '';
    if (emailInput) {
      emailInput.value = user.email || '';
      emailInput.readOnly = true;
    }
    if (phoneInput) phoneInput.value = user.phone || '';
    document.getElementById('dr-gender').value = user.gender || '';
    document.getElementById('dr-address').value = user.address || '';
    if (!isCorrection) {
      if (nameInput) nameInput.readOnly = true;
      if (phoneInput) phoneInput.readOnly = true;
    }
    ['dr-password', 'dr-confirm-password', 'donor-password-divider'].forEach(id => {
      const input = document.getElementById(id);
      if (input) {
        input.required = false;
        const group = input.closest('.form-group') || input;
        group.style.display = 'none';
      }
    });
  }

  if (isCorrection) {
    if (!(await requireAuth('donor'))) return;
    const result = await apiGetMyDonorApplication();
    if (!result.ok || result.data.status !== 'defective') {
      showAlert('donor-reg-alert', result.data?.message || 'There is no defective donor application to correct.', 'danger');
      form.querySelectorAll('input, select, textarea, button').forEach(field => { field.disabled = true; });
      return;
    }
    const application = result.data;
    document.getElementById('dr-name').value = application.name || '';
    document.getElementById('dr-email').value = application.email || '';
    document.getElementById('dr-email').readOnly = true;
    document.getElementById('dr-phone').value = application.phone || '';
    document.getElementById('dr-dob').value = application.date_of_birth || '';
    document.getElementById('dr-age').value = application.age || '';
    document.getElementById('dr-gender').value = application.gender || '';
    document.getElementById('dr-address').value = application.address || '';
    document.getElementById('dr-blood-group').value = application.blood_group || '';
    document.getElementById('dr-identity-document-type').value =
      application.identity_document_type || '';
    document.getElementById('dr-availability').value = application.available ? 'available' : 'unavailable';
    document.getElementById('dr-city').value = application.city || '';
    document.getElementById('dr-last-donation').value = application.last_donation || '';
    document.getElementById('dr-first-time').checked = !application.last_donation;
    document.getElementById('dr-last-donation').required = !!application.last_donation;
    document.getElementById('last-donation-req').style.display =
      application.last_donation ? 'inline' : 'none';
    const certificateGroup = document.getElementById('donation-certificate-group');
    if (certificateGroup) certificateGroup.style.display = application.last_donation ? '' : 'none';
    if (application.has_donation_certificate) {
      document.getElementById('donation-certificate-hint').textContent =
        'A saved donation certificate is on file; select a new file to replace it.';
    }
    const answers = application.health_questionnaire || {};
    const questionnaireFields = {
      medical_conditions: 'dr-medical-conditions',
      heart_disease: 'dr-heart-disease',
      diabetes: 'dr-diabetes',
      blood_pressure: 'dr-blood-pressure',
      hepatitis_b_or_c: 'dr-hepatitis',
      major_surgery: 'dr-major-surgery',
      bleeding_disorder: 'dr-bleeding-disorder',
    };
    Object.entries(questionnaireFields).forEach(([key, id]) => {
      document.getElementById(id).value = answers[key] || '';
    });
    document.getElementById('donor-form-subtitle').textContent = 'Correct the requested information and resubmit your donor application.';
    document.querySelector('.form-card-title').textContent = 'Correct Donor Application';
    document.getElementById('dr-submit-btn').textContent = 'Resubmit for Verification';
    const remarks = document.getElementById('correction-remarks');
    remarks.textContent = `Administrator remarks: ${application.remarks}`;
    remarks.style.display = 'flex';
    if (application.has_identity_document) {
      document.getElementById('identity-document-hint').textContent = 'A saved identity proof is on file; select a new file to replace it.';
      document.querySelector('label[for="dr-identity-document"] .required').style.display = 'none';
    }
    if (application.has_medical_certificate) {
      document.getElementById('medical-certificate-hint').textContent = 'A saved medical certificate is on file; select a new file to replace it.';
      document.querySelector('label[for="dr-medical-certificate"] .required').style.display = 'none';
    }
  }

  const dobInput        = document.getElementById('dr-dob');
  const ageInput        = document.getElementById('dr-age');
  const firstTimeCheck  = document.getElementById('dr-first-time');
  const lastDonGroup    = document.getElementById('last-donation-group');
  const lastDonInput    = document.getElementById('dr-last-donation');
  const lastDonReq      = document.getElementById('last-donation-req');
  const certificateGroup = document.getElementById('donation-certificate-group');
  const certificateInput = document.getElementById('dr-donation-certificate');
  const eligWarn        = document.getElementById('eligibility-warning');
  const ageBlockBanner  = document.getElementById('age-block-banner');
  const submitBtn       = document.getElementById('dr-submit-btn');
  const sectionOne      = document.getElementById('dr-section-1');
  const sectionTwo      = document.getElementById('dr-section-2');

  document.getElementById('dr-next-btn')?.addEventListener('click', () => {
    clearAllErrors(form);
    hideAlert('donor-reg-alert');

    const age = parseInt(ageInput?.value, 10);
    if (!(age > 18 && age < 65)) {
      showAlert('donor-reg-alert', 'Donors must be older than 18 and younger than 65.', 'danger');
      return;
    }

    const checks = [
      validateRequired('dr-name', 'Full name is required.'),
      validateRequired('dr-dob', 'Date of birth is required.'),
      validateRequired('dr-gender', 'Select your gender.'),
      validateEmail('dr-email'),
      validatePhone('dr-phone'),
      validateRequired('dr-address', 'Address is required.'),
      validateRequired('dr-city', 'City is required.'),
      validateRequired('dr-blood-group', 'Blood group is required.'),
      validateRequired('dr-availability', 'Please select your availability.'),
    ];
    const loggedIn = isLoggedIn();
    if (!loggedIn) {
      checks.push(validatePasswordPolicy('dr-password'));
      const password = document.getElementById('dr-password').value;
      const confirmPassword = document.getElementById('dr-confirm-password').value;
      if (password !== confirmPassword) {
        showFieldError('dr-confirm-password', 'Passwords do not match.');
        checks.push(false);
      }
    }
    if (checks.some(result => !result)) return;

    sectionOne.style.display = 'none';
    sectionTwo.style.display = 'block';
    sectionTwo.scrollIntoView({ behavior: 'smooth', block: 'start' });
  });

  document.getElementById('dr-back-btn')?.addEventListener('click', () => {
    sectionTwo.style.display = 'none';
    sectionOne.style.display = 'block';
    sectionOne.scrollIntoView({ behavior: 'smooth', block: 'start' });
  });

  if (isCorrection) {
    const dob = new Date(dobInput.value);
    if (!Number.isNaN(dob.getTime())) {
      const today = new Date();
      let existingAge = today.getFullYear() - dob.getFullYear();
      if (today.getMonth() < dob.getMonth() ||
          (today.getMonth() === dob.getMonth() && today.getDate() < dob.getDate())) existingAge--;
      ageInput.value = existingAge;
    }
  }

  // Auto-calculate age from DOB
  if (dobInput) {
    dobInput.addEventListener('change', () => {
      const dob = new Date(dobInput.value);
      if (isNaN(dob)) { ageInput.value = ''; return; }
      const today = new Date();
      let age = today.getFullYear() - dob.getFullYear();
      const m = today.getMonth() - dob.getMonth();
      if (m < 0 || (m === 0 && today.getDate() < dob.getDate())) age--;

      ageInput.value = age;

      if (age <= 18 || age >= 65) {
        ageBlockBanner.style.display = 'flex';
        submitBtn.disabled = true;
      } else {
        ageBlockBanner.style.display = 'none';
        submitBtn.disabled = false;
      }
    });
  }

  // First-time donor toggle
  if (firstTimeCheck) {
    firstTimeCheck.addEventListener('change', () => {
      const isFirst = firstTimeCheck.checked;
      if (lastDonInput) lastDonInput.required = !isFirst;
      if (lastDonReq)   lastDonReq.style.display = isFirst ? 'none' : 'inline';
      if (lastDonInput) lastDonInput.value = '';
      if (certificateGroup) certificateGroup.style.display = 'none';
      if (certificateInput) certificateInput.value = '';
      if (eligWarn)     eligWarn.classList.remove('show');
      clearFieldError('dr-last-donation');
    });
  }

  // Eligibility warning (90-day interval)
  if (lastDonInput) {
    lastDonInput.addEventListener('change', () => {
      if (certificateGroup) {
        certificateGroup.style.display = lastDonInput.value ? '' : 'none';
        if (!lastDonInput.value && certificateInput) certificateInput.value = '';
      }
      const lastDate = new Date(lastDonInput.value);
      if (isNaN(lastDate)) { eligWarn?.classList.remove('show'); return; }
      const daysSince = (new Date() - lastDate) / (1000 * 60 * 60 * 24);
      if (daysSince < 90) {
        eligWarn?.classList.add('show');
      } else {
        eligWarn?.classList.remove('show');
      }
    });
  }

  form.addEventListener('submit', event => handleDonorRegisterSubmit(event, isCorrection));
}

async function handleDonorRegisterSubmit(e, isCorrection = false) {
  e.preventDefault();
  const form = e.target;
  clearAllErrors(form);
  hideAlert('donor-reg-alert');

  // Age block check
  const age = parseInt(document.getElementById('dr-age')?.value, 10);
  if (!(age > 18 && age < 65)) {
    showAlert('donor-reg-alert', 'Donors must be older than 18 and younger than 65.', 'danger');
    return;
  }

  const isFirstTime = document.getElementById('dr-first-time')?.checked;

  const checks = [
    validateRequired('dr-name', 'Full name is required.'),
    validateEmail('dr-email'),
    validatePhone('dr-phone'),
    validateRequired('dr-dob', 'Date of birth is required.'),
    validateRequired('dr-gender', 'Select your gender.'),
    validateRequired('dr-address', 'Address is required.'),
    validateRequired('dr-blood-group', 'Blood group is required.'),
    validateRequired('dr-availability', 'Please select your availability.'),
    validateRequired('dr-city', 'City is required.'),
    validateRequired('dr-identity-document-type', 'Select your identity document type.'),
  ];
  for (const fieldId of [
    'dr-medical-conditions',
    'dr-heart-disease',
    'dr-diabetes',
    'dr-blood-pressure',
    'dr-hepatitis',
    'dr-major-surgery',
    'dr-bleeding-disorder',
  ]) {
    checks.push(validateRequired(fieldId, 'Answer every health questionnaire question.'));
  }

  const password = document.getElementById('dr-password').value;
  const confirmPassword = document.getElementById('dr-confirm-password').value;
  const loggedIn = isLoggedIn();
  if (!loggedIn) checks.push(validatePasswordPolicy('dr-password'));
  if (!loggedIn && password !== confirmPassword) {
    showFieldError('dr-confirm-password', 'Passwords do not match.');
    checks.push(false);
  } else if (!loggedIn) {
    clearFieldError('dr-confirm-password');
  }

  if (!isFirstTime) {
    checks.push(validateRequired('dr-last-donation', 'Last donation date is required (or check first-time donor).'));
  }
  if (!isCorrection) {
    if (!document.getElementById('dr-identity-document').files.length) {
      showFieldError('dr-identity-document', 'Identity proof is required.');
      checks.push(false);
    }
    if (!document.getElementById('dr-medical-certificate').files.length) {
      showFieldError('dr-medical-certificate', 'Medical certificate is required.');
      checks.push(false);
    }
  }

  const consentField = document.getElementById('dr-consent-9');
  if (!consentField.checked) {
    showFieldError('dr-consent-9', 'You must accept this declaration to register.');
    checks.push(false);
  }

  if (checks.some(v => !v)) return;

  const btn     = document.getElementById('dr-submit-btn');
  const restore = setButtonLoading(btn, 'Registering…');

  const payload = new FormData();
  payload.append('name', document.getElementById('dr-name').value.trim());
  payload.append('email', document.getElementById('dr-email').value.trim());
  payload.append('phone', document.getElementById('dr-phone').value.trim());
  payload.append('gender', document.getElementById('dr-gender').value);
  payload.append('address', document.getElementById('dr-address').value.trim());
  payload.append('password', password);
  payload.append('dob', document.getElementById('dr-dob').value);
  payload.append('age', String(age));
  payload.append('blood_group', document.getElementById('dr-blood-group').value);
  payload.append('available', String(document.getElementById('dr-availability').value === 'available'));
  payload.append('last_donation', isFirstTime ? '' : document.getElementById('dr-last-donation').value);
  payload.append('city', document.getElementById('dr-city').value);
  payload.append(
    'identity_document_type',
    document.getElementById('dr-identity-document-type').value
  );
  payload.append('consent_9', String(consentField.checked));
  payload.append('health_questionnaire', JSON.stringify({
    medical_conditions: document.getElementById('dr-medical-conditions').value,
    heart_disease: document.getElementById('dr-heart-disease').value,
    diabetes: document.getElementById('dr-diabetes').value,
    blood_pressure: document.getElementById('dr-blood-pressure').value,
    hepatitis_b_or_c: document.getElementById('dr-hepatitis').value,
    major_surgery: document.getElementById('dr-major-surgery').value,
    bleeding_disorder: document.getElementById('dr-bleeding-disorder').value,
    details: '',
  }));
  for (const [field, inputId] of [
    ['identity_document', 'dr-identity-document'],
    ['medical_certificate', 'dr-medical-certificate'],
    ['donation_certificate', 'dr-donation-certificate'],
  ]) {
    const file = document.getElementById(inputId).files[0];
    if (file) payload.append(field, file);
  }

  const result = isCorrection
    ? await apiResubmitDonorApplication(payload)
    : await apiRegisterDonor(payload);
  restore();

  if (!result.ok) {
    showAlert('donor-reg-alert', result.data?.message || 'Registration failed. Please try again.', 'danger');
    return;
  }

  if (loggedIn && !isCorrection) {
    const user = result.data?.user || getCurrentUser();
    user.role = 'donor';
    saveSession(sessionStorage.getItem('bb_token'), user);
  }

  if (isCorrection) {
    showToast(result.data?.message || 'Application resubmitted.', 'success');
    setTimeout(() => { window.location.href = 'donor-dashboard.html'; }, 800);
    return;
  }

  // Show success modal
  const modal = document.getElementById('success-modal');
  if (modal) {
    const successLink = document.getElementById('donor-success-link');
    if (loggedIn && successLink) {
      successLink.href = 'donor-dashboard.html';
      successLink.textContent = 'View application status';
    }
    modal.classList.add('open');
  }
  else {
    showToast('Donor registered successfully!', 'success');
    setTimeout(() => { window.location.href = 'login.html'; }, 1200);
  }
}

// ── Donor Dashboard ────────────────────────────────────────
let _incomingRequests = [];
let _donorCity = '';

async function initDonorDashboard() {
  if (!document.getElementById('incoming-grid')) return;
  if (!(await requireAuth('donor'))) return;

  const user = getCurrentUser();
  if (user) {
    const welcomeEl = document.getElementById('donor-welcome');
    const nameEl    = document.getElementById('nav-user-name');
    if (welcomeEl) welcomeEl.textContent = `Welcome back, ${user.name.split(' ')[0]}!`;
    if (nameEl)    nameEl.textContent    = user.name.split(' ')[0];
  }

  const applicationResult = await apiGetMyDonorApplication();
  if (!applicationResult.ok) {
    showToast(applicationResult.data?.message || 'Could not load your donor application.', 'error');
    return;
  }
  const application = applicationResult.data;
  if (application.status !== 'accepted') {
    const statusLabels = {
      pending: ['Verification Pending', 'Your application is being reviewed. You can access donor features after it is accepted.'],
      rejected: ['Application Rejected', application.remarks || 'Your application was rejected. Contact an administrator if you need more information.'],
      defective: ['Corrections Required', application.remarks || 'Please correct your application and resubmit it for review.'],
    };
    const [title, message] = statusLabels[application.status] || ['Application Status', 'Your donor application cannot access donor features yet.'];
    document.getElementById('application-status-title').textContent = title;
    document.getElementById('application-status-message').textContent = message;
    document.getElementById('application-status-card').style.display = 'flex';
    document.getElementById('application-correction-link').style.display =
      application.status === 'defective' ? 'inline-flex' : 'none';
    ['profile-card', 'incoming-section', 'history-section'].forEach(id => {
      document.getElementById(id).style.display = 'none';
    });
    document.querySelector('.dash-main > .stat-cards').style.display = 'none';
    document.getElementById('availability-toggle-wrap').style.display = 'none';
    return;
  }

  await loadDonorProfile();
  await loadIncomingRequests();
  loadDonationHistory();
  window.setInterval(() => {
    loadIncomingRequests(true);
    loadDonationHistory(true);
  }, 10000);
}

async function loadDonorProfile() {
  const result = await apiGetDonorProfile();
  if (!result.ok) return;

  const donor = result.data;
  _donorCity = (donor.city || '').trim().toLowerCase();

  // Avatar initials
  const avatar = document.getElementById('profile-avatar');
  if (avatar) avatar.textContent = (donor.name || '?').split(' ').map(w => w[0]).join('').toUpperCase().slice(0, 2);

  const nameEl  = document.getElementById('profile-name');
  const metaEl  = document.getElementById('profile-meta');
  const tagsEl  = document.getElementById('profile-tags');
  const eligible = typeof donor.eligible === 'boolean'
    ? donor.eligible
    : isDonorEligibleFromProfile(donor);
  const available = eligible && !!donor.available;

  if (nameEl) nameEl.textContent = donor.name || '—';
  if (metaEl) metaEl.innerHTML   = `${escHtml(donor.email)} · ${escHtml(donor.phone)}`;
  if (tagsEl) tagsEl.innerHTML   = `
    <span class="donor-blood-tag">${escHtml(donor.blood_group)}</span>
    <span class="donor-availability-tag ${available ? 'is-available' : 'is-unavailable'}">${available ? 'Available' : 'Unavailable'}</span>
  `;

  // Availability toggle
  const toggle = document.getElementById('availability-toggle');
  if (toggle) {
    toggle.checked = available;
    toggle.disabled = !eligible;
    if (toggle.parentElement) {
      toggle.parentElement.classList.toggle('is-disabled', !eligible);
      toggle.parentElement.title = eligible
        ? 'Toggle your donation availability'
        : 'Availability is locked until the 90-day recovery period ends';
    }
  }
  const availabilityLabel = document.getElementById('availability-label');
  if (availabilityLabel) {
    availabilityLabel.textContent = eligible ? 'Available to donate' : 'Unavailable during recovery period';
  }
  const lockMessage = document.getElementById('availability-lock-message');
  if (lockMessage) {
    lockMessage.textContent = donor.next_eligible
      ? `Available again on ${formatDate(donor.next_eligible)}`
      : 'You are not currently eligible to donate.';
    lockMessage.style.display = eligible ? 'none' : 'block';
  }

  // Dates
  const lastEl = document.getElementById('last-donation-date');
  const nextEl = document.getElementById('next-eligible-date');
  if (lastEl) lastEl.textContent = donor.last_donation   ? formatDate(donor.last_donation) : 'No donations yet';
  if (nextEl) nextEl.textContent = donor.next_eligible   ? formatDate(donor.next_eligible) : '—';

  // Stats
  const statDon = document.getElementById('stat-total-donations');
  if (statDon) statDon.textContent = donor.total_donations ?? 0;
}

function isDonorEligibleFromProfile(donor) {
  if (!donor.last_donation) return true;
  if (!donor.next_eligible) return false;

  const nextEligibleDate = new Date(`${donor.next_eligible}T00:00:00`);
  if (Number.isNaN(nextEligibleDate.getTime())) return false;

  const today = new Date();
  today.setHours(0, 0, 0, 0);
  return today >= nextEligibleDate;
}

async function toggleAvailability(available) {
  const toggle = document.getElementById('availability-toggle');
  if (toggle?.disabled && available) return;

  const result = await apiUpdateDonorAvailability(available);
  if (!result.ok) {
    showToast(result.data?.message || 'Failed to update availability.', 'error');
    // Revert toggle
    if (toggle) toggle.checked = !available;
    return;
  }
  showToast(available ? 'You are now available to donate.' : 'You are marked as unavailable.', 'success');
}

async function loadIncomingRequests(silent = false) {
  const loading   = document.getElementById('incoming-loading');
  const container = document.getElementById('incoming-container');
  const empty     = document.getElementById('incoming-empty');
  const grid      = document.getElementById('incoming-grid');
  const statPend  = document.getElementById('stat-pending-resp');

  if (!_donorCity) {
    _incomingRequests = [];
    if (loading) loading.style.display = 'none';
    if (grid) grid.innerHTML = '';
    if (empty) empty.style.display = 'block';
    if (container) container.style.display = 'none';
    if (statPend) statPend.textContent = '0';
    return;
  }

  const result = await apiGetIncomingRequests();

  if (loading)   loading.style.display   = 'none';
  if (!result.ok) {
    if (!silent) showToast(result.data?.message || 'Failed to load incoming requests.', 'error');
    return;
  }

  // The incoming-requests API already filters by blood group, city variants,
  // availability, eligibility, and active match status.
  _incomingRequests = result.data;
  if (statPend) statPend.textContent = _incomingRequests.length;

  if (!_incomingRequests.length) {
    if (grid) grid.innerHTML = '';
    if (empty)     empty.style.display     = 'block';
    if (container) container.style.display = 'none';
    return;
  }

  if (container) container.style.display = 'block';
  if (empty)     empty.style.display     = 'none';
  if (grid) grid.innerHTML = _incomingRequests.map(req => renderIncomingCard(req)).join('');
}

function renderIncomingCard(req) {
  const urgencyBadge = req.urgency === 'high'
    ? '<span class="badge badge-critical">Urgent</span>'
    : `<span class="badge badge-info">${escHtml(req.urgency)}</span>`;

  return `
    <div class="request-card" id="req-card-${req.id}">
      <div class="request-card-header">
        <div>
          <div style="font-size:15px; font-weight:700;">Blood request</div>
          <div style="font-size:13px; color:var(--color-text-muted); margin-top:2px;">Received: ${escHtml(req.date)}</div>
        </div>
        <div style="display:flex; flex-direction:column; align-items:flex-end; gap:4px;">
          ${urgencyBadge}
        </div>
      </div>
      <div class="request-card-body">
        <div class="request-info-row"><i data-lucide="droplet"></i> Blood group: <strong>${escHtml(req.blood_group)}</strong></div>
        <div class="request-info-row"><i data-lucide="hospital"></i> <strong>${escHtml(req.hospital)}</strong></div>
        <div class="request-info-row"><i data-lucide="map-pin"></i> City: <strong>${escHtml(req.city || '—')}</strong></div>
        <div class="request-info-row"><i data-lucide="calendar-days"></i> Required date: <strong>${escHtml(req.required_by || 'Not specified')}</strong></div>
      </div>
      <div class="request-card-footer">
        <div class="request-card-actions">
          <button class="btn btn-success" id="accept-btn-${req.id}" onclick="acceptRequest(${req.id})">Accept 1 Unit</button>
          <button class="btn btn-danger" id="decline-btn-${req.id}" onclick="declineRequest(${req.id})">Decline</button>
        </div>
      </div>
    </div>`;
}

async function declineRequest(requestId) {
  const btn = document.getElementById(`decline-btn-${requestId}`);
  if (!btn || btn.disabled) return;
  const restore = setButtonLoading(btn, 'Declining…');
  const result = await apiRespondToRequest(requestId, 'declined');
  restore();

  if (!result.ok) {
    showToast(result.data?.message || 'Failed to decline request.', 'error');
    return;
  }

  const requestKey = String(requestId);
  _incomingRequests = _incomingRequests.filter(request => String(request.id) !== requestKey);
  const grid = document.getElementById('incoming-grid');
  if (grid) grid.innerHTML = _incomingRequests.map(req => renderIncomingCard(req)).join('');

  const statPend = document.getElementById('stat-pending-resp');
  if (statPend) statPend.textContent = _incomingRequests.length;

  if (!_incomingRequests.length) {
    const container = document.getElementById('incoming-container');
    const empty = document.getElementById('incoming-empty');
    if (container) container.style.display = 'none';
    if (empty) empty.style.display = 'block';
  }

  showToast('Request declined.', 'success');
}

async function acceptRequest(requestId) {
  const btn     = document.getElementById(`accept-btn-${requestId}`);
  if (!btn) return;
  const restore = setButtonLoading(btn, 'Accepting…');

  const result = await apiAcceptRequest(requestId);
  restore();

  if (!result.ok) {
    if (result.status === 409) {
      await Promise.all([loadIncomingRequests(true), loadDonationHistory(true)]);
      showToast(result.data?.message || 'This request is no longer available.', 'warning');
    } else {
      showToast(result.data?.message || 'Failed to accept request.', 'error');
    }
    return;
  }

  await Promise.all([loadIncomingRequests(true), loadDonationHistory(true)]);
  if (result.data?.requester_notified) {
    showToast('Request accepted. The requester was emailed your contact details.', 'success');
  } else {
    showToast('Request accepted, but the requester notification email could not be sent.', 'warning');
  }
}

async function loadDonationHistory(silent = false) {
  const loading   = document.getElementById('history-loading');
  const container = document.getElementById('history-container');
  const empty     = document.getElementById('history-empty');
  const tbody     = document.getElementById('history-tbody');

  const result = await apiGetMyDonorRequests();

  if (loading) loading.style.display = 'none';
  if (!result.ok) {
    if (!silent) showToast(result.data?.message || 'Failed to load your accepted requests.', 'error');
    return;
  }

  const donorRequests = result.data.filter(r =>
    ['accepted', 'completed', 'not_eligible', 'not_donated'].includes(
      r.donor_status
    )
  );
  const acceptedCount = donorRequests.filter(r =>
    ['accepted', 'completed'].includes(r.donor_status)
  ).length;
  const statAccepted = document.getElementById('stat-accepted-req');
  if (statAccepted) statAccepted.textContent = acceptedCount;

  if (!donorRequests.length) {
    if (tbody) tbody.innerHTML = '';
    if (empty)     empty.style.display     = 'block';
    if (container) container.style.display = 'none';
    return;
  }

  if (container) container.style.display = 'block';
  if (empty)     empty.style.display     = 'none';
  if (tbody) {
    tbody.innerHTML = donorRequests.map(req => `
      <tr>
        <td><strong>${escHtml(req.attender?.name || 'Attender')}</strong><br/>
          <span style="font-size:12px; color:var(--color-text-muted);">Attender</span>
          ${req.attender?.phone ? `<br/><a href="tel:${escHtml(req.attender.phone)}">${escHtml(req.attender.phone)}</a>` : ''}
        </td>
        <td><span class="blood-badge blood-badge-sm">${escHtml(req.blood_group)}</span></td>
        <td>1 unit</td>
        <td style="font-size:13px;">${escHtml(req.hospital)}<br/><span style="color:var(--color-text-muted);">${escHtml(req.city)}</span></td>
        <td style="font-size:13px; color:var(--color-text-muted);">${escHtml(formatDateTime(req.donor_accepted_at || req.accepted_at))}</td>
        <td>${requestStatusBadge(req.donor_status || req.status)}</td>
        <td>${(req.donor_status || req.status) === 'accepted'
          ? 'Contact the attender to coordinate'
          : (req.donor_status || req.status) === 'not_eligible'
            ? 'Requester marked you not eligible for this request'
            : (req.donor_status || req.status) === 'not_donated'
              ? 'Released'
            : '—'}</td>
      </tr>
    `).join('');
  }
}

function requestStatusBadge(status) {
  const labels = {
    accepted: '<span class="badge badge-pending">Accepted</span>',
    completed: '<span class="badge badge-info">Completed</span>',
    not_eligible: '<span class="badge badge-cancelled">Not eligible</span>',
    not_donated: '<span class="badge badge-cancelled">Not donated</span>',
  };
  return labels[status] || `<span class="badge">${escHtml(status)}</span>`;
}

function formatDateTime(value) {
  if (!value) return '—';
  const parsed = new Date(value);
  return Number.isNaN(parsed.getTime()) ? value : parsed.toLocaleString();
}

// ── Helpers ────────────────────────────────────────────────
function formatDate(dateStr) {
  if (!dateStr) return '—';
  const d = new Date(dateStr);
  if (isNaN(d)) return dateStr;
  return d.toLocaleDateString('en-IN', { day: 'numeric', month: 'short', year: 'numeric' });
}

// ── Init ───────────────────────────────────────────────────
document.addEventListener('DOMContentLoaded', async () => {
  initPasswordToggle('dr-password', 'toggle-dr-password');
  initPasswordToggle('dr-confirm-password', 'toggle-dr-confirm-password');
  initDonorRegisterForm();
  await initDonorDashboard();
});
