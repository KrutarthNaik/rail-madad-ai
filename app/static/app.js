const $ = (selector) => document.querySelector(selector);

/* ==========================================================================
   Application State
   ========================================================================== */
let staffRole = '';
let staffUsername = '';
let staffUsers = [];
let departmentNames = [];
let categoryNames = [
  'Cleanliness', 'Coach Maintenance', 'Electrical', 'Water Supply',
  'Staff Behaviour', 'Security', 'Catering', 'Medical Assistance', 'Other',
];
let passengerSignedIn = false;
let currentPassengerEmail = '';
let offlineModeActive = false;
let currentViewId = '';
let wizardStep = 1;
let selectedIssueCategory = '';
let editingQueueKey = null;
let syncInProgress = false;
let draftSaveTimer = null;
let sessionSubmittedReceipts = [];
let activeChatConversationId = null;
let chatRequestInProgress = false;
let lastFailedChatRequest = null;
let lastToastedChatSubmissionId = '';
let notificationTimer = null;
let passengerComplaintsCache = [];
let complaintsById = {};
let lastAnalyticsSnapshot = null;
let adminRefreshSeq = 0;
let staffRefreshSeq = 0;

let dashboardPage = 1;
let dashboardPages = 1;
let staffQueuePage = 1;
let staffQueuePages = 1;
let staffQuickFilter = 'all';
let selectedStaffComplaintId = '';
let selectedAdminComplaintId = '';
let searchDebounce = null;
let staffSearchDebounce = null;

let selectedAttachments = [];
let attachmentPreviewUrls = [];
let maxAttachmentBytes = 25 * 1024 * 1024;
let submissionInProgress = false;
let analysisInProgress = false;
let staffAuthConfigured = false;
let authStatusLoaded = false;
let authServiceReachable = true;
let staffLoginInProgress = false;
let authMode = 'login';
let authRole = 'passenger';
let passengerAuthConfigured = true;
let passengerLoginInProgress = false;
let passengerRegisterInProgress = false;

if ('serviceWorker' in navigator) {
  window.addEventListener('load', () => navigator.serviceWorker.register('/service-worker.js').catch(() => {}));
}

/* ==========================================================================
   Core Helpers: API, Escaping, Icons, Status Badges, Toasts, Confirm Dialog
   ========================================================================== */
const api = async (url, options = {}) => {
  const response = await fetch(url, options);
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    const detail = Array.isArray(data.detail)
      ? data.detail.map(item => item.msg || 'Invalid value').join('. ')
      : data.detail;
    const message = detail || (response.status >= 500 && response.status !== 503
      ? 'An unexpected server error occurred. Please try again shortly.'
      : `Request failed (${response.status})`);
    const err = new Error(message);
    err.status = response.status;
    err.reason = response.headers.get('x-auth-reason') || '';
    throw err;
  }
  return data;
};

function escapeHtml(value = '') {
  return String(value).replace(/[&<>"']/g, char => (
    { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[char]
  ));
}

function showToast(message, tone = 'info') {
  const region = $('#toast-region');
  if (!region || !message) return;
  const el = document.createElement('div');
  el.className = `toast ${tone}`;
  el.textContent = message;
  region.appendChild(el);
  setTimeout(() => el.remove(), 4200);
}

function confirmAction({ title = 'Confirm action', body = '', confirmLabel = 'Confirm', danger = false } = {}) {
  const dialog = $('#confirm-dialog');
  const titleEl = $('#confirm-dialog-title');
  const bodyEl = $('#confirm-dialog-body');
  const okBtn = $('#confirm-dialog-ok');
  const cancelBtn = $('#confirm-dialog-cancel');
  if (!dialog || typeof dialog.showModal !== 'function') {
    return Promise.resolve(true);
  }
  titleEl.textContent = title;
  bodyEl.textContent = body;
  okBtn.textContent = confirmLabel;
  okBtn.className = danger ? 'btn btn-danger' : 'btn btn-primary btn-sm';
  return new Promise((resolve) => {
    let settled = false;
    const finish = (val) => {
      if (settled) return;
      settled = true;
      okBtn.removeEventListener('click', onOk);
      cancelBtn.removeEventListener('click', onCancel);
      dialog.removeEventListener('cancel', onCancel);
      if (dialog.open) dialog.close();
      resolve(val);
    };
    const onOk = () => finish(true);
    const onCancel = () => finish(false);
    okBtn.addEventListener('click', onOk);
    cancelBtn.addEventListener('click', onCancel);
    dialog.addEventListener('cancel', onCancel);
    dialog.showModal();
  });
}

function iconSvg(name, size = 18) {
  const paths = {
    home: '<path d="M3 9l9-7 9 7v11a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/><polyline points="9 22 9 12 15 12 15 22"/>',
    plus: '<circle cx="12" cy="12" r="10"/><line x1="12" y1="8" x2="12" y2="16"/><line x1="8" y1="12" x2="16" y2="12"/>',
    list: '<line x1="8" y1="6" x2="21" y2="6"/><line x1="8" y1="12" x2="21" y2="12"/><line x1="8" y1="18" x2="21" y2="18"/><line x1="3" y1="6" x2="3.01" y2="6"/><line x1="3" y1="12" x2="3.01" y2="12"/><line x1="3" y1="18" x2="3.01" y2="18"/>',
    bell: '<path d="M18 8A6 6 0 0 0 6 8c0 7-3 9-3 9h18s-3-2-3-9"/><path d="M13.73 21a2 2 0 0 1-3.46 0"/>',
    message: '<path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/>',
    inbox: '<polyline points="22 12 16 12 14 15 10 15 8 12 2 12"/><path d="M5.45 5.11L2 12v6a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2v-6l-3.45-6.89A2 2 0 0 0 16.76 4H7.24a2 2 0 0 0-1.79 1.11z"/>',
    grid: '<rect x="3" y="3" width="7" height="7"/><rect x="14" y="3" width="7" height="7"/><rect x="14" y="14" width="7" height="7"/><rect x="3" y="14" width="7" height="7"/>',
    chart: '<line x1="18" y1="20" x2="18" y2="10"/><line x1="12" y1="20" x2="12" y2="4"/><line x1="6" y1="20" x2="6" y2="14"/>',
    sparkles: '<path d="M12 3l1.9 5.1L19 10l-5.1 1.9L12 17l-1.9-5.1L5 10l5.1-1.9L12 3z"/>',
    wrench: '<path d="M14.7 6.3a1 1 0 0 0 0 1.4l1.6 1.6a1 1 0 0 0 1.4 0l3.77-3.77a6 6 0 0 1-7.94 7.94l-6.91 6.91a2.12 2.12 0 0 1-3-3l6.91-6.91a6 6 0 0 1 7.94-7.94l-3.76 3.76z"/>',
    users: '<path d="M17 21v-2a4 4 0 0 0-4-4H5a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M23 21v-2a4 4 0 0 0-3-3.87"/><path d="M16 3.13a4 4 0 0 1 0 7.75"/>',
    sliders: '<line x1="4" y1="21" x2="4" y2="14"/><line x1="4" y1="10" x2="4" y2="3"/><line x1="12" y1="21" x2="12" y2="12"/><line x1="12" y1="8" x2="12" y2="3"/><line x1="20" y1="21" x2="20" y2="16"/><line x1="20" y1="12" x2="20" y2="3"/><line x1="1" y1="14" x2="7" y2="14"/><line x1="9" y1="8" x2="15" y2="8"/><line x1="17" y1="16" x2="23" y2="16"/>',
    check: '<polyline points="20 6 9 17 4 12"/>',
    clock: '<circle cx="12" cy="12" r="10"/><polyline points="12 6 12 12 16 14"/>',
    alert: '<path d="M10.29 3.86L1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0z"/><line x1="12" y1="9" x2="12" y2="13"/><line x1="12" y1="17" x2="12.01" y2="17"/>',
    shield: '<path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/>',
    droplet: '<path d="M12 2.69l5.66 5.66a8 8 0 1 1-11.31 0z"/>',
    zap: '<polygon points="13 2 3 14 12 14 11 22 21 10 12 10 13 2"/>',
    heart: '<path d="M22 12h-4l-3 9L9 3l-3 9H2"/>',
    utensils: '<path d="M3 2v7c0 1.1.9 2 2 2h4a2 2 0 0 0 2-2V2"/><path d="M7 2v20"/><path d="M21 15V2v0a5 5 0 0 0-5 5v6c0 1.1.9 2 2 2h3Zm0 0v7"/>',
    dot: '<circle cx="12" cy="12" r="5"/>',
  };
  return `<svg width="${size}" height="${size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${paths[name] || paths.dot}</svg>`;
}

function renderStatusBadge(status = 'Submitted') {
  const map = {
    'Submitted': { cls: 'status-submitted', ic: 'dot' },
    'Under Review': { cls: 'status-under-review', ic: 'clock' },
    'Assigned': { cls: 'status-assigned', ic: 'users' },
    'In Progress': { cls: 'status-in-progress', ic: 'clock' },
    'Resolved': { cls: 'status-resolved', ic: 'check' },
    'Closed': { cls: 'status-closed', ic: 'check' },
    'Escalated': { cls: 'status-escalated', ic: 'alert' },
  };
  const cfg = map[status] || map['Submitted'];
  return `<span class="status-badge ${cfg.cls}">${iconSvg(cfg.ic, 12)}<span>${escapeHtml(status)}</span></span>`;
}

function renderSeverityBadge(severity = 'Medium') {
  const ic = severity === 'Critical' ? 'alert' : (severity === 'High' ? 'zap' : 'dot');
  return `<span class="priority ${escapeHtml(severity)}">${iconSvg(ic, 12)}<span>${escapeHtml(severity)}</span></span>`;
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

/* ==========================================================================
   Evidence Viewer (Before & After Support + Range/Blob Error Handling)
   ========================================================================== */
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
    let mediaHtml = '<p class="micro-copy" style="padding:8px">Preview unavailable for this format; use Download.</p>';
    if (kind === 'image') {
      mediaHtml = `<img class="evidence-thumb" src="${escapeHtml(url)}" alt="Evidence: ${escapeHtml(att.filename)}" loading="lazy" data-evidence-media />`;
    } else if (kind === 'audio') {
      mediaHtml = `<audio class="evidence-audio" src="${escapeHtml(url)}" controls preload="metadata" data-evidence-media></audio>`;
    } else if (kind === 'video') {
      mediaHtml = `<video class="evidence-video" src="${escapeHtml(url)}" controls preload="metadata" playsinline data-evidence-media></video>`;
    }
    const previewBtn = kind === 'image'
      ? `<button type="button" class="update-btn" data-evidence-preview="${escapeHtml(url)}" data-evidence-download-url="${escapeHtml(dlUrl)}" data-evidence-filename="${escapeHtml(att.filename)}">Full screen</button>`
      : '';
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
  if (originalFiles.length && resolutionFiles.length) {
    return `<div class="evidence-section"><div class="evidence-split">
      <div><div class="evidence-head"><strong>Before · Original evidence</strong><small>${originalFiles.length} file${originalFiles.length === 1 ? '' : 's'}</small></div><div class="evidence-grid">${renderEvidenceCards(complaintId, originalFiles)}</div></div>
      <div><div class="evidence-head"><strong>After · Resolution evidence (staff)</strong><small>${resolutionFiles.length} file${resolutionFiles.length === 1 ? '' : 's'}</small></div><div class="evidence-grid">${renderEvidenceCards(complaintId, resolutionFiles)}</div></div>
    </div></div>`;
  }
  const list = originalFiles.length ? originalFiles : resolutionFiles;
  const heading = resolutionFiles.length ? 'Resolution evidence (staff)' : 'Attached evidence';
  return `<div class="evidence-section"><div class="evidence-head"><strong>${heading}</strong><small>${list.length} file${list.length === 1 ? '' : 's'}</small></div><div class="evidence-grid">${renderEvidenceCards(complaintId, list)}</div></div>`;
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

/* ==========================================================================
   Unified Application Shell & Role Navigation Router
   ========================================================================== */
const NAV_CONFIG = {
  passenger: [
    { id: 'pax-home', label: 'Home', icon: 'home', subtitle: 'Overview & quick actions', breadcrumb: 'Passenger Portal' },
    { id: 'pax-report', label: 'Report', icon: 'plus', subtitle: '4-step guided registration', breadcrumb: 'Passenger Portal' },
    { id: 'pax-complaints', label: 'My complaints', icon: 'list', subtitle: 'Track & confirm resolution', breadcrumb: 'Passenger Portal' },
    { id: 'pax-updates', label: 'Notifications', icon: 'bell', subtitle: 'Status updates & alerts', breadcrumb: 'Passenger Portal', badgeKey: 'unread' },
    { id: 'pax-assistant', label: 'Assistance', icon: 'message', subtitle: 'AI triage & journey support', breadcrumb: 'Passenger Portal' },
  ],
  offline: [
    { id: 'pax-report', label: 'Offline Drafts', icon: 'plus', subtitle: 'Local device queue', breadcrumb: 'Offline Mode' },
    { id: 'pax-home', label: 'Passenger Home', icon: 'home', subtitle: 'Emergency & status info', breadcrumb: 'Offline Mode' },
  ],
  staff: [
    { id: 'staff-queue', label: 'Work Queue', icon: 'inbox', subtitle: 'Assigned & prioritized cases', breadcrumb: 'Staff Workspace' },
    { id: 'staff-notifications', label: 'Notifications', icon: 'bell', subtitle: 'Assignments & reopen alerts', breadcrumb: 'Staff Workspace', badgeKey: 'unread' },
    { id: 'staff-maintenance', label: 'Maintenance Alerts', icon: 'wrench', subtitle: 'Rule-based coach insights', breadcrumb: 'Staff Workspace' },
  ],
  viewer: [
    { id: 'staff-queue', label: 'Assigned Cases', icon: 'inbox', subtitle: 'Read-only inspection queue', breadcrumb: 'Viewer Console' },
    { id: 'staff-notifications', label: 'Notifications', icon: 'bell', subtitle: 'Updates & alerts', breadcrumb: 'Viewer Console', badgeKey: 'unread' },
    { id: 'staff-maintenance', label: 'Maintenance Alerts', icon: 'wrench', subtitle: 'Rule-based coach insights', breadcrumb: 'Viewer Console' },
  ],
  admin: [
    { id: 'admin-overview', label: 'Overview', icon: 'grid', subtitle: 'KPIs & Smart Attention Centre', breadcrumb: 'Admin Control Centre' },
    { id: 'admin-complaints', label: 'Complaints', icon: 'list', subtitle: 'Filter, assign & resolve', breadcrumb: 'Admin Control Centre' },
    { id: 'admin-analytics', label: 'Analytics', icon: 'chart', subtitle: 'Trends & performance metrics', breadcrumb: 'Admin Control Centre' },
    { id: 'admin-ai-review', label: 'AI Review', icon: 'sparkles', subtitle: 'HITL corrections & exports', breadcrumb: 'Admin Control Centre' },
    { id: 'admin-maintenance', label: 'Maintenance', icon: 'wrench', subtitle: 'Proactive coach intelligence', breadcrumb: 'Admin Control Centre' },
    { id: 'admin-staff', label: 'Staff Access', icon: 'users', subtitle: 'Accounts & workload balance', breadcrumb: 'Admin Control Centre' },
    { id: 'admin-settings', label: 'Audit & SLA', icon: 'sliders', subtitle: 'SLA targets, alerts & logs', breadcrumb: 'Admin Control Centre', badgeKey: 'unread' },
  ],
};

function currentNavRoleKey() {
  if (staffRole === 'admin') return 'admin';
  if (staffRole === 'viewer') return 'viewer';
  if (staffRole) return 'staff';
  if (offlineModeActive && !passengerSignedIn) return 'offline';
  return 'passenger';
}

function renderSidebarNav(unreadCount = 0) {
  const nav = $('#sidebar-nav');
  if (!nav) return;
  const items = NAV_CONFIG[currentNavRoleKey()] || [];
  nav.innerHTML = items.map(item => {
    const active = item.id === currentViewId ? 'is-active' : '';
    const badge = item.badgeKey === 'unread' && unreadCount > 0
      ? `<span class="nav-count-badge">${unreadCount}</span>`
      : '';
    return `<button type="button" class="sidebar-link ${active}" data-nav-target="${escapeHtml(item.id)}" aria-current="${item.id === currentViewId ? 'page' : 'false'}">
      ${iconSvg(item.icon, 18)}
      <span class="sidebar-link-label">${escapeHtml(item.label)}</span>
      ${badge}
    </button>`;
  }).join('');
  nav.querySelectorAll('[data-nav-target]').forEach(btn => {
    btn.addEventListener('click', () => navigateTo(btn.dataset.navTarget));
  });
}

function setMobileDrawer(open) {
  const layout = $('#app-workspace');
  const backdrop = $('#sidebar-backdrop');
  const drawerBtn = $('#mobile-drawer-btn');
  if (!layout) return;
  layout.classList.toggle('is-drawer-open', open);
  backdrop?.classList.toggle('hidden', !open);
  drawerBtn?.setAttribute('aria-expanded', open ? 'true' : 'false');
}

function navigateTo(viewId, { focusHeading = false } = {}) {
  const roleKey = currentNavRoleKey();
  const items = NAV_CONFIG[roleKey] || [];
  const target = items.find(i => i.id === viewId) || items[0];
  if (!target) return;
  currentViewId = target.id;

  const isStaffPortal = roleKey === 'staff' || roleKey === 'viewer';
  const isAdminPortal = roleKey === 'admin';
  const isPaxPortal = !isStaffPortal && !isAdminPortal;

  $('#portal-passenger')?.classList.toggle('hidden', !isPaxPortal);
  $('#portal-staff')?.classList.toggle('hidden', !isStaffPortal);
  $('#portal-admin')?.classList.toggle('hidden', !isAdminPortal);
  document.body.classList.toggle('is-passenger-role', isPaxPortal && passengerSignedIn);
  $('#mobile-bottom-nav')?.classList.toggle('hidden', !(isPaxPortal && passengerSignedIn));
  $('#topbar-report-btn')?.classList.toggle('hidden', !(isPaxPortal && target.id !== 'pax-report'));

  document.querySelectorAll('.portal-view').forEach(sec => {
    sec.classList.toggle('hidden', sec.id !== `view-${target.id}`);
  });

  $('#page-title').textContent = target.label;
  const bc = $('#page-breadcrumb');
  if (bc) {
    bc.textContent = target.breadcrumb;
    bc.classList.remove('hidden');
  }

  renderSidebarNav(Number($('#topbar-notif-count')?.dataset.unread || 0));
  document.querySelectorAll('#mobile-bottom-nav [data-pax-nav]').forEach(btn => {
    btn.classList.toggle('is-active', btn.dataset.paxNav === target.id);
  });
  setMobileDrawer(false);

  if (target.id === 'pax-home' || target.id === 'pax-complaints') {
    loadPassengerComplaints();
  } else if (target.id === 'pax-report') {
    renderWizardCategoryGrid();
    setWizardStep(wizardStep, { preserveMessage: true });
    refreshOfflineQueuePanel();
  } else if (isStaffPortal) {
    if (target.id === 'staff-queue') refreshStaffWorkspace();
    else if (target.id === 'staff-maintenance') reloadStaffMaintenance();
  } else if (isAdminPortal) {
    if (target.id === 'admin-ai-review') loadAdminAiQueue();
    if (target.id === 'admin-maintenance') reloadMaintenanceIntelligence();
    if (target.id === 'admin-staff') loadStaffUsers();
  }

  if (focusHeading) {
    $('#page-title')?.focus();
  }
}

function updateShellIdentity() {
  const roleKey = currentNavRoleKey();
  const isStaff = Boolean(staffRole);
  const displayName = isStaff
    ? (staffUsername || 'Staff')
    : (currentPassengerEmail || 'Offline passenger');
  const displayRole = isStaff
    ? staffRole
    : (passengerSignedIn ? 'Passenger' : 'Offline draft mode');
  const sub = roleKey === 'admin'
    ? 'Admin Control Centre'
    : (roleKey === 'staff' || roleKey === 'viewer' ? 'Staff Operations' : 'Passenger Portal');

  $('#sidebar-portal-subtitle').textContent = sub;
  $('#sidebar-user-name').textContent = displayName;
  $('#sidebar-user-role').textContent = displayRole;
  $('#account-menu-label').textContent = displayName;
  $('#account-popover-name').textContent = displayName;
  $('#account-popover-role').textContent = displayRole;
  $('#topbar-notif-btn')?.classList.toggle('hidden', !passengerSignedIn && !staffRole);
}

async function updateConnectivityUi() {
  const offline = !navigator.onLine || offlineModeActive;
  let draftCount = 0;
  if (window.RailMadadOffline) {
    try {
      const pending = await window.RailMadadOffline.listPendingComplaints();
      draftCount = pending.length;
    } catch (_) {}
  }
  const paxDraftKpi = $('#pax-kpi-drafts');
  if (paxDraftKpi) paxDraftKpi.textContent = String(draftCount);

  const label = offline
    ? (draftCount ? `Offline · ${draftCount} queued` : 'Offline')
    : (draftCount ? `Online · ${draftCount} draft${draftCount === 1 ? '' : 's'}` : 'Online');

  const sbPill = $('#sidebar-connectivity');
  const tbPill = $('#topbar-connectivity');
  if (sbPill) {
    sbPill.classList.toggle('is-offline', offline);
    const txt = sbPill.querySelector('.connectivity-text');
    if (txt) txt.textContent = label;
  }
  if (tbPill) {
    tbPill.classList.toggle('is-offline', offline);
    tbPill.textContent = label;
  }
}

$('#sidebar-collapse-btn')?.addEventListener('click', () => {
  const layout = $('#app-workspace');
  const collapsed = layout.classList.toggle('is-collapsed');
  try { localStorage.setItem('railflow_sidebar_collapsed', collapsed ? '1' : '0'); } catch (_) {}
});

$('#mobile-drawer-btn')?.addEventListener('click', () => {
  const isOpen = $('#app-workspace')?.classList.contains('is-drawer-open');
  setMobileDrawer(!isOpen);
});
$('#sidebar-backdrop')?.addEventListener('click', () => setMobileDrawer(false));

$('#account-menu-btn')?.addEventListener('click', (e) => {
  e.stopPropagation();
  const pop = $('#account-menu-popover');
  const willOpen = pop.classList.contains('hidden');
  pop.classList.toggle('hidden', !willOpen);
  $('#account-menu-btn').setAttribute('aria-expanded', willOpen ? 'true' : 'false');
});
document.addEventListener('click', (e) => {
  const pop = $('#account-menu-popover');
  if (pop && !pop.classList.contains('hidden') && !pop.contains(e.target) && e.target !== $('#account-menu-btn')) {
    pop.classList.add('hidden');
    $('#account-menu-btn')?.setAttribute('aria-expanded', 'false');
  }
});
document.addEventListener('keydown', (e) => {
  if (e.key === 'Escape') {
    setMobileDrawer(false);
    $('#account-menu-popover')?.classList.add('hidden');
    $('#account-menu-btn')?.setAttribute('aria-expanded', 'false');
  }
});

$('#topbar-notif-btn')?.addEventListener('click', () => {
  if (staffRole === 'admin') navigateTo('admin-settings');
  else if (staffRole) navigateTo('staff-notifications');
  else navigateTo('pax-updates');
});

document.querySelectorAll('[data-pax-nav]').forEach(btn => {
  btn.addEventListener('click', () => navigateTo(btn.dataset.paxNav));
});
$('#home-report-cta')?.addEventListener('click', () => navigateTo('pax-report'));
$('#home-track-form')?.addEventListener('submit', async (event) => {
  event.preventDefault();
  const id = ($('#home-track-id')?.value || '').trim();
  if (!id) return;
  navigateTo('pax-complaints');
  if ($('#track-id')) $('#track-id').value = id;
  const resultEl = $('#track-result');
  if (resultEl) {
    resultEl.classList.remove('hidden');
    resultEl.textContent = 'Looking up complaint…';
  }
  try {
    await renderTrackedComplaint(id);
    $('#track-result')?.scrollIntoView({ behavior: 'smooth', block: 'start' });
  } catch (error) {
    if (resultEl) resultEl.textContent = error.message;
  }
});
$('#sidebar-brand-link')?.addEventListener('click', (e) => {
  e.preventDefault();
  const items = NAV_CONFIG[currentNavRoleKey()] || [];
  if (items[0]) navigateTo(items[0].id);
});

/* ==========================================================================
   Offline Queue & Active Draft Management (IndexedDB via offline-queue.js)
   ========================================================================== */
function showMessage(text, type = 'success') {
  const el = $('#submit-message');
  if (!el) return;
  el.textContent = text;
  el.className = text ? `message ${type}` : 'message hidden';
}

function detectEmergencyKeywords(text) {
  return Boolean(window.RailMadadOffline?.detectOfflineEmergencyText(text));
}

function updateEmergencyBanners() {
  const form = $('#complaint-form');
  const desc = form ? form.elements.description?.value || '' : '';
  const quick = $('#wizard-quick-summary')?.value || '';
  const combined = `${quick} ${desc}`;
  const isEmergencyCat = selectedIssueCategory === 'Medical Assistance' || selectedIssueCategory === 'Security';
  const hasEmergencyText = detectEmergencyKeywords(combined);
  const offline = !navigator.onLine || offlineModeActive;

  const liveEl = $('#live-emergency-inline');
  if (liveEl) {
    const showLive = isEmergencyCat || hasEmergencyText;
    liveEl.classList.toggle('hidden', !showLive);
    liveEl.innerHTML = showLive
      ? `<strong>IMMEDIATE SAFETY NOTICE${offline ? ' (OFFLINE)' : ''}: Call 139 / 112 or alert on-board staff now</strong>
         ${offline ? 'Locally saved complaints have NOT reached railway staff. Do not wait for connectivity.' : 'For urgent medical distress or security threats, contact the nearest TTE / RPF officer immediately — do not wait for app triage.'}`
      : '';
  }

  const offEl = $('#offline-emergency-inline');
  if (offEl) {
    const showOff = offline && (isEmergencyCat || hasEmergencyText);
    offEl.classList.toggle('hidden', !showOff);
    offEl.textContent = showOff
      ? 'EMERGENCY WARNING (OFFLINE): Locally queued complaints have NOT been received by railway control. Alert on-board staff or call 139 / 112 immediately.'
      : '';
  }
}

function updateOfflineBanner() {
  const banner = $('#offline-banner');
  const submitBtn = $('#submit-btn');
  const offline = !navigator.onLine || offlineModeActive;
  if (banner) {
    banner.classList.toggle('hidden', !offline);
    banner.innerHTML = offline
      ? '<strong>Offline mode — saved drafts stay on this device only.</strong><p>Complaints saved while offline have <b>NOT</b> reached railway staff and will sync only after connectivity returns with your signed-in passenger account. For emergencies, call <b>139 / 112</b> immediately.</p>'
      : '';
  }
  if (submitBtn && !submissionInProgress) {
    submitBtn.textContent = !navigator.onLine || offlineModeActive
      ? 'Save offline to queue →'
      : (editingQueueKey ? 'Submit updated draft →' : 'Submit complaint →');
  }
  updateEmergencyBanners();
  updateConnectivityUi();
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
  for (const key of ['passenger_name', 'passenger_contact', 'train_number', 'train_name', 'coach_number', 'seat_number', 'journey_date', 'journey_from', 'journey_to', 'description']) {
    if (form.elements[key]) form.elements[key].value = fields[key] || '';
  }
  if ($('#wizard-quick-summary')) {
    $('#wizard-quick-summary').value = (fields.description || '').slice(0, 180);
  }
  const optWrap = $('#journey-optional-details');
  if (optWrap) {
    const hasOpt = ['passenger_name', 'passenger_contact', 'train_name', 'journey_from', 'journey_to'].some(k => Boolean((fields[k] || '').trim()));
    if (hasOpt) optWrap.open = true;
  }
  updateEmergencyBanners();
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
    selectedIssueCategory = '';
    $('#complaint-form').reset();
    if ($('#wizard-quick-summary')) $('#wizard-quick-summary').value = '';
    clearAIReview();
    renderAttachmentPreviews();
    renderDraftEditBanner();
    renderWizardCategoryGrid();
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
    selectedIssueCategory = '';
    $('#complaint-form')?.reset();
    if ($('#wizard-quick-summary')) $('#wizard-quick-summary').value = '';
    clearAIReview();
    renderAttachmentPreviews();
    renderDraftEditBanner();
    renderWizardCategoryGrid();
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
  await updateConnectivityUi();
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
      <p class="micro-copy" style="color:var(--rf-text)">${escapeHtml(summaryText.slice(0, 140))}${summaryText.length > 140 ? '…' : ''}</p>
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
    setWizardStep(3);
    await window.RailMadadOffline.saveActiveDraft(item.fields || {}, selectedAttachments, currentPassengerEmail || null, editingQueueKey).catch(() => {});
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
      if (!item.ownerEmail && auto && !claimUnassigned) continue;

      await window.RailMadadOffline.updatePendingComplaint(item.idempotencyKey, {
        status: 'syncing',
        lastError: null,
        errorCode: null,
      });
      await refreshOfflineQueuePanel('Synchronizing queued complaints…');

      const files = window.RailMadadOffline.deserializeFiles(item.attachments || []);
      const formData = buildComplaintFormData(item.fields || {}, files, item.idempotencyKey, item.ownerEmail || currentPassengerEmail);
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
    if (syncedCount && passengerSignedIn) {
      await loadPassengerComplaints();
    }
  }
}

/* ==========================================================================
   Authentication Logic
   ========================================================================== */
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
  if (activeSession) {
    updateShellIdentity();
  }
}

