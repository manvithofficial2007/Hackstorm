/* ============================================================
   Blood Bridge – auth.js
   Authentication helpers: login, register, logout, guards.
   ============================================================ */

// ---------------------------------------------------------------------------
// Toast & UI utilities (shared across all pages)
// ---------------------------------------------------------------------------

/** HTML-escape a string to prevent XSS in template literals */
function escHtml(str) {
  return String(str ?? '').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;');
}

/** Show a toast notification. type: 'success' | 'error' | 'warning' */
function showToast(message, type = 'success', duration = 3500) {
  let container = document.getElementById('toast-container');
  if (!container) {
    container = document.createElement('div');
    container.id = 'toast-container';
    document.body.appendChild(container);
  }

  const toast = document.createElement('div');
  toast.className = `toast ${type}`;
  const icons = { success: 'circle-check', error: 'circle-x', warning: 'triangle-alert' };
  toast.innerHTML = `<i data-lucide="${icons[type] || 'circle'}" aria-hidden="true"></i><span>${message}</span>`;
  refreshLucideIcons();
  container.appendChild(toast);

  setTimeout(() => {
    toast.style.opacity = '0';
    toast.style.transition = 'opacity .3s ease';
    setTimeout(() => toast.remove(), 300);
  }, duration);
}

/** Set a button into loading state. Returns a restore function. */
function setButtonLoading(btn, label = 'Loading…') {
  const original = btn.innerHTML;
  btn.disabled = true;
  btn.innerHTML = `<span class="spinner"></span> ${label}`;
  return () => {
    btn.disabled = false;
    btn.innerHTML = original;
  };
}

/** Show an inline alert inside a container element. */
function showAlert(containerId, message, type = 'danger') {
  const el = document.getElementById(containerId);
  if (!el) return;
  el.className = `alert alert-${type}`;
  el.textContent = message;
  el.style.display = 'flex';
  el.setAttribute('role', 'alert');
}

function hideAlert(containerId) {
  const el = document.getElementById(containerId);
  if (el) el.style.display = 'none';
}

// ---------------------------------------------------------------------------
// Field validation helpers
// ---------------------------------------------------------------------------

function showFieldError(fieldId, message) {
  const field = document.getElementById(fieldId);
  const errorEl = document.getElementById(`${fieldId}-error`);
  if (field) field.classList.add('error');
  if (errorEl) { errorEl.textContent = message; errorEl.classList.add('show'); }
}

function clearFieldError(fieldId) {
  const field = document.getElementById(fieldId);
  const errorEl = document.getElementById(`${fieldId}-error`);
  if (field) field.classList.remove('error');
  if (errorEl) errorEl.classList.remove('show');
}

function clearAllErrors(form) {
  form.querySelectorAll('.form-control.error').forEach(el => el.classList.remove('error'));
  form.querySelectorAll('.field-error.show').forEach(el => el.classList.remove('show'));
}

/** Validate a single required field. Returns true if valid. */
function validateRequired(fieldId, message = 'This field is required.') {
  const field = document.getElementById(fieldId);
  if (!field) return true;
  if (!field.value.trim()) {
    showFieldError(fieldId, message);
    return false;
  }
  clearFieldError(fieldId);
  return true;
}

function validateEmail(fieldId) {
  const field = document.getElementById(fieldId);
  if (!field || !field.value.trim()) return validateRequired(fieldId, 'Email is required.');
  const re = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;
  if (!re.test(field.value.trim())) {
    showFieldError(fieldId, 'Enter a valid email address.');
    return false;
  }
  clearFieldError(fieldId);
  return true;
}

function validatePhone(fieldId) {
  const field = document.getElementById(fieldId);
  if (!field || !field.value.trim()) return validateRequired(fieldId, 'Phone number is required.');
  if (!/^\d{10}$/.test(field.value.trim())) {
    showFieldError(fieldId, 'Enter a valid 10-digit phone number.');
    return false;
  }
  clearFieldError(fieldId);
  return true;
}

function validateMinLength(fieldId, min, label = 'Password') {
  const field = document.getElementById(fieldId);
  if (!field || !field.value) return validateRequired(fieldId);
  if (field.value.length < min) {
    showFieldError(fieldId, `${label} must be at least ${min} characters.`);
    return false;
  }
  clearFieldError(fieldId);
  return true;
}

// ---------------------------------------------------------------------------
// Password visibility toggle
// ---------------------------------------------------------------------------

