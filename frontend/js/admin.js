/* ============================================================
   Blood Bridge – admin.js
   Admin dashboard logic: stats, donors, requests, blood banks.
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
    not_donated: '<span class="badge badge-cancelled">Not donated</span>',
  };
  return map[status] || `<span class="badge">${escHtml(status)}</span>`;
}

// ── State ──────────────────────────────────────────────────
let _adminDonors   = [];
let _adminRequesters = [];
let _adminRequests = [];
let _adminBanks    = [];
let _adminHospitals = [];
let _editingBankId = null;
let _editingHospitalId = null;

// ── Tab navigation ─────────────────────────────────────────
function switchTab(tabId) {
  document.querySelectorAll('.tab-panel').forEach(p => p.classList.remove('active'));
  document.querySelectorAll('.sidebar-link').forEach(l => l.classList.remove('active'));

  const panel   = document.getElementById(`tab-${tabId}`);
  const sideBtn = document.querySelector(`.sidebar-link[data-tab="${tabId}"]`);

  if (panel)   panel.classList.add('active');
  if (sideBtn) sideBtn.classList.add('active');

  // Lazy load data for the activated tab
  if (tabId === 'overview')   loadOverviewData();
  if (tabId === 'donors')     loadDonorsTab();
  if (tabId === 'requesters') loadRequestersTab();
  if (tabId === 'requests')   loadRequestsTab();
  if (tabId === 'bloodbanks') loadBanksTab();
  if (tabId === 'hospitals')  loadHospitalsTab();
}

// Wire up sidebar links
function initAdminNav() {
  document.querySelectorAll('.sidebar-link[data-tab]').forEach(link => {
    link.addEventListener('click', (e) => {
      e.preventDefault();
      switchTab(link.dataset.tab);
    });
  });
}

// ── Overview tab ───────────────────────────────────────────
async function loadOverviewData() {
  const statsResult = await apiGetAdminStats();
  if (statsResult.ok) {
    const s = statsResult.data;
    setText('adm-stat-donors',     s.total_donors);
    setText('adm-stat-requesters', s.total_requesters);
    setText('adm-stat-requests',   s.total_requests);
    setText('adm-stat-pending',    s.pending_requests);
    setText('adm-stat-banks',      s.blood_banks);
    setText('adm-stat-hospitals', s.total_hospitals);
    setText('adm-stat-hospitals-active', s.active_hospitals);
    setText('adm-stat-hospitals-inactive', s.inactive_hospitals);
  }

  const reqsResult = await apiGetAllRequests();
  const loading    = document.getElementById('overview-requests-loading');
  const container  = document.getElementById('overview-requests-container');

  if (loading)  loading.style.display  = 'none';
  if (container) container.style.display = 'block';

  if (reqsResult.ok) {
    const tbody = document.getElementById('overview-requests-tbody');
    if (tbody) {
      tbody.innerHTML = reqsResult.data.slice(0, 5).map(req => `
        <tr>
          <td><strong>${escHtml(req.patient)}</strong><br/><span style="font-size:12px; color:var(--color-text-muted);">Age: ${escHtml(req.age)}</span></td>
          <td><span class="blood-badge blood-badge-sm">${escHtml(req.blood_group)}</span></td>
          <td style="font-size:13px;">${escHtml(req.hospital)}</td>
          <td style="font-size:13px; color:var(--color-text-muted);">${escHtml(req.date)}</td>
          <td>${statusBadge(req.status)}</td>
        </tr>
      `).join('');
    }
  }
}

// ── Donors tab ─────────────────────────────────────────────
async function loadDonorsTab() {
  const loading   = document.getElementById('donors-loading');
  const container = document.getElementById('donors-container');

  const result = await apiGetAllDonors();
  if (loading)   loading.style.display   = 'none';
  if (container) container.style.display = 'block';

  if (!result.ok) { showToast('Failed to load donors.', 'error'); return; }
  _adminDonors = result.data;
  renderDonorsTable(_adminDonors);
}

function renderDonorsTable(donors) {
  const tbody = document.getElementById('donors-tbody');
  if (!tbody) return;
  tbody.innerHTML = donors.map((d, i) => `
    <tr>
      <td style="color:var(--color-text-muted); font-size:13px;">${i + 1}</td>
      <td><strong>${escHtml(d.name)}</strong></td>
      <td><span class="blood-badge blood-badge-sm">${escHtml(d.blood_group)}</span></td>
      <td>${escHtml(d.city || '—')}</td>
      <td><span class="badge ${d.available ? 'badge-accepted' : 'badge-cancelled'}">${d.available ? 'Available' : 'Unavailable'}</span></td>
      <td>${escHtml(d.total_donations ?? 0)}</td>
    </tr>
  `).join('');
}

function filterDonorsTable() {
  const q = document.getElementById('donor-search')?.value.toLowerCase() || '';
  const filtered = _adminDonors.filter(d =>
    d.name.toLowerCase().includes(q) || d.blood_group.toLowerCase().includes(q)
  );
  renderDonorsTable(filtered);
}

// ── Requesters tab ─────────────────────────────────────────
async function loadRequestersTab() {
  const loading = document.getElementById('requesters-loading');
  const container = document.getElementById('requesters-container');

  const result = await apiGetAllRequesters();
  if (loading) loading.style.display = 'none';
  if (container) container.style.display = 'block';

  if (!result.ok) {
    showToast(result.data?.message || 'Failed to load requesters.', 'error');
    return;
  }
  _adminRequesters = result.data;
  renderRequestersTable();
}

function renderRequestersTable() {
  const tbody = document.getElementById('requesters-tbody');
  if (!tbody) return;
  if (!_adminRequesters.length) {
    tbody.innerHTML = '<tr><td colspan="6" style="text-align:center; padding:24px; color:var(--color-text-muted);">No requesters are registered yet.</td></tr>';
    return;
  }
  tbody.innerHTML = _adminRequesters.map((requester, i) => `
    <tr>
      <td style="color:var(--color-text-muted); font-size:13px;">${i + 1}</td>
      <td><strong>${escHtml(requester.name)}</strong></td>
      <td>${escHtml(requester.email)}</td>
      <td>${escHtml(requester.phone)}</td>
      <td>${escHtml(requester.city || '—')}</td>
      <td style="font-size:13px; color:var(--color-text-muted);">${escHtml(requester.created || '—')}</td>
    </tr>
  `).join('');
}

// ── Requests tab ───────────────────────────────────────────
async function loadRequestsTab() {
  const loading   = document.getElementById('adm-requests-loading');
  const container = document.getElementById('adm-requests-container');

  const result = await apiGetAllRequests();
  if (loading)   loading.style.display   = 'none';
  if (container) container.style.display = 'block';

  if (!result.ok) { showToast('Failed to load requests.', 'error'); return; }
  _adminRequests = result.data;
  renderAdminRequests();
}

function renderAdminRequests() {
  const filter = document.getElementById('adm-req-filter')?.value || '';
  const list   = filter ? _adminRequests.filter(r => r.status === filter) : _adminRequests;
  const tbody  = document.getElementById('adm-requests-tbody');
  const count  = document.getElementById('adm-req-count');

  if (count) count.textContent = `${list.length} request${list.length !== 1 ? 's' : ''}`;

  if (!tbody) return;
  tbody.innerHTML = list.map((req, i) => `
    <tr>
      <td style="color:var(--color-text-muted); font-size:13px;">${i + 1}</td>
      <td><strong>${escHtml(req.patient)}</strong><br/><span style="font-size:12px; color:var(--color-text-muted);">Age: ${escHtml(req.age)}</span></td>
      <td><span class="blood-badge blood-badge-sm">${escHtml(req.blood_group)}</span></td>
      <td>${escHtml(req.units)}</td>
      <td style="font-size:13px;">${escHtml(req.hospital)}</td>
      <td style="font-size:13px; color:var(--color-text-muted);">${escHtml(req.date)}</td>
      <td>${statusBadge(req.status)}</td>
      <td>
        <div class="table-actions">
          <button class="btn btn-ghost btn-sm" onclick="openAdminRequestDetails(${Number(req.id)})">View</button>
        </div>
      </td>
    </tr>
  `).join('');
}

function openAdminRequestDetails(requestId) {
  const req = _adminRequests.find(request => Number(request.id) === Number(requestId));
  if (!req) {
    showToast('Blood request details could not be found.', 'error');
    return;
  }

  const attender = req.attender || req.requester || {};
  const phone = String(attender.phone || '').trim();
  const email = String(attender.email || '').trim();
  const acceptedDonors = Array.isArray(req.accepted_donors)
    ? req.accepted_donors
    : [];
  const requestIsActive = ['pending', 'accepted'].includes(req.status);
  const donorRows = acceptedDonors.length
    ? acceptedDonors.map(donor => {
        const donorStatus = donor.status || 'accepted';
        const canConfirm = requestIsActive && donorStatus === 'accepted';
        const completionAction = canConfirm
          ? `<div style="display:flex; gap:8px; flex-wrap:wrap;">
              <button class="btn btn-primary btn-sm" onclick="confirmAcceptedDonorCompletion(${Number(req.id)}, ${Number(donor.donor_id)}, this)">Confirm donation complete</button>
              <button class="btn btn-ghost btn-sm" onclick="markAcceptedDonorNotDonated(${Number(req.id)}, ${Number(donor.donor_id)}, this)">Not donated</button>
            </div>`
          : '';
        return `
          <div style="display:flex; justify-content:space-between; align-items:center; gap:16px; padding:14px 0; border-top:1px solid var(--color-border);">
            <div>
              <strong>${escHtml(donor.name || 'Donor')}</strong>
              <div style="font-size:13px; color:var(--color-text-muted); margin-top:4px;">
                Blood group: ${escHtml(donor.blood_group || '—')}
                ${donor.phone ? ` · Phone: ${escHtml(donor.phone)}` : ''}
              </div>
              <div style="margin-top:6px;">${statusBadge(donorStatus)}</div>
            </div>
            ${completionAction}
          </div>
        `;
      }).join('')
    : '<p style="color:var(--color-text-muted);">No donors have accepted this request yet.</p>';

  document.getElementById('admin-request-modal-title').textContent =
    `Request #${req.id} details`;
  document.getElementById('admin-request-modal-body').innerHTML = `
    <section>
      <h3 style="margin:0 0 10px; color:var(--color-text);">Attender to contact</h3>
      <p style="margin:4px 0;"><strong>Name:</strong> ${escHtml(attender.name || 'Not provided')}</p>
      <p style="margin:4px 0;"><strong>Phone:</strong> ${
        phone
          ? `<a href="tel:${encodeURIComponent(phone)}">${escHtml(phone)}</a>`
          : 'Not provided'
      }</p>
      <p style="margin:4px 0;"><strong>Email:</strong> ${escHtml(email || 'Not provided')}</p>
    </section>
    <section style="margin-top:20px;">
      <h3 style="margin:0 0 10px; color:var(--color-text);">Request details</h3>
      <p style="margin:4px 0;"><strong>Patient:</strong> ${escHtml(req.patient || '—')}</p>
      <p style="margin:4px 0;"><strong>Blood group:</strong> ${escHtml(req.blood_group || '—')}</p>
      <p style="margin:4px 0;"><strong>Units required:</strong> ${escHtml(req.units ?? '—')}</p>
      <p style="margin:4px 0;"><strong>Hospital:</strong> ${escHtml(req.hospital || '—')}</p>
      <p style="margin:4px 0;"><strong>City:</strong> ${escHtml(req.city || '—')}</p>
    </section>
    <section style="margin-top:20px;">
      <h3 style="margin:0 0 10px; color:var(--color-text);">Donor responses</h3>
      ${donorRows}
    </section>
  `;
  document.getElementById('admin-request-modal').classList.add('open');
}

function closeAdminRequestModal() {
  document.getElementById('admin-request-modal').classList.remove('open');
}

async function confirmAcceptedDonorCompletion(requestId, donorId, button) {
  const req = _adminRequests.find(request => Number(request.id) === Number(requestId));
  const donor = req?.accepted_donors?.find(
    acceptedDonor => Number(acceptedDonor.donor_id) === Number(donorId)
  );
  if (!req || !donor || donor.status !== 'accepted') {
    showToast('This donor does not have a pending completion for the request.', 'error');
    return;
  }

  const confirmed = window.confirm(
    `Have you contacted the attender and verified ${donor.name}'s donation? ` +
    'Confirm completion for this donor only.'
  );
  if (!confirmed) return;

  button.disabled = true;
  const result = await apiCompleteRequest(requestId, donorId);
  if (!result.ok) {
    button.disabled = false;
    showToast(result.data?.message || 'Could not confirm this donation.', 'error');
    return;
  }

  if (!result.data?.request) {
    button.disabled = false;
    showToast('Donation completion was saved, but request details could not be refreshed.', 'error');
    return;
  }

  _adminRequests = _adminRequests.map(request =>
    Number(request.id) === Number(requestId) ? result.data.request : request
  );
  renderAdminRequests();
  openAdminRequestDetails(requestId);
  showToast(`Donation completion confirmed for ${donor.name}.`, 'success');
}

async function markAcceptedDonorNotDonated(requestId, donorId, button) {
  const req = _adminRequests.find(request => Number(request.id) === Number(requestId));
  const donor = req?.accepted_donors?.find(
    acceptedDonor => Number(acceptedDonor.donor_id) === Number(donorId)
  );
  if (!req || !donor || donor.status !== 'accepted') {
    showToast('This donor does not have a pending completion for the request.', 'error');
    return;
  }

  const confirmed = window.confirm(
    `Have you contacted the attender and confirmed that ${donor.name} did not donate? ` +
    'This releases the donor and leaves the request pending. No new donor notifications will be sent.'
  );
  if (!confirmed) return;

  button.disabled = true;
  const result = await apiMarkDonorNotDonated(requestId, donorId);
  if (!result.ok) {
    button.disabled = false;
    showToast(result.data?.message || 'Could not update this donor status.', 'error');
    return;
  }

  if (!result.data?.request) {
    button.disabled = false;
    showToast('Donor status was updated, but request details could not be refreshed.', 'error');
    return;
  }

  _adminRequests = _adminRequests.map(request =>
    Number(request.id) === Number(requestId) ? result.data.request : request
  );
  renderAdminRequests();
  openAdminRequestDetails(requestId);
  showToast(`${donor.name} was marked as not donated. The request remains pending.`, 'success');
}

// ── Blood banks tab ────────────────────────────────────────
async function loadBanksTab() {
  const loading   = document.getElementById('banks-loading');
  const container = document.getElementById('banks-container');

  const result = await apiGetBloodBanks();
  if (loading)   loading.style.display   = 'none';
  if (container) container.style.display = 'block';

  if (!result.ok) { showToast('Failed to load blood banks.', 'error'); return; }
  _adminBanks = result.data;
  renderBanksTable(_adminBanks);
}

function renderBanksTable(banks) {
  const tbody = document.getElementById('banks-tbody');
  if (!tbody) return;
  const uniqueBanks = [...new Map(banks.map(bank => [bank.bank_id, bank])).values()];
  tbody.innerHTML = uniqueBanks.map((bank, i) => `
      <tr>
        <td style="color:var(--color-text-muted); font-size:13px;">${i + 1}</td>
        <td><strong>${escHtml(bank.name)}</strong><br/><span style="font-size:12px; color:var(--color-text-muted);">${escHtml(bank.address)}</span></td>
        <td style="font-size:13px;">${escHtml(bank.email)}</td>
        <td style="font-size:13px;">${escHtml(bank.contact)}</td>
        <td>
          <div class="table-actions">
            <button class="btn btn-ghost btn-sm" onclick="openEditBankModal(${bank.bank_id})">Edit</button>
          </div>
        </td>
      </tr>
  `).join('');
}

// ── Hospital directory tab ─────────────────────────────────
let _hospitalSyncPollTimer = null;

async function loadHospitalsTab() {
  const loading = document.getElementById('hospitals-loading');
  const container = document.getElementById('hospitals-container');
  if (loading) loading.style.display = 'block';
  const [hospitalResult, statsResult, syncResult] = await Promise.all([
    apiGet('/admin/hospitals'),
    apiGetAdminStats(),
    apiGet('/admin/hospitals/sync'),
  ]);
  if (loading) loading.style.display = 'none';
  if (container) container.style.display = 'block';

  if (!hospitalResult.ok || !Array.isArray(hospitalResult.data)) {
    showToast(hospitalResult.data?.message || 'Failed to load hospitals.', 'error');
    return;
  }
  _adminHospitals = hospitalResult.data;
  renderHospitalsTable();

  const mangaluruCount = _adminHospitals.filter(hospital =>
    ['Mangaluru', 'Mangalore'].includes(hospital.city) ||
    hospital.district === 'Dakshina Kannada'
  ).length;
  setText('adm-stat-hospitals', statsResult.ok
    ? statsResult.data.total_hospitals
    : _adminHospitals.length);
  setText('adm-stat-mangalore-hospitals', mangaluruCount);
  if (syncResult.ok) {
    renderHospitalSyncStatus(syncResult.data);
    window.clearTimeout(_hospitalSyncPollTimer);
    if (syncResult.data.status === 'syncing') {
      _hospitalSyncPollTimer = window.setTimeout(pollHospitalSyncStatus, 2500);
    }
  } else {
    setText('adm-hospitals-sync-status', 'Unavailable');
    setText('hospital-sync-message',
      syncResult.data?.message || 'Could not load synchronization status.');
  }
}

function renderHospitalSyncStatus(sync) {
  const status = sync.status || 'never';
  const lastSynced = sync.last_synced_at
    ? new Date(sync.last_synced_at + (sync.last_synced_at.endsWith('Z') ? '' : 'Z'))
        .toLocaleString()
    : 'Never';
  setText('adm-hospitals-sync-status', status[0].toUpperCase() + status.slice(1));
  setText('adm-hospitals-last-sync', lastSynced);
  setText('adm-hospitals-new-count', sync.new_hospitals ?? 0);
  setText('adm-hospitals-updated-count', sync.updated_records ?? 0);
  setText('adm-hospitals-duplicates-count', sync.duplicates_skipped ?? 0);
  setText('hospital-sync-message', sync.last_error
    ? `Last synchronization error: ${sync.last_error}`
    : sync.status === 'syncing'
      ? 'Synchronization is running in the background; cached hospitals remain available.'
      : '');
  const button = document.getElementById('sync-hospitals-btn');
  if (button) {
    button.disabled = sync.status === 'syncing';
    button.textContent = sync.status === 'syncing'
      ? 'Synchronizing…'
      : 'Sync Hospitals';
  }
}

function renderHospitalsTable() {
  const tbody = document.getElementById('hospitals-tbody');
  if (!tbody) return;
  const query = document.getElementById('hospital-search')?.value.trim().toLowerCase() || '';
  const city = document.getElementById('hospital-filter-city')?.value || '';
  const records = _adminHospitals.filter(hospital =>
    (!city || hospital.city === city) &&
    (!query || `${hospital.hospital_name} ${hospital.address || ''} ${hospital.locality || ''}`
      .toLowerCase().includes(query))
  );
  if (!records.length) {
    tbody.innerHTML = '<tr><td colspan="7" style="text-align:center; padding:24px; color:var(--color-text-muted);">No hospitals match this filter.</td></tr>';
    return;
  }
  tbody.innerHTML = records.map(hospital => {
    const active = hospital.is_active
      ? '<span class="badge badge-accepted">Active</span>'
      : '<span class="badge badge-cancelled">Inactive</span>';
    const synced = hospital.last_synced_at
      ? new Date(hospital.last_synced_at + (hospital.last_synced_at.endsWith('Z') ? '' : 'Z'))
          .toLocaleDateString()
      : '—';
    const toggleLabel = hospital.is_active ? 'Deactivate' : 'Activate';
    const toggleAction = hospital.is_active ? 'deactivate' : 'activate';
    return `
      <tr>
        <td><strong>${escHtml(hospital.hospital_name)}</strong><br/><span style="font-size:12px;color:var(--color-text-muted);">ID: ${Number(hospital.id)} · ${escHtml(hospital.address || hospital.locality || 'Address not provided')}</span></td>
        <td>${escHtml(hospital.city || '—')}</td>
        <td>${escHtml(hospital.phone || '—')}<br/><span style="font-size:12px;">${escHtml(hospital.pincode || '')}</span></td>
        <td>${escHtml(hospital.source || 'Unspecified')}</td>
        <td>${escHtml(synced)}</td>
        <td>${active}</td>
        <td><div class="table-actions">
          <button class="btn btn-ghost btn-sm" onclick="openHospitalModal(${Number(hospital.id)})">Edit</button>
          <button class="btn btn-ghost btn-sm" onclick="updateHospitalStatus(${Number(hospital.id)}, '${toggleAction}')">${toggleLabel}</button>
        </div></td>
      </tr>
    `;
  }).join('');
}

function openHospitalModal(id = null) {
  const hospital = id === null
    ? null
    : _adminHospitals.find(record => Number(record.id) === Number(id));
  if (id !== null && !hospital) {
    showToast('Hospital record not found. Refresh the list and try again.', 'error');
    return;
  }
  _editingHospitalId = hospital ? Number(hospital.id) : null;
  if (!hospital) {
    showToast('Only synchronized hospital records can be edited.', 'error');
    return;
  }
  document.getElementById('hospital-modal-title').textContent = 'Edit Hospital';
  document.getElementById('directory-hospital-name').value = hospital?.hospital_name || '';
  document.getElementById('directory-hospital-district').value = hospital?.district || '';
  document.getElementById('directory-hospital-state').value = hospital?.state || '';
  document.getElementById('directory-hospital-city').value = hospital?.city || '';
  document.getElementById('directory-hospital-locality').value = hospital?.locality || '';
  document.getElementById('directory-hospital-street').value = hospital?.street || '';
  document.getElementById('directory-hospital-address').value = hospital?.address || '';
  document.getElementById('directory-hospital-phone').value = hospital?.phone || '';
  document.getElementById('directory-hospital-pincode').value = hospital?.pincode || '';
  document.getElementById('directory-hospital-website').value = hospital?.website || '';
  document.getElementById('directory-hospital-latitude').value = hospital?.latitude ?? '';
  document.getElementById('directory-hospital-longitude').value = hospital?.longitude ?? '';
  document.getElementById('save-hospital-btn').textContent = 'Save Changes';
  document.getElementById('hospital-modal').classList.add('open');
}

function closeHospitalModal() {
  document.getElementById('hospital-modal').classList.remove('open');
  _editingHospitalId = null;
}

async function saveHospitalRecord() {
  if (!_editingHospitalId) {
    showToast('Only synchronized hospital records can be edited.', 'error');
    return;
  }
  const nameInput = document.getElementById('directory-hospital-name');
  const districtInput = document.getElementById('directory-hospital-district');
  if (!nameInput.value.trim() || !districtInput.value) {
    (nameInput.value.trim() ? districtInput : nameInput).reportValidity();
    return;
  }
  const value = id => document.getElementById(id).value.trim();
  const payload = {
    hospital_name: value('directory-hospital-name'),
    district: value('directory-hospital-district'),
    state: value('directory-hospital-state'),
    city: value('directory-hospital-city'),
    locality: value('directory-hospital-locality'),
    street: value('directory-hospital-street'),
    address: value('directory-hospital-address'),
    phone: value('directory-hospital-phone'),
    pincode: value('directory-hospital-pincode'),
    website: value('directory-hospital-website'),
    latitude: value('directory-hospital-latitude'),
    longitude: value('directory-hospital-longitude'),
  };
  const button = document.getElementById('save-hospital-btn');
  const restore = setButtonLoading(button, 'Saving…');
  const result = await apiPatch(`/admin/hospitals/${_editingHospitalId}`, payload);
  restore();
  if (!result.ok) {
    showToast(result.data?.message || 'Could not save hospital.', 'error');
    return;
  }
  closeHospitalModal();
  showToast(result.data?.message || 'Hospital record saved.', 'success');
  await loadHospitalsTab();
}

async function updateHospitalStatus(id, action) {
  if (action === 'deactivate' && !window.confirm('Deactivate this hospital? It will be hidden from patients.')) {
    return;
  }
  const result = await apiPatch(`/admin/hospitals/${Number(id)}`, { action });
  if (!result.ok) {
    showToast(result.data?.message || 'Could not update hospital status.', 'error');
    return;
  }
  showToast(result.data?.message || 'Hospital status updated.', 'success');
  await loadHospitalsTab();
}

async function syncHospitals() {
  const button = document.getElementById('sync-hospitals-btn');
  if (button) {
    button.disabled = true;
    button.textContent = 'Starting synchronization…';
  }
  const result = await apiPost('/admin/hospitals/sync', {});
  if (!result.ok) {
    showToast(result.data?.message || 'Could not start hospital synchronization.', 'error');
    if (button) {
      button.disabled = false;
      button.textContent = 'Sync Hospitals';
    }
    return;
  }
  showToast(result.data?.message || 'Hospital synchronization started.', 'success');
  renderHospitalSyncStatus(result.data.sync || {});
  window.clearTimeout(_hospitalSyncPollTimer);
  pollHospitalSyncStatus();
}

async function pollHospitalSyncStatus() {
  const result = await apiGet('/admin/hospitals/sync');
  if (!result.ok) {
    setText('hospital-sync-message',
      result.data?.message || 'Could not refresh synchronization status.');
    const button = document.getElementById('sync-hospitals-btn');
    if (button) {
      button.disabled = false;
      button.textContent = 'Sync Hospitals';
    }
    return;
  }
  renderHospitalSyncStatus(result.data);
  if (result.data.status === 'syncing') {
    _hospitalSyncPollTimer = window.setTimeout(pollHospitalSyncStatus, 2500);
  } else {
    await loadHospitalsTab();
  }
}

async function backfillDonorMatches() {
  const button = document.getElementById('backfill-matches-btn');
  if (button) { button.disabled = true; button.textContent = 'Fixing…'; }
  const result = await apiPost('/admin/blood-requests/backfill-donor-matches', {});
  if (button) { button.disabled = false; button.textContent = 'Fix Missing Donor Matches'; }
  if (!result.ok) {
    showToast(result.data?.message || 'Could not backfill donor matches.', 'error');
    return;
  }
  showToast(
    `Done — ${result.data?.inserted ?? 0} match rows created, ${result.data?.skipped ?? 0} already existed.`,
    'success'
  );
}

async function importCsvHospitals() {
  const button = document.getElementById('import-csv-btn');
  if (button) {
    button.disabled = true;
    button.textContent = 'Importing…';
  }
  const result = await apiPost('/admin/hospitals/import-csv', {});
  if (button) {
    button.disabled = false;
    button.textContent = 'Import CSV Hospitals';
  }
  if (!result.ok) {
    showToast(result.data?.message || 'Could not import CSV hospitals.', 'error');
    return;
  }
  const s = result.data?.summary || {};
  showToast(
    `CSV import complete — ${s.inserted ?? 0} inserted, ${s.updated ?? 0} updated, ${s.skipped ?? 0} skipped.`,
    'success'
  );
  await loadHospitalsTab();
}

// ── Add / Edit blood bank modal ────────────────────────────
function openAddBankModal() {
  _editingBankId = null;
  document.getElementById('bank-modal-title').textContent = 'Add Blood Bank';
  document.getElementById('bank-name').value        = '';
  document.getElementById('bank-address').value     = '';
  document.getElementById('bank-city').value        = '';
  document.getElementById('bank-contact').value     = '';
  document.getElementById('bank-email').value       = '';
  document.getElementById('bank-latitude').value = '';
  document.getElementById('bank-longitude').value = '';
  document.getElementById('bank-associated-hospital-id').value = '';
  document.getElementById('bank-inside-hospital-premises').checked = false;
  document.getElementById('save-bank-btn').textContent = 'Create Blood Bank';
  document.getElementById('bank-modal').classList.add('open');
}

function openEditBankModal(id) {
  const bank = _adminBanks.find(b => b.bank_id === id);
  if (!bank) return;
  _editingBankId = id;
  document.getElementById('bank-modal-title').textContent = 'Edit Blood Bank';
  document.getElementById('bank-name').value        = bank.name;
  document.getElementById('bank-address').value     = bank.address;
  document.getElementById('bank-city').value        = bank.city || '';
  document.getElementById('bank-contact').value     = bank.contact;
  document.getElementById('bank-email').value       = bank.email;
  document.getElementById('bank-latitude').value = bank.latitude ?? '';
  document.getElementById('bank-longitude').value = bank.longitude ?? '';
  document.getElementById('bank-associated-hospital-id').value =
    bank.associated_hospital_id ?? '';
  document.getElementById('bank-inside-hospital-premises').checked =
    bank.inside_hospital_premises === true;
  document.getElementById('save-bank-btn').textContent = 'Save Changes';
  document.getElementById('bank-modal').classList.add('open');
}

function closeBankModal() {
  document.getElementById('bank-modal').classList.remove('open');
  _editingBankId = null;
}

async function saveBloodBank() {
  const name       = document.getElementById('bank-name').value.trim();
  const address    = document.getElementById('bank-address').value.trim();
  const city       = document.getElementById('bank-city').value.trim();
  const contact    = document.getElementById('bank-contact').value.trim();
  const email      = document.getElementById('bank-email').value.trim().toLowerCase();
  const location = {
    latitude: document.getElementById('bank-latitude').value,
    longitude: document.getElementById('bank-longitude').value,
    associated_hospital_id:
      document.getElementById('bank-associated-hospital-id').value,
    inside_hospital_premises:
      document.getElementById('bank-inside-hospital-premises').checked,
  };

  let valid = true;
  if (!name)       { showFieldError('bank-name',        'Name is required.');         valid = false; }
  if (!address)    { showFieldError('bank-address',     'Address is required.');       valid = false; }
  if (!city)       { showFieldError('bank-city',        'City is required.');          valid = false; }
  if (!contact)    { showFieldError('bank-contact',     'Contact required.');          valid = false; }
  if (!email)      { showFieldError('bank-email',       'Email is required.');         valid = false; }
  else if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) {
    showFieldError('bank-email', 'Enter a valid email.');
    valid = false;
  }

  // ── EDITING: just update the bank record ──
  if (_editingBankId) {
    if (!valid) return;
    const btn     = document.getElementById('save-bank-btn');
    const restore = setButtonLoading(btn, 'Saving…');
    const bank = _adminBanks.find(b => b.bank_id === _editingBankId);
    if (!bank) {
      restore();
      showToast('Blood bank not found. Refresh the list and try again.', 'error');
      return;
    }
    const result  = await apiUpdateBloodStock(bank.id, {
      name, address, city, contact, email, ...location,
    });
    restore();
    if (!result.ok) { showToast(result.data?.message || 'Failed to save.', 'error'); return; }
    closeBankModal();
    showToast('Blood bank updated.', 'success');
    loadBanksTab();
    return;
  }

  if (!valid) return;

  const btn     = document.getElementById('save-bank-btn');
  const restore = setButtonLoading(btn, 'Saving…');

  const result = await apiAddBloodBank({
    name, email, address, city, contact, ...location,
  });
  restore();

  if (!result.ok) { showToast(result.data?.message || 'Failed to create blood bank.', 'error'); return; }

  closeBankModal();
  loadBanksTab();
  showToast('Blood bank record added.', 'success');
}

// ── Helper ─────────────────────────────────────────────────
function setText(id, val) {
  const el = document.getElementById(id);
  if (el) el.textContent = val;
}

// ── Init ───────────────────────────────────────────────────
document.addEventListener('DOMContentLoaded', async () => {
  const adminDate = document.getElementById('admin-date');
  if (!adminDate) return;

  if (!(await requireAuth('admin'))) return;

  initAdminNav();

  // Show current date
  adminDate.textContent = new Date().toLocaleDateString('en-IN', { weekday:'long', year:'numeric', month:'long', day:'numeric' });

  // Load overview by default
  loadOverviewData();
});