function renderAuthAvailabilityAlert() {
  if (authMode === 'register') {
    if (authStatusLoaded && authServiceReachable && !passengerAuthConfigured) {
      showAuthAlert($('#auth-register-alert'), 'Registration is temporarily unavailable. Please contact your administrator.');
    } else if (authStatusLoaded && !authServiceReachable && navigator.onLine) {
      showAuthAlert($('#auth-register-alert'), 'Backend server is unreachable. Verify the Rail Madad AI service is running and try again.', 'warning');
    } else {
      showAuthAlert($('#auth-register-alert'), '');
    }
    return;
  }
  if (!authStatusLoaded) {
    showAuthAlert($('#auth-login-alert'), '');
    return;
  }
  if (!authServiceReachable) {
    if (navigator.onLine) {
      showAuthAlert($('#auth-login-alert'), 'Backend server is unreachable. Verify the Rail Madad AI service is running and try again.', 'warning');
    }
    return;
  }
  if (authRole === 'staff' && !staffAuthConfigured) {
    showAuthAlert($('#auth-login-alert'), 'Staff sign-in is temporarily unavailable. Please contact your administrator.');
  } else if (authRole === 'passenger' && !passengerAuthConfigured) {
    showAuthAlert($('#auth-login-alert'), 'Sign-in is temporarily unavailable. Please contact your administrator.');
  } else {
    showAuthAlert($('#auth-login-alert'), '');
  }
}

async function refreshAuthAvailability({ showAlert = false } = {}) {
  try {
    let config;
    try {
      config = await api('/api/config');
      departmentNames = config.departments || [];
      if (Array.isArray(config.categories) && config.categories.length) categoryNames = config.categories;
      if ($('#new-staff-department')) {
        $('#new-staff-department').innerHTML = '<option value="">No department</option>' + departmentNames.map(name => `<option value="${escapeHtml(name)}">${escapeHtml(name)}</option>`).join('');
      }
      if ($('#filter-department')) {
        $('#filter-department').innerHTML = '<option value="">All departments</option>' + departmentNames.map(name => `<option value="${escapeHtml(name)}">${escapeHtml(name)}</option>`).join('');
      }
      if (config.max_upload_mb) {
        if ($('#max-upload')) $('#max-upload').textContent = config.max_upload_mb;
        maxAttachmentBytes = config.max_upload_mb * 1024 * 1024;
        window.RailMadadOffline?.setOfflineMeta({ maxUploadMb: config.max_upload_mb });
      }
    } catch (cfgErr) {
      if (cfgErr && cfgErr.status === 503) {
        throw cfgErr;
      }
      config = await api('/api/auth/status');
    }
    authStatusLoaded = true;
    authServiceReachable = true;
    passengerAuthConfigured = Boolean(config.auth_configured);
    staffAuthConfigured = Boolean(config.staff_auth_configured);
    if ($('#passenger-login-submit')) $('#passenger-login-submit').disabled = passengerLoginInProgress || !passengerAuthConfigured;
    if ($('#passenger-register-submit')) $('#passenger-register-submit').disabled = passengerRegisterInProgress || !passengerAuthConfigured;
    updateStaffLoginButton();
    if (showAlert) renderAuthAvailabilityAlert();
    return true;
  } catch (err) {
    authStatusLoaded = true;
    authServiceReachable = false;
    passengerAuthConfigured = false;
    staffAuthConfigured = false;
    updateStaffLoginButton();
    if (showAlert) {
      if (err && err.status === 503 && err.message) {
        showAuthAlert($('#auth-login-alert'), err.message);
      } else {
        renderAuthAvailabilityAlert();
      }
    }
    return false;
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
  updateStaffLoginButton();
  if (!authStatusLoaded || !authServiceReachable || (isStaff && !staffAuthConfigured) || (!isStaff && !passengerAuthConfigured)) {
    refreshAuthAvailability({ showAlert: true });
  } else {
    renderAuthAvailabilityAlert();
  }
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
    renderAuthAvailabilityAlert();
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
  updateWorkspaceVisibility();
  navigateTo('pax-report');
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
  if (!signedIn && !offlineModeActive) {
    editingQueueKey = null;
    selectedAttachments = [];
    selectedIssueCategory = '';
    passengerComplaintsCache = [];
    activeChatConversationId = null;
    lastFailedChatRequest = null;
    resetChatUi();
    $('#complaint-form')?.reset();
    if ($('#wizard-quick-summary')) $('#wizard-quick-summary').value = '';
    clearAIReview();
    renderAttachmentPreviews();
    renderDraftEditBanner();
    $('#result-card')?.classList.add('hidden');
    $('#result-card')?.replaceChildren();
    $('#track-result')?.classList.add('hidden');
    $('#track-result')?.replaceChildren();
    if ($('#track-id')) $('#track-id').value = '';
  }
  const welcomeEl = $('#pax-welcome-heading');
  if (welcomeEl && email) {
    const shortName = email.split('@')[0];
    welcomeEl.textContent = `Welcome aboard, ${shortName}`;
  } else if (welcomeEl) {
    welcomeEl.textContent = 'Welcome aboard';
  }
  updateOfflineBanner();
  updateWorkspaceVisibility();
}

async function passengerAuth(form, endpoint) {
  const values = new FormData(form);
  const identity = await api(endpoint, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ email: String(values.get('email') || '').trim(), password: values.get('password') }),
  });
  form.reset();
  clearFormErrors(form);
  staffRole = '';
  staffUsername = '';
  offlineModeActive = false;
  setStaffView(false);
  setPassengerView(true, identity.email);
  navigateTo('pax-home', { focusHeading: true });
  startNotificationPolling();
  await restoreWorkingDraftIfAvailable();
  await syncOfflineQueue({ auto: true });
}

