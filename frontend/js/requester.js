/* ============================================================
   Blood Bridge – requester.js
   Requester dashboard and blood request form logic.
   ============================================================ */

// ── Utility ───────────────────────────────────────────────
function escHtml(str) {
  return String(str ?? '').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;');
}

function statusBadge(status) {
  const map = {
    pending:   '<span class="badge badge-pending">Pending</span>',
    accepted:  '<span class="badge badge-accepted">Accepted</span>',
    completed: '<span class="badge badge-accepted">Completed</span>',
    cancelled: '<span class="badge badge-cancelled">Cancelled</span>',
    not_eligible: '<span class="badge badge-cancelled">Not eligible</span>',
  };
  return map[status] || `<span class="badge">${escHtml(status)}</span>`;
}

// ── State ──────────────────────────────────────────────────
let _allRequests   = [];
let _cancelTarget  = null;
let _currentRequest = null; // used by blood-request.html step 2
let _detailsRequestId = null;
const _raisingRequestIds = new Set();

// ── Dashboard page ─────────────────────────────────────────
async function initRequesterDashboard() {
  if (!document.getElementById('requests-tbody')) return;
  if (!(await requireAuth('requester'))) return;

  const user = getCurrentUser();
  if (user) {
    const el = document.getElementById('req-welcome');
    if (el) el.textContent = `Welcome back, ${user.name.split(' ')[0]}. Here are your blood requests.`;
    const nameEl = document.getElementById('nav-user-name');
    if (nameEl) nameEl.textContent = user.name.split(' ')[0];
  }

  loadRequests();
  window.setInterval(() => loadRequests(true), 10000);
}

async function loadRequests(silent = false) {
  const result = await apiGetMyRequests('requester');
  const loading   = document.getElementById('table-loading');

  if (loading) loading.style.display = 'none';

  if (!result.ok) {
    if (!silent) showToast(result.data?.message || 'Failed to load requests.', 'error');
    return;
  }

  _allRequests = result.data;
  renderStats(_allRequests);
  filterRequests();

  if (_detailsRequestId && document.getElementById('details-modal')?.classList.contains('open')) {
    viewRequestDetails(_detailsRequestId);
  }
}

function renderStats(requests) {
  const total     = requests.length;
  const pending   = requests.filter(r => r.status === 'pending').length;
  const accepted  = requests.filter(r => r.status === 'accepted').length;
  const completed = requests.filter(r => r.status === 'completed').length;
  const cancelled = requests.filter(r => r.status === 'cancelled').length;

  setText('stat-total',     total);
  setText('stat-pending',   pending);
  setText('stat-accepted',  accepted);
  setText('stat-completed', completed);
  setText('stat-cancelled', cancelled);
}

function setText(id, val) {
  const el = document.getElementById(id);
  if (el) el.textContent = val;
}

function renderRequestsTable(requests) {
  const tbody = document.getElementById('requests-tbody');
  if (!tbody) return;

  if (!requests.length) {
    const container = document.getElementById('table-container');
    const empty     = document.getElementById('requests-empty');
    if (container) container.style.display = 'none';
    if (empty)     empty.style.display     = 'block';
    return;
  }

  tbody.innerHTML = requests.map((req, i) => `
    <tr>
      <td style="color:var(--color-text-muted); font-size:13px;">${i + 1}</td>
      <td><strong>${escHtml(req.patient)}</strong><br/><span style="font-size:12px; color:var(--color-text-muted);">Age: ${escHtml(req.age)}</span></td>
      <td><span class="blood-badge blood-badge-sm">${escHtml(req.blood_group)}</span></td>
      <td>${escHtml(req.units)} unit${Number(req.units) === 1 ? '' : 's'}<br/>
        <span style="font-size:12px; color:var(--color-text-muted);">${escHtml(req.successful_units || 0)} / ${escHtml(req.units)} donations successful · ${escHtml(req.remaining_units ?? req.units)} remaining</span>
      </td>
      <td style="font-size:13px;">${escHtml(req.hospital)}</td>
      <td style="font-size:13px; color:var(--color-text-muted);">${escHtml(req.date)}</td>
      <td>${statusBadge(req.status)}</td>
      <td>
        <div class="table-actions">
          <button class="btn btn-ghost btn-sm" onclick="viewRequestDetails(${req.id})">Details</button>
          ${req.status === 'pending' && Number(req.matched_units || 0) === 0 ? `<button class="btn btn-sm" style="background:var(--color-danger-light);color:var(--color-danger);border-color:var(--color-danger-light);" onclick="openCancelModal(${req.id})">Cancel</button>` : ''}
        </div>
      </td>
    </tr>
  `).join('');
}

