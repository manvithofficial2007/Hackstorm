/* ============================================================
   Blood Bridge – api.js
   Central API configuration and reusable fetch utilities.
   ============================================================ */

// ---------------------------------------------------------------------------
// Configuration
// ---------------------------------------------------------------------------
const API_BASE_URL = 'http://127.0.0.1:5000/api'; // Update when deploying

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
  const token = localStorage.getItem('bb_token');

  const headers = {
    'Content-Type': 'application/json',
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
      // Only redirect for an expired authenticated session, not a failed login attempt.
      const user = getCurrentUser();
      const loginPage = {
        admin: 'admin-login.html',
        blood_bank: 'blood-bank-login.html',
      }[user?.role] || 'login.html';
      clearSession();
      window.location.href = loginPage;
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
  localStorage.setItem('bb_token', token);
  localStorage.setItem('bb_user', JSON.stringify(user));
}

function clearSession() {
  localStorage.removeItem('bb_token');
  localStorage.removeItem('bb_user');
}

function getCurrentUser() {
  try {
    return JSON.parse(localStorage.getItem('bb_user'));
  } catch {
    return null;
  }
}

function isLoggedIn() {
  return !!localStorage.getItem('bb_token');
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
  return apiPost('/donors/register', payload);
}

async function apiGetIncomingRequests() {
  return apiGet('/donors/incoming-requests');
}

async function apiAcceptRequest(requestId) {
  return apiPost(`/blood-requests/${requestId}/accept`, {});
}

/* Requester */
async function apiGetMyRequests() {
  return apiGet('/blood-requests/mine');
}

async function apiSubmitBloodRequest(payload) {
  return apiPost('/blood-requests', payload);
}

async function apiCancelRequest(requestId) {
  return apiPatch(`/blood-requests/${requestId}/cancel`, {});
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

async function apiGetAllRequests() {
  return apiGet('/admin/blood-requests');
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
