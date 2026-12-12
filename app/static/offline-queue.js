/* IndexedDB persistence, attachment validation, idempotency keys, and sync helpers for offline complaint drafts. */
(function (global) {
  const DB_NAME = 'rail-madad-offline-db';
  const DB_VERSION = 1;
  const PENDING_STORE = 'pending_complaints';
  const DRAFT_STORE = 'active_draft';
  const ACTIVE_DRAFT_ID = 'current';
  const META_STORAGE_KEY = 'rail_madad_offline_meta';
  const SYNC_TAG = 'rail-madad-sync-complaints';
  const MAX_ATTACHMENTS = 5;
  const ALLOWED_EXTENSIONS = new Set([
    'jpg', 'jpeg', 'png', 'webp',
    'mp4', 'mov', 'avi', 'mkv',
    'mp3', 'wav', 'm4a', 'aac', 'ogg',
  ]);
  const CRITICAL_OFFLINE_PATTERNS = [
    /\bfire\b/i, /\bsmoke\b/i, /\bunconscious\b/i, /\bnot breathing\b/i,
    /\bchest pain\b/i, /\bheart attack\b/i, /\bbleeding\b/i, /\binjured\b/i,
    /\bmedical emergency\b/i, /\belectric shock\b/i, /\bsparking\b/i,
    /\bviolence\b/i, /\bweapon\b/i, /\bassault\b/i, /\bthreat\b/i,
  ];

  function openDb() {
    return new Promise((resolve, reject) => {
      if (!('indexedDB' in global)) {
        reject(new Error('Offline local storage (IndexedDB) is unavailable in this browser.'));
        return;
      }
      const req = global.indexedDB.open(DB_NAME, DB_VERSION);
      req.onupgradeneeded = () => {
        const db = req.result;
        if (!db.objectStoreNames.contains(PENDING_STORE)) {
          db.createObjectStore(PENDING_STORE, { keyPath: 'idempotencyKey' });
        }
        if (!db.objectStoreNames.contains(DRAFT_STORE)) {
          db.createObjectStore(DRAFT_STORE, { keyPath: 'key' });
        }
      };
      req.onsuccess = () => resolve(req.result);
      req.onerror = () => reject(req.error || new Error('Could not open offline storage.'));
    });
  }

  async function withStore(storeName, mode, callback) {
    const db = await openDb();
    return new Promise((resolve, reject) => {
      let tx;
      try {
        tx = db.transaction(storeName, mode);
      } catch (err) {
        db.close();
        reject(err);
        return;
      }
      const store = tx.objectStore(storeName);
      let result;
      try {
        result = callback(store, tx);
      } catch (err) {
        db.close();
        reject(err);
        return;
      }
      tx.oncomplete = () => {
        db.close();
        resolve(result && 'result' in result ? result.result : result);
      };
      tx.onabort = () => {
        const err = tx.error || new Error('Offline storage write aborted.');
        db.close();
        reject(err);
      };
      tx.onerror = () => {
        const err = tx.error || new Error('Offline storage operation failed.');
        db.close();
        reject(err);
      };
    });
  }

  function isQuotaError(error) {
    if (!error) return false;
    const name = String(error.name || '');
    const msg = String(error.message || '').toLowerCase();
    return name === 'QuotaExceededError'
      || name === 'NS_ERROR_DOM_QUOTA_REACHED'
      || error.code === 22
      || error.code === 1014
      || msg.includes('quota')
      || msg.includes('disk space');
  }

  function formatStorageError(error) {
    if (isQuotaError(error)) {
      return 'Device storage quota is full. Remove large attachments or delete older drafts, then try again.';
    }
    return (error && error.message) ? error.message : 'Could not access offline browser storage.';
  }

  function generateIdempotencyKey() {
    if (global.crypto && typeof global.crypto.randomUUID === 'function') {
      return `RMQ-${global.crypto.randomUUID()}`;
    }
    if (global.crypto && typeof global.crypto.getRandomValues === 'function') {
      const bytes = new Uint8Array(16);
      global.crypto.getRandomValues(bytes);
      const hex = Array.from(bytes, (b) => b.toString(16).padStart(2, '0')).join('');
      return `RMQ-${hex}`;
    }
    return `RMQ-${Date.now()}-${Math.random().toString(16).slice(2, 14)}`;
  }

  function validateAttachments(files, maxBytes) {
    const list = Array.from(files || []);
    if (list.length > MAX_ATTACHMENTS) {
      return `Choose no more than ${MAX_ATTACHMENTS} attachments.`;
    }
    for (const file of list) {
      const name = String(file.name || '');
      const ext = name.includes('.') ? name.split('.').pop().toLowerCase() : '';
      if (!ALLOWED_EXTENSIONS.has(ext)) {
        return `${name || 'Attachment'} has an unsupported file type. Choose JPG, PNG, WEBP, MP4, MOV, AVI, MKV, MP3, WAV, M4A, AAC or OGG.`;
      }
      if (!file.size || file.size <= 0) {
        return `${name || 'Attachment'} is empty. Remove it and choose a non-empty file.`;
      }
    }
    const totalBytes = list.reduce((sum, item) => sum + Number(item.size || 0), 0);
    if (totalBytes > maxBytes) {
      return `Combined attachments exceed the ${Math.max(1, Math.round(maxBytes / 1024 / 1024))} MB upload limit.`;
    }
    return '';
  }

  async function serializeFiles(files) {
    const out = [];
    for (const file of Array.from(files || [])) {
      const buffer = await file.arrayBuffer();
      out.push({
        name: String(file.name || 'attachment'),
        type: String(file.type || 'application/octet-stream'),
        size: Number(file.size || buffer.byteLength || 0),
        lastModified: Number(file.lastModified || Date.now()),
        buffer,
      });
    }
    return out;
  }

  function deserializeFiles(storedFiles) {
    const files = [];
    for (const item of Array.from(storedFiles || [])) {
      if (!item || !item.buffer) continue;
      const blobPart = item.buffer;
      try {
        files.push(new File([blobPart], item.name || 'attachment', {
          type: item.type || 'application/octet-stream',
          lastModified: item.lastModified || Date.now(),
        }));
      } catch (_) {
        const blob = new Blob([blobPart], { type: item.type || 'application/octet-stream' });
        blob.name = item.name || 'attachment';
        files.push(blob);
      }
    }
    return files;
  }

  async function ensureQuotaHeadroom(files) {
    const needed = Array.from(files || []).reduce((sum, f) => sum + Number(f.size || 0), 0);
    if (!needed || !global.navigator || !navigator.storage || typeof navigator.storage.estimate !== 'function') {
      return;
    }
    try {
      const estimate = await navigator.storage.estimate();
      if (typeof estimate.quota === 'number' && typeof estimate.usage === 'number') {
        const remaining = estimate.quota - estimate.usage;
        if (remaining < needed + 65536) {
          const err = new Error('Storage quota would be exceeded');
          err.name = 'QuotaExceededError';
          throw err;
        }
      }
    } catch (err) {
      if (isQuotaError(err)) throw err;
    }
  }

  async function savePendingComplaint(record) {
    await ensureQuotaHeadroom(record.attachments || []);
    return withStore(PENDING_STORE, 'readwrite', (store) => store.put(record));
  }

  async function getPendingComplaint(idempotencyKey) {
    return withStore(PENDING_STORE, 'readonly', (store) => store.get(idempotencyKey));
  }

  async function listPendingComplaints() {
    const rows = await withStore(PENDING_STORE, 'readonly', (store) => store.getAll());
    return Array.isArray(rows)
      ? rows.sort((a, b) => String(a.createdAt || '').localeCompare(String(b.createdAt || '')))
      : [];
  }

  async function updatePendingComplaint(idempotencyKey, patch) {
    const existing = await getPendingComplaint(idempotencyKey);
    if (!existing) return null;
    const updated = { ...existing, ...patch, updatedAt: new Date().toISOString() };
    await withStore(PENDING_STORE, 'readwrite', (store) => store.put(updated));
    return updated;
  }

  async function deletePendingComplaint(idempotencyKey) {
    return withStore(PENDING_STORE, 'readwrite', (store) => store.delete(idempotencyKey));
  }

  async function clearPendingComplaints() {
    return withStore(PENDING_STORE, 'readwrite', (store) => store.clear());
  }

  async function saveActiveDraft(fields, files, ownerEmail, editingQueueKey) {
    await ensureQuotaHeadroom(files || []);
    const serialized = await serializeFiles(files);
    const payload = {
      key: ACTIVE_DRAFT_ID,
      fields: fields || {},
      attachments: serialized,
      ownerEmail: ownerEmail || null,
      editingQueueKey: editingQueueKey || null,
      updatedAt: new Date().toISOString(),
    };
    return withStore(DRAFT_STORE, 'readwrite', (store) => store.put(payload));
  }

  async function loadActiveDraft() {
    return withStore(DRAFT_STORE, 'readonly', (store) => store.get(ACTIVE_DRAFT_ID));
  }

  async function clearActiveDraft() {
    return withStore(DRAFT_STORE, 'readwrite', (store) => store.delete(ACTIVE_DRAFT_ID));
  }

  function getOfflineMeta() {
    try {
      const raw = global.localStorage.getItem(META_STORAGE_KEY);
      return raw ? JSON.parse(raw) : {};
    } catch (_) {
      return {};
    }
  }

  function setOfflineMeta(patch) {
    try {
      const next = { ...getOfflineMeta(), ...patch };
      global.localStorage.setItem(META_STORAGE_KEY, JSON.stringify(next));
      return next;
    } catch (_) {
      return {};
    }
  }

  function clearOfflineMetaOwner() {
    try {
      const next = { ...getOfflineMeta() };
      delete next.ownerEmail;
      global.localStorage.setItem(META_STORAGE_KEY, JSON.stringify(next));
    } catch (_) {}
  }

  async function requestBackgroundSync() {
    try {
      if (!('serviceWorker' in navigator) || !('SyncManager' in global)) return false;
      const registration = await navigator.serviceWorker.ready;
      if (!registration || !registration.sync || typeof registration.sync.register !== 'function') {
        return false;
      }
      await registration.sync.register(SYNC_TAG);
      return true;
    } catch (_) {
      return false;
    }
  }

  function detectOfflineEmergencyText(text) {
    const value = String(text || '');
    return CRITICAL_OFFLINE_PATTERNS.some((pattern) => pattern.test(value));
  }

  global.RailMadadOffline = {
    MAX_ATTACHMENTS,
    isQuotaError,
    formatStorageError,
    generateIdempotencyKey,
    validateAttachments,
    serializeFiles,
    deserializeFiles,
    savePendingComplaint,
    getPendingComplaint,
    listPendingComplaints,
    updatePendingComplaint,
    deletePendingComplaint,
    clearPendingComplaints,
    saveActiveDraft,
    loadActiveDraft,
    clearActiveDraft,
    getOfflineMeta,
    setOfflineMeta,
    clearOfflineMetaOwner,
    requestBackgroundSync,
    detectOfflineEmergencyText,
  };
}(window));