function initPasswordToggle(inputId, toggleId) {
  const input  = document.getElementById(inputId);
  const toggle = document.getElementById(toggleId);
  if (!input || !toggle) return;

  toggle.addEventListener('click', () => {
    const show = input.type === 'password';
    input.type = show ? 'text' : 'password';
    toggle.innerHTML = `<i data-lucide="${show ? 'eye-off' : 'eye'}" aria-hidden="true"></i>`;
    refreshLucideIcons();
  });
}

function refreshLucideIcons() {
  if (!window.lucide || typeof window.lucide.createIcons !== 'function') return;
  try {
    window.lucide.createIcons({
      attrs: {
        'aria-hidden': 'true',
      },
    });
  } catch (error) {
    console.warn('Lucide icons could not be initialized.', error);
  }
}

document.addEventListener('DOMContentLoaded', refreshLucideIcons);

if (window.MutationObserver) {
  let lucideRefreshQueued = false;
  const lucideObserver = new MutationObserver(() => {
    if (lucideRefreshQueued) return;
    if (!document.querySelector('i[data-lucide]')) return;
    lucideRefreshQueued = true;
    window.setTimeout(() => {
      lucideRefreshQueued = false;
      refreshLucideIcons();
    }, 50);
  });
  lucideObserver.observe(document.documentElement, {
    childList: true,
    subtree: true,
  });
}

// ---------------------------------------------------------------------------
// Navbar user state
// ---------------------------------------------------------------------------

/** Update the navbar to reflect logged-in / logged-out state. */
async function updateNavbarAuth() {
  if (isLoggedIn() && !(await validateSession())) {
    showLoggedOutNavbar();
    return;
  }

  const user = getCurrentUser();
  const loginLinks = document.querySelectorAll('.nav-login');
  const signupLinks = document.querySelectorAll('.nav-signup');
  const userMenus = document.querySelectorAll('.nav-user-menu');
  const userNameElements = document.querySelectorAll('.nav-user-name');

  if (!user) {
    showLoggedOutNavbar();
    return;
  }

  const currentRole = user.role || (Array.isArray(user.roles) ? user.roles[0] : user.roles);
  loginLinks.forEach(link => { link.style.display = 'none'; });
  signupLinks.forEach(link => { link.style.display = 'none'; });
  userMenus.forEach(menu => { menu.style.display = 'flex'; });
  document.querySelectorAll('[data-auth-hide]').forEach(link => { link.style.display = 'none'; });
  document.querySelectorAll('[data-role-hide]').forEach(element => {
    element.style.display = element.dataset.roleHide === currentRole ? 'none' : '';
  });
  userNameElements.forEach(element => {
    element.textContent = (user.name || '').split(' ')[0];
  });

  const dashboardLink = getDashboardUrl(currentRole);
  document.querySelectorAll('.nav-dashboard-link').forEach(link => {
    link.href = dashboardLink;
  });
  const activeRole = currentRole || (Array.isArray(user.roles) ? user.roles[0] : user.role);
  const roles = Array.isArray(user.roles) && user.roles.length ? user.roles : [currentRole];
  document.querySelectorAll('[data-role-link]').forEach(link => {
    const isCurrentRoleLink = link.dataset.roleLink === activeRole;
    link.style.display = isCurrentRoleLink ? '' : 'none';
  });
  document.querySelectorAll('[data-role-action]').forEach(link => {
    const targetRole = link.dataset.roleAction;
    const canRegisterOppositeRole =
      ['requester', 'donor'].includes(activeRole) &&
      targetRole !== activeRole &&
      !roles.includes(targetRole);
    link.style.display = canRegisterOppositeRole ? '' : 'none';
  });
}

function showLoggedOutNavbar() {
  document.querySelectorAll('.nav-login').forEach(link => { link.style.display = ''; });
  document.querySelectorAll('.nav-signup').forEach(link => { link.style.display = ''; });
  document.querySelectorAll('.nav-user-menu').forEach(menu => { menu.style.display = 'none'; });
  document.querySelectorAll('[data-auth-hide]').forEach(link => { link.style.display = ''; });
  document.querySelectorAll('[data-role-hide]').forEach(element => { element.style.display = ''; });
}

function getDashboardUrl(role) {
  const dashboards = {
    requester: 'requester-dashboard.html',
    donor: 'donor-dashboard.html',
    admin: 'admin-dashboard.html',
    medical_officer: 'medical-officer-dashboard.html',
    blood_bank: 'blood-bank-dashboard.html',
  };
  return dashboards[role] || 'index.html';
}

