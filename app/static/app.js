const $ = (selector) => document.querySelector(selector);
let staffRole = '';
let staffUsers = [];
let departmentNames = [];
let categoryNames = ['Cleanliness','Coach Maintenance','Electrical','Water Supply','Staff Behaviour','Security','Catering','Medical Assistance','Other'];
let passengerSignedIn = false;
let currentPassengerEmail = '';
let offlineModeActive = false;
let editingQueueKey = null;
let syncInProgress = false;
let draftSaveTimer = null;
let sessionSubmittedReceipts = [];
let notificationTimer = null;
let dashboardPage = 1;
let dashboardPages = 1;
let searchDebounce = null;
let selectedAttachments = [];
let attachmentPreviewUrls = [];
let maxAttachmentBytes = 25 * 1024 * 1024;
let submissionInProgress = false;
let analysisInProgress = false;
let staffAuthConfigured = false;
let staffLoginInProgress = false;
if ('serviceWorker' in navigator) window.addEventListener('load', () => navigator.serviceWorker.register('/service-worker.js').catch(() => {}));
const api = async (url, options = {}) => {
  const response = await fetch(url, options);
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    const detail = Array.isArray(data.detail) ? data.detail.map(item => item.msg || 'Invalid value').join('. ') : data.detail;
    const err = new Error(detail || `Request failed (${response.status})`);
    err.status = response.status;
    throw err;
  }
  return data;
};

function showMessage(text, type = 'success') {
  const el = $('#submit-message');
  el.textContent = text;
  el.className = `message ${type}`;
}