$('#passenger-login')?.addEventListener('submit', async event => {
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

$('#passenger-register')?.addEventListener('submit', async event => {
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

async function handleSignOut() {
  const wasStaff = Boolean(staffRole);
  await api('/api/auth/logout', { method: 'POST' }).catch(() => {});
  staffRole = '';
  staffUsername = '';
  offlineModeActive = false;
  sessionSubmittedReceipts = [];
  window.RailMadadOffline?.clearOfflineMetaOwner();
  await window.RailMadadOffline?.clearActiveDraft().catch(() => {});
  setStaffView(false);
  setPassengerView(false);
  setAuthRole(wasStaff ? 'staff' : 'passenger');
  setAuthMode('login');
  if (notificationTimer) clearInterval(notificationTimer);
  notificationTimer = null;
  $('#account-menu-popover')?.classList.add('hidden');
  updateWorkspaceVisibility();
  await refreshOfflineQueuePanel('Signed out. Any remaining local drafts stay locked to their original account.');
}

$('#global-logout-btn')?.addEventListener('click', handleSignOut);
$('#sidebar-logout-btn')?.addEventListener('click', handleSignOut);

function updateStaffLoginButton() {
  const button = $('#staff-login-submit');
  if (!button) return;
  button.classList.toggle('is-loading', staffLoginInProgress);
  button.disabled = staffLoginInProgress || !authStatusLoaded || !staffAuthConfigured;
}

$('#staff-login')?.addEventListener('submit', async event => {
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
    const user = await api('/api/staff/login', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ username, password }),
    });
    form.reset();
    staffRole = user.role;
    staffUsername = user.username;
    offlineModeActive = false;
    setPassengerView(false);
    setStaffView(true, user.username);
    startNotificationPolling();
    if (staffRole === 'admin') {
      navigateTo('admin-overview', { focusHeading: true });
      await Promise.all([loadStaffUsers(), loadSlaPolicy()]);
      await refreshDashboard();
    } else {
      navigateTo('staff-queue', { focusHeading: true });
      await refreshStaffWorkspace();
    }
  } catch (error) {
    showAuthAlert($('#auth-login-alert'), error.message);
  } finally {
    staffLoginInProgress = false;
    setAuthButtonLoading(button, false, 'Sign in to staff console', 'Signing in…');
    updateStaffLoginButton();
  }
});

$('#sync-queue-btn')?.addEventListener('click', () => syncOfflineQueue({ auto: false, claimUnassigned: false }));
$('#clear-queue-btn')?.addEventListener('click', async () => {
  if (!window.RailMadadOffline) return;
  const ok = await confirmAction({
    title: 'Delete all local offline drafts?',
    body: 'This removes unsent complaint drafts and attachments stored on this browser. Submitted complaints on the server are unaffected.',
    confirmLabel: 'Delete all drafts',
    danger: true,
  });
  if (!ok) return;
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
  refreshAuthAvailability({ showAlert: !passengerSignedIn && !staffRole });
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

/* ==========================================================================
   Passenger Guided 4-Step Wizard & Complaint Submission
   ========================================================================== */
const CATEGORY_ICONS = {
  'Cleanliness': 'sparkles',
  'Coach Maintenance': 'wrench',
  'Electrical': 'zap',
  'Water Supply': 'droplet',
  'Staff Behaviour': 'users',
  'Security': 'shield',
  'Catering': 'utensils',
  'Medical Assistance': 'heart',
  'Other': 'message',
};

const CATEGORY_DESCRIPTIONS = {
  'Cleanliness': 'Washrooms, coach floors, linen & waste',
  'Coach Maintenance': 'Berths, doors, windows & fittings',
  'Electrical': 'Fans, AC cooling, lights & charging sockets',
  'Water Supply': 'Tap water availability & leakage',
  'Staff Behaviour': 'Onboard crew conduct & assistance',
  'Security': 'Theft, harassment or urgent safety alerts',
  'Catering': 'Food quality, hygiene & overcharging',
  'Medical Assistance': 'Urgent illness, injury or first-aid help',
  'Other': 'General rail feedback or mixed issues',
};

function renderWizardCategoryGrid() {
  const grid = $('#category-grid');
  if (!grid) return;
  grid.innerHTML = categoryNames.map(cat => {
    const isEmergency = cat === 'Medical Assistance' || cat === 'Security';
    const selected = selectedIssueCategory === cat;
    const iconName = CATEGORY_ICONS[cat] || 'dot';
    const desc = CATEGORY_DESCRIPTIONS[cat] || 'Railway journey issue';
    return `<button type="button" class="category-card ${selected ? 'is-selected' : ''} ${isEmergency ? 'is-emergency' : ''}" data-select-category="${escapeHtml(cat)}" role="radio" aria-checked="${selected ? 'true' : 'false'}">
      <span class="category-tile-icon" aria-hidden="true">${iconSvg(iconName, 17)}</span>
      <span class="category-card-body">
        <span class="category-card-title">${escapeHtml(cat)}</span>
        <span class="category-card-sub">${escapeHtml(desc)}</span>
      </span>
    </button>`;
  }).join('');
  grid.querySelectorAll('[data-select-category]').forEach(btn => {
    btn.addEventListener('click', () => {
      selectedIssueCategory = btn.dataset.selectCategory;
      renderWizardCategoryGrid();
      const descEl = $('#complaint-form')?.elements.description;
      if (descEl && !descEl.value.trim()) {
        const prefix = selectedIssueCategory === 'Medical Assistance'
          ? 'Medical Assistance needed: '
          : (selectedIssueCategory === 'Security' ? 'Security concern: ' : `${selectedIssueCategory} issue: `);
        descEl.value = prefix;
        if ($('#wizard-quick-summary')) $('#wizard-quick-summary').value = prefix;
      }
      updateEmergencyBanners();
      scheduleActiveDraftSave();
    });
  });
}

function renderWizardReviewSummary() {
  const el = $('#review-summary');
  if (!el) return;
  const f = getComplaintFormFields();
  const journeyStr = [
    f.train_number ? `Train ${f.train_number}` : '',
    f.coach_number ? `Coach ${f.coach_number}` : '',
    f.seat_number ? `Seat ${f.seat_number}` : '',
    f.journey_date || '',
    (f.journey_from || f.journey_to) ? `${f.journey_from || '?'} → ${f.journey_to || '?'}` : '',
  ].filter(Boolean).join(' · ') || 'No journey details entered';
  const descStr = (f.description || '').trim() || 'No written description (attachments only)';
  const filesStr = selectedAttachments.length
    ? `${selectedAttachments.length} file(s): ${selectedAttachments.map(x => x.name).join(', ')}`
    : 'No attachments';

  el.innerHTML = `
    <div class="review-summary-box"><small>Selected issue category</small><strong>${escapeHtml(selectedIssueCategory || 'Auto-detect from details')}</strong></div>
    <div class="review-summary-box"><small>Journey details</small><strong>${escapeHtml(journeyStr)}</strong></div>
    <div class="review-summary-box"><small>Description</small><strong>${escapeHtml(descStr.slice(0, 180))}${descStr.length > 180 ? '…' : ''}</strong></div>
    <div class="review-summary-box"><small>Evidence files</small><strong>${escapeHtml(filesStr)}</strong></div>`;
}

function setWizardStep(step, { preserveMessage = false } = {}) {
  wizardStep = Math.max(1, Math.min(4, Number(step) || 1));
  document.querySelectorAll('#wizard-steps [data-wizard-tab]').forEach(btn => {
    const n = Number(btn.dataset.wizardTab);
    btn.classList.toggle('is-active', n === wizardStep);
    btn.classList.toggle('is-done', n < wizardStep);
    btn.setAttribute('aria-selected', n === wizardStep ? 'true' : 'false');
  });
  document.querySelectorAll('#complaint-form [data-wizard-pane]').forEach(pane => {
    pane.classList.toggle('hidden', Number(pane.dataset.wizardPane) !== wizardStep);
  });
  $('#wizard-prev-btn')?.classList.toggle('hidden', wizardStep === 1);
  $('#wizard-next-btn')?.classList.toggle('hidden', wizardStep === 4);
  $('#submit-btn')?.classList.toggle('hidden', wizardStep !== 4);
  if (wizardStep === 4) {
    renderWizardReviewSummary();
  }
  if (!preserveMessage) {
    showMessage('');
  }
}

document.querySelectorAll('#wizard-steps [data-wizard-tab]').forEach(btn => {
  btn.addEventListener('click', () => setWizardStep(Number(btn.dataset.wizardTab)));
});
$('#wizard-prev-btn')?.addEventListener('click', () => setWizardStep(wizardStep - 1));
$('#wizard-next-btn')?.addEventListener('click', () => setWizardStep(wizardStep + 1));

$('#wizard-quick-summary')?.addEventListener('input', (e) => {
  const desc = $('#complaint-form')?.elements.description;
  if (desc) desc.value = e.target.value;
  clearAIReview();
  updateEmergencyBanners();
  scheduleActiveDraftSave();
});

function renderResult(item) {
  const el = $('#result-card');
  if (!el) return;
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
    <div class="card-head">
      <div><h3>Complaint registered</h3><small>Save your reference ID to track live progress</small></div>
      <div class="form-actions">
        <span class="status-badge status-submitted">${escapeHtml(item.complaint_id)}</span>
        <button type="button" class="btn btn-secondary btn-sm" id="result-track-now">Track on timeline →</button>
      </div>
    </div>
    ${criticalAlert}
    <div class="result-grid">
      <div><small>Category</small><strong>${escapeHtml(item.category)}</strong></div>
      <div><small>Subcategory</small><strong>${escapeHtml(item.subcategory)}</strong></div>
      <div><small>AI severity</small><strong>${renderSeverityBadge(item.severity)}</strong></div>
      <div><small>Suggested department</small><strong>${escapeHtml(item.department)}</strong></div>
    </div>
    <p class="micro-copy" style="color:var(--au-text)">${escapeHtml(item.ai_summary || '')}</p>
    ${renderResolutionEstimateBlock(item, { forPassenger: true })}
    ${item.sla_deadline ? `<p class="micro-copy">Prototype SLA target: ${renderSlaBadge(item)} (due ${escapeHtml(new Date(item.sla_deadline).toLocaleString())}; not an official guarantee)</p>` : ''}
    ${reviewWarning}
    <details class="au-disclosure">
      <summary>Technical AI &amp; evidence details</summary>
      <p class="micro-copy" style="margin:0">Mode: ${escapeHtml(modeLabel)} · Evidence: ${escapeHtml((item.ai_evidence_sources || []).join(', ') || 'none')} · Rule signal: ${Number(item.ai_confidence || 0).toFixed(2)} · Method: ${escapeHtml(item.ai_method)}. Scores are triage signals, not measured model accuracy.</p>
    </details>
    ${item.attachments && item.attachments.length ? renderEvidenceViewer(item.complaint_id, item.attachments) : ''}`;
  bindEvidenceViewer(el);
  $('#result-track-now')?.addEventListener('click', async () => {
    navigateTo('pax-complaints');
    if ($('#track-id')) $('#track-id').value = item.complaint_id;
    await renderTrackedComplaint(item.complaint_id);
  });
  el.scrollIntoView({ behavior: 'smooth', block: 'center' });
}

function renderAIReview(item) {
  const card = $('#ai-preview');
  if (!card) return;
  card.classList.remove('hidden');
  const confInfo = item.confidence_info || {};
  const modeLabel = confInfo.inference_mode === 'ai_assisted'
    ? `AI-assisted (${(confInfo.models_used || []).join(', ')})`
    : 'Rule-based fallback';
  const criticalAlert = item.severity === 'Critical'
    ? '<p class="review-warning">EMERGENCY NOTICE: Contact on-board railway staff or call 139 / 112 immediately before waiting for app processing.</p>'
    : '';
  const evidenceText = [
    item.transcript ? `<details><summary>Review extracted transcript</summary><p>${escapeHtml(item.transcript)}</p></details>` : '',
    item.ocr_text ? `<details><summary>Review extracted image text</summary><p>${escapeHtml(item.ocr_text)}</p></details>` : '',
  ].join('');
  const reviewNote = item.manual_review_required
    ? `<p class="review-warning">${confInfo.uncertain_critical ? 'Uncertain critical signal — immediate human review required.' : 'Manual review recommended. Check the category, severity, and extracted evidence before submission.'}</p>`
    : '<p class="micro-copy">Review the suggested details before submitting; railway staff verify all AI triage recommendations.</p>';
  card.innerHTML = `
    <div class="ai-review-heading"><b>AI Insight Panel — preliminary triage preview</b><div class="form-actions"><span class="hitl-badge ai-assist">${escapeHtml(modeLabel)}</span>${renderSeverityBadge(item.severity)}</div></div>
    ${criticalAlert}
    <div class="result-grid">
      <div><small>Suggested category</small><strong>${escapeHtml(item.category)} · ${escapeHtml(item.subcategory)}</strong></div>
      <div><small>Suggested department</small><strong>${escapeHtml(item.department)}</strong></div>
      <div><small>Evidence sources used</small><strong>${escapeHtml((item.evidence_sources || []).join(', ') || 'No readable evidence')}</strong></div>
      <div><small>Review status</small><strong>${item.manual_review_required ? 'Human review flagged' : 'Standard staff check'}</strong></div>
    </div>
    <p class="micro-copy" style="color:var(--au-text)">${escapeHtml(item.summary)}</p>
    ${reviewNote}
    <details class="au-disclosure">
      <summary>Technical AI &amp; evidence details</summary>
      ${evidenceText}
      <p class="micro-copy">Triage signal: ${Number(item.confidence).toFixed(2)} (heuristic, not measured model accuracy) · ${escapeHtml(confInfo.explanation || '')} ${escapeHtml((item.processing_notes || []).join(' · '))}</p>
    </details>`;
}

function clearAIReview() {
  $('#ai-preview')?.classList.add('hidden');
  $('#ai-preview')?.replaceChildren();
}

$('#complaint-form')?.elements.description?.addEventListener('input', (e) => {
  if ($('#wizard-quick-summary')) $('#wizard-quick-summary').value = e.target.value.slice(0, 180);
  clearAIReview();
  updateEmergencyBanners();
});
$('#complaint-form')?.addEventListener('input', scheduleActiveDraftSave);
$('#complaint-form')?.addEventListener('change', scheduleActiveDraftSave);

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

$('#analyze-btn')?.addEventListener('click', async () => {
  const description = $('#complaint-form').elements.description.value.trim();
  if (!description && selectedAttachments.length === 0) {
    showMessage('Enter a complaint description in Step 3 or attach at least one file.', 'error');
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
    const result = await api('/api/complaints/analyse', { method: 'POST', body });
    renderAIReview(result);
  } catch (error) {
    showMessage(`AI review could not be completed: ${error.message}. You can still submit for manual review.`, 'error');
  } finally {
    analysisInProgress = false;
    button.disabled = false;
    button.textContent = 'Preview AI classification';
  }
});

function renderAttachmentPreviews() {
  attachmentPreviewUrls.forEach(url => URL.revokeObjectURL(url));
  attachmentPreviewUrls = [];
  const list = $('#attachment-list');
  if (!list) return;
  list.classList.toggle('hidden', selectedAttachments.length === 0);
  list.innerHTML = selectedAttachments.map((file, index) => {
    const ext = file.name.split('.').pop().toLowerCase();
    const kind = ['jpg', 'jpeg', 'png', 'webp'].includes(ext) ? 'image' : ['mp4', 'mov', 'avi', 'mkv'].includes(ext) ? 'video' : 'audio';
    const url = URL.createObjectURL(file);
    attachmentPreviewUrls.push(url);
    const preview = kind === 'image'
      ? `<img src="${url}" alt="Preview of ${escapeHtml(file.name)}"/>`
      : (kind === 'video' ? `<video src="${url}" controls preload="metadata"></video>` : `<audio src="${url}" controls preload="metadata"></audio>`);
    return `<div class="attachment-preview-card"><div class="attachment-preview-media">${preview}</div><div class="attachment-preview-info"><b title="${escapeHtml(file.name)}">${escapeHtml(file.name)}</b><small>${(file.size / 1024 / 1024).toFixed(2)} MB</small></div><button type="button" class="attachment-remove" data-remove-attachment="${index}" aria-label="Remove ${escapeHtml(file.name)}">Remove</button></div>`;
  }).join('');
  list.querySelectorAll('[data-remove-attachment]').forEach(button => button.addEventListener('click', () => {
    selectedAttachments.splice(Number(button.dataset.removeAttachment), 1);
    clearAIReview();
    renderAttachmentPreviews();
    scheduleActiveDraftSave();
  }));
}

$('#media-file')?.addEventListener('change', event => {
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
  showMessage('');
  renderAttachmentPreviews();
  scheduleActiveDraftSave();
});

function uploadComplaintWithProgress(formData, headers, onProgress) {
  return new Promise((resolve, reject) => {
    if (typeof XMLHttpRequest === 'undefined') {
      fetch('/api/complaints', { method: 'POST', headers, body: formData })
        .then(async res => ({
          status: res.status,
          ok: res.ok,
          replayed: res.headers.get('x-idempotency-replayed') === 'true',
          data: await res.json().catch(() => ({})),
        }))
        .then(resolve)
        .catch(() => reject(new TypeError('Network request failed')));
      return;
    }
    const xhr = new XMLHttpRequest();
    xhr.open('POST', '/api/complaints');
    Object.entries(headers || {}).forEach(([k, v]) => xhr.setRequestHeader(k, v));
    xhr.upload.addEventListener('progress', (e) => {
      if (e.lengthComputable && typeof onProgress === 'function') {
        onProgress(Math.round((e.loaded / e.total) * 100));
      }
    });
    xhr.onload = () => {
      let data = {};
      try { data = JSON.parse(xhr.responseText || '{}'); } catch (_) {}
      resolve({
        status: xhr.status,
        ok: xhr.status >= 200 && xhr.status < 300,
        replayed: xhr.getResponseHeader('x-idempotency-replayed') === 'true',
        data,
      });
    };
    xhr.onerror = () => reject(new TypeError('Network request failed'));
    xhr.send(formData);
  });
}

$('#complaint-form')?.addEventListener('submit', async (event) => {
  event.preventDefault();
  if (submissionInProgress) return;
  const form = event.currentTarget;
  const fields = getComplaintFormFields();
  if (!fields.description.trim() && selectedAttachments.length === 0) {
    showMessage('Enter a complaint description in Step 3 or attach at least one file.', 'error');
    setWizardStep(3, { preserveMessage: true });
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
  const progWrap = $('#upload-progress');
  const progBar = $('#upload-progress-bar');
  const progPct = $('#upload-progress-pct');
  button.disabled = true;
  $('#result-card')?.classList.add('hidden');
  const activeKey = editingQueueKey || window.RailMadadOffline.generateIdempotencyKey();

  if (!navigator.onLine || offlineModeActive || !passengerSignedIn) {
    try {
      const saved = await queueComplaintLocally(fields, selectedAttachments, {
        idempotencyKey: activeKey,
        status: 'pending',
        lastError: !passengerSignedIn && navigator.onLine ? 'Sign in with your passenger account to submit this queued draft.' : null,
      });
      if (saved) {
        showMessage(`Saved offline as draft ${saved.idempotencyKey} on this device. It has NOT reached railway staff yet and will sync automatically when you are online and signed in.`, 'success');
      }
    } finally {
      submissionInProgress = false;
      button.disabled = false;
      updateOfflineBanner();
    }
    return;
  }

  button.textContent = 'Submitting…';
  if (selectedAttachments.length && progWrap) {
    progWrap.classList.remove('hidden');
    if (progBar) progBar.value = 10;
    if (progPct) progPct.textContent = '10%';
  }
  const expectedEmail = currentPassengerEmail;
  const formData = buildComplaintFormData(fields, selectedAttachments, activeKey, expectedEmail);
  try {
    const res = await uploadComplaintWithProgress(
      formData,
      { 'Idempotency-Key': activeKey, 'X-Expected-Passenger-Email': expectedEmail },
      (pct) => {
        if (progBar) progBar.value = pct;
        if (progPct) progPct.textContent = `${pct}%`;
      }
    );
    const result = res.data || {};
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
    selectedIssueCategory = '';
    form.reset();
    if ($('#wizard-quick-summary')) $('#wizard-quick-summary').value = '';
    clearAIReview();
    renderAttachmentPreviews();
    renderDraftEditBanner();
    renderWizardCategoryGrid();
    setWizardStep(1, { preserveMessage: true });
    sessionSubmittedReceipts.unshift({
      serverComplaintId: result.complaint_id,
      idempotencyKey: activeKey,
      category: result.category || 'Complaint',
      submittedAt: new Date().toISOString(),
      replayed: res.replayed,
    });
    renderResult(result);
    showMessage(`Complaint ${result.complaint_id} was registered on the server. Save this ID to track progress.`, 'success');
    await refreshOfflineQueuePanel();
    await loadPassengerComplaints();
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
    progWrap?.classList.add('hidden');
    updateOfflineBanner();
  }
});

$('#pnr-lookup')?.addEventListener('click', async () => {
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
    const result = await api('/api/journey/lookup', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ pnr }) });
    const masked = result.pnr_masked ? ` PNR ${result.pnr_masked}.` : '';
    const simPrefix = result.is_mock ? '[SIMULATED PROTOTYPE DATA] ' : '';
    message.textContent = simPrefix + result.message + masked;
    message.classList.toggle('mock-journey-warning', Boolean(result.is_mock));
    if (result.available) {
      let optOpened = false;
      for (const field of ['train_number', 'train_name', 'journey_date', 'coach_number', 'seat_number', 'journey_from', 'journey_to']) {
        const control = $('#complaint-form').elements[field];
        if (control && result[field] && !control.value.trim()) {
          control.value = result[field];
          if (['train_name', 'journey_from', 'journey_to'].includes(field)) optOpened = true;
        }
      }
      if (optOpened && $('#journey-optional-details')) $('#journey-optional-details').open = true;
      scheduleActiveDraftSave();
    }
  } catch (error) {
    message.textContent = `${error.message} Enter journey details manually.`;
  } finally {
    input.value = '';
    button.disabled = false;
  }
});

/* ==========================================================================
   Passenger My Complaints & Railway Journey Timeline
   ========================================================================== */
function renderPassengerComplaintList() {
  const homeList = $('#pax-recent-list');
  const fullList = $('#pax-complaints-list');
  const q = ($('#pax-complaints-search')?.value || '').trim().toLowerCase();
  const stFilter = $('#pax-complaints-status')?.value || '';

  const activeCount = passengerComplaintsCache.filter(c => !['Resolved', 'Closed'].includes(c.status)).length;
  const resolvedCount = passengerComplaintsCache.filter(c => ['Resolved', 'Closed'].includes(c.status)).length;
  if ($('#pax-kpi-active')) $('#pax-kpi-active').textContent = String(activeCount);
  if ($('#pax-kpi-resolved')) $('#pax-kpi-resolved').textContent = String(resolvedCount);

  const renderRows = (items, emptyMsg) => {
    if (!items.length) return `<div class="empty-state">${escapeHtml(emptyMsg)}</div>`;
    return items.map(item => {
      const actionLabel = item.status === 'Resolved' ? 'Review resolution' : 'Track timeline →';
      const trainCoach = [item.train_number ? `Train ${item.train_number}` : '', item.coach_number ? `Coach ${item.coach_number}` : ''].filter(Boolean).join(' / ') || 'Train not listed';
      return `<div class="recent-row">
        <div class="recent-row-main">
          <div class="recent-row-title">
            <span>${escapeHtml(item.complaint_id)}</span>
            ${renderStatusBadge(item.status)}
            ${renderSeverityBadge(item.severity)}
          </div>
          <div class="recent-row-meta">
            <b>${escapeHtml(item.category)}</b> (${escapeHtml(item.subcategory || 'General')}) · ${escapeHtml(trainCoach)} · Dept: ${escapeHtml(item.department)} · Updated ${escapeHtml(new Date(item.updated_at || item.created_at).toLocaleString())}
          </div>
        </div>
        <div class="recent-row-actions">
          <button type="button" class="btn ${item.status === 'Resolved' ? 'btn-primary' : 'btn-secondary'} btn-sm" data-track-cid="${escapeHtml(item.complaint_id)}">${actionLabel}</button>
        </div>
      </div>`;
    }).join('');
  };

  if (homeList) {
    homeList.innerHTML = renderRows(passengerComplaintsCache.slice(0, 4), 'No complaints submitted yet. Select "Report an issue" above to begin.');
  }
  if (fullList) {
    const filtered = passengerComplaintsCache.filter(item => {
      if (stFilter && item.status !== stFilter) return false;
      if (q) {
        const hay = `${item.complaint_id} ${item.category} ${item.subcategory} ${item.train_number || ''} ${item.coach_number || ''} ${item.description || ''}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
    fullList.innerHTML = renderRows(filtered, passengerComplaintsCache.length ? 'No complaints match your search filter.' : 'No complaints submitted yet.');
  }

  document.querySelectorAll('[data-track-cid]').forEach(btn => {
    btn.addEventListener('click', async () => {
      const cid = btn.dataset.trackCid;
      if (currentViewId !== 'pax-complaints') navigateTo('pax-complaints');
      if ($('#track-id')) $('#track-id').value = cid;
      await renderTrackedComplaint(cid);
      $('#track-result')?.scrollIntoView({ behavior: 'smooth', block: 'start' });
    });
  });
}

async function loadPassengerComplaints() {
  if (!passengerSignedIn) {
    renderPassengerComplaintList();
    return;
  }
  try {
    const res = await api('/api/complaints?paginated=true&page=1&page_size=50');
    passengerComplaintsCache = Array.isArray(res.items) ? res.items : [];
  } catch (_) {
    passengerComplaintsCache = [];
    activeChatConversationId = null;
    lastFailedChatRequest = null;
    resetChatUi();
  }
  renderPassengerComplaintList();
}

$('#pax-complaints-search')?.addEventListener('input', renderPassengerComplaintList);
$('#pax-complaints-status')?.addEventListener('change', renderPassengerComplaintList);

function renderRailwayTimeline(item) {
  const history = item.status_history || [];
  const latestIdx = history.length - 1;
  const completedStops = history.map((entry, idx) => {
    const isLatest = idx === latestIdx;
    const isTerminalDone = item.status === 'Closed';
    let cls = 'is-done';
    if (isLatest && !isTerminalDone) {
      cls = entry.to_status === 'Escalated' ? 'is-escalated' : 'is-current';
    }
    const dotIcon = cls === 'is-done' ? iconSvg('check', 12) : (cls === 'is-escalated' ? iconSvg('alert', 12) : iconSvg('dot', 10));
    const noteParts = [entry.from_status ? `from ${entry.from_status}` : '', entry.note || ''].filter(Boolean).join(' · ');
    return `<li class="rail-stop ${cls}" ${isLatest ? 'aria-current="step"' : ''}>
      <span class="rail-station-dot" aria-hidden="true">${dotIcon}</span>
      <div class="rail-stop-card">
        <div class="rail-stop-top">
          <strong>${escapeHtml(entry.to_status)}</strong>
          <small>${escapeHtml(new Date(entry.created_at).toLocaleString())}</small>
        </div>
        ${noteParts ? `<p class="rail-stop-note">${escapeHtml(noteParts)}</p>` : ''}
      </div>
    </li>`;
  });

  const upcomingStages = [];
  if (!['Resolved', 'Closed'].includes(item.status)) {
    if (!history.some(h => h.to_status === 'Assigned') && !item.assigned_to) {
      upcomingStages.push({ label: 'Assigned to railway staff', desc: 'Pending department assignment' });
    }
    if (item.status !== 'In Progress') {
      upcomingStages.push({ label: 'In Progress', desc: 'Pending staff inspection / resolution work' });
    }
    upcomingStages.push({ label: 'Resolved', desc: 'Pending staff resolution note & verification' });
    upcomingStages.push({ label: 'Closed', desc: 'Pending passenger confirmation & feedback' });
  } else if (item.status === 'Resolved') {
    upcomingStages.push({ label: 'Closed', desc: 'Pending passenger confirmation below' });
  }

  const pendingStops = upcomingStages.map(st => `<li class="rail-stop is-pending">
    <span class="rail-station-dot" aria-hidden="true"></span>
    <div class="rail-stop-card">
      <div class="rail-stop-top"><strong>${escapeHtml(st.label)}</strong><small>Upcoming stage</small></div>
      <p class="rail-stop-note">${escapeHtml(st.desc)}</p>
    </div>
  </li>`);

  if (!completedStops.length && !pendingStops.length) {
    return '<p class="micro-copy">No status events are available.</p>';
  }
  return `<div style="margin-top:16px"><strong>Railway Journey Timeline</strong><ol class="rail-timeline">${completedStops.join('')}${pendingStops.join('')}</ol></div>`;
}

function renderResolutionHistory(item) {
  const history = item.resolution_history || [];
  if (!item.resolution_note && !history.length) return '';
  const latestMeta = item.resolved_by
    ? `<small class="micro-copy">Resolved by <b>${escapeHtml(item.resolved_by)}</b>${item.resolved_at ? ` · ${escapeHtml(new Date(item.resolved_at).toLocaleString())}` : ''}${item.passenger_confirmation_status ? ` · Confirmation: <b>${escapeHtml(item.passenger_confirmation_status)}</b>` : ''}</small>`
    : '';
  const historyHtml = history.length > 1 || (history.length === 1 && history[0].rejection_reason)
    ? `<div style="display:grid;gap:6px;margin-top:8px">${history.map(rec => `<div class="audit-item"><span><b>Cycle ${Number(rec.cycle)}</b> · ${escapeHtml(rec.resolved_by)} · ${escapeHtml(rec.resolution_note)}${rec.rejection_reason ? ` · <i>Rejected: ${escapeHtml(rec.rejection_reason)}</i>` : ''}</span><small>${escapeHtml(rec.confirmation_status)}</small></div>`).join('')}</div>`
    : '';
  return `<div class="resolution-summary"><strong>Resolution details${item.reopen_count ? ` (Reopened ${Number(item.reopen_count)}×)` : ''}</strong>${item.resolution_note ? `<p class="micro-copy" style="color:var(--rf-text)">${escapeHtml(item.resolution_note)}</p>` : ''}${latestMeta}${historyHtml}</div>`;
}

async function renderTrackedComplaint(id) {
  const resultEl = $('#track-result');
  if (!resultEl) return;
  resultEl.classList.remove('hidden');
  resultEl.innerHTML = '<div class="skeleton-line" style="width:65%"></div>';
  const item = await api(`/api/complaints/${encodeURIComponent(id)}`);
  const incidentHtml = item.incident_group
    ? `<div class="incident-box"><strong>Shared incident ${escapeHtml(item.incident_group.incident_id)} (${escapeHtml(item.incident_group.status)})</strong><small class="micro-copy">Affected passengers: <b>${item.incident_group.affected_passengers_count}</b> · Related reports: <b>${item.incident_group.related_complaints_count}</b>. Your complaint ID and tracking stay independent.</small></div>`
    : '';
  const confirmHtml = item.status === 'Resolved'
    ? `<div class="resolution-confirm-box">
        <strong>Verify resolution</strong>
        <p class="micro-copy">Review the resolution note and attached evidence. Accept to close this complaint, or reject with a reason to reopen it for staff review.</p>
        <div class="form-actions" style="margin-top:10px"><button type="button" id="accept-resolution-btn" class="btn btn-primary btn-sm">Accept &amp; Close Complaint</button></div>
        <form id="reopen-form" class="reopen-form"><input name="reason" placeholder="Not resolved? Explain why (min 5 chars) to reject &amp; reopen" required minlength="5" maxlength="500"/><button class="btn btn-danger" type="submit">Reject &amp; Reopen</button></form>
        <div id="reopen-message" class="micro-copy" role="status"></div>
      </div>`
    : '';
  const feedbackHtml = item.status === 'Closed'
    ? `<form id="feedback-form" class="feedback-form"><input name="feedback" value="${escapeHtml(item.feedback || '')}" placeholder="Share feedback about how this closed complaint was handled" required maxlength="2000"/><button class="btn btn-secondary btn-sm" type="submit">Send feedback</button></form><div id="feedback-message" class="micro-copy" role="status">${item.feedback ? `Saved feedback (${escapeHtml(item.feedback_sentiment || 'recorded')}).` : ''}</div>`
    : '<p class="micro-copy">Feedback can be submitted once you accept a resolution and close the complaint.</p>';
  const est = item.resolution_estimate;
  const estSummaryValue = est
    ? (est.requires_immediate_assistance ? 'Call 139 / 112 immediately' : escapeHtml(est.estimated_range_display))
    : 'Not available';

  resultEl.innerHTML = `
    <div class="track-summary">
      <div><small>Complaint ID</small><b>${escapeHtml(item.complaint_id)}</b></div>
      <div><small>Current status</small><b>${renderStatusBadge(item.status)}</b></div>
      <div><small>Department / assigned staff</small><b>${escapeHtml(item.department)} · ${escapeHtml(item.assigned_to || 'Awaiting assignment')}</b></div>
      <div><small>Priority &amp; SLA target</small><b>${renderSeverityBadge(item.severity)} ${renderSlaBadge(item)}</b></div>
      <div><small>Submitted</small><b>${escapeHtml(new Date(item.created_at).toLocaleString())}</b></div>
      <div><small>Estimated resolution</small><b>${estSummaryValue}</b></div>
    </div>
    ${renderResolutionEstimateBlock(item, { forPassenger: true })}
    ${incidentHtml}
    <div class="progress-track"><div class="progress-label"><b>Resolution progress</b><span>${Number(item.progress_percent) || 0}%</span></div><progress max="100" value="${Number(item.progress_percent) || 0}"></progress></div>
    ${renderResolutionHistory(item)}
    ${renderRailwayTimeline(item)}
    ${item.attachments && item.attachments.length ? renderEvidenceViewer(item.complaint_id, item.attachments) : ''}
    ${confirmHtml}
    ${feedbackHtml}`;

  bindEvidenceViewer(resultEl);
  $('#accept-resolution-btn')?.addEventListener('click', async (acceptEvent) => {
    const btn = acceptEvent.currentTarget;
    btn.disabled = true;
    try {
      await api(`/api/complaints/${encodeURIComponent(id)}/confirm-resolution`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ accepted: true }),
      });
      showToast(`Complaint ${id} accepted and closed.`, 'success');
      await renderTrackedComplaint(id);
      await loadPassengerComplaints();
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
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ accepted: false, reason }),
      });
      showToast(`Complaint ${id} reopened for staff review.`, 'info');
      await renderTrackedComplaint(id);
      await loadPassengerComplaints();
    } catch (error) {
      $('#reopen-message').textContent = error.message;
    }
  });
  $('#feedback-form')?.addEventListener('submit', async (feedbackEvent) => {
    feedbackEvent.preventDefault();
    const feedback = new FormData(feedbackEvent.currentTarget).get('feedback');
    try {
      const response = await api(`/api/complaints/${encodeURIComponent(id)}/feedback`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ feedback }),
      });
      $('#feedback-message').textContent = `Feedback saved. Detected sentiment: ${response.sentiment}.`;
      showToast('Thank you for your feedback.', 'success');
    } catch (error) {
      $('#feedback-message').textContent = error.message;
    }
  });
}

