/* ============================================================
   Blood Bridge – bloodbank.js
   Blood Bank Portal dashboard: overview, stock update by
   blood group, full inventory table.
   ============================================================ */

// ── Constants ─────────────────────────────────────────────
const BLOOD_GROUPS = ['A+', 'A-', 'B+', 'B-', 'O+', 'O-', 'AB+', 'AB-'];

// ── State ──────────────────────────────────────────────────
let _allBanks    = [];   // full list from API

// ── Helpers ────────────────────────────────────────────────
function escH(str) {
  return String(str ?? '').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;');
}

function unitClass(n) {
  if (n === 0)  return 'none';
  if (n <= 2)   return 'low';
  return 'ok';
}

function unitStatusLabel(n) {
  if (n === 0)  return 'No Stock';
  if (n <= 2)   return 'Low Stock';
  return 'Available';
}

// ── Tab navigation ─────────────────────────────────────────
function bbSwitchTab(tabId) {
  document.querySelectorAll('.tab-panel').forEach(p => p.classList.remove('active'));
  document.querySelectorAll('.sidebar-link[data-tab]').forEach(l => l.classList.remove('active'));

  const panel = document.getElementById(`tab-${tabId}`);
  const link  = document.querySelector(`.sidebar-link[data-tab="${tabId}"]`);
  if (panel) panel.classList.add('active');
  if (link)  link.classList.add('active');

  if (tabId === 'overview') loadOverview();
  if (tabId === 'stock')    loadOwnBankStock();
}

function initBBNav() {
  document.querySelectorAll('.sidebar-link[data-tab]').forEach(link => {
    link.addEventListener('click', e => {
      e.preventDefault();
      bbSwitchTab(link.dataset.tab);
    });
  });
}

// ── Load all banks (shared) ────────────────────────────────
async function fetchAllBanks() {
  const result = await apiGetBloodBanks();
  if (result.ok) _allBanks = result.data;
  return result;
}

function getOwnBankStocks() {
  const userEmail = getCurrentUser()?.email?.toLowerCase();
  return _allBanks.filter(bank => bank.email?.toLowerCase() === userEmail);
}

// ── OVERVIEW TAB ───────────────────────────────────────────
async function loadOverview() {
  const loading = document.getElementById('ov-loading');
  const grid    = document.getElementById('ov-bg-grid');
  if (loading) loading.style.display = '';
  if (grid)    grid.style.display    = 'none';

  const result = await fetchAllBanks();
  if (!result.ok) {
    if (loading) loading.style.display = 'none';
    showToast(result.data?.message || 'Failed to load your blood bank stock.', 'error');
    return;
  }
  const ownStocks = getOwnBankStocks();

  // Aggregate units per blood group
  const bgTotals = {};
  BLOOD_GROUPS.forEach(bg => { bgTotals[bg] = 0; });
  ownStocks.forEach(b => {
    if (bgTotals[b.blood_group] !== undefined) bgTotals[b.blood_group] += b.units;
  });

  if (grid) {
    grid.innerHTML = BLOOD_GROUPS.map(bg => {
      const units = bgTotals[bg];
      const cls   = unitClass(units);
      const lbl   = unitStatusLabel(units);
      const count = ownStocks.filter(b => b.blood_group === bg).length;
      return `
        <div class="bg-card">
          <div class="bg-card-header">
            <span class="bg-card-name">${count ? 'Your stock' : 'Not registered'}</span>
            <span class="blood-badge blood-badge-sm">${escH(bg)}</span>
          </div>
          <div class="bg-units ${cls}">${units}</div>
          <div>
            <span class="bg-status ${cls}">${lbl}</span>
          </div>
        </div>`;
    }).join('');
    grid.style.display = '';
  }

  if (loading) loading.style.display = 'none';
}