function escapeHtml(value = '') {
  return String(value).replace(/[&<>"']/g, char => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[char]));
}

function formatDurationMinutes(seconds) {
  const absMins = Math.max(1, Math.round(Math.abs(seconds) / 60));
  if (absMins < 60) return `${absMins}m`;
  const hours = Math.floor(absMins / 60);
  const mins = absMins % 60;
  return mins ? `${hours}h ${mins}m` : `${hours}h`;
}

function renderSlaBadge(item) {
  if (!item || !item.sla_status || item.sla_status === 'not_set') return '';
  if (item.sla_status === 'completed') return '<span class="sla-pill completed">SLA completed</span>';
  const remaining = Number(item.sla_remaining_seconds);
  if (item.sla_status === 'overdue') {
    const label = Number.isFinite(remaining) ? `Overdue by ${formatDurationMinutes(remaining)}` : 'SLA overdue';
    return `<span class="sla-pill overdue">${escapeHtml(label)}</span>`;
  }
  if (item.sla_status === 'due_soon') {
    const label = Number.isFinite(remaining) ? `Due in ${formatDurationMinutes(remaining)}` : 'SLA due soon';
    return `<span class="sla-pill due_soon">${escapeHtml(label)}</span>`;
  }
  const label = Number.isFinite(remaining) ? `${formatDurationMinutes(remaining)} left` : 'On track';
  return `<span class="sla-pill on_track">${escapeHtml(label)}</span>`;
}

function renderResolutionEstimateBadge(item) {
  const est = item && item.resolution_estimate;
  if (!est) return '';
  if (est.requires_immediate_assistance) {
    return '<span class="eta-pill emergency">Immediate help · 139 / 112</span>';
  }
  if (est.status_state === 'completed') return '';
  const cls = est.source === 'historical' ? 'historical' : 'fallback';
  const tag = est.source === 'historical' ? `Hist (${Number(est.sample_count || 0)})` : 'SLA fallback';
  return `<span class="eta-pill ${cls}" title="${escapeHtml(est.source_label || '')}">Est. ${escapeHtml(est.estimated_range_display)} · ${escapeHtml(tag)}</span>`;
}

function renderResolutionEstimateBlock(item, { forPassenger = false } = {}) {
  const est = item && item.resolution_estimate;
  if (!est) return '';
  if (est.requires_immediate_assistance) {
    const staffMeta = !forPassenger
      ? `<p class="micro-copy">${escapeHtml(est.source_label || '')}${est.workload_summary ? ` · ${escapeHtml(est.workload_summary)}` : ''} · ${escapeHtml(est.disclaimer || '')}</p>`
      : '';
    return `<div class="eta-box emergency"><p class="review-warning">${escapeHtml(est.immediate_assistance_guidance || 'Contact railway staff or call 139 / 112 immediately.')}</p>${staffMeta}</div>`;
  }
  if (est.status_state === 'completed') {
    return `<p class="micro-copy"><b>Resolution status:</b> ${escapeHtml(est.source_label || est.estimated_range_display)}</p>`;
  }
  const badge = est.source === 'historical'
    ? `<span class="eta-pill historical">Historical (${Number(est.sample_count || 0)} cases)</span>`
    : '<span class="eta-pill fallback">SLA-based fallback</span>';
  const medianTxt = est.estimated_median_minutes ? ` · Typical midpoint: ~${formatDurationMinutes(est.estimated_median_minutes * 60)}` : '';
  return `<div class="eta-box">
    <div class="eta-head"><strong>Estimated resolution window: ${escapeHtml(est.estimated_range_display)}</strong>${badge}</div>
    <p class="micro-copy">${escapeHtml(est.source_label || '')}${escapeHtml(medianTxt)}</p>
    ${est.workload_summary ? `<p class="micro-copy">${escapeHtml(est.workload_summary)} (load factor ${Number(est.workload_factor || 1).toFixed(2)}×)</p>` : ''}
    <p class="micro-copy">${escapeHtml(est.disclaimer || '')}</p>
  </div>`;
}

function formatBytes(bytes) {
  const size = Number(bytes) || 0;
  if (size <= 0) return 'Size unknown';
  if (size < 1024) return `${size} B`;
  if (size < 1024 * 1024) return `${(size / 1024).toFixed(1)} KB`;
  return `${(size / 1024 / 1024).toFixed(2)} MB`;
}

function attachmentUrl(complaintId, attachmentId, download = false) {
  const base = `/api/complaints/${encodeURIComponent(complaintId)}/attachments/${encodeURIComponent(attachmentId)}`;
  return download ? `${base}?download=true` : base;
}

async function describeEvidenceError(url) {
  try {
    const response = await fetch(url, { headers: { Range: 'bytes=0-0' } });
    if (response.ok || response.status === 206) return '';
    const data = await response.json().catch(() => ({}));
    return data.detail || `Attachment file is unavailable (${response.status}).`;
  } catch (_) {
    return 'Attachment file could not be loaded. Check your connection or try again.';
  }
}

function openImagePreviewDialog(url, downloadUrl, filename) {
  const dialog = $('#evidence-dialog');
  const title = $('#evidence-dialog-title');
  const img = $('#evidence-dialog-img');
  const errorEl = $('#evidence-dialog-error');
  const downloadEl = $('#evidence-dialog-download');
  if (!dialog) return;
  title.textContent = filename || 'Attachment preview';
  errorEl.textContent = '';
  errorEl.classList.add('hidden');
  img.classList.remove('hidden');
  img.alt = `Preview of ${filename || 'attachment'}`;
  img.src = url;
  downloadEl.href = downloadUrl;
  downloadEl.setAttribute('download', filename || 'attachment');
  img.onerror = async () => {
    img.classList.add('hidden');
    errorEl.textContent = await describeEvidenceError(url);
    errorEl.classList.remove('hidden');
  };
  if (typeof dialog.showModal === 'function') dialog.showModal();
  else dialog.setAttribute('open', 'open');
}

function renderEvidenceCards(complaintId, attachments = []) {
  return attachments.map(att => {
    const url = attachmentUrl(complaintId, att.id, false);
    const dlUrl = attachmentUrl(complaintId, att.id, true);
    const kind = att.media_type === 'image' || att.media_type === 'video' || att.media_type === 'audio' ? att.media_type : 'file';
    const roleBadge = att.attachment_kind === 'resolution'
      ? `<span class="evidence-badge resolution">RESOLUTION${att.resolution_cycle ? ` #${Number(att.resolution_cycle)}` : ''}</span>`
      : '';
    let mediaHtml = '<p class="micro-copy">Preview unavailable for this format; use Download.</p>';
    if (kind === 'image') {
      mediaHtml = `<img class="evidence-thumb" src="${escapeHtml(url)}" alt="Evidence: ${escapeHtml(att.filename)}" loading="lazy" data-evidence-media />`;
    } else if (kind === 'audio') {
      mediaHtml = `<audio class="evidence-audio" src="${escapeHtml(url)}" controls preload="metadata" data-evidence-media></audio>`;
    } else if (kind === 'video') {
      mediaHtml = `<video class="evidence-video" src="${escapeHtml(url)}" controls preload="metadata" playsinline data-evidence-media></video>`;
    }
    const previewBtn = kind === 'image' ? `<button type="button" class="update-btn" data-evidence-preview="${escapeHtml(url)}" data-evidence-download-url="${escapeHtml(dlUrl)}" data-evidence-filename="${escapeHtml(att.filename)}">Preview</button>` : '';
    return `<div class="evidence-card" data-evidence-url="${escapeHtml(url)}">
      <div class="evidence-card-top"><span class="evidence-badge">${escapeHtml(kind.toUpperCase())}</span><b title="${escapeHtml(att.filename)}">${escapeHtml(att.filename)}</b>${roleBadge}<small>${escapeHtml(formatBytes(att.size_bytes))}</small></div>
      <div class="evidence-media">${mediaHtml}</div>
      <p class="evidence-status hidden" role="alert"></p>
      <div class="evidence-actions">${previewBtn}<button type="button" class="update-btn" data-evidence-download="${escapeHtml(dlUrl)}" data-evidence-filename="${escapeHtml(att.filename)}">Download</button></div>
    </div>`;
  }).join('');
}

function renderEvidenceViewer(complaintId, attachments = []) {
  if (!attachments || !attachments.length) {
    return '<div class="evidence-section"><div class="evidence-head"><strong>Attached evidence</strong><small>None attached</small></div></div>';
  }
  const originalFiles = attachments.filter(att => att.attachment_kind !== 'resolution');
  const resolutionFiles = attachments.filter(att => att.attachment_kind === 'resolution');
  const parts = [];
  if (originalFiles.length) {
    parts.push(`<div class="evidence-head"><strong>${resolutionFiles.length ? 'Original complaint evidence' : 'Attached evidence'}</strong><small>${originalFiles.length} file${originalFiles.length === 1 ? '' : 's'}</small></div><div class="evidence-grid">${renderEvidenceCards(complaintId, originalFiles)}</div>`);
  }
  if (resolutionFiles.length) {
    parts.push(`<div class="evidence-head resolution-evidence-head"><strong>Resolution evidence (staff)</strong><small>${resolutionFiles.length} file${resolutionFiles.length === 1 ? '' : 's'}</small></div><div class="evidence-grid">${renderEvidenceCards(complaintId, resolutionFiles)}</div>`);
  }
  return `<div class="evidence-section">${parts.join('')}</div>`;
}

function renderResolutionHistory(item) {
  const history = item.resolution_history || [];
  if (!item.resolution_note && !history.length) return '';
  const latestMeta = item.resolved_by
    ? `<small>Resolved by <b>${escapeHtml(item.resolved_by)}</b>${item.resolved_at ? ` · ${escapeHtml(new Date(item.resolved_at).toLocaleString())}` : ''}${item.passenger_confirmation_status ? ` · Confirmation: <b>${escapeHtml(item.passenger_confirmation_status)}</b>` : ''}</small>`
    : '';
  const historyHtml = history.length > 1 || (history.length === 1 && history[0].rejection_reason)
    ? `<div class="resolution-cycles">${history.map(rec => `<div class="resolution-cycle-item"><span><b>Cycle ${Number(rec.cycle)}</b> · ${escapeHtml(rec.resolved_by)} · ${escapeHtml(rec.resolution_note)}${rec.rejection_reason ? ` · <i>Rejected: ${escapeHtml(rec.rejection_reason)}</i>` : ''}</span><small>${escapeHtml(rec.confirmation_status)}</small></div>`).join('')}</div>`
    : '';
  return `<div class="resolution-summary"><strong>Resolution details${item.reopen_count ? ` (Reopened ${Number(item.reopen_count)}×)` : ''}</strong>${item.resolution_note ? `<p>${escapeHtml(item.resolution_note)}</p>` : ''}${latestMeta}${historyHtml}</div>`;
}

function renderStaffResolutionPanel(item) {
  if (staffRole === 'viewer' || !['Under Review', 'In Progress', 'Escalated'].includes(item.status)) {
    return '';
  }
  const optionalNote = item.resolution_evidence_optional_reason
    ? escapeHtml(item.resolution_evidence_optional_reason)
    : 'Resolution photographs or media are optional and validated securely.';
  const groupToggle = item.incident_group
    ? `<label class="hitl-downgrade-confirm"><input type="checkbox" name="propagate_to_incident" checked /> Propagate resolution to open complaints in ${escapeHtml(item.incident_group.incident_id)}</label>`
    : '';
  return `<form class="hitl-form resolve-form" data-resolve-form>
    <strong>Verify &amp; resolve complaint</strong>
    <label>Resolution note (required, min 5 characters)<textarea name="resolution_note" rows="2" required minlength="5" maxlength="2000" placeholder="Describe corrective action taken before asking passenger to confirm">${escapeHtml(item.resolution_note || '')}</textarea></label>
    <label>Resolution evidence (optional photos/audio/video)<input type="file" name="files" multiple accept=".jpg,.jpeg,.png,.webp,.mp4,.mov,.avi,.mkv,.mp3,.wav,.m4a,.aac,.ogg" /></label>
    <small class="micro-copy">${optionalNote}</small>
    ${groupToggle}
    <div class="hitl-form-actions"><button type="submit" class="btn btn-primary">Mark Resolved &amp; Request Confirmation</button><small class="micro-copy resolve-feedback"></small></div>
  </form>`;
}

function bindEvidenceViewer(container) {
  if (!container) return;
  container.querySelectorAll('[data-evidence-media]').forEach(mediaEl => {
    mediaEl.addEventListener('error', async () => {
      const card = mediaEl.closest('.evidence-card');
      const statusEl = card ? card.querySelector('.evidence-status') : null;
      const mediaWrap = card ? card.querySelector('.evidence-media') : null;
      const url = card ? card.dataset.evidenceUrl : '';
      if (mediaWrap) mediaWrap.classList.add('hidden');
      if (statusEl) {
        statusEl.textContent = (await describeEvidenceError(url)) || 'Attachment file is unavailable or corrupted.';
        statusEl.classList.remove('hidden');
      }
    });
  });
  container.querySelectorAll('[data-evidence-preview]').forEach(button => {
    button.addEventListener('click', () => {
      openImagePreviewDialog(button.dataset.evidencePreview, button.dataset.evidenceDownloadUrl, button.dataset.evidenceFilename);
    });
  });
  container.querySelectorAll('[data-evidence-download]').forEach(button => {
    button.addEventListener('click', async () => {
      const card = button.closest('.evidence-card');
      const statusEl = card ? card.querySelector('.evidence-status') : null;
      const dlUrl = button.dataset.evidenceDownload;
      const filename = button.dataset.evidenceFilename || 'attachment';
      button.disabled = true;
      try {
        const probe = await fetch(dlUrl, { method: 'HEAD' });
        if (!probe.ok) {
          const msg = await describeEvidenceError(dlUrl);
          if (statusEl) {
            statusEl.textContent = msg;
            statusEl.classList.remove('hidden');
          }
          return;
        }
        const link = document.createElement('a');
        link.href = dlUrl;
        link.download = filename;
        document.body.appendChild(link);
        link.click();
        link.remove();
      } catch (_) {
        if (statusEl) {
          statusEl.textContent = 'Attachment download failed. Please try again.';
          statusEl.classList.remove('hidden');
        }
      } finally {
        button.disabled = false;
      }
    });
  });
}

$('#evidence-dialog-close')?.addEventListener('click', () => {
  const dialog = $('#evidence-dialog');
  const img = $('#evidence-dialog-img');
  if (img) img.removeAttribute('src');
  if (dialog && typeof dialog.close === 'function' && dialog.open) dialog.close();
  else dialog?.removeAttribute('open');
});

function updateOfflineBanner() {
  const banner = $('#offline-banner');
  const submitBtn = $('#submit-btn');
  const offline = !navigator.onLine || offlineModeActive;
  if (banner) {
    banner.classList.toggle('hidden', !offline);
    if (offline) {
      banner.innerHTML = '<strong>Offline mode — saved drafts stay on this device only.</strong><p>Complaints saved while offline have <b>NOT</b> reached railway staff and will sync only after connectivity returns with your signed-in passenger account. For urgent medical or safety emergencies, alert on-board railway staff (TTE/RPF) or call <b>139 / 112</b> immediately.</p>';
    } else {
      banner.textContent = '';
    }
  }
  if (submitBtn && !submissionInProgress) {
    submitBtn.innerHTML = !navigator.onLine
      ? 'Save offline to queue <span>→</span>'
      : (editingQueueKey ? 'Submit updated draft <span>→</span>' : 'Submit complaint <span>→</span>');
  }
  updateOfflineEmergencyInline();
}

function updateOfflineEmergencyInline() {
  const warningEl = $('#offline-emergency-inline');
  const form = $('#complaint-form');
  if (!warningEl || !form) return;
  const desc = form.elements.description?.value || '';
  const show = (!navigator.onLine || offlineModeActive) && window.RailMadadOffline?.detectOfflineEmergencyText(desc);
  warningEl.classList.toggle('hidden', !show);
  warningEl.textContent = show
    ? 'EMERGENCY WARNING (OFFLINE): Locally queued complaints have NOT been received by railway control. Alert on-board staff or call 139 / 112 immediately instead of waiting for synchronization.'
    : '';
}

function getComplaintFormFields() {
  const form = $('#complaint-form');
  if (!form) return {};
  return {
    passenger_name: form.elements.passenger_name?.value || '',
    passenger_contact: form.elements.passenger_contact?.value || '',
    train_number: form.elements.train_number?.value || '',
    train_name: form.elements.train_name?.value || '',
    coach_number: form.elements.coach_number?.value || '',
    seat_number: form.elements.seat_number?.value || '',
    journey_date: form.elements.journey_date?.value || '',
    journey_from: form.elements.journey_from?.value || '',
    journey_to: form.elements.journey_to?.value || '',
    description: form.elements.description?.value || '',
  };
}

function applyComplaintFormFields(fields = {}) {
  const form = $('#complaint-form');
  if (!form) return;
  for (const key of ['passenger_name','passenger_contact','train_number','train_name','coach_number','seat_number','journey_date','journey_from','journey_to','description']) {
    if (form.elements[key]) form.elements[key].value = fields[key] || '';
  }
  updateOfflineEmergencyInline();
}

function renderDraftEditBanner() {
  const banner = $('#draft-edit-banner');
  if (!banner) return;
  banner.classList.toggle('hidden', !editingQueueKey);
  if (!editingQueueKey) {
    banner.textContent = '';
    return;
  }
  banner.innerHTML = `<span>Editing queued draft <b>${escapeHtml(editingQueueKey)}</b>. Saving or submitting updates this local draft.</span><button type="button" class="update-btn" id="cancel-draft-edit-btn">Cancel edit</button>`;
  $('#cancel-draft-edit-btn')?.addEventListener('click', async () => {
    editingQueueKey = null;
    selectedAttachments = [];
    $('#complaint-form').reset();
    clearAIReview();
    renderAttachmentPreviews();
    renderDraftEditBanner();
    updateOfflineBanner();
    await window.RailMadadOffline?.clearActiveDraft().catch(() => {});
  });
}

function scheduleActiveDraftSave() {
  if (!window.RailMadadOffline) return;
  clearTimeout(draftSaveTimer);
  draftSaveTimer = setTimeout(async () => {
    const fields = getComplaintFormFields();
    const hasContent = Object.values(fields).some(v => String(v || '').trim()) || selectedAttachments.length > 0;
    try {
      if (!hasContent && !editingQueueKey) {
        await window.RailMadadOffline.clearActiveDraft();
        return;
      }
      await window.RailMadadOffline.saveActiveDraft(fields, selectedAttachments, currentPassengerEmail || null, editingQueueKey);
    } catch (err) {
      if (window.RailMadadOffline.isQuotaError(err)) {
        showMessage(window.RailMadadOffline.formatStorageError(err), 'error');
      }
    }
  }, 250);
}

async function restoreWorkingDraftIfAvailable() {
  if (!window.RailMadadOffline) return;
  try {
    const draft = await window.RailMadadOffline.loadActiveDraft();
    if (!draft) return;
    if (draft.ownerEmail && currentPassengerEmail && draft.ownerEmail.toLowerCase() !== currentPassengerEmail.toLowerCase()) {
      return;
    }
    applyComplaintFormFields(draft.fields || {});
    selectedAttachments = window.RailMadadOffline.deserializeFiles(draft.attachments || []);
    editingQueueKey = draft.editingQueueKey || null;
    renderAttachmentPreviews();
    renderDraftEditBanner();
    updateOfflineBanner();
  } catch (_) {}
}

function buildComplaintFormData(fields, files, idempotencyKey, expectedOwnerEmail) {
  const fd = new FormData();
  for (const [k, v] of Object.entries(fields || {})) {
    if (v != null && String(v) !== '') fd.append(k, String(v));
  }
  if (idempotencyKey) fd.append('idempotency_key', idempotencyKey);
  if (expectedOwnerEmail) fd.append('expected_passenger_email', expectedOwnerEmail);
  for (const file of Array.from(files || [])) {
    fd.append('files', file, file.name || 'attachment');
  }
  return fd;
}

async function queueComplaintLocally(fields, files, { idempotencyKey = null, status = 'pending', lastError = null, errorCode = null } = {}) {
  const offline = window.RailMadadOffline;
  const errMsg = offline.validateAttachments(files, maxAttachmentBytes);
  if (errMsg) {
    showMessage(errMsg, 'error');
    return null;
  }
  const cleanDesc = String(fields.description || '').trim();
  if (!cleanDesc && (!files || !files.length)) {
    showMessage('Enter a complaint description or attach at least one file.', 'error');
    return null;
  }
  const key = idempotencyKey || offline.generateIdempotencyKey();
  try {
    const serialized = await offline.serializeFiles(files);
    const existing = await offline.getPendingComplaint(key);
    const record = {
      idempotencyKey: key,
      ownerEmail: (existing && existing.ownerEmail) || currentPassengerEmail || null,
      status,
      lastError,
      errorCode,
      fields,
      attachments: serialized,
      createdAt: (existing && existing.createdAt) || new Date().toISOString(),
      updatedAt: new Date().toISOString(),
    };
    await offline.savePendingComplaint(record);
    await offline.clearActiveDraft().catch(() => {});
    editingQueueKey = null;
    selectedAttachments = [];
    $('#complaint-form')?.reset();
    clearAIReview();
    renderAttachmentPreviews();
    renderDraftEditBanner();
    updateOfflineBanner();
    const bgRegistered = await offline.requestBackgroundSync();
    await refreshOfflineQueuePanel(
      status === 'failed'
        ? lastError
        : (bgRegistered
            ? 'Saved offline on this device. Background sync is requested when connectivity returns; manual Retry also remains available.'
            : 'Saved offline on this device (NOT sent to railway staff yet). Use "Sync queued now" once back online.')
    );
    return record;
  } catch (err) {
    showMessage(offline.formatStorageError(err), 'error');
    return null;
  }
}

async function refreshOfflineQueuePanel(customMessage = '') {
  const card = $('#offline-queue-card');
  const listEl = $('#offline-queue-list');
  const msgEl = $('#offline-queue-message');
  const syncBtn = $('#sync-queue-btn');
  const clearBtn = $('#clear-queue-btn');
  if (!card || !listEl || !window.RailMadadOffline) return;
  let items = [];
  try {
    items = await window.RailMadadOffline.listPendingComplaints();
  } catch (err) {
    card.classList.remove('hidden');
    if (msgEl) msgEl.textContent = window.RailMadadOffline.formatStorageError(err);
    return;
  }
  const hasAny = items.length > 0 || sessionSubmittedReceipts.length > 0;
  card.classList.toggle('hidden', !hasAny);
  if (!hasAny) {
    listEl.replaceChildren();
    if (msgEl) msgEl.textContent = '';
    return;
  }
  if (syncBtn) syncBtn.disabled = syncInProgress || !items.length || !navigator.onLine || !passengerSignedIn;
  if (clearBtn) clearBtn.disabled = syncInProgress || !items.length;
  if (msgEl) {
    msgEl.textContent = customMessage || (
      !passengerSignedIn && items.length
        ? 'Sign in with your passenger account to synchronize queued drafts, or delete unsent drafts from this device.'
        : (items.length ? `${items.length} local draft${items.length === 1 ? '' : 's'} stored in IndexedDB awaiting sync.` : 'All queued complaints in this session have been synchronized and cleared from local storage.')
    );
  }
  const pendingHtml = items.map(item => {
    const owner = item.ownerEmail || '';
    const wrongAccount = Boolean(owner && currentPassengerEmail && owner.toLowerCase() !== currentPassengerEmail.toLowerCase());
    const unassignedDraft = !owner && passengerSignedIn;
    const stateLabel = item.status === 'syncing' ? 'Syncing' : (item.status === 'failed' ? 'Failed' : 'Pending');
    const summaryText = (item.fields?.description || '').trim() || `${(item.attachments || []).length} attachment(s) only`;
    const attNames = (item.attachments || []).map(a => a.name).join(', ');
    const routeMeta = [item.fields?.train_number ? `Train ${item.fields.train_number}` : '', item.fields?.coach_number ? `Coach ${item.fields.coach_number}` : ''].filter(Boolean).join(' / ');
    const ownerNote = owner
      ? (wrongAccount ? `Locked to ${owner} (sign in with that account to sync)` : `Account: ${owner}`)
      : 'Created before sign-in (review & claim to submit)';
    const errorHtml = item.lastError ? `<p class="evidence-status">${escapeHtml(item.lastError)}</p>` : '';
    const canRetry = navigator.onLine && passengerSignedIn && !wrongAccount && item.status !== 'syncing';
    const retryLabel = unassignedDraft ? 'Claim & submit' : 'Retry';
    const editBtn = wrongAccount || item.status === 'syncing' ? '' : `<button type="button" class="update-btn" data-queue-edit="${escapeHtml(item.idempotencyKey)}">Edit</button>`;
    const retryBtn = `<button type="button" class="update-btn" data-queue-retry="${escapeHtml(item.idempotencyKey)}" ${canRetry ? '' : 'disabled'}>${retryLabel}</button>`;
    const delBtn = item.status === 'syncing' ? '' : `<button type="button" class="attachment-remove" data-queue-delete="${escapeHtml(item.idempotencyKey)}">Delete</button>`;
    return `<div class="offline-queue-item">
      <div class="offline-queue-top">
        <span><b>Local draft</b> <small>${escapeHtml(item.idempotencyKey)}</small></span>
        <span class="queue-status-pill ${escapeHtml(item.status || 'pending')}">${escapeHtml(stateLabel)}</span>
      </div>
      <p class="result-summary">${escapeHtml(summaryText.slice(0, 140))}${summaryText.length > 140 ? '…' : ''}</p>
      <p class="micro-copy">${escapeHtml(routeMeta || 'No train/coach entered')}${attNames ? ` · Files: ${escapeHtml(attNames)}` : ''} · Saved ${escapeHtml(new Date(item.updatedAt || item.createdAt).toLocaleString())} · ${escapeHtml(ownerNote)}</p>
      ${errorHtml}
      <div class="form-actions">${editBtn}${retryBtn}${delBtn}</div>
    </div>`;
  }).join('');

  const receiptsHtml = sessionSubmittedReceipts.map(r => `<div class="offline-queue-item is-submitted">
    <div class="offline-queue-top">
      <span><b>Server Complaint ${escapeHtml(r.serverComplaintId)}</b> <small>(${escapeHtml(r.idempotencyKey)})</small></span>
      <span class="queue-status-pill submitted">Submitted</span>
    </div>
    <p class="micro-copy">${escapeHtml(r.category)} · Synchronized at ${escapeHtml(new Date(r.submittedAt).toLocaleString())}${r.replayed ? ' · Deduplicated safely by server idempotency key' : ''} · Sensitive draft removed from device storage.</p>
  </div>`).join('');

  listEl.innerHTML = pendingHtml + receiptsHtml;
  listEl.querySelectorAll('[data-queue-edit]').forEach(btn => btn.addEventListener('click', async () => {
    const key = btn.dataset.queueEdit;
    const item = await window.RailMadadOffline.getPendingComplaint(key);
    if (!item) return;
    if (item.ownerEmail && currentPassengerEmail && item.ownerEmail.toLowerCase() !== currentPassengerEmail.toLowerCase()) {
      await refreshOfflineQueuePanel(`Draft ${key} belongs to ${item.ownerEmail} and cannot be edited under ${currentPassengerEmail}.`);
      return;
    }
    applyComplaintFormFields(item.fields || {});
    selectedAttachments = window.RailMadadOffline.deserializeFiles(item.attachments || []);
    editingQueueKey = key;
    renderAttachmentPreviews();
    renderDraftEditBanner();
    updateOfflineBanner();
    await window.RailMadadOffline.saveActiveDraft(item.fields || {}, selectedAttachments, currentPassengerEmail || null, editingQueueKey).catch(() => {});
    $('#complaint-form')?.scrollIntoView({ behavior: 'smooth', block: 'start' });
  }));
  listEl.querySelectorAll('[data-queue-retry]').forEach(btn => btn.addEventListener('click', () => {
    syncOfflineQueue({ auto: false, targetKey: btn.dataset.queueRetry, claimUnassigned: true });
  }));
  listEl.querySelectorAll('[data-queue-delete]').forEach(btn => btn.addEventListener('click', async () => {
    const key = btn.dataset.queueDelete;
    await window.RailMadadOffline.deletePendingComplaint(key);
    if (editingQueueKey === key) {
      editingQueueKey = null;
      renderDraftEditBanner();
    }
    await refreshOfflineQueuePanel('Local draft deleted from this device.');
  }));
}

async function syncOfflineQueue({ auto = false, targetKey = null, claimUnassigned = false } = {}) {
  if (syncInProgress || !window.RailMadadOffline) return;
  if (!navigator.onLine) {
    await refreshOfflineQueuePanel('You are currently offline. Sync will run automatically when connectivity returns.');
    return;
  }
  let sessionUser;
  try {
    sessionUser = await api('/api/auth/session');
  } catch (err) {
    if (err.status === 401) {
      setPassengerView(false);
      await refreshOfflineQueuePanel('Your passenger session expired. Sign in again to synchronize your queued drafts.');
    }
    return;
  }
  if (!sessionUser || sessionUser.type !== 'passenger') return;
  currentPassengerEmail = sessionUser.email;
  passengerSignedIn = true;
  offlineModeActive = false;
  window.RailMadadOffline.setOfflineMeta({ ownerEmail: sessionUser.email });
  updateOfflineBanner();

  const items = await window.RailMadadOffline.listPendingComplaints();
  const candidates = targetKey ? items.filter(i => i.idempotencyKey === targetKey) : items;
  if (!candidates.length) {
    await refreshOfflineQueuePanel();
    return;
  }

  syncInProgress = true;
  await refreshOfflineQueuePanel('Synchronizing queued complaints…');
  let syncedCount = 0;
  try {
    for (const item of candidates) {
      if (item.ownerEmail && item.ownerEmail.toLowerCase() !== currentPassengerEmail.toLowerCase()) {
        await window.RailMadadOffline.updatePendingComplaint(item.idempotencyKey, {
          status: 'failed',
          errorCode: 'account_mismatch',
          lastError: `Queued under ${item.ownerEmail}; cannot submit while signed in as ${currentPassengerEmail}.`,
        });
        continue;
      }
      if (!item.ownerEmail && auto && !claimUnassigned) {
        continue;
      }
      await window.RailMadadOffline.updatePendingComplaint(item.idempotencyKey, {
        status: 'syncing',
        lastError: null,
        errorCode: null,
      });
      await refreshOfflineQueuePanel('Synchronizing queued complaints…');

      const files = window.RailMadadOffline.deserializeFiles(item.attachments || []);
      const formData = buildComplaintFormData(
        item.fields || {},
        files,
        item.idempotencyKey,
        item.ownerEmail || currentPassengerEmail,
      );
      try {
        const res = await fetch('/api/complaints', {
          method: 'POST',
          headers: {
            'Idempotency-Key': item.idempotencyKey,
            'X-Expected-Passenger-Email': item.ownerEmail || currentPassengerEmail,
          },
          body: formData,
        });
        const data = await res.json().catch(() => ({}));
        if (!res.ok) {
          const detail = Array.isArray(data.detail) ? data.detail.map(d => d.msg || 'Invalid value').join('. ') : data.detail;
          if (res.status === 401) {
            await window.RailMadadOffline.updatePendingComplaint(item.idempotencyKey, {
              status: 'failed',
              errorCode: 'expired_session',
              lastError: 'Session expired during upload. Sign in again and click Retry.',
            });
            setPassengerView(false);
            break;
          }
          await window.RailMadadOffline.updatePendingComplaint(item.idempotencyKey, {
            status: 'failed',
            errorCode: `http_${res.status}`,
            lastError: detail || `Sync failed (${res.status}). Edit or retry when ready.`,
          });
          continue;
        }
        await window.RailMadadOffline.deletePendingComplaint(item.idempotencyKey);
        if (editingQueueKey === item.idempotencyKey) {
          editingQueueKey = null;
          renderDraftEditBanner();
        }
        sessionSubmittedReceipts.unshift({
          serverComplaintId: data.complaint_id,
          idempotencyKey: item.idempotencyKey,
          category: data.category || 'Complaint',
          submittedAt: new Date().toISOString(),
          replayed: res.headers.get('x-idempotency-replayed') === 'true',
        });
        renderResult(data);
        showMessage(`Queued complaint synced as ${data.complaint_id}. Local draft data was removed from this device.`, 'success');
        syncedCount += 1;
      } catch (_) {
        await window.RailMadadOffline.updatePendingComplaint(item.idempotencyKey, {
          status: 'pending',
          errorCode: 'network',
          lastError: 'Connection interrupted during upload. Safe to retry with duplicate protection.',
        });
      }
    }
  } finally {
    syncInProgress = false;
    await refreshOfflineQueuePanel(
      syncedCount ? `Synchronized ${syncedCount} complaint${syncedCount === 1 ? '' : 's'} with the server.` : ''
    );
  }
}

let authMode = 'login';
let authRole = 'passenger';
let passengerAuthConfigured = true;
let passengerLoginInProgress = false;
let passengerRegisterInProgress = false;

function showAuthAlert(el, message, tone = 'error') {
  if (!el) return;
  el.textContent = message || '';
  el.className = message ? `auth-alert ${tone}` : 'auth-alert hidden';
}

function setFieldError(inputId, msg) {
  const input = document.getElementById(inputId);
  const errEl = document.getElementById(`${inputId}-error`);
  if (input) {
    if (msg) input.setAttribute('aria-invalid', 'true');
    else input.removeAttribute('aria-invalid');
  }
  if (errEl) errEl.textContent = msg || '';
}

function clearFormErrors(form) {
  if (!form) return;
  form.querySelectorAll('.auth-input').forEach((el) => {
    el.removeAttribute('aria-invalid');
    const err = document.getElementById(`${el.id}-error`);
    if (err) err.textContent = '';
  });
}

function setAuthButtonLoading(button, loading, idleText, loadingText) {
  if (!button) return;
  button.classList.toggle('is-loading', loading);
  button.disabled = loading;
  const label = button.querySelector('.auth-btn-label');
  if (label) label.textContent = loading ? loadingText : idleText;
  else button.textContent = loading ? loadingText : idleText;
}

function updateWorkspaceVisibility() {
  const activeSession = passengerSignedIn || Boolean(staffRole) || offlineModeActive;
  $('#auth-shell')?.classList.toggle('hidden', activeSession);
  $('#app-workspace')?.classList.toggle('hidden', !activeSession);
  const offNotice = $('#auth-offline-notice');
  if (offNotice) {
    offNotice.classList.toggle('hidden', navigator.onLine);
  }
}

function setAuthRole(role) {
  authRole = role === 'staff' ? 'staff' : 'passenger';
  const isStaff = authRole === 'staff';
  $('#auth-role-passenger')?.setAttribute('aria-selected', isStaff ? 'false' : 'true');
  $('#auth-role-staff')?.setAttribute('aria-selected', isStaff ? 'true' : 'false');
  $('#passenger-login')?.classList.toggle('hidden', isStaff);
  $('#staff-login')?.classList.toggle('hidden', !isStaff);
  $('#auth-register-prompt')?.classList.toggle('hidden', isStaff);
  showAuthAlert($('#auth-login-alert'), '');
  clearFormErrors($('#passenger-login'));
  clearFormErrors($('#staff-login'));
  if (isStaff && !staffAuthConfigured) {
    showAuthAlert($('#auth-login-alert'), 'Staff sign-in is unavailable. Configure SESSION_SECRET and an enabled staff account, then restart the server.');
  } else if (!isStaff && !passengerAuthConfigured) {
    showAuthAlert($('#auth-login-alert'), 'Authentication is not configured. Set a SESSION_SECRET of at least 32 characters in .env, then restart the server.');
  }
  updateStaffLoginButton();
}

function setAuthMode(mode) {
  authMode = mode === 'register' ? 'register' : 'login';
  const isRegister = authMode === 'register';
  $('#auth-view-login')?.classList.toggle('hidden', isRegister);
  $('#auth-view-register')?.classList.toggle('hidden', !isRegister);
  showAuthAlert($('#auth-login-alert'), '');
  showAuthAlert($('#auth-register-alert'), '');
  clearFormErrors($('#passenger-login'));
  clearFormErrors($('#staff-login'));
  clearFormErrors($('#passenger-register'));
  if (isRegister) {
    if (!passengerAuthConfigured) {
      showAuthAlert($('#auth-register-alert'), 'Registration is unavailable until SESSION_SECRET is configured.');
    }
    $('#passenger-register-email')?.focus();
  } else {
    setAuthRole(authRole);
    (authRole === 'staff' ? $('#staff-login-username') : $('#passenger-login-email'))?.focus();
  }
}

document.querySelectorAll('[data-toggle-password]').forEach((btn) => {
  btn.addEventListener('click', () => {
    const target = document.getElementById(btn.dataset.togglePassword);
    if (!target) return;
    const reveal = target.type === 'password';
    target.type = reveal ? 'text' : 'password';
    btn.setAttribute('aria-pressed', reveal ? 'true' : 'false');
    btn.setAttribute('aria-label', reveal ? 'Hide password' : 'Show password');
    btn.textContent = reveal ? 'Hide' : 'Show';
  });
});

document.querySelectorAll('.auth-input').forEach((input) => {
  input.addEventListener('input', () => setFieldError(input.id, ''));
});

$('#auth-role-passenger')?.addEventListener('click', () => setAuthRole('passenger'));
$('#auth-role-staff')?.addEventListener('click', () => setAuthRole('staff'));
document.querySelector('.auth-role-tabs')?.addEventListener('keydown', (event) => {
  if (event.key === 'ArrowLeft' || event.key === 'ArrowRight') {
    event.preventDefault();
    const next = authRole === 'passenger' ? 'staff' : 'passenger';
    setAuthRole(next);
    (next === 'staff' ? $('#auth-role-staff') : $('#auth-role-passenger'))?.focus();
  }
});
$('#switch-to-register')?.addEventListener('click', () => setAuthMode('register'));
$('#switch-to-login')?.addEventListener('click', () => setAuthMode('login'));
$('#auth-offline-draft-btn')?.addEventListener('click', async () => {
  offlineModeActive = true;
  const cachedMeta = window.RailMadadOffline ? window.RailMadadOffline.getOfflineMeta() : {};
  currentPassengerEmail = cachedMeta.ownerEmail || '';
  setStaffView(false);
  setPassengerView(false);
  await restoreWorkingDraftIfAvailable();
  await refreshOfflineQueuePanel();
  updateOfflineBanner();
});

function setPassengerView(signedIn, email = '') {
  passengerSignedIn = signedIn;
  if (signedIn && email) {
    currentPassengerEmail = email;
    offlineModeActive = false;
    window.RailMadadOffline?.setOfflineMeta({ ownerEmail: email });
  } else if (!offlineModeActive) {
    currentPassengerEmail = '';
  }
  const showComplaintForm = signedIn || offlineModeActive;
  $('#passenger-auth')?.classList.toggle('hidden', !showComplaintForm);
  $('#passenger-logout')?.classList.toggle('hidden', !signedIn);
  $('#passenger-complaint-area')?.classList.toggle('hidden', !showComplaintForm);
  $('#passenger-tracking-card')?.classList.toggle('hidden', !signedIn);
  if (!signedIn && !offlineModeActive) {
    editingQueueKey = null;
    selectedAttachments = [];
    $('#complaint-form').reset();
    clearAIReview();
    renderAttachmentPreviews();
    renderDraftEditBanner();
    $('#result-card').classList.add('hidden');
    $('#result-card').replaceChildren();
    $('#track-result').classList.add('hidden');
    $('#track-result').replaceChildren();
    $('#track-id').value = '';
  }
  $('#passenger-auth-message').textContent = signedIn
    ? `Signed in as ${email}. You can submit and track your complaints.`
    : (offlineModeActive
        ? `Offline draft mode${currentPassengerEmail ? ` (${currentPassengerEmail})` : ''}. Drafts saved now will sync once online and authenticated.`
        : 'Sign in or register to submit and track your complaints.');
  updateOfflineBanner();
  updateWorkspaceVisibility();
}

async function passengerAuth(form, endpoint) {
  const values = new FormData(form);
  const identity = await api(endpoint, {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({email:String(values.get('email') || '').trim(), password:values.get('password')})});
  form.reset();
  clearFormErrors(form);
  staffRole = '';
  offlineModeActive = false;
  setStaffView(false);
  setPassengerView(true, identity.email);
  window.location.hash = 'submit';
  startNotificationPolling();
  await restoreWorkingDraftIfAvailable();
  await syncOfflineQueue({ auto: true });
}

$('#passenger-login').addEventListener('submit', async event => {
  event.preventDefault();
  if (passengerLoginInProgress) return;
  const form = event.currentTarget;
  const email = form.elements.email.value.trim();
  const password = form.elements.password.value;
  clearFormErrors(form);
  showAuthAlert($('#auth-login-alert'), '');
  let valid = true;
  if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) {
    setFieldError('passenger-login-email', 'Enter a valid email address.');
    valid = false;
  }
  if (!password) {
    setFieldError('passenger-login-password', 'Enter your password.');
    valid = false;
  }
  if (!valid) {
    form.querySelector('[aria-invalid="true"]')?.focus();
    return;
  }
  const btn = $('#passenger-login-submit');
  passengerLoginInProgress = true;
  setAuthButtonLoading(btn, true, 'Sign in', 'Signing in…');
  try {
    await passengerAuth(form, '/api/passenger/login');
  } catch (error) {
    showAuthAlert($('#auth-login-alert'), error.message);
  } finally {
    passengerLoginInProgress = false;
    setAuthButtonLoading(btn, false, 'Sign in', 'Signing in…');
  }
});

$('#passenger-register').addEventListener('submit', async event => {
  event.preventDefault();
  if (passengerRegisterInProgress) return;
  const form = event.currentTarget;
  const email = form.elements.email.value.trim();
  const password = form.elements.password.value;
  clearFormErrors(form);
  showAuthAlert($('#auth-register-alert'), '');
  let valid = true;
  if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) {
    setFieldError('passenger-register-email', 'Enter a valid email address.');
    valid = false;
  }
  if (password.length < 12) {
    setFieldError('passenger-register-password', 'Password must be at least 12 characters long.');
    valid = false;
  }
  if (!valid) {
    form.querySelector('[aria-invalid="true"]')?.focus();
    return;
  }
  const btn = $('#passenger-register-submit');
  passengerRegisterInProgress = true;
  setAuthButtonLoading(btn, true, 'Create account', 'Creating account…');
  try {
    await passengerAuth(form, '/api/passenger/register');
  } catch (error) {
    showAuthAlert($('#auth-register-alert'), error.message);
  } finally {
    passengerRegisterInProgress = false;
    setAuthButtonLoading(btn, false, 'Create account', 'Creating account…');
  }
});