$('#track-form')?.addEventListener('submit', async (event) => {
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

/* ==========================================================================
   Shared Staff & Admin Detail Workspace (AI Insight, HITL, Duplicates, Resolve)
   ========================================================================== */
function renderCorrectionPanel(item) {
  const origCat = item.ai_predicted_category || item.category;
  const origSub = item.ai_predicted_subcategory || item.subcategory;
  const origSev = item.ai_predicted_severity || item.severity;
  const origDept = item.ai_predicted_department || item.department;
  const correctionMeta = item.corrected_by
    ? `<p class="micro-copy"><b>Last reviewed by:</b> ${escapeHtml(item.corrected_by)}${item.corrected_at ? ` · ${escapeHtml(new Date(item.corrected_at).toLocaleString())}` : ''} · <b>Reason:</b> ${escapeHtml(item.correction_reason || '—')}</p>`
    : '';
  const comparison = `<div class="ai-insight-card">
    <div class="ai-review-heading"><b>AI Insight &amp; Classification Summary</b><small class="micro-copy" style="margin:0">Signal: ${Number(item.ai_confidence || 0).toFixed(2)} (not accuracy) · Evidence: ${escapeHtml((item.ai_evidence_sources || []).join(', ') || 'text')}</small></div>
    <div class="hitl-comparison">
      <div class="hitl-box"><small>Original AI prediction</small><b>${escapeHtml(origCat)} · ${escapeHtml(origSub)}</b><span>${escapeHtml(origSev)} · ${escapeHtml(origDept)}</span></div>
      <div class="hitl-box"><small>${item.ai_corrected ? 'Corrected classification' : 'Current classification'}</small><b>${escapeHtml(item.category)} · ${escapeHtml(item.subcategory)}</b><span>${escapeHtml(item.severity)} · ${escapeHtml(item.department)} · Priority ${escapeHtml(item.priority_score)}</span></div>
    </div>
    ${correctionMeta}
  </div>`;
  if (staffRole === 'viewer' || item.status === 'Closed') return comparison;
  const wasCritical = item.severity === 'Critical' || origSev === 'Critical';
  const catOptions = (categoryNames.length ? categoryNames : [item.category]).map(c => `<option value="${escapeHtml(c)}" ${c === item.category ? 'selected' : ''}>${escapeHtml(c)}</option>`).join('');
  const deptOptions = (departmentNames.length ? departmentNames : [item.department]).map(d => `<option value="${escapeHtml(d)}" ${d === item.department ? 'selected' : ''}>${escapeHtml(d)}</option>`).join('');
  const sevOptions = ['Critical', 'High', 'Medium', 'Low'].map(s => {
    const disabled = (wasCritical && s !== 'Critical' && staffRole !== 'admin') ? 'disabled' : '';
    return `<option value="${s}" ${s === item.severity ? 'selected' : ''} ${disabled}>${s}</option>`;
  }).join('');
  const criticalConfirm = (wasCritical && staffRole === 'admin')
    ? '<label class="hitl-downgrade-confirm"><input type="checkbox" name="confirm_critical_downgrade" /> Confirm safety verification to downgrade a Critical complaint</label>'
    : (wasCritical ? '<p class="micro-copy">Critical complaints can only be downgraded by an administrator after safety verification.</p>' : '');
  const needsReviewOpen = !item.human_reviewed && item.manual_review_required;
  return `${comparison}<details class="au-disclosure" ${needsReviewOpen ? 'open' : ''}>
    <summary>Review or correct AI classification (HITL)</summary>
    <form class="hitl-form" style="margin-top:0" data-correction-form="${escapeHtml(item.complaint_id)}">
      <strong>Human-in-the-loop AI correction</strong>
      <div class="hitl-form-grid">
        <label>Category<select name="category" required>${catOptions}</select></label>
        <label>Subcategory<input name="subcategory" value="${escapeHtml(item.subcategory)}" required minlength="2" maxlength="100" /></label>
        <label>Severity<select name="severity" required>${sevOptions}</select></label>
        <label>Department<select name="department" required>${deptOptions}</select></label>
      </div>
      <label>Correction reason (required, min 5 characters)<input name="reason" placeholder="Short reason for correction or verification" required minlength="5" maxlength="500" /></label>
      ${criticalConfirm}
      <div class="form-actions"><button type="submit" class="btn btn-secondary btn-sm">Save AI correction</button><span class="micro-copy hitl-feedback" role="status"></span></div>
    </form>
  </details>`;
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
    <label>Resolution note (required, min 5 characters)<textarea name="resolution_note" rows="3" required minlength="5" maxlength="2000" placeholder="Describe corrective action taken before asking passenger to confirm">${escapeHtml(item.resolution_note || '')}</textarea></label>
    <label>Resolution evidence (optional photos/audio/video)<input type="file" name="files" multiple accept=".jpg,.jpeg,.png,.webp,.mp4,.mov,.avi,.mkv,.mp3,.wav,.m4a,.aac,.ogg" /></label>
    <small class="micro-copy">${optionalNote}</small>
    ${groupToggle}
    <div class="form-actions"><button type="submit" class="btn btn-primary btn-sm">Mark Resolved &amp; Request Confirmation</button><small class="micro-copy resolve-feedback" role="status"></small></div>
  </form>`;
}

async function loadComplaintDuplicates(complaintId, slot, onChanged) {
  if (!slot) return;
  try {
    const data = await api(`/api/complaints/${encodeURIComponent(complaintId)}/duplicates`);
    const group = data.incident_group;
    const suggestions = data.suggestions || [];
    const groupHtml = group
      ? `<div class="incident-box"><strong>Shared incident: ${escapeHtml(group.incident_id)} (${escapeHtml(group.status)})</strong><small class="micro-copy">${escapeHtml(group.title)} · Affected passengers: <b>${group.affected_passengers_count}</b> · Related complaints: <b>${group.related_complaints_count}</b> (${escapeHtml((group.related_complaint_ids || []).join(', '))})</small></div>`
      : '';
    const sugHtml = suggestions.length
      ? `<div class="duplicate-list">${suggestions.map(s => `<div class="duplicate-card"><div><b>Candidate ${escapeHtml(s.other_complaint_id)}</b> (${escapeHtml(s.other_status)}) · ${escapeHtml(s.other_category)} / ${escapeHtml(s.other_subcategory)} · Train ${escapeHtml(s.other_train_number || '—')} / Coach ${escapeHtml(s.other_coach_number || '—')} · Score ${Math.round(Number(s.similarity_score || 0) * 100)}%<div class="duplicate-reasons">${(s.match_reasons || []).map(r => `<span>${escapeHtml(r)}</span>`).join('')}</div></div>${s.status === 'pending' && staffRole !== 'viewer' ? `<div class="form-actions"><button type="button" class="btn btn-secondary btn-sm" data-confirm-dup="${s.id}">Confirm group</button><button type="button" class="btn-danger" data-reject-dup="${s.id}">Reject</button></div>` : `<span class="hitl-badge ${s.status === 'confirmed' ? 'corrected' : ''}">${escapeHtml(s.status)}</span>`}</div>`).join('')}</div>`
      : (group ? '' : '<p class="micro-copy">No duplicate incident suggestions for this complaint.</p>');
    slot.innerHTML = groupHtml + sugHtml;
    slot.querySelectorAll('[data-confirm-dup]').forEach(btn => btn.addEventListener('click', async () => {
      btn.disabled = true;
      try {
        await api(`/api/complaints/${encodeURIComponent(complaintId)}/duplicates/${btn.dataset.confirmDup}/confirm`, { method: 'POST' });
        showToast('Duplicate group confirmed.', 'success');
        await onChanged();
      } catch (error) { showToast(error.message, 'error'); btn.disabled = false; }
    }));
    slot.querySelectorAll('[data-reject-dup]').forEach(btn => btn.addEventListener('click', async () => {
      btn.disabled = true;
      try {
        await api(`/api/complaints/${encodeURIComponent(complaintId)}/duplicates/${btn.dataset.rejectDup}/reject`, { method: 'POST' });
        showToast('Duplicate suggestion dismissed.', 'info');
        await onChanged();
      } catch (error) { showToast(error.message, 'error'); btn.disabled = false; }
    }));
  } catch (error) {
    slot.innerHTML = `<p class="micro-copy">${escapeHtml(error.message)}</p>`;
  }
}

function buildComplaintsQuery(params = {}) {
  const qs = new URLSearchParams();
  Object.entries(params).forEach(([k, v]) => {
    if (v !== undefined && v !== null && String(v) !== '') {
      qs.set(k, String(v));
    }
  });
  return `/api/complaints?${qs.toString()}`;
}

function indexComplaints(list = []) {
  (list || []).forEach(c => {
    if (c && c.complaint_id) complaintsById[c.complaint_id] = c;
  });
}

async function openComplaintDetailInto(complaintId, paneSelector, { onUpdated, showCloseBtn = false, onClose = null } = {}) {
  const pane = $(paneSelector);
  if (!pane) return;
  pane.classList.remove('hidden');
  pane.innerHTML = '<div class="skeleton-line" style="width:70%"></div><div class="skeleton-line" style="width:45%;margin-top:10px"></div>';
  try {
    let baseItem = complaintsById[complaintId] || null;
    const reqs = [api(`/api/complaints/${encodeURIComponent(complaintId)}`)];
    if (!baseItem) {
      reqs.push(api(buildComplaintsQuery({ paginated: true, page: 1, page_size: 10, q: complaintId })).catch(() => null));
    }
    const [trackingData, searchRes] = await Promise.all(reqs);
    if (!baseItem && searchRes && Array.isArray(searchRes.items)) {
      indexComplaints(searchRes.items);
      baseItem = complaintsById[complaintId] || null;
    }
    const item = { ...(baseItem || {}), ...(trackingData || {}) };
    const transitions = {
      'Submitted': ['Under Review', 'Assigned', 'Escalated'],
      'Assigned': ['Under Review', 'In Progress', 'Escalated'],
      'Under Review': ['Assigned', 'In Progress', 'Resolved', 'Escalated'],
      'In Progress': ['Under Review', 'Resolved', 'Escalated'],
      'Escalated': ['Under Review', 'Assigned', 'In Progress', 'Resolved'],
      'Resolved': ['In Progress', 'Closed'],
      'Closed': [],
    };
    const allowedNext = (transitions[item.status] || []).filter(s => !(item.status === 'Resolved' && item.passenger_confirmation_status === 'pending' && s === 'Closed'));

    let contextNextBtn = '';
    if (staffRole !== 'viewer') {
      if (['Submitted', 'Assigned', 'Under Review'].includes(item.status)) {
        contextNextBtn = '<button type="button" class="btn btn-primary btn-sm" data-quick-status="In Progress">Start work →</button>';
      } else if (item.status === 'In Progress' || item.status === 'Escalated') {
        contextNextBtn = '<button type="button" class="btn btn-primary btn-sm" id="jump-resolve-btn">Prepare resolution ↓</button>';
      }
    }

    const statusControls = staffRole !== 'viewer' && allowedNext.length
      ? `<div class="form-actions">
          ${contextNextBtn}
          <select id="detail-status-select" class="status-select" aria-label="Change complaint status">
            <option value="${escapeHtml(item.status)}">${escapeHtml(item.status)}</option>
            ${allowedNext.map(s => `<option value="${escapeHtml(s)}">${escapeHtml(s)}</option>`).join('')}
          </select>
          <button type="button" class="btn btn-secondary btn-sm" id="detail-status-save">Update status</button>
        </div>`
      : '';

    const adminAssignControl = staffRole === 'admin'
      ? `<div class="form-actions" style="margin-top:8px">
          <label style="display:flex;align-items:center;gap:8px">Assigned staff
            <select id="detail-assign-select" class="assignee-select">
              <option value="">Unassigned</option>
              ${staffUsers.filter(u => u.role === 'staff' && u.enabled && u.available && u.department === item.department).map(u => `<option value="${escapeHtml(u.username)}" ${u.username === item.assigned_to ? 'selected' : ''}>${escapeHtml(u.username)}</option>`).join('')}
            </select>
          </label>
        </div>`
      : '';

    const journeyLine = [
      item.train_number ? `Train ${item.train_number}` : '',
      item.coach_number ? `Coach ${item.coach_number}` : '',
      item.seat_number ? `Seat ${item.seat_number}` : '',
      (item.journey_from || item.journey_to) ? `${item.journey_from || '?'} → ${item.journey_to || '?'}` : '',
      item.journey_date || '',
    ].filter(Boolean).join(' · ') || 'No journey metadata recorded';

    const slaLine = item.sla_deadline
      ? `<p class="micro-copy"><b>SLA target:</b> ${escapeHtml(new Date(item.sla_deadline).toLocaleString())} · ${renderSlaBadge(item)}${item.sla_escalation_reason ? ` · <b>Escalation reason:</b> ${escapeHtml(item.sla_escalation_reason)}` : ''}</p>`
      : '';

    pane.innerHTML = `
      <div class="card-head">
        <div>
          <h3>${escapeHtml(item.complaint_id)} · ${escapeHtml(item.category)}</h3>
          <small>${escapeHtml(journeyLine)} · Dept: <b>${escapeHtml(item.department)}</b> · Owner: <b>${escapeHtml(item.assigned_to || 'Unassigned')}</b></small>
        </div>
        <div class="form-actions">
          ${renderStatusBadge(item.status)}
          ${renderSeverityBadge(item.severity)}
          ${showCloseBtn ? '<button type="button" class="btn btn-ghost btn-sm" id="detail-close-btn">Close</button>' : ''}
        </div>
      </div>
      ${statusControls}
      ${adminAssignControl}
      <div style="margin-top:12px;padding:12px 14px;border-radius:8px;background:var(--rf-bg-alt);border:1px solid var(--rf-border-subtle)">
        <small style="display:block;font-size:11px;text-transform:uppercase;color:var(--rf-text-muted)">Passenger description</small>
        <p style="margin:4px 0 0;font-size:14px;color:var(--rf-text)">${escapeHtml(item.description || item.ai_summary || 'No text description provided.')}</p>
      </div>
      ${slaLine}
      ${renderResolutionEstimateBlock(item, { forPassenger: false })}
      ${renderResolutionHistory(item)}
      ${renderCorrectionPanel(item)}
      ${(item.attachments && item.attachments.length) ? renderEvidenceViewer(item.complaint_id, item.attachments) : ''}
      <div class="incident-detail-slot"><p class="micro-copy">Checking duplicate incident grouping…</p></div>
      ${renderStaffResolutionPanel(item)}
      ${renderRailwayTimeline(item)}`;

    bindEvidenceViewer(pane);
    loadComplaintDuplicates(item.complaint_id, pane.querySelector('.incident-detail-slot'), async () => {
      await onUpdated();
      await openComplaintDetailInto(complaintId, paneSelector, { onUpdated, showCloseBtn, onClose });
    });

    pane.querySelector('#detail-close-btn')?.addEventListener('click', () => {
      pane.classList.add('hidden');
      if (typeof onClose === 'function') onClose();
    });

    pane.querySelector('#jump-resolve-btn')?.addEventListener('click', () => {
      const noteEl = pane.querySelector('[data-resolve-form] textarea[name="resolution_note"]');
      noteEl?.scrollIntoView({ behavior: 'smooth', block: 'center' });
      noteEl?.focus();
    });

    pane.querySelector('[data-quick-status]')?.addEventListener('click', async (ev) => {
      const nextStatus = ev.currentTarget.dataset.quickStatus;
      ev.currentTarget.disabled = true;
      try {
        await api(`/api/complaints/${encodeURIComponent(complaintId)}/status`, {
          method: 'PATCH',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ status: nextStatus, human_reviewed: true }),
        });
        showToast(`Status updated to ${nextStatus}.`, 'success');
        await onUpdated();
        await openComplaintDetailInto(complaintId, paneSelector, { onUpdated, showCloseBtn, onClose });
      } catch (err) {
        showToast(err.message, 'error');
        ev.currentTarget.disabled = false;
      }
    });

    pane.querySelector('#detail-status-save')?.addEventListener('click', async () => {
      const next = pane.querySelector('#detail-status-select')?.value;
      if (next === 'Resolved') {
        const noteEl = pane.querySelector('[data-resolve-form] textarea[name="resolution_note"]');
        const fb = pane.querySelector('[data-resolve-form] .resolve-feedback');
        if (fb) fb.textContent = 'Enter a resolution note and optionally attach proof below before marking Resolved.';
        noteEl?.scrollIntoView({ behavior: 'smooth', block: 'center' });
        noteEl?.focus();
        return;
      }
      try {
        await api(`/api/complaints/${encodeURIComponent(complaintId)}/status`, {
          method: 'PATCH',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ status: next, human_reviewed: true }),
        });
        showToast(`Status updated to ${next}.`, 'success');
        await onUpdated();
        await openComplaintDetailInto(complaintId, paneSelector, { onUpdated, showCloseBtn, onClose });
      } catch (err) {
        showToast(err.message, 'error');
      }
    });

    pane.querySelector('#detail-assign-select')?.addEventListener('change', async (ev) => {
      const assigned_to = ev.target.value || null;
      ev.target.disabled = true;
      try {
        await api(`/api/complaints/${encodeURIComponent(complaintId)}/assignment`, {
          method: 'PATCH',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ assigned_to, department: item.department }),
        });
        showToast(assigned_to ? `Assigned to ${assigned_to}.` : 'Complaint unassigned.', 'success');
        await onUpdated();
        await openComplaintDetailInto(complaintId, paneSelector, { onUpdated, showCloseBtn, onClose });
      } catch (err) {
        showToast(err.message, 'error');
        ev.target.disabled = false;
      }
    });

    const corrForm = pane.querySelector('[data-correction-form]');
    corrForm?.addEventListener('submit', async (ev) => {
      ev.preventDefault();
      const fd = new FormData(corrForm);
      const sevVal = fd.get('severity');
      const wasCrit = item.severity === 'Critical' || (item.ai_predicted_severity === 'Critical');
      if (wasCrit && sevVal !== 'Critical' && fd.get('confirm_critical_downgrade') === 'on') {
        const ok = await confirmAction({
          title: 'Downgrade Critical complaint?',
          body: `Confirm safety verification to downgrade ${complaintId} from Critical to ${sevVal}. Original AI prediction remains preserved.`,
          confirmLabel: 'Confirm downgrade',
          danger: true,
        });
        if (!ok) return;
      }
      const btn = corrForm.querySelector('button[type="submit"]');
      const fb = corrForm.querySelector('.hitl-feedback');
      btn.disabled = true;
      fb.textContent = 'Saving correction…';
      try {
        await api(`/api/complaints/${encodeURIComponent(complaintId)}/correction`, {
          method: 'PATCH',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            category: fd.get('category'),
            subcategory: fd.get('subcategory'),
            severity: sevVal,
            department: fd.get('department'),
            reason: fd.get('reason'),
            confirm_critical_downgrade: fd.get('confirm_critical_downgrade') === 'on',
          }),
        });
        showToast('AI correction saved.', 'success');
        await onUpdated();
        await openComplaintDetailInto(complaintId, paneSelector, { onUpdated, showCloseBtn, onClose });
      } catch (err) {
        fb.textContent = err.message;
        btn.disabled = false;
      }
    });

    const resForm = pane.querySelector('[data-resolve-form]');
    resForm?.addEventListener('submit', async (ev) => {
      ev.preventDefault();
      const fd = new FormData(resForm);
      const btn = resForm.querySelector('button[type="submit"]');
      const fb = resForm.querySelector('.resolve-feedback');
      btn.disabled = true;
      fb.textContent = 'Saving verified resolution…';
      try {
        const prop = resForm.querySelector('input[name="propagate_to_incident"]');
        fd.set('propagate_to_incident', prop && prop.checked ? 'true' : 'false');
        const res = await fetch(`/api/complaints/${encodeURIComponent(complaintId)}/resolve`, { method: 'POST', body: fd });
        const data = await res.json().catch(() => ({}));
        if (!res.ok) throw new Error(data.detail || 'Could not resolve complaint');
        showToast(`Complaint ${complaintId} marked Resolved.`, 'success');
        await onUpdated();
        await openComplaintDetailInto(complaintId, paneSelector, { onUpdated, showCloseBtn, onClose });
      } catch (err) {
        fb.textContent = err.message;
        btn.disabled = false;
      }
    });
  } catch (error) {
    pane.innerHTML = `<p class="evidence-status">${escapeHtml(error.message)}</p>`;
  }
}

/* ==========================================================================
   Staff / Viewer Master-Detail Workspace
   ========================================================================== */
async function refreshStaffWorkspace() {
  if (!staffRole || staffRole === 'admin') return;
  const seq = ++staffRefreshSeq;
  const listEl = $('#staff-queue-list');
  try {
    let statusParam = $('#staff-filter-status')?.value || '';
    let severityParam = '';
    let slaParam = '';
    let groupParam = '';
    if (staffQuickFilter === 'critical') severityParam = 'Critical';
    else if (staffQuickFilter === 'overdue') slaParam = 'true';
    else if (staffQuickFilter === 'in_progress') statusParam = 'In Progress';
    else if (staffQuickFilter === 'resolved') statusParam = 'Resolved';
    else if (staffQuickFilter === 'duplicates') groupParam = 'pending_suggestions';

    const q = $('#staff-filter-search')?.value || '';
    const cat = $('#staff-filter-category')?.value || '';
    const [metrics, pageData] = await Promise.all([
      api('/api/analytics'),
      api(buildComplaintsQuery({
        paginated: true,
        page: staffQueuePage,
        page_size: 15,
        q,
        status: statusParam,
        severity: severityParam,
        category: cat,
        sla_overdue: slaParam,
        grouping: groupParam,
      })),
    ]);
    if (seq !== staffRefreshSeq) return;
    indexComplaints(pageData.items || []);
    lastAnalyticsSnapshot = metrics;
    if ($('#staff-kpi-assigned')) $('#staff-kpi-assigned').textContent = String(metrics.total_complaints || 0);
    if ($('#staff-kpi-critical')) $('#staff-kpi-critical').textContent = String(metrics.critical_complaints || 0);
    if ($('#staff-kpi-overdue')) $('#staff-kpi-overdue').textContent = String(metrics.sla_overdue_complaints ?? metrics.overdue_complaints ?? 0);
    if ($('#staff-kpi-progress')) $('#staff-kpi-progress').textContent = String(metrics.in_progress_complaints || 0);
    if ($('#staff-kpi-resolved')) $('#staff-kpi-resolved').textContent = String(metrics.resolved_complaints || 0);

    staffQueuePages = pageData.pages || 1;
    $('#staff-page-label').textContent = `Page ${pageData.page} of ${staffQueuePages} · ${pageData.total} cases`;
    $('#staff-page-prev').disabled = pageData.page <= 1;
    $('#staff-page-next').disabled = pageData.page >= staffQueuePages;

    const items = pageData.items || [];
    if (!items.length) {
      listEl.innerHTML = '<div class="empty-state">No complaints match your current filter.</div>';
      return;
    }

    listEl.innerHTML = items.map(item => {
      const sel = item.complaint_id === selectedStaffComplaintId ? 'is-selected' : '';
      const critCls = item.severity === 'Critical' ? 'is-critical-row' : '';
      const overCls = item.sla_status === 'overdue' ? 'is-overdue-row' : '';
      const trainCoach = [item.train_number || '—', item.coach_number || '—'].join(' / ');
      const sla = renderSlaBadge(item);
      const summary = (item.description || item.ai_summary || item.subcategory || '').slice(0, 72);
      return `<button type="button" class="queue-item ${critCls} ${overCls} ${sel}" data-staff-select="${escapeHtml(item.complaint_id)}">
        <div class="queue-item-top">
          <span class="queue-item-id">${escapeHtml(item.complaint_id)}</span>
          <div class="form-actions">${renderSeverityBadge(item.severity)}${renderStatusBadge(item.status)}</div>
        </div>
        <div class="queue-item-summary">${escapeHtml(item.category)} · ${escapeHtml(summary)}${summary.length >= 72 ? '…' : ''}</div>
        <div class="queue-item-meta"><span>${escapeHtml(trainCoach)}</span>${sla}<span>${escapeHtml(item.department)}</span></div>
      </button>`;
    }).join('');

    listEl.querySelectorAll('[data-staff-select]').forEach(btn => {
      btn.addEventListener('click', async () => {
        selectedStaffComplaintId = btn.dataset.staffSelect;
        listEl.querySelectorAll('[data-staff-select]').forEach(b => b.classList.toggle('is-selected', b.dataset.staffSelect === selectedStaffComplaintId));
        $('#staff-inbox')?.classList.add('is-detail-open');
        await openComplaintDetailInto(selectedStaffComplaintId, '#staff-detail-pane', {
          onUpdated: refreshStaffWorkspace,
        });
      });
    });

    if (!selectedStaffComplaintId && items[0] && window.innerWidth >= 1024) {
      selectedStaffComplaintId = items[0].complaint_id;
      listEl.querySelector(`[data-staff-select="${CSS.escape(selectedStaffComplaintId)}"]`)?.classList.add('is-selected');
      await openComplaintDetailInto(selectedStaffComplaintId, '#staff-detail-pane', {
        onUpdated: refreshStaffWorkspace,
      });
    }
  } catch (error) {
    listEl.innerHTML = `<div class="evidence-status">${escapeHtml(error.message)}</div>`;
  }
}

$('#staff-refresh-btn')?.addEventListener('click', refreshStaffWorkspace);
$('#staff-detail-back')?.addEventListener('click', () => {
  $('#staff-inbox')?.classList.remove('is-detail-open');
});
document.querySelectorAll('[data-staff-qfilter]').forEach(btn => {
  btn.addEventListener('click', () => {
    staffQuickFilter = btn.dataset.staffQfilter;
    document.querySelectorAll('[data-staff-qfilter]').forEach(p => p.classList.toggle('is-active', p === btn));
    staffQueuePage = 1;
    refreshStaffWorkspace();
  });
});
['#staff-filter-status', '#staff-filter-category'].forEach(sel => $(sel)?.addEventListener('change', () => {
  staffQueuePage = 1;
  refreshStaffWorkspace();
}));
$('#staff-filter-search')?.addEventListener('input', () => {
  clearTimeout(staffSearchDebounce);
  staffSearchDebounce = setTimeout(() => { staffQueuePage = 1; refreshStaffWorkspace(); }, 300);
});
$('#staff-page-prev')?.addEventListener('click', () => { if (staffQueuePage > 1) { staffQueuePage -= 1; refreshStaffWorkspace(); } });
$('#staff-page-next')?.addEventListener('click', () => { if (staffQueuePage < staffQueuePages) { staffQueuePage += 1; refreshStaffWorkspace(); } });

async function reloadStaffMaintenance() {
  const host = $('#staff-maintenance-container');
  if (!host) return;
  try {
    const data = await api('/api/maintenance/recommendations?window_days=30&include_dismissed=true');
    const flagged = data.flagged_coaches || [];
    const recs = data.recommendations || [];
    host.innerHTML = `
      <div class="card-head"><div><h3>Recurring coach intelligence (read-only)</h3><small>${escapeHtml(data.window_days || 30)}-day rule-based window</small></div></div>
      ${flagged.length ? flagged.map(fc => `<div class="flagged-coach-card"><b>Train ${escapeHtml(fc.train_number)} · Coach ${escapeHtml(fc.coach_number)}</b><span>Risk ${Number(fc.coach_risk_score)}/100 · ${escapeHtml((fc.categories_affected || []).join(', '))}</span></div>`).join('') : ''}
      ${recs.length ? recs.map(r => `<div class="maint-card"><div class="maint-head"><b>${escapeHtml(r.category)} · Train ${escapeHtml(r.train_number)} / Coach ${escapeHtml(r.coach_number)}</b>${renderSeverityBadge(r.risk_level)}</div><p class="micro-copy">${escapeHtml(r.recommendation)}</p></div>`).join('') : '<div class="empty-state">No recurring maintenance issues detected yet.</div>'}`;
  } catch (err) {
    host.innerHTML = `<div class="evidence-status">${escapeHtml(err.message)}</div>`;
  }
}

/* ==========================================================================
   Admin Control Centre: Overview, Analytics, Complaints, AI Review, Maint, Staff
   ========================================================================== */
function renderBars(container, items, className = 'bar-fill') {
  if (!container) return;
  if (!items || !items.length) {
    container.className = 'bar-list empty-state';
    container.textContent = 'No records available yet.';
    return;
  }
  container.className = 'bar-list';
  const max = Math.max(...items.map(x => x.count), 1);
  container.innerHTML = items.map(item => `<div class="bar-row"><span>${escapeHtml(item.label)}</span><div class="bar-track"><div class="${className}" style="width:${(item.count / max) * 100}%"></div></div><b class="bar-count">${item.count}</b></div>`).join('');
}

function renderSeverity(items, target = $('#severity-chart')) {
  const container = target;
  if (!container) return;
  if (!items || !items.length) {
    container.className = 'severity-list empty-state';
    container.textContent = 'No data recorded yet.';
    return;
  }
  container.className = 'severity-list';
  const order = ['Critical', 'High', 'Medium', 'Low'];
  const sorted = [...items].sort((a, b) => order.indexOf(a.label) - order.indexOf(b.label));
  container.innerHTML = sorted.map(item => `<div class="severity-row"><span class="severity-label"><i class="severity-dot ${escapeHtml(item.label)}"></i>${escapeHtml(item.label)}</span><b>${item.count}</b></div>`).join('');
}

function renderTrendChart(container, dailyTrend = []) {
  if (!container) return;
  if (!dailyTrend || !dailyTrend.length) {
    container.innerHTML = '<div class="empty-state">No complaint trend data available yet.</div>';
    return;
  }
  const maxCount = Math.max(...dailyTrend.map(d => Number(d.count || 0)), 1);
  const w = 560;
  const h = 150;
  const barSlot = w / dailyTrend.length;
  const barW = Math.max(14, barSlot - 10);
  const barsSvg = dailyTrend.map((d, i) => {
    const val = Number(d.count || 0);
    const barH = Math.max(val > 0 ? 8 : 3, Math.round((val / maxCount) * 105));
    const x = Math.round(i * barSlot + (barSlot - barW) / 2);
    const y = 122 - barH;
    const fill = val > 0 ? (val === maxCount ? '#0E7490' : '#0369A1') : '#E2E8F0';
    return `<g><title>${escapeHtml(d.label)}: ${val} complaints</title><rect x="${x}" y="${y}" width="${barW}" height="${barH}" rx="4" fill="${fill}"/><text x="${x + barW / 2}" y="140" font-size="9" text-anchor="middle" fill="#475569">${i % 2 === 0 || i === dailyTrend.length - 1 ? escapeHtml(d.label) : ''}</text></g>`;
  }).join('');
  const total14 = dailyTrend.reduce((s, d) => s + Number(d.count || 0), 0);
  container.innerHTML = `
    <svg class="trend-svg" viewBox="0 0 ${w} ${h}" role="img" aria-label="14-day complaint volume trend">
      <line x1="0" y1="122" x2="${w}" y2="122" stroke="#E2E8F0" stroke-width="1" />
      ${barsSvg}
    </svg>
    <div class="trend-legend"><span>Past 14 days total: <b>${total14}</b></span><span>Peak day: <b>${maxCount}</b></span></div>`;
}

function renderAttentionCentre(metrics) {
  const grid = $('#admin-attention-grid');
  if (!grid) return;
  const revStats = metrics.ai_review_metrics || {};
  const maintSum = (metrics.maintenance_intelligence || {}).summary || {};
  const cards = [
    { label: 'Critical open', count: metrics.critical_complaints || 0, tone: 'tone-critical', meta: 'Immediate safety/medical review', action: 'critical' },
    { label: 'SLA overdue', count: metrics.sla_overdue_complaints ?? 0, tone: 'tone-warning', meta: 'Past deadline target', action: 'overdue' },
    { label: 'Unassigned', count: metrics.unassigned_complaints || 0, tone: '', meta: 'Needs staff owner', action: 'unassigned' },
    { label: 'Low-confidence AI', count: revStats.low_confidence_unreviewed || 0, tone: 'tone-teal', meta: 'Pending AI review', action: 'ai_review' },
    { label: 'Maintenance alerts', count: maintSum.open_recommendations || 0, tone: 'tone-purple', meta: `${maintSum.flagged_coaches_count || 0} flagged coaches`, action: 'maintenance' },
    { label: 'Reopened cases', count: metrics.reopened_complaints || 0, tone: 'tone-warning', meta: 'Passenger rejected resolution', action: 'reopened' },
  ];
  grid.innerHTML = cards.map(c => `<button type="button" class="attention-card ${c.tone}" data-attention="${c.action}">
    <strong>${Number(c.count)}</strong>
    <span>${escapeHtml(c.label)}</span>
    <small>${escapeHtml(c.meta)}</small>
  </button>`).join('');
  grid.querySelectorAll('[data-attention]').forEach(btn => {
    btn.addEventListener('click', async () => {
      const act = btn.dataset.attention;
      if (act === 'maintenance') {
        navigateTo('admin-maintenance');
        return;
      }
      if (act === 'ai_review') {
        navigateTo('admin-ai-review');
        return;
      }
      resetAdminFilters();
      if (act === 'critical') $('#filter-severity').value = 'Critical';
      else if (act === 'overdue') $('#filter-sla').value = 'true';
      else if (act === 'unassigned') $('#filter-unassigned').value = 'true';
      else if (act === 'reopened' && $('#filter-reopened')) $('#filter-reopened').value = 'true';
      dashboardPage = 1;
      navigateTo('admin-complaints');
      await refreshDashboard();
    });
  });
}

function resetAdminFilters() {
  ['#filter-search', '#filter-status', '#filter-severity', '#filter-category', '#filter-department', '#filter-unassigned', '#filter-sla', '#filter-reopened', '#filter-grouping', '#filter-review-queue'].forEach(sel => {
    const el = $(sel);
    if (el) el.value = '';
  });
}

function renderComplaints(items) {
  const tbody = $('#complaint-rows');
  if (!tbody) return;
  if (!items.length) {
    tbody.innerHTML = '<tr><td colspan="8" class="empty-state">No complaints match these filters.</td></tr>';
    return;
  }
  const transitions = {
    'Submitted': ['Under Review', 'Assigned', 'Escalated'],
    'Assigned': ['Under Review', 'In Progress', 'Escalated'],
    'Under Review': ['Assigned', 'In Progress', 'Resolved', 'Escalated'],
    'In Progress': ['Under Review', 'Resolved', 'Escalated'],
    'Escalated': ['Under Review', 'Assigned', 'In Progress', 'Resolved'],
    'Resolved': ['In Progress', 'Closed'],
    'Closed': [],
  };
  tbody.innerHTML = items.map(item => {
    const attachmentCount = (item.attachments || []).length;
    const toggleLabel = attachmentCount ? `Inspect (${attachmentCount} files)` : 'Inspect & review';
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
      <td style="min-width:220px"><b>${escapeHtml(item.category)}</b> ${badges}<br><small>${escapeHtml(item.subcategory)}</small><div class="micro-copy" style="margin-top:4px">${escapeHtml((item.description || item.ai_summary || '').slice(0, 68))}${(item.description || '').length > 68 ? '…' : ''}</div></td>
      <td>${escapeHtml(item.train_number || '—')} / ${escapeHtml(item.coach_number || '—')}</td>
      <td>${renderSeverityBadge(item.severity)}${metaPills ? `<div style="margin-top:6px;display:flex;gap:4px;flex-wrap:wrap">${metaPills}</div>` : ''}</td>
      <td>${escapeHtml(item.department)}</td>
      <td>${staffRole === 'admin' ? `<select class="assignee-select" data-assignment-id="${escapeHtml(item.complaint_id)}"><option value="">Unassigned</option>${staffUsers.filter(user => user.role === 'staff' && user.enabled && user.available && user.department === item.department).map(user => `<option value="${escapeHtml(user.username)}" ${user.username === item.assigned_to ? 'selected' : ''}>${escapeHtml(user.username)}</option>`).join('')}</select>` : escapeHtml(item.assigned_to || 'Unassigned')}</td>
      <td><select class="status-select" data-status-id="${escapeHtml(item.complaint_id)}"><option value="${escapeHtml(item.status)}">${escapeHtml(item.status)}</option>${allowedNext.map(s => `<option>${escapeHtml(s)}</option>`).join('')}</select></td>
      <td><div class="form-actions"><button type="button" class="update-btn" data-update-id="${escapeHtml(item.complaint_id)}">Save</button><button type="button" class="btn btn-secondary btn-sm" data-admin-inspect="${escapeHtml(item.complaint_id)}">${escapeHtml(toggleLabel)}</button></div></td>
    </tr>`;
  }).join('');

  tbody.querySelectorAll('[data-admin-inspect]').forEach(btn => {
    btn.addEventListener('click', async () => {
      selectedAdminComplaintId = btn.dataset.adminInspect;
      await openComplaintDetailInto(selectedAdminComplaintId, '#admin-detail-pane', {
        onUpdated: refreshDashboard,
        showCloseBtn: true,
        onClose: () => { selectedAdminComplaintId = ''; },
      });
      $('#admin-detail-pane')?.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
    });
  });

  tbody.querySelectorAll('[data-update-id]').forEach(button => button.addEventListener('click', async () => {
    const id = button.dataset.updateId;
    const select = tbody.querySelector(`[data-status-id="${CSS.escape(id)}"]`);
    if (select && select.value === 'Resolved') {
      selectedAdminComplaintId = id;
      await openComplaintDetailInto(id, '#admin-detail-pane', {
        onUpdated: refreshDashboard,
        showCloseBtn: true,
        onClose: () => { selectedAdminComplaintId = ''; },
      });
      const noteInput = $('#admin-detail-pane')?.querySelector('[data-resolve-form] textarea[name="resolution_note"]');
      const fb = $('#admin-detail-pane')?.querySelector('[data-resolve-form] .resolve-feedback');
      if (fb) fb.textContent = 'Enter a resolution note and optionally attach proof before marking Resolved.';
      noteInput?.focus();
      return;
    }
    button.disabled = true;
    button.textContent = '…';
    try {
      await api(`/api/complaints/${encodeURIComponent(id)}/status`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ status: select.value, human_reviewed: true }),
      });
      showToast(`Complaint ${id} updated to ${select.value}.`, 'success');
      await refreshDashboard();
    } catch (error) {
      showToast(error.message, 'error');
    } finally {
      button.disabled = false;
      button.textContent = 'Save';
    }
  }));

  tbody.querySelectorAll('[data-assignment-id]').forEach(select => select.addEventListener('change', async () => {
    const id = select.dataset.assignmentId;
    select.disabled = true;
    try {
      const rowItem = items.find(item => item.complaint_id === id);
      await api(`/api/complaints/${encodeURIComponent(id)}/assignment`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ assigned_to: select.value || null, department: rowItem.department }),
      });
      showToast(select.value ? `Assigned ${id} to ${select.value}.` : `Unassigned ${id}.`, 'success');
      await refreshDashboard();
    } catch (error) {
      showToast(error.message, 'error');
      await refreshDashboard();
    }
  }));
}

