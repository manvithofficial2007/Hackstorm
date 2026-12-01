function escHtml(value) {
  return String(value ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');
}

let _medicalOfficerApplicationId = null;
let _medicalOfficerAuthorized = false;
let _medicalOfficerDocumentUrl = null;
let _medicalOfficerDocumentPreviewRequest = 0;

function medicalReviewItem(label, value) {
  return `<div class="medical-review-item"><span class="medical-review-label">${escHtml(label)}</span>${escHtml(value || '—')}</div>`;
}

function formatMedicalDate(value) {
  if (!value) return '—';
  const parsed = new Date(value);
  return Number.isNaN(parsed.getTime()) ? value : parsed.toLocaleDateString();
}

function formatMedicalDateTime(value) {
  if (!value) return '—';
  const parsed = new Date(value);
  return Number.isNaN(parsed.getTime()) ? value : parsed.toLocaleString();
}

function setMedicalText(id, value) {
  const element = document.getElementById(id);
  if (element) element.textContent = value;
}

async function loadMedicalOfficerDashboard() {
  const stats = await apiGetMedicalOfficerStats();
  if (!stats.ok) {
    showToast(stats.data?.message || 'Could not load application totals.', 'error');
  } else {
    setMedicalText('medical-stat-total', stats.data.total_applications);
    setMedicalText('medical-stat-pending', stats.data.pending_applications);
    setMedicalText('medical-stat-accepted', stats.data.accepted_applications);
    setMedicalText('medical-stat-rejected', stats.data.rejected_applications);
    setMedicalText('medical-stat-defective', stats.data.defective_applications);
  }
  await loadMedicalApplications();
}

async function loadMedicalApplications() {
  const loading = document.getElementById('medical-applications-loading');
  const container = document.getElementById('medical-applications-container');
  loading.style.display = 'block';
  container.style.display = 'none';
  const filter = document.getElementById('medical-status-filter').value;
  const result = await apiGetMedicalOfficerApplications(filter);
  loading.style.display = 'none';
  container.style.display = 'block';
  if (!result.ok) {
    showToast(result.data?.message || 'Could not load donor applications.', 'error');
    return;
  }

  const applications = result.data;
  document.getElementById('medical-application-count').textContent =
    `${applications.length} application${applications.length === 1 ? '' : 's'}`;
  const tbody = document.getElementById('medical-applications-tbody');
  if (!applications.length) {
    tbody.innerHTML = '<tr><td colspan="7" style="text-align:center; padding:24px; color:var(--color-text-muted);">No donor applications found.</td></tr>';
    return;
  }
  tbody.innerHTML = applications.map(application => `
    <tr>
      <td><strong>${escHtml(application.name)}</strong></td>
      <td>${escHtml(application.email)}</td>
      <td>${escHtml(application.phone)}</td>
      <td><span class="blood-badge blood-badge-sm">${escHtml(application.blood_group)}</span></td>
      <td style="font-size:13px; color:var(--color-text-muted);">${escHtml(formatMedicalDate(application.submitted_at))}</td>
      <td><span class="medical-status ${escHtml(application.status)}">${escHtml(application.status)}</span></td>
      <td><button class="btn btn-ghost btn-sm" onclick="openMedicalApplication(${Number(application.id)})">View</button></td>
    </tr>
  `).join('');
}

async function openMedicalApplication(id) {
  _medicalOfficerApplicationId = id;
  const modal = document.getElementById('medical-application-modal');
  const loading = document.getElementById('medical-application-loading');
  const content = document.getElementById('medical-application-content');
  const actions = document.getElementById('medical-application-actions');
  loading.textContent = 'Loading application…';
  loading.style.display = 'block';
  content.style.display = 'none';
  actions.style.display = 'none';
  document.getElementById('medical-application-error').style.display = 'none';
  modal.classList.add('open');

  const result = await apiGetMedicalOfficerApplication(id);
  if (!result.ok) {
    loading.textContent = result.data?.message || 'Could not load this application.';
    return;
  }
  const application = result.data;
  const identityDocumentType = {
    aadhaar: 'Aadhaar',
    identity_card: 'Identity Card',
  }[application.identity_document_type] || '—';
  document.getElementById('medical-application-modal-title').textContent =
    `${application.name} · ${application.blood_group}`;
  document.getElementById('medical-personal-details').innerHTML = [
    medicalReviewItem('Email', application.email),
    medicalReviewItem('Phone', application.phone),
    medicalReviewItem('Age', application.age),
    medicalReviewItem('Date of birth', application.date_of_birth),
    medicalReviewItem('Gender', application.gender),
    medicalReviewItem('Address', application.address),
    medicalReviewItem('City', application.city),
    medicalReviewItem('Blood group', application.blood_group),
    medicalReviewItem('Identity document type', identityDocumentType),
    medicalReviewItem('Last donation', application.last_donation || 'First-time donor'),
    medicalReviewItem('Submitted', formatMedicalDate(application.submitted_at)),
    medicalReviewItem('Consent version', application.consent_version),
    medicalReviewItem('Consent date and time', formatMedicalDateTime(application.consent_at)),
    medicalReviewItem('Status', application.status),
    medicalReviewItem('Previous remarks', application.remarks),
  ].join('');
  const questionnaire = application.health_questionnaire || {};
  const healthLabels = {
    medical_conditions: 'Chronic medical conditions',
    heart_disease: 'Ever diagnosed with heart disease',
    diabetes: 'Diabetes',
    blood_pressure: 'High or low blood pressure',
    hepatitis_b_or_c: 'Ever diagnosed with Hepatitis B or C',
    major_surgery: 'Ever undergone major surgery',
    bleeding_disorder: 'Bleeding or blood-clotting disorder',
    details: 'Additional details',
  };
  document.getElementById('medical-health-details').innerHTML =
    Object.entries(healthLabels)
      .map(([key, label]) => medicalReviewItem(label, questionnaire[key] || '—'))
      .join('');
  const documents = [
    ['identity', 'Identity proof', application.has_identity_document],
    ['medical-certificate', 'Medical certificate', application.has_medical_certificate],
    ['donation-certificate', 'Previous donation certificate', application.has_donation_certificate],
  ];
  document.getElementById('medical-documents').innerHTML = documents.map(([type, label, exists]) =>
    exists
      ? `<button type="button" class="btn btn-outline btn-sm" onclick="previewMedicalDocument(${Number(id)}, '${type}')">Preview ${escHtml(label)}</button>`
      : `<span class="medical-review-item">${escHtml(label)} not provided</span>`
  ).join('');
  document.getElementById('medical-application-remarks').value = application.remarks || '';
  loading.style.display = 'none';
  content.style.display = 'grid';
  actions.style.display = application.status === 'pending' ? 'flex' : 'none';
}

function closeMedicalApplication() {
  document.getElementById('medical-application-modal').classList.remove('open');
  _medicalOfficerApplicationId = null;
}

async function previewMedicalDocument(id, type) {
  closeMedicalDocumentPreview();
  const requestId = ++_medicalOfficerDocumentPreviewRequest;
  const modal = document.getElementById('medical-document-preview-modal');
  const title =
    type === 'identity'
      ? 'Identity proof'
      : type === 'medical-certificate'
        ? 'Medical certificate'
        : 'Previous donation certificate';
  const content = document.getElementById('medical-document-preview');
  document.getElementById('medical-document-preview-title').textContent = title;
  content.textContent = 'Loading preview…';
  modal.classList.add('open');

  const result = await apiGetMedicalOfficerDocument(id, type);
  if (requestId !== _medicalOfficerDocumentPreviewRequest) return;
  if (!result.ok) {
    closeMedicalDocumentPreview();
    showToast(result.data?.message || 'Could not retrieve this document.', 'error');
    return;
  }
  if (!['application/pdf', 'image/jpeg', 'image/png'].includes(result.blob.type)) {
    closeMedicalDocumentPreview();
    showToast('This document type cannot be previewed.', 'error');
    return;
  }

  _medicalOfficerDocumentUrl = URL.createObjectURL(result.blob);

  if (result.blob.type === 'application/pdf') {
    const frame = document.createElement('iframe');
    frame.className = 'medical-document-frame';
    frame.src = _medicalOfficerDocumentUrl;
    frame.title = `${title} preview`;
    content.replaceChildren(frame);
  } else {
    const image = document.createElement('img');
    image.className = 'medical-document-image';
    image.src = _medicalOfficerDocumentUrl;
    image.alt = `${title} preview`;
    content.replaceChildren(image);
  }
}

function closeMedicalDocumentPreview() {
  _medicalOfficerDocumentPreviewRequest += 1;
  document.getElementById('medical-document-preview-modal').classList.remove('open');
  document.getElementById('medical-document-preview').replaceChildren();
  if (_medicalOfficerDocumentUrl) {
    URL.revokeObjectURL(_medicalOfficerDocumentUrl);
    _medicalOfficerDocumentUrl = null;
  }
}

async function reviewMedicalApplication(status) {
  if (!_medicalOfficerAuthorized || !_medicalOfficerApplicationId) return;
  const remarks = document.getElementById('medical-application-remarks').value.trim();
  const error = document.getElementById('medical-application-error');
  if (['rejected', 'defective'].includes(status) && !remarks) {
    error.textContent = 'Remarks are required for rejection or correction requests.';
    error.style.display = 'block';
    return;
  }
  error.style.display = 'none';
  const result = await apiUpdateMedicalOfficerApplication(
    _medicalOfficerApplicationId, status, remarks
  );
  if (!result.ok) {
    error.textContent = result.data?.message || 'Could not update this application.';
    error.style.display = 'block';
    return;
  }
  closeMedicalApplication();
  showToast('Donor application updated.', 'success');
  await loadMedicalOfficerDashboard();
}

document.addEventListener('DOMContentLoaded', async () => {
  if (!(await requireAuth('medical_officer'))) return;
  _medicalOfficerAuthorized = true;
  const user = getCurrentUser();
  document.getElementById('medical-officer-name').textContent =
    user?.name || 'Medical Officer';
  document.getElementById('medical-officer-date').textContent =
    new Date().toLocaleDateString('en-IN', {
      weekday: 'long', year: 'numeric', month: 'long', day: 'numeric',
    });
  document.querySelectorAll('.sidebar-link[href^="#"]').forEach(link => {
    link.addEventListener('click', () => {
      document.querySelectorAll('.sidebar-link').forEach(item => item.classList.remove('active'));
      link.classList.add('active');
    });
  });
  await loadMedicalOfficerDashboard();
});