$('#passenger-logout').addEventListener('click', async () => {
  await api('/api/auth/logout', {method:'POST'}).catch(() => {});
  offlineModeActive = false;
  sessionSubmittedReceipts = [];
  window.RailMadadOffline?.clearOfflineMetaOwner();
  await window.RailMadadOffline?.clearActiveDraft().catch(() => {});
  setPassengerView(false);
  setAuthRole('passenger');
  setAuthMode('login');
  if (notificationTimer) clearInterval(notificationTimer);
  notificationTimer = null;
  await refreshOfflineQueuePanel('Signed out. Any remaining local drafts stay locked to their original account.');
});

$('#sync-queue-btn')?.addEventListener('click', () => syncOfflineQueue({ auto: false, claimUnassigned: false }));
$('#clear-queue-btn')?.addEventListener('click', async () => {
  if (!window.RailMadadOffline) return;
  await window.RailMadadOffline.clearPendingComplaints();
  if (editingQueueKey) {
    editingQueueKey = null;
    renderDraftEditBanner();
  }
  await refreshOfflineQueuePanel('All local drafts removed from this device.');
});
window.addEventListener('online', () => {
  offlineModeActive = false;
  updateOfflineBanner();
  refreshOfflineQueuePanel();
  syncOfflineQueue({ auto: true });
});
window.addEventListener('offline', () => {
  updateOfflineBanner();
  refreshOfflineQueuePanel('Device went offline. Drafts remain safely queued on this device.');
});
if ('serviceWorker' in navigator) {
  navigator.serviceWorker.addEventListener('message', (event) => {
    if (event.data && event.data.type === 'RAIL_MADAD_SYNC_QUEUE') {
      syncOfflineQueue({ auto: true });
    }
  });
}