async function raiseRequestAgain(requestId, donorId) {
  const btn = document.getElementById(`raise-again-btn-${requestId}-${donorId}`);
  if (!btn || btn.disabled || _raisingRequestIds.has(requestId)) return;
  _raisingRequestIds.add(requestId);
  const restore = setButtonLoading(btn, 'Reopening…');
  const idempotencyKey = window.crypto?.randomUUID
    ? window.crypto.randomUUID()
    : `${Date.now()}-${Math.random().toString(36).slice(2)}`;
  const result = await apiRaiseRequestAgain(requestId, donorId, idempotencyKey);
  restore();
  _raisingRequestIds.delete(requestId);

  if (!result.ok) {
    showToast(result.data?.message || 'Failed to raise this request again.', 'error');
    return;
  }

  await loadRequests(true);
  const count = Number(result.data?.notification_count || 0);
  const emailCount = Number(result.data?.email_notifications?.sent || 0);
  showToast(
    `Donor marked not eligible. ${count} eligible donor(s) notified${emailCount ? `; ${emailCount} email(s) sent` : ''}.`,
    'success'
  );
}

function filterRequests() {
  const filter = document.getElementById('filter-status')?.value || '';
  const filtered = filter ? _allRequests.filter(r => r.status === filter) : _allRequests;
  renderRequestsTable(filtered);
  const container = document.getElementById('table-container');
  const empty     = document.getElementById('requests-empty');
  if (container) container.style.display = filtered.length ? 'block' : 'none';
  if (empty)     empty.style.display     = filtered.length ? 'none'  : 'block';
}

// ── Request details modal ──────────────────────────────────
function viewRequestDetails(id) {
  const req = _allRequests.find(r => r.id === id);
  if (!req) return;
  _detailsRequestId = id;

  const body = document.getElementById('details-modal-body');
  if (body) {
    const donors = req.accepted_donors || (req.accepted_donor ? [req.accepted_donor] : []);
    const donorDetails = donors.length
      ? `
        <div class="request-details-donors">
          <strong>Matched donors</strong>
          ${donors.map((donor, index) => `
            <div class="request-details-donor">
              <strong>Donor ${index + 1}</strong>
              <div>Name: ${escHtml(donor.name)}</div>
              <div>Blood group: ${escHtml(donor.blood_group)}</div>
              <div>Age: ${escHtml(donor.age)}</div>
              <div>City: ${escHtml(donor.city || '—')}</div>
              <div>Contact: <a href="tel:${escHtml(donor.phone)}">${escHtml(donor.phone)}</a></div>
              <div>Status: ${statusBadge(donor.status)}</div>
              <div>Accepted at: ${escHtml(formatRequestDateTime(donor.accepted_at))}</div>
              <div style="display:flex; gap:8px; flex-wrap:wrap; margin-top:8px;">
                ${donor.status === 'accepted'
                  ? `<button type="button" class="btn btn-success btn-sm" id="confirm-donation-${req.id}-${donor.donor_id}" onclick="confirmDonationCompleted(${req.id}, ${donor.donor_id})">Confirm donation completed</button>`
                  : ''}
                ${Number(req.remaining_units ?? req.units) > 0 && !['cancelled', 'completed'].includes(req.status) && donor.status === 'accepted'
                  ? `<button type="button" class="btn btn-primary btn-sm" id="raise-again-btn-${req.id}-${donor.donor_id}" onclick="raiseRequestAgain(${req.id}, ${donor.donor_id})">Raise Request Again</button>`
                  : ''}
              </div>
            </div>
          `).join('')}
        </div>`
      : '';
    body.innerHTML = `
      <div class="request-details-grid">
        <div><span class="request-details-label">Patient</span><div class="request-details-value">${escHtml(req.patient)}, Age ${escHtml(req.age)}</div></div>
        <div><span class="request-details-label">Blood Group</span><div class="request-details-value"><span class="blood-badge blood-badge-sm">${escHtml(req.blood_group)}</span></div></div>
        <div><span class="request-details-label">Status</span><div class="request-details-value">${statusBadge(req.status)}</div></div>
        <div><span class="request-details-label">Hospital</span><div class="request-details-value">${escHtml(req.hospital)}</div></div>
        <div><span class="request-details-label">City</span><div class="request-details-value">${escHtml(req.city || '—')}</div></div>
        <div><span class="request-details-label">Date</span><div class="request-details-value">${escHtml(req.date)}</div></div>
        <div><span class="request-details-label">Urgency</span><div class="request-details-value">${escHtml(req.urgency)}</div></div>
        ${donorDetails}
      </div>`;
  }
  document.getElementById('details-modal')?.classList.add('open');
}