function handleHomeRequestBloodClick(event) {
  event.preventDefault();
  const loginUrl = 'login.html?role=requester&next=blood-request.html';
  const user = getCurrentUser();

  if (!isLoggedIn()) {
    window.location.href = loginUrl;
    return;
  }

  if (user?.role === 'requester') {
    window.location.href = 'blood-request.html';
    return;
  }

  clearSession();
  window.location.href = loginUrl;
}

// ---------------------------------------------------------------------------
// Route guards
// ---------------------------------------------------------------------------

/** Redirect home unless the current backend session is valid for this role. */
async function requireAuth(expectedRole = null) {
  if (!isLoggedIn()) {
    clearSession();
    redirectHome();
    return false;
  }

  if (!(await validateSession())) return false;
  const user = getCurrentUser();
  if (expectedRole && !(user?.roles || [user?.role]).includes(expectedRole)) {
    clearSession();
    redirectHome();
    return false;
  }

  return true;
}

/** Redirect dashboard if already logged in. */
async function redirectIfLoggedIn(role) {
  if (!isLoggedIn() || !(await validateSession())) return;
  const user = getCurrentUser();
  window.location.href = getDashboardUrl(user?.role);
}

// ---------------------------------------------------------------------------
// Login form handler
// ---------------------------------------------------------------------------

async function handleLoginSubmit(e) {
  e.preventDefault();
  const form = e.target;
  clearAllErrors(form);
  hideAlert('login-alert');

  const emailValid = validateEmail('login-email');
  const passValid  = validateMinLength('login-password', 4, 'Password');
  if (!emailValid || !passValid) return;

  const btn           = form.querySelector('[type="submit"]');
  const restore       = setButtonLoading(btn, 'Signing in…');
  const email         = document.getElementById('login-email').value.trim();
  const password      = document.getElementById('login-password').value;
  const selectedRole  = document.getElementById('login-role')?.value || null;

  const result = await apiLogin(email, password);
  restore();

  if (!result.ok) {
    showAlert('login-alert', result.data?.message || 'Login failed. Please try again.');
    return;
  }

  const user = result.data.user;
  const roles = user.roles || [user.role];
  if (selectedRole && !roles.includes(selectedRole)) {
    showAlert('login-alert', `This account is not registered as ${selectedRole}. Select an available role and try again.`);
    return;
  }

  const activeRole = selectedRole || user.role;
  const sessionUser = {
    ...user,
    role: activeRole,
    roles: Array.isArray(user.roles) && user.roles.length ? [...new Set(user.roles.concat(activeRole))] : [activeRole],
  };

  saveSession(result.data.token, sessionUser);
  showToast('Welcome back, ' + sessionUser.name.split(' ')[0] + '!', 'success');

  const role = sessionUser.role;
  setTimeout(() => {
    const nextPage = new URLSearchParams(window.location.search).get('next');
    if (role === 'requester' && nextPage === 'blood-request.html') {
      window.location.href = nextPage;
      return;
    }
    if (role === 'donor')           window.location.href = 'donor-dashboard.html';
    else if (role === 'admin')      window.location.href = 'admin-dashboard.html';
    else if (role === 'medical_officer') window.location.href = 'medical-officer-dashboard.html';
    else if (role === 'blood_bank') window.location.href = 'blood-bank-dashboard.html';
    else                            window.location.href = 'requester-dashboard.html';
  }, 500);
}

// ---------------------------------------------------------------------------
// Register form handler
// ---------------------------------------------------------------------------

async function handleRegisterSubmit(e) {
  e.preventDefault();
  const form = e.target;
  clearAllErrors(form);
  hideAlert('register-alert');

  const checks = [
    validateRequired('reg-name',  'Full name is required.'),
    validateEmail('reg-email'),
    validatePhone('reg-phone'),
    validateMinLength('reg-password', 8),
  ];

  const password = document.getElementById('reg-password')?.value;
  const confirm  = document.getElementById('reg-confirm')?.value;
  if (password && confirm && password !== confirm) {
    showFieldError('reg-confirm', 'Passwords do not match.');
    checks.push(false);
  } else {
    clearFieldError('reg-confirm');
  }

  if (checks.some(v => !v)) return;

  const btn     = form.querySelector('[type="submit"]');
  const restore = setButtonLoading(btn, 'Creating account…');

  const payload = {
    name:     document.getElementById('reg-name').value.trim(),
    email:    document.getElementById('reg-email').value.trim(),
    phone:    document.getElementById('reg-phone').value.trim(),
    password: document.getElementById('reg-password').value,
  };

  const result = await apiRegister(payload);
  restore();

  if (!result.ok) {
    showAlert('register-alert', result.data?.message || 'Registration failed. Please try again.');
    return;
  }

  showToast('Account created! Please log in.', 'success');
  setTimeout(() => { window.location.href = 'login.html'; }, 1000);
}