function renderResult(item) {
  const el = $('#result-card');
  el.classList.remove('hidden');
  const confInfo = item.confidence_info || {};
  const modeLabel = confInfo.inference_mode === 'ai_assisted'
    ? `AI-assisted (${(confInfo.models_used || []).join(', ')})`
    : 'Rule-based fallback';
  const criticalAlert = item.severity === 'Critical'
    ? '<p class="review-warning">EMERGENCY NOTICE: Contact on-board railway staff or call 139 / 112 immediately — do not wait for app triage.</p>'
    : '';
  const reviewWarning = item.manual_review_required
    ? `<p class="review-warning">${confInfo.uncertain_critical ? 'Uncertain critical signal — immediate human review required.' : 'This prediction is uncertain or safety-related and requires authorised staff review.'}</p>`
    : '';
  el.innerHTML = `
    <div class="result-head"><h3>Complaint registered</h3><span class="result-id">${escapeHtml(item.complaint_id)}</span></div>
    ${criticalAlert}
    <div class="result-grid">
      <div><small>Category</small><strong>${escapeHtml(item.category)}</strong></div>
      <div><small>Subcategory</small><strong>${escapeHtml(item.subcategory)}</strong></div>
      <div><small>AI severity</small><strong><span class="priority ${escapeHtml(item.severity)}">${escapeHtml(item.severity)}</span></strong></div>
      <div><small>Suggested department</small><strong>${escapeHtml(item.department)}</strong></div>
    </div>
    <p class="result-summary">${escapeHtml(item.ai_summary || '')}</p>
    ${renderResolutionEstimateBlock(item, { forPassenger: true })}
    ${item.sla_deadline ? `<p class="micro-copy">Prototype SLA target: ${renderSlaBadge(item)} (due ${escapeHtml(new Date(item.sla_deadline).toLocaleString())}; not an official guarantee)</p>` : ''}
    <p class="micro-copy">Mode: ${escapeHtml(modeLabel)} · Evidence: ${escapeHtml((item.ai_evidence_sources || []).join(', ') || 'none')} · Rule signal: ${Number(item.ai_confidence || 0).toFixed(2)} · Method: ${escapeHtml(item.ai_method)}. Scores are triage signals, not measured model accuracy.</p>
    ${reviewWarning}
    ${item.attachments && item.attachments.length ? renderEvidenceViewer(item.complaint_id, item.attachments) : ''}`;
  bindEvidenceViewer(el);
  el.scrollIntoView({ behavior: 'smooth', block: 'center' });
}

function renderAIReview(item) {
  const card = $('#ai-preview');
  card.classList.remove('hidden');
  const confInfo = item.confidence_info || {};
  const modeLabel = confInfo.inference_mode === 'ai_assisted'
    ? `AI-assisted (${(confInfo.models_used || []).join(', ')})`
    : 'Rule-based fallback';
  const criticalAlert = item.severity === 'Critical'
    ? '<p class="review-warning">EMERGENCY NOTICE: Contact on-board railway staff or call 139 / 112 immediately before waiting for app processing.</p>'
    : '';
  const evidenceText = [item.transcript ? `<details><summary>Review extracted transcript</summary><p>${escapeHtml(item.transcript)}</p></details>` : '', item.ocr_text ? `<details><summary>Review extracted image text</summary><p>${escapeHtml(item.ocr_text)}</p></details>` : ''].join('');
  const reviewNote = item.manual_review_required
    ? `<p class="review-warning">${confInfo.uncertain_critical ? 'Uncertain critical signal — immediate human review required.' : 'Manual review recommended. Check the category, severity, and extracted evidence before submission.'}</p>`
    : '<p class="micro-copy">Review the suggested details before submitting; staff will verify the complaint.</p>';
  card.innerHTML = `<div class="ai-review-heading"><b>AI generated details — review before submitting</b><span class="priority ${escapeHtml(item.severity)}">${escapeHtml(item.severity)}</span></div>${criticalAlert}<div class="result-grid"><div><small>Category</small><strong>${escapeHtml(item.category)} · ${escapeHtml(item.subcategory)}</strong></div><div><small>Suggested department</small><strong>${escapeHtml(item.department)}</strong></div><div><small>Evidence sources</small><strong>${escapeHtml(item.evidence_sources.join(', ') || 'No readable evidence')}</strong></div><div><small>Mode / signal</small><strong>${escapeHtml(modeLabel)} · ${Number(item.confidence).toFixed(2)} (not accuracy)</strong></div></div><p class="result-summary">${escapeHtml(item.summary)}</p>${evidenceText}<p class="micro-copy">${escapeHtml(confInfo.explanation || '')} ${escapeHtml(item.processing_notes.join(' · '))}</p>${reviewNote}`;
}

function clearAIReview() {
  $('#ai-preview').classList.add('hidden');
  $('#ai-preview').replaceChildren();
}

$('#complaint-form').elements.description.addEventListener('input', () => { clearAIReview(); updateOfflineEmergencyInline(); });
$('#complaint-form').addEventListener('input', scheduleActiveDraftSave);
$('#complaint-form').addEventListener('change', scheduleActiveDraftSave);
$('#save-draft-btn')?.addEventListener('click', async () => {
  const fields = getComplaintFormFields();
  const saved = await queueComplaintLocally(fields, selectedAttachments, {
    idempotencyKey: editingQueueKey,
    status: 'pending',
  });
  if (saved) {
    showMessage(`Draft ${saved.idempotencyKey} saved locally on this device (not submitted to railway staff yet).`, 'success');
  }
});
$('#analyze-btn').addEventListener('click', async () => {
  const description = $('#complaint-form').elements.description.value.trim();
  if (!description && selectedAttachments.length === 0) {
    showMessage('Enter a complaint description or attach at least one file.', 'error');
    return;
  }
  if (analysisInProgress) return;
  analysisInProgress = true;
  const button = $('#analyze-btn');
  button.disabled = true;
  button.textContent = 'Analyzing…';
  const body = new FormData();
  body.append('description', description);
  selectedAttachments.forEach(file => body.append('files', file, file.name));
  try {
    const result = await api('/api/complaints/analyse', {method:'POST', body});
    renderAIReview(result);
  } catch (error) {
    showMessage(`AI review could not be completed: ${error.message}. You can still submit for manual review.`, 'error');
  } finally {
    analysisInProgress = false;
    button.disabled = false;
    button.textContent = 'Review AI details';
  }
});

function renderAttachmentPreviews() {
  attachmentPreviewUrls.forEach(url => URL.revokeObjectURL(url));
  attachmentPreviewUrls = [];
  const list = $('#attachment-list');
  list.classList.toggle('hidden', selectedAttachments.length === 0);
  list.innerHTML = selectedAttachments.map((file, index) => {
    const ext = file.name.split('.').pop().toLowerCase();
    const kind = ['jpg','jpeg','png','webp'].includes(ext) ? 'image' : ['mp4','mov','avi','mkv'].includes(ext) ? 'video' : 'audio';
    const url = URL.createObjectURL(file);
    attachmentPreviewUrls.push(url);
    const preview = kind === 'image' ? `<img src="${url}" alt="Preview of ${escapeHtml(file.name)}"/>` : kind === 'video' ? `<video src="${url}" controls preload="metadata"></video>` : `<audio src="${url}" controls preload="metadata"></audio>`;
    return `<div class="attachment-preview-card"><div class="attachment-preview-media">${preview}</div><div class="attachment-preview-info"><b title="${escapeHtml(file.name)}">${escapeHtml(file.name)}</b><small>${(file.size / 1024 / 1024).toFixed(2)} MB</small></div><button type="button" class="attachment-remove" data-remove-attachment="${index}" aria-label="Remove ${escapeHtml(file.name)}">Remove</button></div>`;
  }).join('');
  list.querySelectorAll('[data-remove-attachment]').forEach(button => button.addEventListener('click', () => {
    selectedAttachments.splice(Number(button.dataset.removeAttachment), 1);
    clearAIReview();
    renderAttachmentPreviews();
    scheduleActiveDraftSave();
  }));
}

$('#media-file').addEventListener('change', event => {
  const incoming = Array.from(event.target.files || []);
  event.target.value = '';
  const validationErr = window.RailMadadOffline
    ? window.RailMadadOffline.validateAttachments([...selectedAttachments, ...incoming], maxAttachmentBytes)
    : '';
  if (validationErr) {
    showMessage(validationErr, 'error');
    return;
  }
  selectedAttachments.push(...incoming);
  clearAIReview();
  $('#submit-message').classList.add('hidden');
  renderAttachmentPreviews();
  scheduleActiveDraftSave();
});

