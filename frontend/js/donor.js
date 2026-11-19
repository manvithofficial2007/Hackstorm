/* ============================================================
   Blood Bridge – donor.js
   Donor dashboard and registration form logic.
   ============================================================ */

// ── Utility ───────────────────────────────────────────────
function escHtml(str) {
  return String(str ?? '').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;');
}

// ── Donor Registration Form ────────────────────────────────
function initDonorRegisterForm() {
  const form = document.getElementById('donor-register-form');
  if (!form) return;

  const user = isLoggedIn() ? getCurrentUser() : null;
  if (user) {
    const nameInput = document.getElementById('dr-name');
    const emailInput = document.getElementById('dr-email');
    const phoneInput = document.getElementById('dr-phone');
    if (nameInput) {
      nameInput.value = user.name || '';
      nameInput.readOnly = true;
    }
    if (emailInput) emailInput.value = user.email || '';
    if (phoneInput) {
      phoneInput.value = user.phone || '';
      phoneInput.readOnly = true;
    }
    ['dr-password', 'dr-confirm-password'].forEach(id => {
      const input = document.getElementById(id);
      if (input) {
        input.required = false;
        input.closest('.form-group').style.display = 'none';
      }
    });
  }

  const dobInput        = document.getElementById('dr-dob');
  const ageInput        = document.getElementById('dr-age');
  const firstTimeCheck  = document.getElementById('dr-first-time');
  const lastDonGroup    = document.getElementById('last-donation-group');
  const lastDonInput    = document.getElementById('dr-last-donation');
  const lastDonReq      = document.getElementById('last-donation-req');
  const eligWarn        = document.getElementById('eligibility-warning');
  const ageBlockBanner  = document.getElementById('age-block-banner');
  const submitBtn       = document.getElementById('dr-submit-btn');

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

      if (age < 18) {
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
      if (eligWarn)     eligWarn.classList.remove('show');
      clearFieldError('dr-last-donation');
    });
  }

  // Eligibility warning (90-day interval)
  if (lastDonInput) {
    lastDonInput.addEventListener('change', () => {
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

  form.addEventListener('submit', handleDonorRegisterSubmit);
}

async function handleDonorRegisterSubmit(e) {
  e.preventDefault();
  const form = e.target;
  clearAllErrors(form);
  hideAlert('donor-reg-alert');

  // Age block check
  const age = parseInt(document.getElementById('dr-age')?.value, 10);
  if (age < 18) {
    showAlert('donor-reg-alert', 'You must be at least 18 years old to register as a donor.', 'danger');
    return;
  }

  const isFirstTime = document.getElementById('dr-first-time')?.checked;

  const checks = [
    validateRequired('dr-name', 'Full name is required.'),
    validateEmail('dr-email'),
    validatePhone('dr-phone'),
    validateRequired('dr-dob', 'Date of birth is required.'),
    validateRequired('dr-blood-group', 'Blood group is required.'),
    validateRequired('dr-availability', 'Please select your availability.'),
    validateRequired('dr-city', 'City is required.'),
  ];

  const password = document.getElementById('dr-password').value;
  const confirmPassword = document.getElementById('dr-confirm-password').value;
  const loggedIn = isLoggedIn();
  if (!loggedIn) checks.push(validateMinLength('dr-password', 8, 'Password'));
  if (!loggedIn && password !== confirmPassword) {
    showFieldError('dr-confirm-password', 'Passwords do not match.');
    checks.push(false);
  } else if (!loggedIn) {
    clearFieldError('dr-confirm-password');
  }

  if (!isFirstTime) {
    checks.push(validateRequired('dr-last-donation', 'Last donation date is required (or check first-time donor).'));
  }

  const consentCheck = document.getElementById('dr-consent');
  if (consentCheck && !consentCheck.checked) {
    showFieldError('dr-consent', 'You must accept the consent statement to register.');
    checks.push(false);
  }

  if (checks.some(v => !v)) return;

  const btn     = document.getElementById('dr-submit-btn');
  const restore = setButtonLoading(btn, 'Registering…');

  const payload = {
    name:          document.getElementById('dr-name').value.trim(),
    email:         document.getElementById('dr-email').value.trim(),
    phone:         document.getElementById('dr-phone').value.trim(),
    password,
    dob:           document.getElementById('dr-dob').value,
    age:           age,
    blood_group:   document.getElementById('dr-blood-group').value,
    available:     document.getElementById('dr-availability').value === 'available',
    first_time:    isFirstTime,
    last_donation: isFirstTime ? null : document.getElementById('dr-last-donation').value,
    city:          document.getElementById('dr-city').value,
  };

  const result = await apiRegisterDonor(payload);
  restore();

  if (!result.ok) {
    showAlert('donor-reg-alert', result.data?.message || 'Registration failed. Please try again.', 'danger');
    return;
  }

  if (loggedIn) {
    const user = result.data?.user || getCurrentUser();
    user.role = 'donor';
    saveSession(sessionStorage.getItem('bb_token'), user);
  }

  // Show success modal
  const modal = document.getElementById('success-modal');
  if (modal) modal.classList.add('open');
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

  _incomingRequests = result.data.filter(request =>
    (request.city || '').trim().toLowerCase() === _donorCity &&
    !getDeclinedRequestIds().includes(String(request.id))
  );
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
          <div style="font-size:13px; color:var(--color-text-muted); margin-top:2px;">${escHtml(req.date)}</div>
        </div>
        <div style="display:flex; flex-direction:column; align-items:flex-end; gap:4px;">
          <span class="blood-badge">${escHtml(req.blood_group)}</span>
          ${urgencyBadge}
        </div>
      </div>
      <div class="request-card-body">
        <div class="request-info-row">🏥 <strong>${escHtml(req.hospital)}</strong></div>
        <div class="request-info-row">📍 ${escHtml(req.city || '—')}</div>
        <div class="request-info-row">🩸 Units needed: <strong>${escHtml(req.units)}</strong></div>
        <div class="request-info-row">Urgency: <strong>${escHtml(req.urgency)}</strong></div>
      </div>
      <div class="request-card-footer">
        <div class="request-card-actions">
          <button class="btn btn-success" id="accept-btn-${req.id}" onclick="acceptRequest(${req.id})">Accept Request</button>
          <button class="btn btn-danger" id="decline-btn-${req.id}" onclick="declineRequest(${req.id})">Decline</button>
        </div>
      </div>
    </div>`;
}

function getDeclinedRequestIds() {
  const user = typeof getCurrentUser === 'function' ? getCurrentUser() : null;
  const userKey = user?.id || user?.email || 'donor';
  try {
    return JSON.parse(sessionStorage.getItem(`bb_declined_requests_${userKey}`) || '[]');
  } catch {
    return [];
  }
}

function declineRequest(requestId) {
  const user = typeof getCurrentUser === 'function' ? getCurrentUser() : null;
  const userKey = user?.id || user?.email || 'donor';
  const declined = getDeclinedRequestIds();
  const requestKey = String(requestId);
  if (!declined.includes(requestKey)) declined.push(requestKey);
  sessionStorage.setItem(`bb_declined_requests_${userKey}`, JSON.stringify(declined));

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
      showToast('This request has already been accepted by another donor.', 'warning');
    } else {
      showToast(result.data?.message || 'Failed to accept request.', 'error');
    }
    return;
  }

  await Promise.all([loadIncomingRequests(true), loadDonationHistory(true)]);
  showToast('Request accepted! Please coordinate with the attender.', 'success');
}

async function loadDonationHistory(silent = false) {
  const loading   = document.getElementById('history-loading');
  const container = document.getElementById('history-container');
  const empty     = document.getElementById('history-empty');
  const tbody     = document.getElementById('history-tbody');

  const result = await apiGetMyRequests('donor');

  if (loading) loading.style.display = 'none';
  if (!result.ok) {
    if (!silent) showToast(result.data?.message || 'Failed to load your accepted requests.', 'error');
    return;
  }

  const accepted = result.data.filter(r => ['accepted', 'completed'].includes(r.status));
  const statAccepted = document.getElementById('stat-accepted-req');
  if (statAccepted) statAccepted.textContent = accepted.length;

  if (!accepted.length) {
    if (tbody) tbody.innerHTML = '';
    if (empty)     empty.style.display     = 'block';
    if (container) container.style.display = 'none';
    return;
  }

  if (container) container.style.display = 'block';
  if (empty)     empty.style.display     = 'none';
  if (tbody) {
    tbody.innerHTML = accepted.map(req => `
      <tr>
        <td><strong>${escHtml(req.attender?.name || 'Attender')}</strong><br/>
          <span style="font-size:12px; color:var(--color-text-muted);">Attender</span>
          ${req.attender?.phone ? `<br/><a href="tel:${escHtml(req.attender.phone)}">${escHtml(req.attender.phone)}</a>` : ''}
        </td>
        <td><span class="blood-badge blood-badge-sm">${escHtml(req.blood_group)}</span></td>
        <td>${escHtml(req.units)}</td>
        <td style="font-size:13px;">${escHtml(req.hospital)}<br/><span style="color:var(--color-text-muted);">${escHtml(req.city)}</span></td>
        <td style="font-size:13px; color:var(--color-text-muted);">${escHtml(formatDateTime(req.accepted_at))}</td>
        <td>${requestStatusBadge(req.status)}</td>
        <td>${req.status === 'accepted'
          ? `<button class="btn btn-primary btn-sm" onclick="completeAcceptedRequest(${req.id})">Mark Completed</button>`
          : '—'}</td>
      </tr>
    `).join('');
  }
}

function requestStatusBadge(status) {
  const labels = {
    accepted: '<span class="badge badge-accepted">Accepted</span>',
    completed: '<span class="badge badge-info">Completed</span>',
  };
  return labels[status] || `<span class="badge">${escHtml(status)}</span>`;
}

function formatDateTime(value) {
  if (!value) return '—';
  const parsed = new Date(value);
  return Number.isNaN(parsed.getTime()) ? value : parsed.toLocaleString();
}

async function completeAcceptedRequest(requestId) {
  const result = await apiCompleteRequest(requestId);
  if (!result.ok) {
    showToast(result.data?.message || 'Failed to update donation status.', 'error');
    return;
  }

  await Promise.all([loadDonationHistory(true), loadDonorProfile()]);
  showToast('Donation marked as completed.', 'success');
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