// ---------------------------------------------------------------------------
// Logout
// ---------------------------------------------------------------------------

function logout(redirectTo = 'index.html') {
  clearSession();
  showToast('You have been logged out.', 'success');
  setTimeout(() => { window.location.href = redirectTo; }, 400);
}

// ---------------------------------------------------------------------------
// Hamburger menu
// ---------------------------------------------------------------------------

function initHamburger() {
  const btn     = document.getElementById('hamburger');
  const overlay = document.getElementById('nav-overlay');
  if (!btn || !overlay) return;
  const setOpen = isOpen => {
    overlay.classList.toggle('open', isOpen);
    btn.setAttribute('aria-expanded', String(isOpen));
    btn.setAttribute('aria-label', isOpen ? 'Close menu' : 'Open menu');
  };
  btn.setAttribute('aria-expanded', 'false');
  btn.addEventListener('click', () => setOpen(!overlay.classList.contains('open')));
  overlay.querySelectorAll('a, button').forEach(link => {
    link.addEventListener('click', () => setOpen(false));
  });
  overlay.addEventListener('click', event => {
    if (event.target === overlay) setOpen(false);
  });
  document.addEventListener('keydown', event => {
    if (event.key === 'Escape' && overlay.classList.contains('open')) {
      setOpen(false);
      btn.focus();
    }
  });
}

function initSidebarToggle() {
  document.querySelectorAll('.sidebar').forEach((sidebar, index) => {
    const nav = sidebar.querySelector('.sidebar-nav');
    if (!nav || sidebar.querySelector('.sidebar-toggle')) return;

    if (!nav.id) nav.id = `sidebar-nav-${index + 1}`;
    sidebar.classList.add('sidebar-collapsible');

    const toggle = document.createElement('button');
    toggle.type = 'button';
    toggle.className = 'sidebar-toggle';
    toggle.setAttribute('aria-controls', nav.id);
    toggle.setAttribute('aria-expanded', 'false');
    toggle.innerHTML = '<i data-lucide="menu"></i><span>Dashboard menu</span><i class="sidebar-toggle-chevron" data-lucide="chevron-down"></i>';

    const setOpen = isOpen => {
      sidebar.classList.toggle('is-open', isOpen);
      toggle.setAttribute('aria-expanded', String(isOpen));
      toggle.querySelector('span').textContent = isOpen ? 'Close menu' : 'Dashboard menu';
    };

    toggle.addEventListener('click', () => {
      setOpen(!sidebar.classList.contains('is-open'));
    });
    nav.addEventListener('click', event => {
      if (event.target.closest('a')) setOpen(false);
    });
    document.addEventListener('keydown', event => {
      if (event.key === 'Escape' && sidebar.classList.contains('is-open')) {
        setOpen(false);
        toggle.focus();
      }
    });
    sidebar.insertBefore(toggle, nav);
  });
  refreshLucideIcons();
}

// ---------------------------------------------------------------------------
// Bootstrap on DOM ready
// ---------------------------------------------------------------------------

document.addEventListener('DOMContentLoaded', () => {
  refreshLucideIcons();
  updateNavbarAuth();
  initHamburger();
  initSidebarToggle();
  initPasswordToggle('login-password', 'toggle-login-pwd');
  initPasswordToggle('reg-password', 'toggle-reg-pwd');
  initPasswordToggle('reg-confirm', 'toggle-reg-confirm');

  const loginRole = document.getElementById('login-role');
  const requestedRole = new URLSearchParams(window.location.search).get('role');
  if (loginRole && ['requester', 'donor'].includes(requestedRole)) {
    loginRole.value = requestedRole;
  }

  const loginForm = document.getElementById('login-form');
  if (loginForm) loginForm.addEventListener('submit', handleLoginSubmit);
  // register-form submit is handled inline in register.html (role-aware)
});