$('#complaint-form').addEventListener('submit', async (event) => {
  event.preventDefault();
  if (submissionInProgress) return;
  const form = event.currentTarget;
  const fields = getComplaintFormFields();
  if (!fields.description.trim() && selectedAttachments.length === 0) {
    showMessage('Enter a complaint description or attach at least one file.', 'error');
    return;
  }
  const validationErr = window.RailMadadOffline
    ? window.RailMadadOffline.validateAttachments(selectedAttachments, maxAttachmentBytes)
    : '';
  if (validationErr) {
    showMessage(validationErr, 'error');
    return;
  }
  submissionInProgress = true;
  const button = $('#submit-btn');
  button.disabled = true;
  $('#result-card').classList.add('hidden');
  const activeKey = editingQueueKey || window.RailMadadOffline.generateIdempotencyKey();

  if (!navigator.onLine || offlineModeActive || !passengerSignedIn) {
    try {
      const saved = await queueComplaintLocally(fields, selectedAttachments, {
        idempotencyKey: activeKey,
        status: 'pending',
        lastError: !passengerSignedIn && navigator.onLine ? 'Sign in with your passenger account to submit this queued draft.' : null,
      });
      if (saved) {
        showMessage(
          `Saved offline as draft ${saved.idempotencyKey} on this device. It has NOT reached railway staff yet and will sync automatically when you are online and signed in.`,
          'success'
        );
      }
    } finally {
      submissionInProgress = false;
      button.disabled = false;
      updateOfflineBanner();
    }
    return;
  }

  button.textContent = 'Submitting…';
  const expectedEmail = currentPassengerEmail;
  const formData = buildComplaintFormData(fields, selectedAttachments, activeKey, expectedEmail);
  try {
    const res = await fetch('/api/complaints', {
      method: 'POST',
      headers: {
        'Idempotency-Key': activeKey,
        'X-Expected-Passenger-Email': expectedEmail,
      },
      body: formData,
    });
    const result = await res.json().catch(() => ({}));
    if (!res.ok) {
      const detail = Array.isArray(result.detail) ? result.detail.map(item => item.msg || 'Invalid value').join('. ') : result.detail;
      if (res.status === 401) {
        const queued = await queueComplaintLocally(fields, selectedAttachments, {
          idempotencyKey: activeKey,
          status: 'failed',
          errorCode: 'expired_session',
          lastError: 'Your passenger session expired before upload finished. Draft saved locally — sign in again and click Retry.',
        });
        setPassengerView(false);
        if (queued) showMessage('Session expired. Your complaint and attachments were preserved in your local offline queue.', 'error');
        return;
      }
      throw new Error(detail || `Request failed (${res.status})`);
    }
    if (editingQueueKey) {
      await window.RailMadadOffline.deletePendingComplaint(editingQueueKey).catch(() => {});
    }
    await window.RailMadadOffline.clearActiveDraft().catch(() => {});
    editingQueueKey = null;
    selectedAttachments = [];
    form.reset();
    clearAIReview();
    renderAttachmentPreviews();
    renderDraftEditBanner();
    sessionSubmittedReceipts.unshift({
      serverComplaintId: result.complaint_id,
      idempotencyKey: activeKey,
      category: result.category || 'Complaint',
      submittedAt: new Date().toISOString(),
      replayed: res.headers.get('x-idempotency-replayed') === 'true',
    });
    renderResult(result);
    showMessage(`Complaint ${result.complaint_id} was registered on the server. Save this ID to track the complaint.`, 'success');
    await refreshOfflineQueuePanel();
  } catch (error) {
    if (!navigator.onLine || error instanceof TypeError) {
      const queued = await queueComplaintLocally(fields, selectedAttachments, {
        idempotencyKey: activeKey,
        status: 'pending',
        lastError: 'Network unavailable during submit — saved locally with duplicate protection.',
      });
      if (queued) {
        showMessage(`Network unavailable. Saved locally as ${queued.idempotencyKey} and ready to retry safely without duplicates.`, 'error');
      }
    } else {
      showMessage(error.message, 'error');
    }
  } finally {
    submissionInProgress = false;
    button.disabled = false;
    updateOfflineBanner();
  }
});

$('#pnr-lookup').addEventListener('click', async () => {
  const input = $('#pnr-value');
  const message = $('#journey-lookup-message');
  const button = $('#pnr-lookup');
  const pnr = input.value;
  if (!/^\d{10}$/.test(pnr)) {
    message.textContent = 'Enter exactly 10 digits, or leave the PNR blank and enter journey details manually.';
    return;
  }
  button.disabled = true;
  message.textContent = 'Checking journey information…';
  try {
    const result = await api('/api/journey/lookup', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({pnr})});
    const masked = result.pnr_masked ? ` PNR ${result.pnr_masked}.` : '';
    message.textContent = result.message + masked;
    message.classList.toggle('mock-journey-warning', result.is_mock);
    if (result.available) {
      for (const field of ['train_number','train_name','journey_date','coach_number','seat_number','journey_from','journey_to']) {
        const control = $('#complaint-form').elements[field];
        if (control && result[field] && !control.value.trim()) control.value = result[field];
      }
    }
  } catch (error) {
    message.textContent = `${error.message} Enter journey details manually.`;
  } finally {
    input.value = '';
    button.disabled = false;
  }
});

function renderBars(container, items, className = 'bar-fill') {
  if (!items.length) { container.className = 'bar-list empty-state'; container.textContent = 'No complaints yet.'; return; }
  container.className = 'bar-list';
  const max = Math.max(...items.map(x => x.count), 1);
  container.innerHTML = items.map(item => `<div class="bar-row"><span>${escapeHtml(item.label)}</span><div class="bar-track"><div class="${className}" style="width:${(item.count/max)*100}%"></div></div><b class="bar-count">${item.count}</b></div>`).join('');
}

function renderSeverity(items, target = $('#severity-chart')) {
  const container = target;
  if (!items.length) { container.className = 'severity-list empty-state'; container.textContent = 'No complaints yet.'; return; }
  container.className = 'severity-list';
  const order = ['Critical','High','Medium','Low'];
  const sorted = [...items].sort((a,b) => order.indexOf(a.label)-order.indexOf(b.label));
  container.innerHTML = sorted.map(item => `<div class="severity-row"><span class="severity-label"><i class="severity-dot ${escapeHtml(item.label)}"></i>${escapeHtml(item.label)}</span><b>${item.count}</b></div>`).join('');
}

function renderCorrectionPanel(item) {
  const origCat = item.ai_predicted_category || item.category;
  const origSub = item.ai_predicted_subcategory || item.subcategory;
  const origSev = item.ai_predicted_severity || item.severity;
  const origDept = item.ai_predicted_department || item.department;
  const correctionMeta = item.corrected_by
    ? `<p class="micro-copy"><b>Last reviewed by:</b> ${escapeHtml(item.corrected_by)}${item.corrected_at ? ` · ${escapeHtml(new Date(item.corrected_at).toLocaleString())}` : ''} · <b>Reason:</b> ${escapeHtml(item.correction_reason || '—')}</p>`
    : '';
  const comparison = `<div class="hitl-comparison">
    <div class="hitl-box"><small>Original AI prediction</small><b>${escapeHtml(origCat)} · ${escapeHtml(origSub)}</b><span>${escapeHtml(origSev)} · ${escapeHtml(origDept)} · Conf: ${Number(item.ai_confidence || 0).toFixed(2)}</span></div>
    <div class="hitl-box"><small>${item.ai_corrected ? 'Corrected classification' : 'Current classification'}</small><b>${escapeHtml(item.category)} · ${escapeHtml(item.subcategory)}</b><span>${escapeHtml(item.severity)} · ${escapeHtml(item.department)} · Priority ${escapeHtml(item.priority_score)}</span></div>
  </div>${correctionMeta}`;
  if (staffRole === 'viewer' || item.status === 'Closed') return comparison;
  const wasCritical = item.severity === 'Critical' || origSev === 'Critical';
  const catOptions = (categoryNames.length ? categoryNames : [item.category]).map(c => `<option value="${escapeHtml(c)}" ${c===item.category?'selected':''}>${escapeHtml(c)}</option>`).join('');
  const deptOptions = (departmentNames.length ? departmentNames : [item.department]).map(d => `<option value="${escapeHtml(d)}" ${d===item.department?'selected':''}>${escapeHtml(d)}</option>`).join('');
  const sevOptions = ['Critical','High','Medium','Low'].map(s => {
    const disabled = (wasCritical && s !== 'Critical' && staffRole !== 'admin') ? 'disabled' : '';
    return `<option value="${s}" ${s===item.severity?'selected':''} ${disabled}>${s}</option>`;
  }).join('');
  const criticalConfirm = (wasCritical && staffRole === 'admin')
    ? '<label class="hitl-downgrade-confirm"><input type="checkbox" name="confirm_critical_downgrade" /> Confirm safety verification to downgrade a Critical complaint</label>'
    : (wasCritical ? '<p class="micro-copy">Critical complaints can only be downgraded by an administrator after safety verification.</p>' : '');
  return `${comparison}<form class="hitl-form" data-correction-form="${escapeHtml(item.complaint_id)}">
    <div class="hitl-form-grid">
      <label>Category<select name="category" required>${catOptions}</select></label>
      <label>Subcategory<input name="subcategory" value="${escapeHtml(item.subcategory)}" required minlength="2" maxlength="100" /></label>
      <label>Severity<select name="severity" required>${sevOptions}</select></label>
      <label>Department<select name="department" required>${deptOptions}</select></label>
    </div>
    <label class="full-field">Correction reason (required)<input name="reason" placeholder="Short reason for correction or verification (min 5 chars)" required minlength="5" maxlength="500" /></label>
    ${criticalConfirm}
    <div class="hitl-form-actions"><button type="submit" class="update-btn">Save AI correction</button><span class="micro-copy hitl-feedback" role="status"></span></div>
  </form>`;
}

function renderComplaints(items) {
  const tbody = $('#complaint-rows');
  if (!items.length) { tbody.innerHTML = '<tr><td colspan="8" class="empty-state">No complaints match these filters.</td></tr>'; return; }
  const transitions = {'Submitted':['Under Review','Assigned','Escalated'],'Assigned':['Under Review','In Progress','Escalated'],'Under Review':['Assigned','In Progress','Resolved','Escalated'],'In Progress':['Under Review','Resolved','Escalated'],'Escalated':['Under Review','Assigned','In Progress','Resolved'],'Resolved':['In Progress','Closed'],'Closed':[]};
  tbody.innerHTML = items.map(item => {
    const attachmentCount = (item.attachments || []).length;
    const toggleLabel = attachmentCount ? `Review & evidence (${attachmentCount})` : 'Review / correct';
    const badges = [
      item.ai_corrected ? '<span class="hitl-badge corrected">AI corrected</span>' : '',
      (!item.human_reviewed && item.manual_review_required) ? '<span class="hitl-badge review">Needs review</span>' : '',
      item.reopen_count > 0 ? `<span class="hitl-badge review">Reopened (${Number(item.reopen_count)})</span>` : '',
      (item.status === 'Resolved' && item.passenger_confirmation_status === 'pending') ? '<span class="hitl-badge incident">Awaiting confirmation</span>' : '',
      item.incident_group ? `<span class="hitl-badge incident">${escapeHtml(item.incident_group.incident_id)} · ${item.incident_group.affected_passengers_count} pax</span>` : '',
      item.pending_duplicate_count > 0 ? `<span class="hitl-badge review">Duplicate? (${item.pending_duplicate_count})</span>` : '',
    ].filter(Boolean).join('');
    const allowedNext = (transitions[item.status] || []).filter(s => !(item.status === 'Resolved' && item.passenger_confirmation_status === 'pending' && s === 'Closed'));
    const etaBadge = renderResolutionEstimateBadge(item);
    const slaBadge = renderSlaBadge(item);
    const metaPills = [slaBadge, item.sla_escalated_at ? '<span class="hitl-badge review">Auto-escalated</span>' : '', etaBadge].filter(Boolean).join(' ');
    return `<tr>
    <td>${escapeHtml(item.complaint_id)}</td>
    <td><b>${escapeHtml(item.category)}</b> ${badges}<br><span>${escapeHtml(item.subcategory)}</span><br><span>${escapeHtml((item.description || item.ai_summary || '').slice(0, 66))}${(item.description || '').length > 66 ? '…' : ''}</span><div class="evidence-row-actions"><button type="button" class="evidence-toggle" data-toggle-details="${escapeHtml(item.complaint_id)}" data-toggle-label="${escapeHtml(toggleLabel)}" aria-expanded="false">${escapeHtml(toggleLabel)}</button></div></td>
    <td>${escapeHtml(item.train_number || '—')} / ${escapeHtml(item.coach_number || '—')}</td>
    <td><span class="priority ${escapeHtml(item.severity)}">${escapeHtml(item.severity)}</span>${metaPills ? `<div class="sla-cell-meta">${metaPills}</div>` : ''}</td>
    <td>${escapeHtml(item.department)}</td>
    <td>${staffRole === 'admin' ? `<select class="assignee-select" data-assignment-id="${escapeHtml(item.complaint_id)}"><option value="">Unassigned</option>${staffUsers.filter(user => user.role==='staff' && user.enabled && user.available && user.department===item.department).map(user => `<option value="${escapeHtml(user.username)}" ${user.username===item.assigned_to?'selected':''}>${escapeHtml(user.username)}</option>`).join('')}</select>` : escapeHtml(item.assigned_to || 'Unassigned')}</td>
    <td>${staffRole === 'viewer' ? escapeHtml(item.status) : `<select class="status-select" data-status-id="${escapeHtml(item.complaint_id)}"><option value="${escapeHtml(item.status)}">${escapeHtml(item.status)}</option>${allowedNext.map(s => `<option>${escapeHtml(s)}</option>`).join('')}</select>`}</td>
    <td>${staffRole === 'viewer' ? '' : `<button class="update-btn" data-update-id="${escapeHtml(item.complaint_id)}">Save</button>`}</td>
  </tr>
  <tr class="complaint-detail-row hidden" data-detail-for="${escapeHtml(item.complaint_id)}"><td colspan="8"></td></tr>`;
  }).join('');
  tbody.querySelectorAll('[data-toggle-details]').forEach(button => button.addEventListener('click', () => {
    const id = button.dataset.toggleDetails;
    const detailRow = tbody.querySelector(`[data-detail-for="${CSS.escape(id)}"]`);
    if (!detailRow) return;
    const opening = detailRow.classList.contains('hidden');
    detailRow.classList.toggle('hidden', !opening);
    button.setAttribute('aria-expanded', opening ? 'true' : 'false');
    button.textContent = opening ? 'Hide details' : (button.dataset.toggleLabel || 'Review / correct');
    if (opening && !detailRow.dataset.rendered) {
      const rowItem = items.find(row => row.complaint_id === id);
      const cell = detailRow.querySelector('td');
      if (rowItem && cell) {
        const evidenceHtml = (rowItem.attachments && rowItem.attachments.length) ? renderEvidenceViewer(rowItem.complaint_id, rowItem.attachments) : '';
        const slaLine = rowItem.sla_deadline
          ? `<p class="micro-copy"><b>SLA target:</b> ${escapeHtml(new Date(rowItem.sla_deadline).toLocaleString())} · ${renderSlaBadge(rowItem)}${rowItem.sla_escalation_reason ? ` · <b>Escalation reason:</b> ${escapeHtml(rowItem.sla_escalation_reason)}` : ''}</p>`
          : '';
        cell.innerHTML = `<div class="complaint-detail-panel"><p class="result-summary"><b>Full description:</b> ${escapeHtml(rowItem.description || rowItem.ai_summary || 'No text description provided.')}</p>${slaLine}${renderResolutionEstimateBlock(rowItem, { forPassenger: false })}${renderResolutionHistory(rowItem)}<div class="incident-detail-slot"><p class="micro-copy">Checking incident grouping and duplicate suggestions…</p></div>${renderCorrectionPanel(rowItem)}${renderStaffResolutionPanel(rowItem)}${evidenceHtml}</div>`;
        bindEvidenceViewer(cell);
        loadComplaintDuplicates(rowItem.complaint_id, cell.querySelector('.incident-detail-slot'));
        const resolveForm = cell.querySelector('[data-resolve-form]');
        if (resolveForm) {
          resolveForm.addEventListener('submit', async (event) => {
            event.preventDefault();
            const fd = new FormData(resolveForm);
            const submitBtn = resolveForm.querySelector('button[type="submit"]');
            const feedbackEl = resolveForm.querySelector('.resolve-feedback');
            submitBtn.disabled = true;
            feedbackEl.textContent = 'Saving verified resolution…';
            try {
              const propagateBox = resolveForm.querySelector('input[name="propagate_to_incident"]');
              fd.set('propagate_to_incident', propagateBox && propagateBox.checked ? 'true' : 'false');
              const res = await fetch(`/api/complaints/${encodeURIComponent(id)}/resolve`, { method: 'POST', body: fd });
              const data = await res.json().catch(() => ({}));
              if (!res.ok) throw new Error(data.detail || 'Could not resolve complaint');
              await refreshDashboard();
            } catch (error) {
              feedbackEl.textContent = error.message;
              submitBtn.disabled = false;
            }
          });
        }
        const form = cell.querySelector('[data-correction-form]');
        if (form) {
          form.addEventListener('submit', async (event) => {
            event.preventDefault();
            const fd = new FormData(form);
            const submitBtn = form.querySelector('button[type="submit"]');
            const feedbackEl = form.querySelector('.hitl-feedback');
            submitBtn.disabled = true;
            feedbackEl.textContent = 'Saving correction…';
            try {
              await api(`/api/complaints/${encodeURIComponent(id)}/correction`, {
                method: 'PATCH',
                headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({
                  category: fd.get('category'),
                  subcategory: fd.get('subcategory'),
                  severity: fd.get('severity'),
                  department: fd.get('department'),
                  reason: fd.get('reason'),
                  confirm_critical_downgrade: fd.get('confirm_critical_downgrade') === 'on',
                }),
              });
              await refreshDashboard();
            } catch (error) {
              feedbackEl.textContent = error.message;
              submitBtn.disabled = false;
            }
          });
        }
        detailRow.dataset.rendered = '1';
      }
    }
  }));
  tbody.querySelectorAll('[data-update-id]').forEach(button => button.addEventListener('click', async () => {
    const id = button.dataset.updateId;
    const select = tbody.querySelector(`[data-status-id="${CSS.escape(id)}"]`);
    if (select && select.value === 'Resolved') {
      const toggleBtn = tbody.querySelector(`[data-toggle-details="${CSS.escape(id)}"]`);
      const detailRow = tbody.querySelector(`[data-detail-for="${CSS.escape(id)}"]`);
      if (toggleBtn && detailRow && detailRow.classList.contains('hidden')) toggleBtn.click();
      const noteInput = detailRow?.querySelector('[data-resolve-form] textarea[name="resolution_note"]');
      const feedbackEl = detailRow?.querySelector('[data-resolve-form] .resolve-feedback');
      if (feedbackEl) feedbackEl.textContent = 'Enter a resolution note and optionally attach proof before marking Resolved.';
      noteInput?.focus();
      return;
    }
    button.disabled = true; button.textContent = '…';
    try {
      await api(`/api/complaints/${encodeURIComponent(id)}/status`, {method:'PATCH', headers:{'Content-Type':'application/json'}, body:JSON.stringify({status:select.value,human_reviewed:true})});
      await refreshDashboard();
    } catch (error) { alert(error.message); }
    finally { button.disabled = false; button.textContent = 'Save'; }
  }));
  tbody.querySelectorAll('[data-assignment-id]').forEach(select => select.addEventListener('change', async () => {
    const id = select.dataset.assignmentId;
    select.disabled = true;
    try {
      const rowItem = items.find(item => item.complaint_id === id);
      await api(`/api/complaints/${encodeURIComponent(id)}/assignment`, {method:'PATCH',headers:{'Content-Type':'application/json'},body:JSON.stringify({assigned_to:select.value || null, department:rowItem.department})});
      await refreshDashboard();
    } catch (error) { alert(error.message); await refreshDashboard(); }
  }));
}

