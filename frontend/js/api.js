/* ============================================================
   Blood Bridge – api.js
   Central API configuration and reusable fetch utilities.
   ============================================================ */

// ---------------------------------------------------------------------------
// Configuration
// ---------------------------------------------------------------------------
const API_BASE_URL = '/api';

// Remove sessions saved by older builds, which persisted across browser restarts.
localStorage.removeItem('bb_token');
localStorage.removeItem('bb_user');

// ---------------------------------------------------------------------------
// Low-level fetch wrapper
// ---------------------------------------------------------------------------

/**
 * Make an authenticated API request.
 * @param {string} endpoint  - e.g. '/donors', '/blood-requests'
 * @param {object} [options] - standard fetch options (method, body, …)
 * @returns {Promise<{ok: boolean, status: number, data: any}>}
 */
async function apiFetch(endpoint, options = {}) {
  const token = endpoint === '/auth/login'
    ? null
    : sessionStorage.getItem('bb_token');

  const isFormData = options.body instanceof FormData;
  const headers = {
    ...(!isFormData ? { 'Content-Type': 'application/json' } : {}),
    ...(token ? { Authorization: `Bearer ${token}` } : {}),
    ...(options.headers || {}),
  };

  try {
    const res = await fetch(`${API_BASE_URL}${endpoint}`, {
      ...options,
      headers,
    });

    let data = null;
    const contentType = res.headers.get('content-type') || '';
    if (contentType.includes('application/json')) {
      data = await res.json();
    } else {
      data = { message: await res.text() };
    }

    if (res.status === 401 && token) {
      clearSession();
      redirectHome();
    }

    return { ok: res.ok, status: res.status, data };
  } catch (err) {
    console.error('API request failed:', err);
    return { ok: false, status: 0, data: { message: 'Network error. Please try again.' } };
  }
}

// Shorthand helpers
const apiGet  = (ep)       => apiFetch(ep, { method: 'GET' });
const apiPost = (ep, body) => apiFetch(ep, { method: 'POST',  body: JSON.stringify(body) });
const apiPut  = (ep, body) => apiFetch(ep, { method: 'PUT',   body: JSON.stringify(body) });
const apiPatch= (ep, body) => apiFetch(ep, { method: 'PATCH', body: JSON.stringify(body) });
const apiDel  = (ep)       => apiFetch(ep, { method: 'DELETE' });

// ---------------------------------------------------------------------------
// Session helpers
// ---------------------------------------------------------------------------

function saveSession(token, user) {
  sessionStorage.setItem('bb_token', token);
  sessionStorage.setItem('bb_user', JSON.stringify(user));
}

function clearSession() {
  sessionStorage.removeItem('bb_token');
  sessionStorage.removeItem('bb_user');
}

function getCurrentUser() {
  try {
    return JSON.parse(sessionStorage.getItem('bb_user'));
  } catch {
    return null;
  }
}

function isLoggedIn() {
  return !!sessionStorage.getItem('bb_token');
}

function redirectHome() {
  const currentPage = window.location.pathname.split('/').pop();
  if (currentPage !== '' && currentPage !== 'index.html') {
    window.location.replace('index.html');
  }
}

let _sessionValidationPromise = null;

async function validateSession() {
  const token = sessionStorage.getItem('bb_token');
  if (!token) {
    clearSession();
    return false;
  }

  if (!_sessionValidationPromise) {
    _sessionValidationPromise = (async () => {
      const result = await apiGet('/auth/me');
      if (!result.ok || sessionStorage.getItem('bb_token') !== token) {
        clearSession();
        redirectHome();
        return false;
      }

      const currentUser = getCurrentUser();
      const user = result.data.user;
      const activeRole = currentUser?.role || user.role || (Array.isArray(user.roles) ? user.roles[0] : user.roles);
      if (activeRole) {
        user.role = activeRole;
        user.roles = Array.isArray(user.roles) && user.roles.length
          ? [...new Set(user.roles.concat(activeRole))]
          : [activeRole];
      }
      saveSession(token, user);
      return true;
    })().finally(() => {
      _sessionValidationPromise = null;
    });
  }

  return _sessionValidationPromise;
}

// ---------------------------------------------------------------------------
// Domain-level API functions
// ---------------------------------------------------------------------------

/* Auth */
async function apiLogin(email, password) {
  return apiPost('/auth/login', { email, password });
}

async function apiRegister(payload) {
  return apiPost('/auth/register', payload);
}

async function apiLogout() {
  clearSession();
  return { ok: true };
}