function renderAudit(items) {
  const list = $('#audit-list');
  if (!list) return;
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
  }).join('') : '<div class="empty-state">No staff actions recorded yet.</div>';
}

async function refreshDashboard() {
  if (staffRole && staffRole !== 'admin') {
    return refreshStaffWorkspace();
  }
  const seq = ++adminRefreshSeq;
  const msgEl = $('#dashboard-message');
  if (msgEl) msgEl.textContent = 'Loading control centre data…';
  try {
    const [metrics, complaints, audit] = await Promise.all([
      api('/api/analytics'),
      api(buildComplaintsQuery({
        paginated: true,
        page: dashboardPage,
        page_size: 20,
        q: $('#filter-search')?.value || '',
        status: $('#filter-status')?.value || '',
        severity: $('#filter-severity')?.value || '',
        category: $('#filter-category')?.value || '',
        department: $('#filter-department')?.value || '',
        unassigned: $('#filter-unassigned')?.value || '',
        sla_overdue: $('#filter-sla')?.value || '',
        reopened: $('#filter-reopened')?.value || '',
        grouping: $('#filter-grouping')?.value || '',
        review_queue: staffRole === 'admin' ? ($('#filter-review-queue')?.value || '') : '',
      })),
      api('/api/audit?limit=30'),
    ]);
    if (seq !== adminRefreshSeq) return;
    indexComplaints(complaints.items || []);
    lastAnalyticsSnapshot = metrics;

    if ($('#admin-kpi-total')) $('#admin-kpi-total').textContent = String(metrics.total_complaints || 0);
    if ($('#admin-kpi-rate')) $('#admin-kpi-rate').textContent = `${metrics.resolution_rate_percent ?? 0}% resolution rate`;
    if ($('#admin-kpi-active')) $('#admin-kpi-active').textContent = String(metrics.open_complaints || 0);
    if ($('#admin-kpi-critical')) $('#admin-kpi-critical').textContent = String(metrics.critical_complaints || 0);
    if ($('#admin-kpi-resolved')) $('#admin-kpi-resolved').textContent = String(metrics.resolved_complaints || 0);
    if ($('#admin-kpi-unassigned')) $('#admin-kpi-unassigned').textContent = String(metrics.unassigned_complaints || 0);
    if ($('#admin-kpi-resolution')) $('#admin-kpi-resolution').textContent = metrics.average_resolution_hours == null ? '—' : `${metrics.average_resolution_hours} h`;
    if ($('#admin-kpi-satisfaction')) {
      $('#admin-kpi-satisfaction').textContent = metrics.satisfaction_percent == null
        ? 'No rated feedback yet'
        : `${metrics.satisfaction_percent}% positive (${metrics.feedback_count} responses)`;
    }

    renderAttentionCentre(metrics);
    renderTrendChart($('#overview-trend-chart'), metrics.daily_trend || []);
    renderBars($('#overview-category-chart'), (metrics.category_breakdown || []).slice(0, 6));
    renderTrendChart($('#trend-chart'), metrics.daily_trend || []);
    renderBars($('#category-chart'), metrics.category_breakdown || []);
    renderSeverity(metrics.severity_breakdown || [], $('#severity-chart'));
    renderBars($('#department-chart'), metrics.department_breakdown || []);
    renderBars($('#workload-chart'), (metrics.staff_workload || []).map(item => ({
      label: `${item.username}${item.department ? ` · ${item.department}` : ''}${item.enabled ? '' : ' (disabled)'}`,
      count: item.active_complaints,
    })));
    renderSeverity(metrics.feedback_sentiment || [], $('#feedback-chart'));
    if ($('#satisfaction-caption')) {
      $('#satisfaction-caption').textContent = metrics.satisfaction_percent == null
        ? 'No classified feedback yet'
        : `${metrics.satisfaction_percent}% positive sentiment across ${metrics.feedback_count} feedback responses`;
    }
    const estStats = metrics.resolution_estimate_metrics || {};
    if ($('#resolution-perf-summary')) {
      $('#resolution-perf-summary').innerHTML = `
        <div class="result-grid">
          <div><small>Mean duration</small><strong>${metrics.average_resolution_hours == null ? '—' : `${metrics.average_resolution_hours} h`}</strong></div>
          <div><small>Median duration</small><strong>${estStats.median_resolution_hours == null ? '—' : `${estStats.median_resolution_hours} h`}</strong></div>
          <div><small>IQR (P25–P75)</small><strong>${estStats.p25_resolution_hours ?? '—'}–${estStats.p75_resolution_hours ?? '—'} h</strong></div>
          <div><small>Valid samples</small><strong>${Number(estStats.valid_historical_samples || 0)} (${Number(estStats.excluded_historical_records || 0)} excluded)</strong></div>
        </div>
        <p class="micro-copy">${escapeHtml(metrics.note || '')}</p>`;
    }

    const recList = $('#recurring-analytics-list');
    if (recList) {
      const pats = metrics.recurring_patterns || [];
      recList.innerHTML = pats.length
        ? pats.map(p => `<div class="recurring-item"><span><b>${escapeHtml(p.category)}</b> · Train ${escapeHtml(p.train_number)} / Coach ${escapeHtml(p.coach_number)}</span><strong>${p.complaint_count} reports</strong></div>`).join('')
        : '<div class="empty-state">No recurring patterns recorded yet.</div>';
    }

    const reviewStats = metrics.ai_review_metrics || {};
    if ($('#correction-caption')) {
      $('#correction-caption').textContent = `Reviewed: ${reviewStats.human_reviewed_complaints || 0} · Corrected: ${reviewStats.corrected_complaints || 0} (${reviewStats.correction_rate_percent ?? 0}%) · Needs review: ${reviewStats.low_confidence_unreviewed || 0}`;
    }
    renderBars($('#correction-chart'), reviewStats.field_change_breakdown || []);

    renderComplaints(complaints.items || []);
    dashboardPages = complaints.pages || 1;
    $('#page-label').textContent = `Page ${complaints.page} of ${dashboardPages} · ${complaints.total} complaints`;
    $('#page-prev').disabled = complaints.page <= 1;
    $('#page-next').disabled = complaints.page >= dashboardPages;

    renderAudit(audit || []);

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
        : '<div class="empty-state">No grouped incidents yet.</div>';
    }
    if (msgEl) msgEl.textContent = complaints.total ? '' : 'No complaints match the current filters.';
  } catch (error) {
    if (msgEl) msgEl.textContent = `Dashboard data could not be loaded: ${error.message}`;
  }
}