function renderAudit(items) {
  const list = $('#audit-list');
  list.innerHTML = items.length ? items.map(item => {
    let details = {};
    try { details = JSON.parse(item.details || '{}'); } catch (_) {}
    let summary = `changed <b>${escapeHtml(item.complaint_id || 'record')}</b> to <b>${escapeHtml(details.status || item.action)}</b>`;
    if (item.action === 'complaint_ai_corrected' && details.to) {
      summary = `corrected AI on <b>${escapeHtml(item.complaint_id || 'record')}</b> → <b>${escapeHtml(details.to.category || '')} / ${escapeHtml(details.to.severity || '')}</b>`;
    } else if (item.action === 'reviewed_data_exported') {
      summary = `exported <b>${escapeHtml(String(details.count ?? 0))}</b> reviewed records (${escapeHtml(details.format || 'json')})`;
    } else if (item.action === 'complaint_sla_escalated') {
      summary = `auto-escalated <b>${escapeHtml(item.complaint_id || 'record')}</b> (SLA ${escapeHtml(details.severity || '')} expired)`;
    } else if (item.action === 'sla_policy_updated') {
      summary = 'updated prototype <b>SLA deadline targets</b>';
    } else if (item.action === 'incident_group_confirmed') {
      summary = `grouped <b>${escapeHtml(item.complaint_id || 'record')}</b> into <b>${escapeHtml(details.incident_id || 'incident')}</b>`;
    } else if (item.action === 'duplicate_suggestion_rejected') {
      summary = `rejected duplicate match for <b>${escapeHtml(item.complaint_id || 'record')}</b>`;
    } else if (item.action === 'complaint_resolved') {
      summary = `resolved <b>${escapeHtml(item.complaint_id || 'record')}</b> (cycle ${escapeHtml(String(details.resolution_cycle ?? 1))})`;
    } else if (item.action === 'complaint_resolution_accepted') {
      summary = `accepted resolution for <b>${escapeHtml(item.complaint_id || 'record')}</b>`;
    } else if (item.action === 'complaint_incident_resolution_propagated') {
      summary = `resolved linked complaint <b>${escapeHtml(item.complaint_id || 'record')}</b> via ${escapeHtml(details.incident_id || 'incident')}`;
    } else if (item.action === 'complaint_reopened_by_passenger') {
      summary = `reopened <b>${escapeHtml(item.complaint_id || 'record')}</b>`;
    } else if (item.action === 'maintenance_recommendation_acknowledged' || item.action === 'maintenance_recommendation_dismissed') {
      summary = `${escapeHtml(details.status || 'reviewed')} maintenance alert <b>${escapeHtml(details.recommendation_key || 'record')}</b>`;
    }
    return `<div class="audit-item"><span><b>${escapeHtml(item.actor)}</b> ${summary}</span><small>${escapeHtml(new Date(item.created_at).toLocaleString())}</small></div>`;
  }).join('') : 'No staff actions recorded.';
}

async function loadComplaintDuplicates(complaintId, slot) {
  if (!slot) return;
  try {
    const data = await api(`/api/complaints/${encodeURIComponent(complaintId)}/duplicates`);
    const group = data.incident_group;
    const suggestions = data.suggestions || [];
    const groupHtml = group
      ? `<div class="incident-box"><strong>Shared incident: ${escapeHtml(group.incident_id)} (${escapeHtml(group.status)})</strong><small>${escapeHtml(group.title)} · Affected passengers: <b>${group.affected_passengers_count}</b> · Related complaints: <b>${group.related_complaints_count}</b> (${escapeHtml((group.related_complaint_ids || []).join(', '))})</small></div>`
      : '';
    const sugHtml = suggestions.length
      ? `<div class="duplicate-list">${suggestions.map(s => `<div class="duplicate-card"><div><b>Candidate ${escapeHtml(s.other_complaint_id)}</b> (${escapeHtml(s.other_status)}) · ${escapeHtml(s.other_category)} / ${escapeHtml(s.other_subcategory)} · Train ${escapeHtml(s.other_train_number || '—')} / Coach ${escapeHtml(s.other_coach_number || '—')} · Score ${Math.round(Number(s.similarity_score || 0) * 100)}%<div class="duplicate-reasons">${(s.match_reasons || []).map(r => `<span>${escapeHtml(r)}</span>`).join('')}</div></div>${s.status === 'pending' && staffRole !== 'viewer' ? `<div class="duplicate-actions"><button type="button" class="update-btn" data-confirm-dup="${s.id}">Confirm group</button><button type="button" class="attachment-remove" data-reject-dup="${s.id}">Reject</button></div>` : `<span class="hitl-badge ${s.status === 'confirmed' ? 'corrected' : ''}">${escapeHtml(s.status)}</span>`}</div>`).join('')}</div>`
      : (group ? '' : '<p class="micro-copy">No duplicate incident suggestions for this complaint.</p>');
    slot.innerHTML = groupHtml + sugHtml;
    slot.querySelectorAll('[data-confirm-dup]').forEach(btn => btn.addEventListener('click', async () => {
      btn.disabled = true;
      try {
        await api(`/api/complaints/${encodeURIComponent(complaintId)}/duplicates/${btn.dataset.confirmDup}/confirm`, { method: 'POST' });
        await refreshDashboard();
      } catch (error) { alert(error.message); btn.disabled = false; }
    }));
    slot.querySelectorAll('[data-reject-dup]').forEach(btn => btn.addEventListener('click', async () => {
      btn.disabled = true;
      try {
        await api(`/api/complaints/${encodeURIComponent(complaintId)}/duplicates/${btn.dataset.rejectDup}/reject`, { method: 'POST' });
        await refreshDashboard();
      } catch (error) { alert(error.message); btn.disabled = false; }
    }));
  } catch (error) {
    slot.innerHTML = `<p class="micro-copy">${escapeHtml(error.message)}</p>`;
  }
}

async function refreshDashboard() {
  $('#dashboard-message').textContent = 'Loading dashboard data…';
  $('#dashboard-message').className = 'dashboard-message';
  try {
    const reviewQueueParam = staffRole === 'admin' ? `&review_queue=${encodeURIComponent($('#filter-review-queue')?.value || '')}` : '';
    const slaOverdueParam = `&sla_overdue=${encodeURIComponent($('#filter-sla')?.value || '')}`;
    const groupingParam = `&grouping=${encodeURIComponent($('#filter-grouping')?.value || '')}`;
    const [metrics, complaints, audit] = await Promise.all([
      api('/api/analytics'),
      api(`/api/complaints?paginated=true&page=${dashboardPage}&page_size=20&q=${encodeURIComponent($('#filter-search').value)}&status=${encodeURIComponent($('#filter-status').value)}&severity=${encodeURIComponent($('#filter-severity').value)}&category=${encodeURIComponent($('#filter-category').value)}&department=${encodeURIComponent($('#filter-department').value)}&unassigned=${$('#filter-unassigned').value}${slaOverdueParam}${groupingParam}${reviewQueueParam}`),
      api('/api/audit?limit=20')
    ]);
    $('#metric-total').textContent = metrics.total_complaints;
    $('#metric-pending').textContent = metrics.pending_complaints;
    $('#metric-assigned').textContent = metrics.assigned_complaints;
    $('#metric-progress').textContent = metrics.in_progress_complaints;
    $('#metric-resolved').textContent = metrics.resolved_complaints;
    $('#metric-critical').textContent = metrics.critical_complaints;
    $('#metric-overdue').textContent = metrics.sla_overdue_complaints ?? metrics.overdue_complaints;
    $('#metric-resolution-time').textContent = metrics.average_resolution_hours == null ? '—' : `${metrics.average_resolution_hours} h`;
    const estStats = metrics.resolution_estimate_metrics || {};
    $('#metric-resolution-time').title = estStats.median_resolution_hours != null
      ? `Median: ${estStats.median_resolution_hours} h · IQR: ${estStats.p25_resolution_hours ?? '—'}–${estStats.p75_resolution_hours ?? '—'} h (${estStats.valid_historical_samples} valid historical samples, ${estStats.excluded_historical_records} excluded)`
      : '';
    $('#metric-rate').textContent = `${metrics.resolution_rate_percent}%`;
    renderBars($('#category-chart'), metrics.category_breakdown);
    renderSeverity(metrics.severity_breakdown);
    renderBars($('#department-chart'), metrics.department_breakdown);
    renderBars($('#workload-chart'), metrics.staff_workload.map(item => ({label:`${item.username}${item.department ? ` · ${item.department}` : ''}${item.enabled ? '' : ' (disabled)'}`, count:item.active_complaints})));
    renderSeverity(metrics.feedback_sentiment || [], $('#feedback-chart'));
    $('#satisfaction-caption').textContent = metrics.satisfaction_percent == null ? 'No classified feedback yet' : `${metrics.satisfaction_percent}% positive sentiment across ${metrics.feedback_count} feedback responses`;
    const reviewStats = metrics.ai_review_metrics || {};
    $('#correction-caption').textContent = `Reviewed: ${reviewStats.human_reviewed_complaints || 0} · Corrected: ${reviewStats.corrected_complaints || 0} (${reviewStats.correction_rate_percent ?? 0}%) · Needs review: ${reviewStats.low_confidence_unreviewed || 0}`;
    renderBars($('#correction-chart'), reviewStats.field_change_breakdown || []);
    renderComplaints(complaints.items);
    dashboardPages = complaints.pages;
    $('#page-label').textContent = `Page ${complaints.page} of ${dashboardPages} · ${complaints.total} complaints`;
    $('#page-prev').disabled = complaints.page <= 1;
    $('#page-next').disabled = complaints.page >= dashboardPages;
    renderAudit(audit);
    const maintWindow = $('#maintenance-window')?.value || '30';
    const showDismissed = $('#maintenance-show-dismissed')?.checked ?? true;
    let maintData = metrics.maintenance_intelligence || null;
    if (maintWindow !== '30' || !showDismissed) {
      maintData = await api(`/api/maintenance/recommendations?window_days=${encodeURIComponent(maintWindow)}&include_dismissed=${showDismissed ? 'true' : 'false'}`);
    }
    renderMaintenanceIntelligence(maintData);
    const incMetrics = metrics.incident_metrics || {};
    const incCaption = $('#incident-stats-caption');
    if (incCaption) {
      incCaption.textContent = `Active groups: ${incMetrics.active_incident_groups || 0} · Grouped complaints: ${incMetrics.grouped_complaints || 0} · Pending matches: ${incMetrics.pending_duplicate_suggestions || 0}`;
    }
    const incList = $('#incident-groups-list');
    if (incList) {
      const topInc = incMetrics.top_incidents || [];
      incList.innerHTML = topInc.length
        ? topInc.map(g => `<div class="recurring-item"><span><b>${escapeHtml(g.incident_id)}</b> (${escapeHtml(g.status)}) · ${escapeHtml(g.category)} · Train ${escapeHtml(g.train_number)} / Coach ${escapeHtml(g.coach_number)}</span><strong>${g.affected_passengers} pax · ${g.complaint_count} complaints</strong></div>`).join('')
        : 'No grouped incidents yet.';
    }
    $('#dashboard-message').textContent = complaints.total ? '' : 'No complaints match the current filters.';
    $('#dashboard-message').className = 'dashboard-message';
  } catch (error) {
    $('#dashboard-message').textContent = `Dashboard data could not be loaded: ${error.message}`;
    $('#dashboard-message').className = 'dashboard-message error';
  }
}