// ── STOCK UPDATE TAB ───────────────────────────────────────
async function loadOwnBankStock() {
  const form = document.getElementById('stock-form-area');
  const placeholder = document.getElementById('stock-placeholder');
  const placeholderTitle = document.getElementById('stock-placeholder-title');
  const placeholderMessage = document.getElementById('stock-placeholder-message');
  if (form) form.style.display = 'none';
  if (placeholder) placeholder.style.display = '';
  if (placeholderTitle) placeholderTitle.textContent = 'Loading your blood bank stock…';
  if (placeholderMessage) placeholderMessage.textContent = 'Your registered stock will appear here.';

  const result = await fetchAllBanks();
  if (!result.ok) {
    if (placeholderTitle) placeholderTitle.textContent = 'Unable to load stock';
    if (placeholderMessage) {
      placeholderMessage.textContent = result.data?.message || 'Please refresh and try again.';
    }
    showToast(result.data?.message || 'Failed to load your blood bank stock.', 'error');
    return;
  }

  const ownStocks = getOwnBankStocks();
  if (ownStocks.length === 0) {
    if (placeholderTitle) placeholderTitle.textContent = 'No stock is linked to this account';
    if (placeholderMessage) {
      placeholderMessage.textContent = 'Contact an administrator to link your blood bank account.';
    }
    showToast('No blood bank stock is linked to this account.', 'error');
    return;
  }

  const bank = ownStocks[0];

  if (form) form.style.display = '';
  if (placeholder) placeholder.style.display = 'none';

  setText('stock-bank-title', bank.name);
  setText('stock-bank-city',  bank.city + (bank.address ? ` · ${bank.address}` : ''));

  const grid = document.getElementById('stock-fields-grid');
  if (!grid) return;

  grid.innerHTML = BLOOD_GROUPS.map(bg => {
    const match  = ownStocks.find(stock =>
      stock.bank_id === bank.bank_id && stock.blood_group === bg
    );
    const units  = match ? match.units : '';
    const bankId = match ? match.id : '';
    const cls    = match ? unitClass(match.units) : '';
    return `
      <div class="form-group" style="margin-bottom:0;">
        <label style="display:flex; align-items:center; gap:8px;">
          <span class="blood-badge blood-badge-sm">${escH(bg)}</span>
          ${escH(bg)} Units
          ${match ? `<span class="bg-status ${cls}" style="font-size:11px; padding:1px 8px;">${unitStatusLabel(match.units)}</span>` : '<span style="font-size:11px; color:var(--color-text-light);">Not registered</span>'}
        </label>
        <input
          class="form-control"
          type="number"
          min="0"
          id="stock-field-${escH(bg).replace('+','plus').replace('-','minus')}"
          data-bank-id="${bankId}"
          data-blood-group="${escH(bg)}"
          value="${units}"
          placeholder="${match ? '0' : 'N/A — bank not registered for this group'}"
          ${match ? '' : 'disabled style="background:var(--color-surface); color:var(--color-text-light);"'}
        />
      </div>`;
  }).join('');
}

async function saveAllStock() {
  const btn     = document.getElementById('save-all-stock-btn');
  const restore = setButtonLoading(btn, 'Saving…');

  const inputs = document.querySelectorAll('#stock-fields-grid input[data-bank-id]');
  const tasks  = [];

  inputs.forEach(inp => {
    const bankId = parseInt(inp.dataset.bankId, 10);
    const val    = inp.value.trim();
    if (!bankId || val === '') return;
    tasks.push(apiUpdateBloodStock(bankId, { units: parseInt(val, 10) }));
  });

  if (tasks.length === 0) {
    restore();
    showToast('No changes to save.', 'warning');
    return;
  }

  const results = await Promise.all(tasks);
  restore();

  const failed = results.filter(r => !r.ok).length;
  if (failed > 0) {
    showToast(`${failed} update(s) failed. Please try again.`, 'error');
  } else {
    showToast(`Stock updated for ${tasks.length} blood group(s)!`, 'success');
  }

  // Refresh data
  await loadOwnBankStock();
}

// ── Helper ─────────────────────────────────────────────────
function setText(id, val) {
  const el = document.getElementById(id);
  if (el) el.textContent = val;
}

// ── Init ───────────────────────────────────────────────────
document.addEventListener('DOMContentLoaded', async () => {
  if (!(await requireAuth('blood_bank'))) return;

  // Show date
  const dateEl = document.getElementById('bb-date');
  if (dateEl) dateEl.textContent = new Date().toLocaleDateString('en-IN', {
    weekday: 'long', year: 'numeric', month: 'long', day: 'numeric'
  });

  // Show bank name in nav
  const user = getCurrentUser();
  if (user) {
    const nameEl = document.getElementById('nav-bank-name');
    if (nameEl) nameEl.textContent = user.name || 'Blood Bank Portal';
  }

  initBBNav();
  initHamburger();
  loadOverview();
});