async function loadAdminAiQueue() {
  const listEl = $('#admin-ai-queue-list');
  if (!listEl || staffRole !== 'admin') return;
  try {
    const res = await api(buildComplaintsQuery({ paginated: true, page: 1, page_size: 20, review_queue: 'all' }));
    const items = res.items || [];
    indexComplaints(items);
    if (!items.length) {
      listEl.innerHTML = '<div class="empty-state">No low-confidence or AI-corrected complaints currently queued.</div>';
      return;
    }
    listEl.innerHTML = items.map(item => `<div class="recent-row">
      <div class="recent-row-main">
        <div class="recent-row-title"><span>${escapeHtml(item.complaint_id)}</span>${renderSeverityBadge(item.severity)}${item.ai_corrected ? '<span class="hitl-badge corrected">Corrected</span>' : '<span class="hitl-badge review">Needs review</span>'}</div>
        <div class="recent-row-meta">${escapeHtml(item.category)} · ${escapeHtml(item.subcategory)} · Dept: ${escapeHtml(item.department)} · Rule signal: ${Number(item.ai_confidence || 0).toFixed(2)}</div>
      </div>
      <button type="button" class="btn btn-secondary btn-sm" data-open-ai-case="${escapeHtml(item.complaint_id)}">Inspect &amp; correct</button>
    </div>`).join('');
    listEl.querySelectorAll('[data-open-ai-case]').forEach(btn => {
      btn.addEventListener('click', async () => {
        selectedAdminComplaintId = btn.dataset.openAiCase;
        navigateTo('admin-complaints');
        await openComplaintDetailInto(selectedAdminComplaintId, '#admin-detail-pane', {
          onUpdated: refreshDashboard,
          showCloseBtn: true,
          onClose: () => { selectedAdminComplaintId = ''; },
        });
        $('#admin-detail-pane')?.scrollIntoView({ behavior: 'smooth', block: 'start' });
      });
    });
  } catch (err) {
    listEl.innerHTML = `<div class="evidence-status">${escapeHtml(err.message)}</div>`;
  }
}