function renderNotifications(container, items) {
  if (!container) return;
  const unread = items.filter(item => !item.is_read).length;
  container.innerHTML = `<div class="notification-heading"><strong>Notifications</strong><small>${unread} unread</small></div>` + (items.length ? `<div class="notification-list">${items.map(item => `<div class="notification-item ${item.is_read ? 'read' : 'unread'}"><div><b>${escapeHtml(item.title)}</b><span>${escapeHtml(item.message)}</span><small>${escapeHtml(item.complaint_id)} · ${escapeHtml(new Date(item.created_at).toLocaleString())}</small></div>${item.is_read ? '' : `<button type="button" class="update-btn" data-read-notification="${item.id}">Mark read</button>`}</div>`).join('')}</div>` : '<p class="micro-copy">No notifications yet.</p>');
  container.querySelectorAll('[data-read-notification]').forEach(button => button.addEventListener('click', async () => {
    button.disabled = true;
    try {
      await api(`/api/notifications/${button.dataset.readNotification}/read`, {method:'PATCH'});
      await refreshNotifications();
    } catch (_) { button.disabled = false; }
  }));
}

async function refreshNotifications() {
  if (!staffRole && !passengerSignedIn) return;
  try {
    const items = await api('/api/notifications?limit=20');
    renderNotifications(staffRole ? $('#staff-notification-panel') : $('#passenger-notification-panel'), items);
  } catch (_) {}
}

function startNotificationPolling() {
  if (notificationTimer) clearInterval(notificationTimer);
  notificationTimer = setInterval(refreshNotifications, 15000);
  refreshNotifications();
}

$('#refresh-btn').addEventListener('click', refreshDashboard);
['#maintenance-window','#maintenance-show-dismissed'].forEach(selector => $(selector)?.addEventListener('change', reloadMaintenanceIntelligence));

function renderMaintenanceIntelligence(maint) {
  const flaggedEl = $('#flagged-coaches-list');
  const recEl = $('#recurring-list');
  const captionEl = $('#maintenance-summary-caption');
  if (!recEl) return;
  if (!maint) {
    if (flaggedEl) flaggedEl.innerHTML = '';
    recEl.innerHTML = 'No recurring maintenance issues detected yet.';
    return;
  }
  const summary = maint.summary || {};
  if (captionEl) {
    captionEl.textContent = `${maint.window_days}-day window · ${summary.open_recommendations || 0} open · ${summary.flagged_coaches_count || 0} flagged coaches · ${summary.distinct_incidents || 0} incidents (${summary.affected_passengers || 0} pax).`;
  }
  if (flaggedEl) {
    const flagged = maint.flagged_coaches || [];
    flaggedEl.innerHTML = flagged.length
      ? `<div class="maint-subhead"><strong>Coaches flagged for inspection</strong><small>${flagged.length} coach${flagged.length === 1 ? '' : 'es'} crossing rule thresholds</small></div>` + flagged.map(fc => `<div class="flagged-coach-card"><div><b>Train ${escapeHtml(fc.train_number)} · Coach ${escapeHtml(fc.coach_number)}</b> <span class="priority ${fc.coach_risk_score >= 75 ? 'Critical' : (fc.coach_risk_score >= 55 ? 'High' : 'Medium')}">Risk ${Number(fc.coach_risk_score)}/100</span><div class="maint-meta">${escapeHtml((fc.categories_affected || []).join(', '))} · ${fc.incident_count} distinct incident${fc.incident_count === 1 ? '' : 's'} · ${fc.affected_passengers} affected passenger${fc.affected_passengers === 1 ? '' : 's'}</div><small class="micro-copy">${escapeHtml((fc.flag_reasons || []).join(' · '))}</small></div></div>`).join('')
      : '';
  }
  const recs = maint.recommendations || [];
  if (!recs.length) {
    recEl.innerHTML = summary.dismissed_hidden ? `No open maintenance recommendations (${summary.dismissed_hidden} dismissed hidden).` : 'No recurring maintenance recommendations in this window.';
    return;
  }
  recEl.innerHTML = recs.map(rec => {
    const sb = rec.score_breakdown || {};
    const statusBadge = rec.retriggered_after_dismissal
      ? '<span class="hitl-badge review">Retriggered after dismissal</span>'
      : (rec.review_status === 'acknowledged'
          ? '<span class="hitl-badge corrected">Acknowledged</span>'
          : (rec.review_status === 'dismissed' ? '<span class="hitl-badge">Dismissed</span>' : ''));
    const dupNote = rec.grouped_duplicate_complaints > 0
      ? ` (${rec.complaint_count} total reports · ${rec.grouped_duplicate_complaints} grouped duplicate)`
      : '';
    const evidenceIds = (rec.recent_complaint_ids || []).join(', ');
    const groupIds = (rec.incident_group_ids || []).length ? ` · Groups: ${rec.incident_group_ids.join(', ')}` : '';
    const subStr = (rec.top_subcategories || []).map(s => `${s.subcategory} (${s.count})`).join(', ');
    const reviewNote = rec.review_reason
      ? `<p class="micro-copy"><b>Admin decision (${escapeHtml(rec.reviewed_by || 'admin')}):</b> ${escapeHtml(rec.review_reason)}</p>`
      : '';
    const actionForm = staffRole === 'admin'
      ? `<form class="maint-action-form" data-maint-key="${escapeHtml(rec.recommendation_key)}"><input name="reason" placeholder="Inspection work-order note or dismissal reason (min 5 chars)" required minlength="5" maxlength="500" /><button type="button" class="update-btn" data-maint-action="acknowledged">Acknowledge</button><button type="button" class="attachment-remove" data-maint-action="dismissed">Dismiss</button></form><small class="micro-copy maint-action-msg"></small>`
      : '';
    return `<div class="maint-card ${rec.review_status === 'dismissed' && !rec.retriggered_after_dismissal ? 'is-dismissed' : ''}">
      <div class="maint-head"><span><b>${escapeHtml(rec.category)}</b> (${escapeHtml(rec.problem_type || '')}) · Train ${escapeHtml(rec.train_number)} / Coach ${escapeHtml(rec.coach_number)} ${statusBadge}</span><span class="priority ${escapeHtml(rec.risk_level)}">Risk ${Number(rec.risk_score)}/100 · ${escapeHtml(rec.risk_level)}</span></div>
      <div class="maint-meta"><b>${rec.incident_count}</b> distinct incident${rec.incident_count === 1 ? '' : 's'} · <b>${rec.affected_passengers}</b> affected passenger${rec.affected_passengers === 1 ? '' : 's'}${escapeHtml(dupNote)} · ${rec.distinct_occurrence_dates} occurrence day${rec.distinct_occurrence_dates === 1 ? '' : 's'}</div>
      <div class="maint-meta">Score breakdown: Frequency ${Number(sb.frequency_score || 0)}/40 · Severity ${Number(sb.severity_score || 0)}/35 · Recurrence ${Number(sb.recurrence_score || 0)}/25</div>
      <p class="maint-rec"><b>Inspection recommendation:</b> ${escapeHtml(rec.recommendation)}</p>
      <p class="micro-copy"><b>Supporting evidence:</b> ${escapeHtml(subStr || 'N/A')} · IDs: ${escapeHtml(evidenceIds)}${escapeHtml(groupIds)}</p>
      ${reviewNote}${actionForm}
    </div>`;
  }).join('');
  recEl.querySelectorAll('[data-maint-action]').forEach(btn => btn.addEventListener('click', async () => {
    const form = btn.closest('.maint-action-form');
    const msg = form?.nextElementSibling;
    const reason = form?.elements.reason?.value.trim() || '';
    if (reason.length < 5) {
      if (msg) msg.textContent = 'Enter at least 5 characters explaining your inspection or dismissal decision.';
      return;
    }
    btn.disabled = true;
    try {
      await api('/api/admin/maintenance/recommendations/action', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({
          recommendation_key: form.dataset.maintKey,
          status: btn.dataset.maintAction,
          reason,
          window_days: Number($('#maintenance-window')?.value || 30),
        }),
      });
      await reloadMaintenanceIntelligence();
    } catch (error) {
      if (msg) msg.textContent = error.message;
      btn.disabled = false;
    }
  }));
}

async function reloadMaintenanceIntelligence() {
  if (!staffRole) return;
  try {
    const windowDays = $('#maintenance-window')?.value || '30';
    const showDismissed = $('#maintenance-show-dismissed')?.checked ?? true;
    const data = await api(`/api/maintenance/recommendations?window_days=${encodeURIComponent(windowDays)}&include_dismissed=${showDismissed ? 'true' : 'false'}`);
    renderMaintenanceIntelligence(data);
  } catch (_) {}
}
['#filter-status','#filter-severity','#filter-category','#filter-department','#filter-unassigned','#filter-sla','#filter-grouping','#filter-review-queue'].forEach(selector => $(selector)?.addEventListener('change', () => { dashboardPage = 1; refreshDashboard(); }));
['json','csv'].forEach(fmt => $(`#export-reviewed-${fmt}`)?.addEventListener('click', async () => {
  try {
    const response = await fetch(`/api/admin/reviewed-export?format=${fmt}`);
    if (!response.ok) {
      const data = await response.json().catch(() => ({}));
      throw new Error(data.detail || `Export failed (${response.status})`);
    }
    const blob = await response.blob();
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = url;
    link.download = `rail_madad_reviewed_data.${fmt}`;
    document.body.appendChild(link);
    link.click();
    link.remove();
    URL.revokeObjectURL(url);
  } catch (error) { alert(error.message); }
}));
$('#filter-search').addEventListener('input', () => {
  clearTimeout(searchDebounce);
  searchDebounce = setTimeout(() => { dashboardPage = 1; refreshDashboard(); }, 300);
});
$('#page-prev').addEventListener('click', () => { if (dashboardPage > 1) { dashboardPage -= 1; refreshDashboard(); } });
$('#page-next').addEventListener('click', () => { if (dashboardPage < dashboardPages) { dashboardPage += 1; refreshDashboard(); } });

function setStaffView(signedIn, username = '') {
  $('#staff')?.classList.toggle('hidden', !signedIn);
  $('#submit')?.classList.toggle('hidden', signedIn);
  $('#assistant')?.classList.toggle('hidden', signedIn);
  document.querySelectorAll('.dashboard-grid, .table-card, .recurring-card').forEach(el => el.classList.toggle('hidden', !signedIn));
  $('#staff-logout')?.classList.toggle('hidden', !signedIn);
  $('#staff-auth-message').textContent = signedIn ? `Signed in as ${username} · ${staffRole}.` : 'Sign in to view complaints and analytics.';
  $('#staff-user-admin').classList.toggle('hidden', !signedIn || staffRole !== 'admin');
  $('#staff-sla-admin')?.classList.toggle('hidden', !signedIn || staffRole !== 'admin');
  $('#staff-notification-panel').classList.toggle('hidden', !signedIn);
  $('#filter-unassigned').classList.toggle('hidden', !signedIn || staffRole !== 'admin');
  $('#filter-review-queue')?.classList.toggle('hidden', !signedIn || staffRole !== 'admin');
  $('#export-reviewed-actions')?.classList.toggle('hidden', !signedIn || staffRole !== 'admin');
  updateWorkspaceVisibility();
}

async function loadSlaPolicy() {
  if (staffRole !== 'admin') return;
  try {
    const data = await api('/api/sla/policy');
    const form = $('#sla-policy-form');
    if (form && data.deadlines_minutes) {
      for (const sev of ['Critical','High','Medium','Low']) {
        if (form.elements[sev] && data.deadlines_minutes[sev] != null) form.elements[sev].value = data.deadlines_minutes[sev];
      }
    }
    if (data.disclaimer) $('#sla-policy-disclaimer').textContent = `${data.disclaimer} Automatic escalation requires an external scheduler.`;
  } catch (_) {}
}

$('#sla-policy-form')?.addEventListener('submit', async event => {
  event.preventDefault();
  const fd = new FormData(event.currentTarget);
  const msg = $('#sla-policy-message');
  try {
    await api('/api/admin/sla-policy', {
      method: 'PUT',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({
        Critical: Number(fd.get('Critical')),
        High: Number(fd.get('High')),
        Medium: Number(fd.get('Medium')),
        Low: Number(fd.get('Low')),
      }),
    });
    msg.textContent = 'Saved prototype SLA targets for new complaints.';
  } catch (error) { msg.textContent = error.message; }
});

$('#sla-run-btn')?.addEventListener('click', async () => {
  const btn = $('#sla-run-btn');
  const msg = $('#sla-policy-message');
  btn.disabled = true;
  try {
    const res = await api('/api/admin/sla/run', {method: 'POST'});
    msg.textContent = `SLA check complete: ${res.escalated_count} escalated (${res.notifications_created} notifications created).`;
    await refreshDashboard();
    await refreshNotifications();
  } catch (error) { msg.textContent = error.message; }
  finally { btn.disabled = false; }
});

function updateStaffLoginButton() {
  const button = $('#staff-login-submit');
  if (!button) return;
  button.classList.toggle('is-loading', staffLoginInProgress);
  button.disabled = staffLoginInProgress || !staffAuthConfigured;
}