async function confirmDonationCompleted(requestId, donorId) {
  if (!window.confirm('Confirm that this donor completed their donation?')) return;

  const btn = document.getElementById(`confirm-donation-${requestId}-${donorId}`);
  const restore = btn ? setButtonLoading(btn, 'Confirming…') : () => {};
  const result = await apiCompleteRequest(requestId, donorId);
  restore();

  if (!result.ok) {
    showToast(result.data?.message || 'Failed to confirm the donation.', 'error');
    return;
  }

  await loadRequests(true);
  showToast('Donation completion confirmed.', 'success');
}

function closeDetailsModal() {
  _detailsRequestId = null;
  document.getElementById('details-modal')?.classList.remove('open');
}

function formatRequestDateTime(value) {
  if (!value) return '—';
  const parsed = new Date(value);
  return Number.isNaN(parsed.getTime()) ? value : parsed.toLocaleString();
}

// ── Cancel modal ───────────────────────────────────────────
function openCancelModal(id) {
  _cancelTarget = id;
  document.getElementById('cancel-modal')?.classList.add('open');
}

function closeCancelModal() {
  _cancelTarget = null;
  document.getElementById('cancel-modal')?.classList.remove('open');
}

async function confirmCancel() {
  if (!_cancelTarget) return;
  const btn     = document.getElementById('confirm-cancel-btn');
  const restore = setButtonLoading(btn, 'Cancelling…');

  const result = await apiCancelRequest(_cancelTarget);
  restore();

  if (!result.ok) {
    showToast(result.data?.message || 'Failed to cancel.', 'error');
    return;
  }

  // Update local state
  closeCancelModal();
  await loadRequests(true);
  showToast('Request cancelled.', 'success');
}

// ── Blood request form (blood-request.html) ────────────────
// Stores blood group / units / city from Step 1
let _searchParams = null;

function initBloodRequestForm() {
  const searchForm  = document.getElementById('search-form');
  const requestForm = document.getElementById('blood-request-form');
  if (searchForm)  searchForm.addEventListener('submit', handleSearchSubmit);
  if (requestForm) requestForm.addEventListener('submit', handleNotifySubmit);
}

// Step 1: validate blood group + units + city → show blood banks
async function handleSearchSubmit(e) {
  e.preventDefault();
  const form = e.target;
  clearAllErrors(form);

  const checks = [
    validateRequired('s-blood-group', 'Blood group is required.'),
    validateRequired('s-units',       'Units required is required.'),
    validateRequired('s-city',        'City is required.'),
  ];
  if (checks.some(v => !v)) return;

  _searchParams = {
    blood_group: document.getElementById('s-blood-group').value,
    units:       document.getElementById('s-units').value,
    city:        document.getElementById('s-city').value,
  };

  showStep('step1-results');
  updateStepIndicator(1, true);
  updateStepIndicator(2, false);

  const loading   = document.getElementById('bb-results-loading');
  const container = document.getElementById('bb-results-container');
  const summaryEl = document.getElementById('bb-summary-text');
  const noStock   = document.getElementById('no-stock-section');

  loading.style.display   = 'block';
  container.style.display = 'none';
  if (noStock) noStock.style.display = 'none';
  if (summaryEl) summaryEl.textContent = `Checking blood banks in ${_searchParams.city} for ${_searchParams.blood_group}…`;

  const result = await apiSearchBloodBanks(_searchParams.blood_group, _searchParams.city);
  loading.style.display = 'none';

  if (!result.ok) {
    if (summaryEl) summaryEl.textContent = 'Failed to load blood bank data.';
    return;
  }

  const banks      = result.data;
  const minUnits   = parseInt(_searchParams.units, 10);
  const sufficient = banks.filter(b => b.units >= minUnits);

  if (summaryEl) {
    summaryEl.textContent = banks.length === 0
      ? `No registered blood banks found in ${_searchParams.city}.`
      : `Found ${banks.length} blood bank(s) in ${_searchParams.city}. ${sufficient.length} have ≥ ${_searchParams.units} unit(s) of ${_searchParams.blood_group}.`;
  }

  container.style.display = 'block';

  if (banks.length === 0) {
    container.innerHTML = '';
    if (noStock) noStock.style.display = 'block';
  } else {
    container.innerHTML = renderBankCards(banks);
    if (sufficient.length === 0 && noStock) noStock.style.display = 'block';
  }
}