$('#open-ai-queue-table-btn')?.addEventListener('click', async () => {
  resetAdminFilters();
  if ($('#filter-review-queue')) $('#filter-review-queue').value = 'all';
  dashboardPage = 1;
  navigateTo('admin-complaints');
  await refreshDashboard();
});

function renderNotifications(container, items) {
  if (!container) return;
  const unreadItems = items.filter(item => !item.is_read);
  const readItems = items.filter(item => item.is_read);
  const badgeEl = $('#topbar-notif-count');
  if (badgeEl) {
    badgeEl.dataset.unread = String(unreadItems.length);
    badgeEl.textContent = String(unreadItems.length);
    badgeEl.classList.toggle('hidden', unreadItems.length === 0);
  }
  renderSidebarNav(unreadItems.length);

  const renderGroup = (title, list) => {
    if (!list.length) return '';
    return `<div class="notif-group"><span class="notif-group-title">${escapeHtml(title)} (${list.length})</span>${list.map(item => `
      <div class="notification-item ${item.is_read ? 'read' : 'unread'}">
        <div>
          <b>${escapeHtml(item.title)}</b>
          <span>${escapeHtml(item.message)}</span>
          <small>${escapeHtml(item.complaint_id)} · ${escapeHtml(new Date(item.created_at).toLocaleString())}</small>
        </div>
        <div class="form-actions">
          <button type="button" class="update-btn" data-open-notif-cid="${escapeHtml(item.complaint_id)}">Open complaint</button>
          ${item.is_read ? '' : `<button type="button" class="btn btn-secondary btn-sm" data-read-notification="${item.id}">Mark read</button>`}
        </div>
      </div>`).join('')}</div>`;
  };

  container.innerHTML = `
    <div class="card-head"><div><h3>Notification inbox</h3><small>${unreadItems.length} unread · ${items.length} total</small></div></div>
    ${items.length ? (renderGroup('Unread', unreadItems) + renderGroup('Earlier', readItems)) : '<div class="empty-state">No notifications yet.</div>'}`;

  container.querySelectorAll('[data-read-notification]').forEach(button => button.addEventListener('click', async () => {
    button.disabled = true;
    try {
      await api(`/api/notifications/${button.dataset.readNotification}/read`, { method: 'PATCH' });
      await refreshNotifications();
    } catch (_) { button.disabled = false; }
  }));

  container.querySelectorAll('[data-open-notif-cid]').forEach(button => button.addEventListener('click', async () => {
    const cid = button.dataset.openNotifCid;
    if (passengerSignedIn) {
      navigateTo('pax-complaints');
      if ($('#track-id')) $('#track-id').value = cid;
      await renderTrackedComplaint(cid);
    } else if (staffRole === 'admin') {
      navigateTo('admin-complaints');
      await openComplaintDetailInto(cid, '#admin-detail-pane', { onUpdated: refreshDashboard, showCloseBtn: true });
    } else if (staffRole) {
      selectedStaffComplaintId = cid;
      navigateTo('staff-queue');
      $('#staff-inbox')?.classList.add('is-detail-open');
      await openComplaintDetailInto(cid, '#staff-detail-pane', { onUpdated: refreshStaffWorkspace });
    }
  }));
}

async function refreshNotifications() {
  if (!staffRole && !passengerSignedIn) return;
  try {
    const items = await api('/api/notifications?limit=25');
    if (passengerSignedIn) {
      renderNotifications($('#passenger-notification-panel'), items);
    } else if (staffRole === 'admin') {
      renderNotifications($('#staff-notification-panel'), items);
    } else {
      renderNotifications($('#staff-notification-panel-staff'), items);
    }
  } catch (_) {}
}

let visibilityPollBound = false;
function startNotificationPolling() {
  if (notificationTimer) clearInterval(notificationTimer);
  notificationTimer = setInterval(() => {
    if (document.hidden || !navigator.onLine) return;
    refreshNotifications();
  }, 15000);
  if (!visibilityPollBound) {
    visibilityPollBound = true;
    document.addEventListener('visibilitychange', () => {
      if (!document.hidden && navigator.onLine) refreshNotifications();
    });
  }
  if (!document.hidden && navigator.onLine) refreshNotifications();
}

$('#refresh-btn')?.addEventListener('click', refreshDashboard);
['#maintenance-window', '#maintenance-show-dismissed'].forEach(selector => $(selector)?.addEventListener('change', reloadMaintenanceIntelligence));

function renderMaintenanceIntelligence(maint) {
  const flaggedEl = $('#flagged-coaches-list');
  const recEl = $('#recurring-list');
  const captionEl = $('#maintenance-summary-caption');
  if (!recEl) return;
  if (!maint) {
    if (flaggedEl) flaggedEl.innerHTML = '';
    recEl.innerHTML = '<div class="empty-state">No recurring maintenance issues detected yet.</div>';
    return;
  }
  const summary = maint.summary || {};
  if (captionEl) {
    captionEl.textContent = `${maint.window_days}-day window · ${summary.open_recommendations || 0} open · ${summary.flagged_coaches_count || 0} flagged coaches · ${summary.distinct_incidents || 0} incidents (${summary.affected_passengers || 0} pax).`;
  }
  if (flaggedEl) {
    const flagged = maint.flagged_coaches || [];
    flaggedEl.innerHTML = flagged.length
      ? `<div class="card-head" style="margin-bottom:8px"><div><strong>Coaches flagged for inspection</strong><small>${flagged.length} coach${flagged.length === 1 ? '' : 'es'} crossing rule thresholds</small></div></div>` + flagged.map(fc => `<div class="flagged-coach-card"><div><b>Train ${escapeHtml(fc.train_number)} · Coach ${escapeHtml(fc.coach_number)}</b> <span class="priority ${fc.coach_risk_score >= 75 ? 'Critical' : (fc.coach_risk_score >= 55 ? 'High' : 'Medium')}">Risk ${Number(fc.coach_risk_score)}/100</span><div class="micro-copy">${escapeHtml((fc.categories_affected || []).join(', '))} · ${fc.incident_count} distinct incident${fc.incident_count === 1 ? '' : 's'} · ${fc.affected_passengers} affected passenger${fc.affected_passengers === 1 ? '' : 's'}</div><small class="micro-copy">${escapeHtml((fc.flag_reasons || []).join(' · '))}</small></div></div>`).join('')
      : '';
  }
  const recs = maint.recommendations || [];
  if (!recs.length) {
    recEl.innerHTML = `<div class="empty-state">${summary.dismissed_hidden ? `No open maintenance recommendations (${summary.dismissed_hidden} dismissed hidden).` : 'No recurring maintenance recommendations in this window.'}</div>`;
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
      ? `<form class="maint-action-form" data-maint-key="${escapeHtml(rec.recommendation_key)}"><input name="reason" placeholder="Inspection work-order note or dismissal reason (min 5 chars)" required minlength="5" maxlength="500" /><button type="button" class="btn btn-secondary btn-sm" data-maint-action="acknowledged">Acknowledge</button><button type="button" class="btn-danger" data-maint-action="dismissed">Dismiss</button></form><small class="micro-copy maint-action-msg"></small>`
      : '';
    return `<div class="maint-card ${rec.review_status === 'dismissed' && !rec.retriggered_after_dismissal ? 'is-dismissed' : ''}">
      <div class="maint-head"><span><b>${escapeHtml(rec.category)}</b> (${escapeHtml(rec.problem_type || '')}) · Train ${escapeHtml(rec.train_number)} / Coach ${escapeHtml(rec.coach_number)} ${statusBadge}</span><span class="priority ${escapeHtml(rec.risk_level)}">Risk ${Number(rec.risk_score)}/100 · ${escapeHtml(rec.risk_level)}</span></div>
      <div class="micro-copy"><b>${rec.incident_count}</b> distinct incident${rec.incident_count === 1 ? '' : 's'} · <b>${rec.affected_passengers}</b> affected passenger${rec.affected_passengers === 1 ? '' : 's'}${escapeHtml(dupNote)} · ${rec.distinct_occurrence_dates} occurrence day${rec.distinct_occurrence_dates === 1 ? '' : 's'}</div>
      <div class="micro-copy">Score breakdown: Frequency ${Number(sb.frequency_score || 0)}/40 · Severity ${Number(sb.severity_score || 0)}/35 · Recurrence ${Number(sb.recurrence_score || 0)}/25</div>
      <p class="micro-copy" style="color:var(--rf-text)"><b>Inspection recommendation:</b> ${escapeHtml(rec.recommendation)}</p>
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
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          recommendation_key: form.dataset.maintKey,
          status: btn.dataset.maintAction,
          reason,
          window_days: Number($('#maintenance-window')?.value || 30),
        }),
      });
      showToast(`Maintenance alert ${btn.dataset.maintAction}.`, 'success');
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

['#filter-status', '#filter-severity', '#filter-category', '#filter-department', '#filter-unassigned', '#filter-sla', '#filter-reopened', '#filter-grouping', '#filter-review-queue'].forEach(selector => $(selector)?.addEventListener('change', () => {
  dashboardPage = 1;
  refreshDashboard();
}));

['json', 'csv'].forEach(fmt => $(`#export-reviewed-${fmt}`)?.addEventListener('click', async () => {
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
    showToast(`Exported reviewed dataset (${fmt.toUpperCase()}).`, 'success');
  } catch (error) { showToast(error.message, 'error'); }
}));