$('#staff-login').addEventListener('submit', async event => {
  event.preventDefault();
  if (staffLoginInProgress || !staffAuthConfigured) return;
  const form = event.currentTarget;
  const username = form.elements.username.value.trim();
  const password = form.elements.password.value;
  clearFormErrors(form);
  showAuthAlert($('#auth-login-alert'), '');
  let valid = true;
  if (!username) {
    setFieldError('staff-login-username', 'Enter your staff username or email.');
    valid = false;
  }
  if (!password) {
    setFieldError('staff-login-password', 'Enter your password.');
    valid = false;
  }
  if (!valid) {
    form.querySelector('[aria-invalid="true"]')?.focus();
    return;
  }
  const button = $('#staff-login-submit');
  staffLoginInProgress = true;
  setAuthButtonLoading(button, true, 'Sign in to staff console', 'Signing in…');
  try {
    const user = await api('/api/staff/login', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({username, password})});
    form.reset();
    staffRole = user.role;
    setPassengerView(false);
    setStaffView(true, user.username);
    window.location.hash = 'staff';
    startNotificationPolling();
    if (staffRole === 'admin') { await loadStaffUsers(); await loadSlaPolicy(); }
    await refreshDashboard();
  } catch (error) {
    showAuthAlert($('#auth-login-alert'), error.message);
  } finally {
    staffLoginInProgress = false;
    setAuthButtonLoading(button, false, 'Sign in to staff console', 'Signing in…');
    updateStaffLoginButton();
  }
});

$('#staff-logout').addEventListener('click', async () => {
  await api('/api/auth/logout', {method:'POST'}).catch(() => {});
  staffRole = '';
  setStaffView(false);
  setPassengerView(false);
  setAuthRole('staff');
  setAuthMode('login');
  if (notificationTimer) clearInterval(notificationTimer);
  notificationTimer = null;
});

function renderStaffUsers(users) {
  staffUsers = users;
  const list = $('#staff-user-list');
  list.innerHTML = users.map(user => `<div class="staff-user-row" data-user="${escapeHtml(user.username)}"><b>${escapeHtml(user.username)}</b><select class="user-role"><option value="admin" ${user.role==='admin'?'selected':''}>Admin</option><option value="staff" ${user.role==='staff'?'selected':''}>Staff</option><option value="viewer" ${user.role==='viewer'?'selected':''}>Viewer</option></select><select class="user-department"><option value="">No department</option>${departmentNames.map(department => `<option value="${escapeHtml(department)}" ${user.department===department?'selected':''}>${escapeHtml(department)}</option>`).join('')}</select><label class="user-enabled"><input type="checkbox" class="user-active" ${user.enabled?'checked':''}/> Active</label><label><input type="checkbox" class="user-available" ${user.available?'checked':''}/> Available</label><button class="update-btn user-save">Save</button></div>`).join('');
  list.querySelectorAll('.user-save').forEach(button => button.addEventListener('click', async () => {
    const row = button.closest('.staff-user-row');
    try {
      await api(`/api/staff/users/${encodeURIComponent(row.dataset.user)}`, {method:'PATCH',headers:{'Content-Type':'application/json'},body:JSON.stringify({role:row.querySelector('.user-role').value,enabled:row.querySelector('.user-active').checked,available:row.querySelector('.user-available').checked,department:row.querySelector('.user-department').value || null})});
      await loadStaffUsers();
    } catch (error) { alert(error.message); }
  }));
}

async function loadStaffUsers() {
  if (staffRole !== 'admin') return;
  renderStaffUsers(await api('/api/staff/users'));
}

$('#staff-user-form').addEventListener('submit', async event => {
  event.preventDefault();
  const form = new FormData(event.currentTarget);
  try {
    await api('/api/staff/users', {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({username:form.get('username'),password:form.get('password'),role:form.get('role'),department:form.get('department') || null,available:form.get('available') === 'on'})});
    event.currentTarget.reset();
    await loadStaffUsers();
  } catch (error) { alert(error.message); }
});

$('#chat-form').addEventListener('submit', async (event) => {
  event.preventDefault();
  const input = $('#chat-input');
  const message = input.value.trim();
  if (!message) return;
  const messages = $('#chat-messages');
  messages.insertAdjacentHTML('beforeend', `<div class="chat-bubble user">${escapeHtml(message)}</div>`);
  input.value = '';
  try {
    const complaintForm = $('#complaint-form');
    const trainNumber = complaintForm ? complaintForm.elements.train_number?.value.trim() || null : null;
    const coachNumber = complaintForm ? complaintForm.elements.coach_number?.value.trim() || null : null;
    const response = await api('/api/chatbot', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({message, train_number: trainNumber, coach_number: coachNumber})});
    messages.insertAdjacentHTML('beforeend', `<div class="chat-bubble bot">${escapeHtml(response.reply)}<br><br><b>Suggested category:</b> ${escapeHtml(response.detected_category)}<br><b>Suggested urgency:</b> ${escapeHtml(response.detected_severity)}<br><b>Department:</b> ${escapeHtml(response.suggested_department)}</div>`);
  } catch (error) {
    messages.insertAdjacentHTML('beforeend', `<div class="chat-bubble bot">${escapeHtml(error.message)}</div>`);
  }
  messages.scrollTop = messages.scrollHeight;
});

(async function init(){
  const cachedMeta = window.RailMadadOffline ? window.RailMadadOffline.getOfflineMeta() : {};
  if (cachedMeta.maxUploadMb) {
    maxAttachmentBytes = Number(cachedMeta.maxUploadMb) * 1024 * 1024;
    const maxEl = $('#max-upload');
    if (maxEl) maxEl.textContent = cachedMeta.maxUploadMb;
  }
  try {
    const config = await api('/api/config');
    departmentNames = config.departments || [];
    if (Array.isArray(config.categories) && config.categories.length) categoryNames = config.categories;
    $('#new-staff-department').innerHTML = '<option value="">No department</option>' + departmentNames.map(name => `<option value="${escapeHtml(name)}">${escapeHtml(name)}</option>`).join('');
    $('#filter-department').innerHTML = '<option value="">All departments</option>' + departmentNames.map(name => `<option value="${escapeHtml(name)}">${escapeHtml(name)}</option>`).join('');
    $('#max-upload').textContent = config.max_upload_mb;
    maxAttachmentBytes = config.max_upload_mb * 1024 * 1024;
    window.RailMadadOffline?.setOfflineMeta({ maxUploadMb: config.max_upload_mb });
    passengerAuthConfigured = Boolean(config.auth_configured);
    if (!passengerAuthConfigured) {
      $('#passenger-login-submit').disabled = true;
      $('#passenger-register-submit').disabled = true;
      showAuthAlert($('#auth-login-alert'), 'Authentication is not configured. Set a SESSION_SECRET of at least 32 characters in .env, then restart the server.');
    }
    staffAuthConfigured = Boolean(config.staff_auth_configured);
    updateStaffLoginButton();
    if (!staffAuthConfigured && authRole === 'staff') {
      showAuthAlert($('#auth-login-alert'), 'Staff sign-in is unavailable. Configure SESSION_SECRET and ensure an enabled staff account exists, then restart the server.');
    }
  } catch (e) {
    console.error(e);
    if (navigator.onLine) {
      showAuthAlert($('#auth-login-alert'), `Could not check server configuration: ${e.message}`);
    }
    updateStaffLoginButton();
  }
  try {
    const user = await api('/api/auth/session');
    if (user.type === 'staff') {
      staffRole = user.role;
      offlineModeActive = false;
      setStaffView(true, user.username);
      window.location.hash = 'staff';
      startNotificationPolling();
      setPassengerView(false);
      if (staffRole === 'admin') { await loadStaffUsers(); await loadSlaPolicy(); }
      await refreshDashboard();
    } else {
      setStaffView(false);
      offlineModeActive = false;
      setPassengerView(true, user.email);
      startNotificationPolling();
      await restoreWorkingDraftIfAvailable();
      await syncOfflineQueue({ auto: true });
    }
  } catch (e) {
    setStaffView(false);
    const isNetworkOffline = !navigator.onLine || (e && !e.status);
    if (isNetworkOffline) {
      offlineModeActive = true;
      currentPassengerEmail = cachedMeta.ownerEmail || '';
      setPassengerView(false);
      await restoreWorkingDraftIfAvailable();
    } else {
      offlineModeActive = false;
      setPassengerView(false);
    }
    await refreshOfflineQueuePanel();
  }
  updateOfflineBanner();
})();


async function renderTrackedComplaint(id) {
  const resultEl = $('#track-result');
  const item = await api(`/api/complaints/${encodeURIComponent(id)}`);
  const timeline = (item.status_history || []).map(entry => `<div class="status-history-item"><span><b>${escapeHtml(entry.to_status)}</b>${entry.from_status ? ` <small>from ${escapeHtml(entry.from_status)}</small>` : ''}${entry.note ? ` <small>· ${escapeHtml(entry.note)}</small>` : ''}</span><small>${escapeHtml(new Date(entry.created_at).toLocaleString())}</small></div>`).join('');
  const incidentHtml = item.incident_group
    ? `<div class="incident-box"><strong>Shared incident ${escapeHtml(item.incident_group.incident_id)} (${escapeHtml(item.incident_group.status)})</strong><small>Affected passengers: <b>${item.incident_group.affected_passengers_count}</b> · Related reports: <b>${item.incident_group.related_complaints_count}</b>. Your complaint ID and tracking stay independent.</small></div>`
    : '';
  const confirmHtml = item.status === 'Resolved'
    ? `<div class="resolution-confirm-box">
        <strong>Verify resolution</strong>
        <p class="micro-copy">Review the resolution details and attached evidence. Accept to close this complaint, or reject with a reason to reopen it for staff review.</p>
        <div class="resolution-confirm-actions"><button type="button" id="accept-resolution-btn" class="btn btn-primary">Accept &amp; Close Complaint</button></div>
        <form id="reopen-form" class="reopen-form"><input name="reason" placeholder="Not resolved? Explain why (min 5 chars) to reject &amp; reopen" required minlength="5" maxlength="500"/><button class="update-btn" type="submit">Reject &amp; Reopen</button></form>
        <div id="reopen-message" class="micro-copy"></div>
      </div>`
    : '';
  const feedbackHtml = item.status === 'Closed'
    ? `<form id="feedback-form" class="feedback-form"><input name="feedback" value="${escapeHtml(item.feedback || '')}" placeholder="Share feedback about the handling of this closed complaint" required maxlength="2000"/><button class="update-btn" type="submit">Send feedback</button></form><div id="feedback-message" class="micro-copy">${item.feedback ? `Saved feedback (${escapeHtml(item.feedback_sentiment || 'recorded')}).` : ''}</div>`
    : '<p class="micro-copy">Feedback can be submitted once you accept a resolution and close the complaint.</p>';
  const est = item.resolution_estimate;
  const estSummaryValue = est
    ? (est.requires_immediate_assistance ? 'Call 139 / 112 immediately' : escapeHtml(est.estimated_range_display))
    : 'Not available';
  resultEl.innerHTML = `<div class="track-summary"><div><small>Complaint ID</small><b>${escapeHtml(item.complaint_id)}</b></div><div><small>Current status</small><b>${escapeHtml(item.status)}</b></div><div><small>Department / assigned staff</small><b>${escapeHtml(item.department)} · ${escapeHtml(item.assigned_to || 'Awaiting assignment')}</b></div><div><small>Priority &amp; SLA target</small><b><span class="priority ${escapeHtml(item.severity)}">${escapeHtml(item.severity)}</span> ${renderSlaBadge(item)}</b></div><div><small>Submitted</small><b>${escapeHtml(new Date(item.created_at).toLocaleString())}</b></div><div><small>Estimated resolution</small><b>${estSummaryValue}</b></div></div>${renderResolutionEstimateBlock(item, { forPassenger: true })}${incidentHtml}<div class="progress-track"><div class="progress-label"><b>Resolution progress</b><span>${Number(item.progress_percent) || 0}%</span></div><progress max="100" value="${Number(item.progress_percent) || 0}"></progress></div>${renderResolutionHistory(item)}<div class="status-history"><b>Status history</b>${timeline || '<p class="micro-copy">No status events are available.</p>'}</div>${item.attachments && item.attachments.length ? renderEvidenceViewer(item.complaint_id, item.attachments) : ''}${confirmHtml}${feedbackHtml}`;
  bindEvidenceViewer(resultEl);
  $('#accept-resolution-btn')?.addEventListener('click', async (acceptEvent) => {
    const btn = acceptEvent.currentTarget;
    btn.disabled = true;
    try {
      await api(`/api/complaints/${encodeURIComponent(id)}/confirm-resolution`, {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({ accepted: true }),
      });
      await renderTrackedComplaint(id);
    } catch (error) {
      $('#reopen-message').textContent = error.message;
      btn.disabled = false;
    }
  });
  $('#reopen-form')?.addEventListener('submit', async (reopenEvent) => {
    reopenEvent.preventDefault();
    const reason = new FormData(reopenEvent.currentTarget).get('reason');
    try {
      await api(`/api/complaints/${encodeURIComponent(id)}/confirm-resolution`, {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({ accepted: false, reason }),
      });
      await renderTrackedComplaint(id);
    } catch (error) { $('#reopen-message').textContent = error.message; }
  });
  $('#feedback-form')?.addEventListener('submit', async (feedbackEvent) => {
    feedbackEvent.preventDefault();
    const feedback = new FormData(feedbackEvent.currentTarget).get('feedback');
    try {
      const response = await api(`/api/complaints/${encodeURIComponent(id)}/feedback`, {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({feedback})});
      $('#feedback-message').textContent = `Feedback saved. Detected sentiment: ${response.sentiment}.`;
    } catch (error) { $('#feedback-message').textContent = error.message; }
  });
}

$('#track-form').addEventListener('submit', async (event) => {
  event.preventDefault();
  const id = $('#track-id').value.trim();
  const resultEl = $('#track-result');
  resultEl.classList.remove('hidden');
  resultEl.textContent = 'Looking up complaint…';
  try {
    await renderTrackedComplaint(id);
  } catch (error) {
    resultEl.textContent = error.message;
  }
});