/* Donor */
async function apiGetDonorProfile() {
  return apiGet('/donors/me');
}

async function apiUpdateDonorAvailability(available) {
  return apiPatch('/donors/me/availability', { available });
}

async function apiRegisterDonor(payload) {
  if (payload instanceof FormData) {
    return apiFetch('/donors/register', { method: 'POST', body: payload });
  }
  return apiPost('/donors/register', payload);
}

async function apiGetMyDonorApplication() {
  return apiGet('/donors/application');
}

async function apiResubmitDonorApplication(payload) {
  return apiFetch('/donors/application', { method: 'PATCH', body: payload });
}

async function apiGetIncomingRequests() {
  return apiGet('/donors/incoming-requests');
}

async function apiAcceptRequest(requestId) {
  return apiPost(`/blood-requests/${requestId}/accept`, {});
}

async function apiRespondToRequest(requestId, status) {
  return apiPost(`/blood-requests/${requestId}/respond`, { status });
}

async function apiCompleteRequest(requestId, donorId) {
  return apiPatch(`/blood-requests/${requestId}/complete`, { donor_id: donorId });
}

/* Requester */
async function apiGetMyRequests(role) {
  const query = role ? `?role=${encodeURIComponent(role)}` : '';
  return apiGet(`/blood-requests/mine${query}`);
}

async function apiSubmitBloodRequest(payload) {
  return apiPost('/blood-requests', payload);
}

async function apiCancelRequest(requestId) {
  return apiPatch(`/blood-requests/${requestId}/cancel`, {});
}

async function apiRaiseRequestAgain(requestId, donorId, idempotencyKey) {
  return apiFetch(`/blood-requests/${requestId}/raise-again`, {
    method: 'POST',
    headers: { 'Idempotency-Key': idempotencyKey },
    body: JSON.stringify({ donor_id: donorId }),
  });
}

/* Blood Banks */
async function apiSearchBloodBanks(bloodGroup, city) {
  const params = new URLSearchParams();
  if (bloodGroup) params.set('blood_group', bloodGroup);
  if (city) params.set('city', city);
  return apiGet(`/blood-banks?${params.toString()}`);
}

async function apiGetBloodBanks() {
  return apiGet('/blood-banks');
}

async function apiUpdateBloodStock(bankId, payload) {
  return apiPatch(`/blood-banks/${bankId}`, payload);
}

async function apiAddBloodBank(payload) {
  return apiPost('/blood-banks', payload);
}

/* Admin */
async function apiGetAdminStats() {
  return apiGet('/admin/stats');
}

async function apiGetAllDonors() {
  return apiGet('/admin/donors');
}

async function apiGetAllRequesters() {
  return apiGet('/admin/requesters');
}

async function apiGetAllRequests() {
  return apiGet('/admin/blood-requests');
}

/* Medical Officer */
async function apiGetMedicalOfficerStats() {
  return apiGet('/medical-officer/stats');
}

async function apiGetMedicalOfficerApplications(status = '') {
  const query = status ? `?status=${encodeURIComponent(status)}` : '';
  return apiGet(`/medical-officer/applications${query}`);
}

async function apiGetMedicalOfficerApplication(id) {
  return apiGet(`/medical-officer/applications/${id}`);
}

async function apiUpdateMedicalOfficerApplication(id, status, remarks) {
  return apiPatch(`/medical-officer/applications/${id}/status`, { status, remarks });
}

async function apiGetMedicalOfficerDocument(id, documentType) {
  const token = sessionStorage.getItem('bb_token');
  try {
    const response = await fetch(
      `${API_BASE_URL}/medical-officer/applications/${id}/documents/${encodeURIComponent(documentType)}`,
      { headers: token ? { Authorization: `Bearer ${token}` } : {} }
    );
    if (!response.ok) {
      const data = await response.json().catch(() => ({}));
      return { ok: false, status: response.status, data };
    }
    return { ok: true, blob: await response.blob() };
  } catch (error) {
    console.error('Document request failed:', error);
    return { ok: false, status: 0, data: { message: 'Network error. Please try again.' } };
  }
}

/**
 * Register a new blood_bank user account then create the blood bank record.
 * Returns { ok, user, bank, error } — caller shows credentials on success.
 */
async function apiRegisterBloodBank({ name, email, password, address, city, contact }) {
  const result = await apiPost('/blood-banks', {
    name, email, password, address, city, contact,
  });
  if (!result.ok) {
    return { ok: false, error: result.data?.message || 'Failed to register blood bank.' };
  }
  return { ok: true, user: { email, password }, bank: result.data };
}