function renderBankCards(banks) {
  return banks.map(bank => {
    const avail    = bank.units > 0;
    const unitsCls = avail ? 'units-available' : 'units-none';
    const unitsLbl = avail ? 'Available' : 'Not Available';
    return `
      <div style="display:flex; align-items:center; justify-content:space-between; padding:14px 20px; border-bottom:1px solid var(--color-border-light); flex-wrap:wrap; gap:12px;">
        <div>
          <div style="font-size:14px; font-weight:700;">${escHtml(bank.name)}</div>
          <div style="font-size:12px; color:var(--color-text-muted); margin-top:2px;"><i data-lucide="map-pin"></i> ${escHtml(bank.address)} · <i data-lucide="phone"></i> ${escHtml(bank.contact)}</div>
        </div>
        <div style="display:flex; gap:10px; align-items:center;">
          <span style="padding:3px 10px; border-radius:20px; font-size:12px; font-weight:700;" class="${unitsCls} bb-units-badge">${unitsLbl}</span>
          <a class="btn btn-primary btn-sm" href="tel:${escHtml(bank.contact)}"><i data-lucide="phone"></i> Call</a>
        </div>
      </div>`;
  }).join('');
}

// Navigate to Step 2 (patient details)
function goToStep2() {
  showStep('step2');
  updateStepIndicator(1, false);
  updateStepIndicator(2, true);
}

function backToStep1() {
  showStep('step1');
  updateStepIndicator(1, true);
  updateStepIndicator(2, false);
}

function backToResults() {
  showStep('step1-results');
  updateStepIndicator(1, true);
  updateStepIndicator(2, false);
}

function showStep(id) {
  ['step1', 'step1-results', 'step2', 'step-success'].forEach(s => {
    const el = document.getElementById(s);
    if (el) el.style.display = s === id ? 'block' : 'none';
  });
}

function updateStepIndicator(num, active) {
  const el = document.getElementById(`step-ind-${num}`);
  if (!el) return;
  const dot = el.querySelector('span');
  el.style.color = active ? 'var(--color-primary)' : 'var(--color-text-muted)';
  if (dot) {
    dot.style.background = active ? 'var(--color-primary)' : 'var(--color-border)';
    dot.style.color      = active ? '#fff' : 'var(--color-text-muted)';
  }
}

// Step 2 submit: patient details → notify donors
async function handleNotifySubmit(e) {
  e.preventDefault();
  const form = e.target;
  clearAllErrors(form);
  hideAlert('request-alert');

  const checks = [
    validateRequired('req-patient-name', 'Patient name is required.'),
    validateRequired('req-age',      'Age is required.'),
    validatePhone('req-contact'),
    validateRequired('req-urgency', 'Required blood timing is required.'),
    validateRequired('req-hospital', 'Hospital name is required.'),
  ];
  if (checks.some(v => !v)) return;

  const btn     = document.getElementById('notify-btn');
  const restore = setButtonLoading(btn, 'Notifying…');

  const payload = {
    patient_name: document.getElementById('req-patient-name').value.trim(),
    age:         document.getElementById('req-age').value,
    blood_group: _searchParams.blood_group,
    units:       _searchParams.units,
    city:        _searchParams.city,
    contact:     document.getElementById('req-contact').value.trim(),
    urgency:     document.getElementById('req-urgency').value,
    hospital:    document.getElementById('req-hospital').value.trim(),
    notes:       document.getElementById('req-notes')?.value.trim() || '',
  };

  const result = await apiSubmitBloodRequest(payload);
  restore();

  if (!result.ok) {
    showAlert('request-alert', result.data?.message || 'Failed to submit request.', 'danger');
    return;
  }

  const emailNotifications = result.data?.email_notifications;
  const successMessage = document.getElementById('request-success-message');
  showStep('step-success');
  if (emailNotifications?.status === 'sent') {
    if (successMessage) {
      successMessage.textContent = 'Matching donors in your area have been emailed. You can track this request from your dashboard.';
    }
    showToast(`${emailNotifications.sent} matching donor(s) emailed.`, 'success');
  } else if (emailNotifications?.status === 'no_matching_donors') {
    if (successMessage) {
      successMessage.textContent = 'Your request was submitted, but no active, eligible donors matching your blood group and city were found.';
    }
    showToast('No eligible matching donors were found.', 'warning');
  } else {
    if (successMessage) {
      successMessage.textContent = 'Your request was submitted, but email notifications could not be delivered. You can still track the request from your dashboard.';
    }
    showToast('Request submitted, but donor emails could not be sent.', 'warning');
  }
}

// ── Init on page load ──────────────────────────────────────
document.addEventListener('DOMContentLoaded', async () => {
  await initRequesterDashboard();
  if (document.getElementById('blood-request-form') && !(await requireAuth('requester'))) return;
  initBloodRequestForm();
});