$('#filter-search')?.addEventListener('input', () => {
  clearTimeout(searchDebounce);
  searchDebounce = setTimeout(() => { dashboardPage = 1; refreshDashboard(); }, 300);
});
$('#page-prev')?.addEventListener('click', () => { if (dashboardPage > 1) { dashboardPage -= 1; refreshDashboard(); } });
$('#page-next')?.addEventListener('click', () => { if (dashboardPage < dashboardPages) { dashboardPage += 1; refreshDashboard(); } });

function setStaffView(signedIn, username = '') {
  if (!signedIn) {
    staffUsername = '';
    selectedStaffComplaintId = '';
    selectedAdminComplaintId = '';
  } else {
    staffUsername = username || staffUsername;
  }
  updateWorkspaceVisibility();
}

async function loadSlaPolicy() {
  if (staffRole !== 'admin') return;
  try {
    const data = await api('/api/sla/policy');
    const form = $('#sla-policy-form');
    if (form && data.deadlines_minutes) {
      for (const sev of ['Critical', 'High', 'Medium', 'Low']) {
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
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        Critical: Number(fd.get('Critical')),
        High: Number(fd.get('High')),
        Medium: Number(fd.get('Medium')),
        Low: Number(fd.get('Low')),
      }),
    });
    msg.textContent = 'Saved prototype SLA targets for new complaints.';
    showToast('SLA targets updated.', 'success');
  } catch (error) { msg.textContent = error.message; }
});

$('#sla-run-btn')?.addEventListener('click', async () => {
  const ok = await confirmAction({
    title: 'Run manual SLA deadline check?',
    body: 'Overdue unresolved complaints will be escalated and assigned staff/administrators will receive in-app notifications.',
    confirmLabel: 'Run SLA check',
  });
  if (!ok) return;
  const btn = $('#sla-run-btn');
  const msg = $('#sla-policy-message');
  btn.disabled = true;
  try {
    const res = await api('/api/admin/sla/run', { method: 'POST' });
    msg.textContent = `SLA check complete: ${res.escalated_count} escalated (${res.notifications_created} notifications created).`;
    showToast(msg.textContent, 'info');
    await refreshDashboard();
    await refreshNotifications();
  } catch (error) { msg.textContent = error.message; }
  finally { btn.disabled = false; }
});

function renderStaffUsers(users) {
  staffUsers = users;
  const list = $('#staff-user-list');
  if (!list) return;
  const workloadMap = Object.fromEntries(
    ((lastAnalyticsSnapshot && lastAnalyticsSnapshot.staff_workload) || []).map(w => [w.username, w.active_complaints])
  );
  list.innerHTML = users.map(user => {
    const activeCount = workloadMap[user.username];
    const wlTag = user.role === 'staff' && activeCount != null
      ? `<span class="sla-pill completed">${activeCount} active</span>`
      : '';
    return `<div class="staff-user-row" data-user="${escapeHtml(user.username)}">
      <b style="min-width:140px">${escapeHtml(user.username)}</b>
      ${wlTag}
      <select class="user-role"><option value="admin" ${user.role === 'admin' ? 'selected' : ''}>Admin</option><option value="staff" ${user.role === 'staff' ? 'selected' : ''}>Staff</option><option value="viewer" ${user.role === 'viewer' ? 'selected' : ''}>Viewer</option></select>
      <select class="user-department"><option value="">No department</option>${departmentNames.map(department => `<option value="${escapeHtml(department)}" ${user.department === department ? 'selected' : ''}>${escapeHtml(department)}</option>`).join('')}</select>
      <label style="display:flex;align-items:center;gap:5px"><input type="checkbox" class="user-active" ${user.enabled ? 'checked' : ''}/> Active</label>
      <label style="display:flex;align-items:center;gap:5px"><input type="checkbox" class="user-available" ${user.available ? 'checked' : ''}/> Available</label>
      <button type="button" class="btn btn-secondary btn-sm user-save" style="margin-left:auto">Save</button>
    </div>`;
  }).join('');
  list.querySelectorAll('.user-save').forEach(button => button.addEventListener('click', async () => {
    const row = button.closest('.staff-user-row');
    button.disabled = true;
    try {
      await api(`/api/staff/users/${encodeURIComponent(row.dataset.user)}`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          role: row.querySelector('.user-role').value,
          enabled: row.querySelector('.user-active').checked,
          available: row.querySelector('.user-available').checked,
          department: row.querySelector('.user-department').value || null,
        }),
      });
      showToast(`Saved changes for ${row.dataset.user}.`, 'success');
      await loadStaffUsers();
    } catch (error) {
      showToast(error.message, 'error');
      button.disabled = false;
    }
  }));
}

async function loadStaffUsers() {
  if (staffRole !== 'admin') return;
  renderStaffUsers(await api('/api/staff/users'));
}

$('#staff-user-form')?.addEventListener('submit', async event => {
  event.preventDefault();
  const form = new FormData(event.currentTarget);
  try {
    await api('/api/staff/users', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        username: form.get('username'),
        password: form.get('password'),
        role: form.get('role'),
        department: form.get('department') || null,
        available: form.get('available') === 'on',
      }),
    });
    event.currentTarget.reset();
    showToast('Staff account created.', 'success');
    await loadStaffUsers();
  } catch (error) { showToast(error.message, 'error'); }
});

/* ==========================================================================
   AI Assistant Chatbot (Stateful Memory, Journey Extraction & Confirmation)
   ========================================================================== */
const CHAT_STAGE_LABELS = {
  collect_description: 'Step 1 · Issue details',
  collect_journey: 'Step 2 · Journey details',
  await_confirmation: 'Ready to confirm',
  submitted: 'Submitted',
};

function resetChatUi(initialText = 'Hello. Describe the issue you are experiencing along with your train and coach number, or reply step by step.') {
  lastToastedChatSubmissionId = '';
  const messages = $('#chat-messages');
  const summarySlot = $('#chat-summary-slot');
  const pill = $('#chat-stage-pill');
  if (messages) {
    messages.innerHTML = `<div class="chat-bubble bot">${escapeHtml(initialText)}</div>`;
  }
  if (summarySlot) summarySlot.replaceChildren();
  if (pill) {
    pill.className = 'status-badge status-submitted';
    pill.textContent = 'New conversation';
  }
  renderChatQuickReplies([
    { label: 'Fan not working', message: 'The fan is not working' },
    { label: 'No water in washroom', message: 'No water in washroom tap' },
    { label: 'Medical emergency', message: 'Medical emergency: passenger needs urgent help' },
  ]);
}

function renderChatQuickReplies(replies = []) {
  const host = $('#assistant-quick-chips');
  if (!host) return;
  host.innerHTML = (replies || []).map(item => {
    const attr = item.action
      ? `data-chat-action="${escapeHtml(item.action)}"`
      : `data-chat-prompt="${escapeHtml(item.message || item.label)}"`;
    return `<button type="button" class="filter-pill" ${attr}>${escapeHtml(item.label)}</button>`;
  }).join('');
  host.querySelectorAll('[data-chat-prompt]').forEach(btn => {
    btn.addEventListener('click', () => sendChatbotRequest({ message: btn.dataset.chatPrompt }));
  });
  host.querySelectorAll('[data-chat-action]').forEach(btn => {
    btn.addEventListener('click', () => sendChatbotRequest({ action: btn.dataset.chatAction }));
  });
}

function renderChatSummaryCard(response) {
  const slot = $('#chat-summary-slot');
  if (!slot) return;
  const card = response.summary_card;
  if (!card) {
    slot.replaceChildren();
    return;
  }
  const isSubmitted = response.stage === 'submitted' && response.complaint_id;
  const actionsHtml = isSubmitted
    ? `<div class="form-actions">
        <button type="button" class="btn btn-primary btn-sm" data-chat-track="${escapeHtml(response.complaint_id)}">Track complaint →</button>
        <button type="button" class="btn btn-secondary btn-sm" data-chat-card-action="new_complaint">Start new complaint</button>
      </div>`
    : `<div class="form-actions">
        <button type="button" class="btn btn-primary btn-sm" data-chat-card-action="confirm">Confirm &amp; Submit</button>
        <button type="button" class="btn btn-secondary btn-sm" data-chat-card-action="edit">Edit details</button>
        <button type="button" class="btn btn-ghost btn-sm" data-chat-card-action="new_complaint">Start new</button>
      </div>`;

  slot.innerHTML = `<div class="chat-summary-card">
    <div class="chat-summary-head">
      <strong>${isSubmitted ? `Complaint registered · ${escapeHtml(response.complaint_id)}` : 'Review complaint summary'}</strong>
      <div class="form-actions">${renderSeverityBadge(card.severity)}${isSubmitted ? renderStatusBadge('Submitted') : ''}</div>
    </div>
    <div class="chat-summary-grid">
      <div><small>Category</small><strong>${escapeHtml(card.category)} · ${escapeHtml(card.subcategory || 'General')}</strong></div>
      <div><small>Department</small><strong>${escapeHtml(card.department)}</strong></div>
      <div><small>Train / Coach</small><strong>${escapeHtml(card.train_number || '—')} / ${escapeHtml(card.coach_number || '—')}</strong></div>
      ${card.seat_number ? `<div><small>Seat / Berth</small><strong>${escapeHtml(card.seat_number)}</strong></div>` : ''}
    </div>
    <p class="micro-copy" style="color:var(--rf-text);margin:0"><b>Issue:</b> ${escapeHtml(card.description || '')}</p>
    ${actionsHtml}
  </div>`;

  slot.querySelector('[data-chat-track]')?.addEventListener('click', async (ev) => {
    const cid = ev.currentTarget.dataset.chatTrack;
    navigateTo('pax-complaints');
    if ($('#track-id')) $('#track-id').value = cid;
    await renderTrackedComplaint(cid);
    await loadPassengerComplaints();
  });
  slot.querySelectorAll('[data-chat-card-action]').forEach(btn => {
    btn.addEventListener('click', () => {
      const act = btn.dataset.chatCardAction;
      if (act === 'edit') {
        sendChatbotRequest({ action: 'edit' });
        $('#chat-input')?.focus();
      } else {
        sendChatbotRequest({ action: act });
      }
    });
  });
}

async function sendChatbotRequest({ message = '', action = null } = {}) {
  const messages = $('#chat-messages');
  const sendBtn = $('#chat-send-btn');
  const newBtn = $('#chat-new-btn');
  if (!messages || chatRequestInProgress) return;
  const cleanMsg = String(message || '').trim();
  if (!action && !cleanMsg) return;

  chatRequestInProgress = true;
  lastFailedChatRequest = null;
  if (sendBtn) sendBtn.disabled = true;
  if (newBtn) newBtn.disabled = true;

  if (action === 'new_complaint') {
    activeChatConversationId = null;
  } else if (cleanMsg) {
    messages.insertAdjacentHTML('beforeend', `<div class="chat-bubble user">${escapeHtml(cleanMsg)}</div>`);
  } else if (action === 'confirm') {
    messages.insertAdjacentHTML('beforeend', '<div class="chat-bubble user">Confirm &amp; Submit complaint</div>');
  } else if (action === 'edit') {
    messages.insertAdjacentHTML('beforeend', '<div class="chat-bubble user">Edit details</div>');
  } else if (action === 'cancel') {
    messages.insertAdjacentHTML('beforeend', '<div class="chat-bubble user">Cancel draft</div>');
  }

  const typingId = `chat-typing-${Date.now()}`;
  messages.insertAdjacentHTML('beforeend', `<div id="${typingId}" class="chat-bubble bot chat-typing">Checking details…</div>`);
  messages.scrollTop = messages.scrollHeight;

  try {
    const response = await api('/api/chatbot', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        message: cleanMsg,
        conversation_id: activeChatConversationId,
        action: action || 'message',
      }),
    });
    document.getElementById(typingId)?.remove();

    if (action === 'new_complaint') {
      resetChatUi(response.reply);
      activeChatConversationId = response.conversation_id || null;
      return;
    }

    activeChatConversationId = response.conversation_id || activeChatConversationId;
    const bubbleClass = response.is_emergency ? 'chat-bubble bot is-emergency' : 'chat-bubble bot';
    const trackInlineId = (
      response.track_complaint_id &&
      (!response.summary_card || ['complaint_status_enquiry', 'resolution_time_enquiry', 'feedback_or_reopen_assistance'].includes(response.intent))
    ) ? response.track_complaint_id : '';
    const trackBtnHtml = trackInlineId
      ? `<div style="margin-top:8px"><button type="button" class="btn btn-secondary btn-sm" data-inline-track="${escapeHtml(trackInlineId)}">Open ${escapeHtml(trackInlineId)} timeline →</button></div>`
      : '';
    messages.insertAdjacentHTML('beforeend', `<div class="${bubbleClass}">${escapeHtml(response.reply)}${trackBtnHtml}</div>`);
    if (trackInlineId) {
      messages.lastElementChild?.querySelector('[data-inline-track]')?.addEventListener('click', async (ev) => {
        const cid = ev.currentTarget.dataset.inlineTrack;
        navigateTo('pax-complaints');
        if ($('#track-id')) $('#track-id').value = cid;
        await renderTrackedComplaint(cid);
        await loadPassengerComplaints();
      });
    }

    const pill = $('#chat-stage-pill');
    if (pill) {
      const stageCls = response.stage === 'submitted'
        ? 'status-resolved'
        : (response.stage === 'await_confirmation' ? 'status-assigned' : 'status-under-review');
      pill.className = `status-badge ${stageCls}`;
      pill.textContent = response.submission_status === 'cancelled'
        ? 'Draft cancelled'
        : (CHAT_STAGE_LABELS[response.stage] || 'In conversation');
    }
    renderChatSummaryCard(response);
    renderChatQuickReplies(response.quick_replies || []);
    if (response.stage === 'submitted' && response.complaint_id && response.complaint_id !== lastToastedChatSubmissionId) {
      lastToastedChatSubmissionId = response.complaint_id;
      await loadPassengerComplaints();
      showToast(`Complaint ${response.complaint_id} submitted via assistant.`, 'success');
    }
  } catch (error) {
    document.getElementById(typingId)?.remove();
    lastFailedChatRequest = { message: cleanMsg, action };
    const retryBtnId = `chat-retry-${Date.now()}`;
    const offlineBtnId = `chat-offline-${Date.now()}`;
    const isOfflineErr = !navigator.onLine || error instanceof TypeError || !error.status;
    const friendlyMsg = isOfflineErr
      ? 'Assistant is offline or the backend is unreachable. Offline drafts in "Report an issue" stay on this device until synced and have not reached railway staff; call 139 / 112 for emergencies.'
      : error.message;
    messages.insertAdjacentHTML(
      'beforeend',
      `<div class="chat-bubble bot is-error">${escapeHtml(friendlyMsg)} <div class="form-actions" style="margin-top:8px"><button type="button" id="${retryBtnId}" class="update-btn">Retry</button>${isOfflineErr ? `<button type="button" id="${offlineBtnId}" class="btn btn-secondary btn-sm">Open Report form</button>` : ''}</div></div>`
    );
    document.getElementById(retryBtnId)?.addEventListener('click', () => {
      if (lastFailedChatRequest) sendChatbotRequest(lastFailedChatRequest);
    });
    document.getElementById(offlineBtnId)?.addEventListener('click', () => navigateTo('pax-report'));
  } finally {
    chatRequestInProgress = false;
    if (sendBtn) sendBtn.disabled = false;
    if (newBtn) newBtn.disabled = false;
    messages.scrollTop = messages.scrollHeight;
  }
}

$('#chat-form')?.addEventListener('submit', async (event) => {
  event.preventDefault();
  const input = $('#chat-input');
  const message = input.value.trim();
  if (!message || chatRequestInProgress) return;
  input.value = '';
  await sendChatbotRequest({ message });
});

$('#chat-new-btn')?.addEventListener('click', () => sendChatbotRequest({ action: 'new_complaint' }));

document.querySelectorAll('#assistant-quick-chips [data-chat-prompt]').forEach(btn => {
  btn.addEventListener('click', () => sendChatbotRequest({ message: btn.dataset.chatPrompt }));
});

/* ==========================================================================
   Bootstrap Session & Configuration
   ========================================================================== */
(async function init() {
  try {
    if (localStorage.getItem('railflow_sidebar_collapsed') === '1') {
      $('#app-workspace')?.classList.add('is-collapsed');
    }
  } catch (_) {}

  const cachedMeta = window.RailMadadOffline ? window.RailMadadOffline.getOfflineMeta() : {};
  if (cachedMeta.maxUploadMb) {
    maxAttachmentBytes = Number(cachedMeta.maxUploadMb) * 1024 * 1024;
    const maxEl = $('#max-upload');
    if (maxEl) maxEl.textContent = cachedMeta.maxUploadMb;
  }
  await refreshAuthAvailability({ showAlert: true });

  renderWizardCategoryGrid();

  try {
    const user = await api('/api/auth/session');
    if (user.type === 'staff') {
      staffRole = user.role;
      staffUsername = user.username;
      offlineModeActive = false;
      setPassengerView(false);
      setStaffView(true, user.username);
      startNotificationPolling();
      if (staffRole === 'admin') {
        navigateTo('admin-overview');
        await Promise.all([loadStaffUsers(), loadSlaPolicy()]);
        await refreshDashboard();
      } else {
        navigateTo('staff-queue');
        await refreshStaffWorkspace();
      }
    } else {
      setStaffView(false);
      offlineModeActive = false;
      setPassengerView(true, user.email);
      navigateTo('pax-home');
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
      updateWorkspaceVisibility();
      navigateTo('pax-report');
      await restoreWorkingDraftIfAvailable();
    } else {
      offlineModeActive = false;
      setPassengerView(false);
      updateWorkspaceVisibility();
      if (e && e.status === 401 && e.reason === 'session_expired') {
        showAuthAlert($('#auth-login-alert'), 'Your session has expired. Please sign in again.');
      }
    }
    await refreshOfflineQueuePanel();
  }
  updateOfflineBanner();
})();
