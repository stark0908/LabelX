'use strict';

/* ── API helpers ──────────────────────────────────────────────────────────── */
const API = {
  async get(path) {
    const r = await fetch(path);
    if (!r.ok) throw new Error(`GET ${path} → ${r.status}`);
    return r.json();
  },
  async post(path, body, isFormData = false) {
    const opts = isFormData
      ? { method: 'POST', body }
      : { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) };
    const r = await fetch(path, opts);
    if (!r.ok) {
      const err = await r.text();
      throw new Error(err || `POST ${path} → ${r.status}`);
    }
    return r.json();
  },
  async put(path, body) {
    const r = await fetch(path, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    });
    if (!r.ok) throw new Error(`PUT ${path} → ${r.status}`);
    return r.json();
  },
  async del(path) {
    const r = await fetch(path, { method: 'DELETE' });
    if (!r.ok) throw new Error(`DELETE ${path} → ${r.status}`);
    return r.json();
  },
};

/* ── Toast ────────────────────────────────────────────────────────────────── */
const Toast = {
  container: document.getElementById('toast-container'),
  show(msg, type = 'info', duration = 3500) {
    const el = document.createElement('div');
    el.className = `toast ${type}`;
    el.textContent = msg;
    this.container.appendChild(el);
    setTimeout(() => {
      el.classList.add('hiding');
      el.addEventListener('animationend', () => el.remove());
    }, duration);
  },
};

/* ── Navigation ───────────────────────────────────────────────────────────── */
const Views = {
  current: 'upload',
  btns: document.querySelectorAll('.nav-btn'),
  views: document.querySelectorAll('.view'),

  go(name) {
    this.btns.forEach(b => b.classList.toggle('active', b.dataset.view === name));
    this.views.forEach(v => {
      const active = v.id === `view-${name}`;
      v.classList.toggle('active', active);
      if (active) v.style.display = '';
    });
    this.current = name;
    if (name === 'videos') Videos.load();
    if (name === 'annotate') Annotate.initVideoSelect();
  },
};

document.querySelectorAll('.nav-btn').forEach(btn => {
  btn.addEventListener('click', () => Views.go(btn.dataset.view));
});

/* ── Worker status check ──────────────────────────────────────────────────── */
const WorkerStatus = {
  dot: document.getElementById('status-dot'),
  text: document.getElementById('status-text'),

  async check() {
    try {
      await API.get('/health');
      this.dot.className = 'status-dot online';
      this.text.textContent = 'API online';
    } catch {
      this.dot.className = 'status-dot offline';
      this.text.textContent = 'API offline';
    }
  },
};

WorkerStatus.check();
setInterval(() => WorkerStatus.check(), 10000);

/* ── Upload View ──────────────────────────────────────────────────────────── */
const Upload = {
  selectedFile: null,
  activeJobs: [],

  init() {
    const dz = document.getElementById('drop-zone');
    const fi = document.getElementById('file-input');
    const btn = document.getElementById('btn-upload-file');

    dz.addEventListener('dragover', e => { e.preventDefault(); dz.classList.add('dragover'); });
    dz.addEventListener('dragleave', () => dz.classList.remove('dragover'));
    dz.addEventListener('drop', e => {
      e.preventDefault();
      dz.classList.remove('dragover');
      const f = e.dataTransfer.files[0];
      if (f) this._setFile(f);
    });
    dz.addEventListener('click', () => fi.click());

    fi.addEventListener('change', () => {
      if (fi.files[0]) this._setFile(fi.files[0]);
    });

    btn.addEventListener('click', () => this._uploadFile());
    document.getElementById('btn-upload-path').addEventListener('click', () => this._uploadPath());
  },

  _setFile(f) {
    this.selectedFile = f;
    const dz = document.getElementById('drop-zone');
    dz.classList.add('has-file');
    dz.querySelector('.drop-text').textContent = f.name;
    dz.querySelector('.drop-sub').textContent = `${(f.size / 1024 / 1024).toFixed(1)} MB`;
    document.getElementById('btn-upload-file').disabled = false;
  },

  async _uploadFile() {
    if (!this.selectedFile) return;
    const fd = new FormData();
    fd.append('file', this.selectedFile);
    fd.append('interval_sec', document.getElementById('file-interval').value);
    const status = document.getElementById('upload-file-status');
    this._setStatus(status, 'info', '⏳ Uploading…');
    document.getElementById('btn-upload-file').disabled = true;
    try {
      const res = await API.post('/api/videos/upload-file', fd, true);
      this._setStatus(status, 'success', `✓ Queued! Job ID: ${res.job_id}`);
      this._trackJob(res.job_id, res.video_id, this.selectedFile.name);
      Toast.show(`"${this.selectedFile.name}" queued for processing`, 'success');
    } catch (e) {
      this._setStatus(status, 'error', `✗ ${e.message}`);
      document.getElementById('btn-upload-file').disabled = false;
    }
  },

  async _uploadPath() {
    const path = document.getElementById('path-input').value.trim();
    if (!path) { Toast.show('Please enter a path', 'error'); return; }
    const fd = new FormData();
    fd.append('source_path', path);
    fd.append('interval_sec', document.getElementById('path-interval').value);
    const name = document.getElementById('path-name').value.trim();
    if (name) fd.append('name', name);
    const status = document.getElementById('upload-path-status');
    this._setStatus(status, 'info', '⏳ Registering…');
    try {
      const res = await API.post('/api/videos/upload-path', fd, true);
      this._setStatus(status, 'success', `✓ Queued! Job ID: ${res.job_id}`);
      this._trackJob(res.job_id, res.video_id, name || path);
      Toast.show('Source registered and queued', 'success');
    } catch (e) {
      this._setStatus(status, 'error', `✗ ${e.message}`);
    }
  },

  _setStatus(el, type, msg) {
    el.className = `upload-status ${type}`;
    el.textContent = msg;
  },

  _trackJob(jobId, videoId, name) {
    this.activeJobs.push({ jobId, videoId, name, startedAt: Date.now() });
    this._renderJobs();
    this._pollJob(jobId);
    document.getElementById('active-jobs-card').style.display = '';
  },

  _renderJobs() {
    const list = document.getElementById('jobs-list');
    list.innerHTML = '';
    this.activeJobs.forEach(j => {
      const div = document.createElement('div');
      div.className = 'job-item';
      div.id = `job-${j.jobId}`;
      div.innerHTML = `
        <span class="job-name">${j.name}</span>
        <span class="job-meta" id="job-status-${j.jobId}">queued</span>
        <span class="status-badge pending" id="job-badge-${j.jobId}">pending</span>
      `;
      list.appendChild(div);
    });
  },

  async _pollJob(jobId) {
    for (let i = 0; i < 120; i++) {
      await sleep(3000);
      try {
        const res = await API.get(`/api/jobs/${jobId}`);
        const badge = document.getElementById(`job-badge-${jobId}`);
        const meta  = document.getElementById(`job-status-${jobId}`);
        if (badge) { badge.className = `status-badge ${res.status}`; badge.textContent = res.status; }
        if (meta)  meta.textContent = res.status;
        if (res.status === 'finished') {
          Toast.show(`Processing complete! ${res.result?.frame_count ?? ''} frames`, 'success');
          return;
        }
        if (res.status === 'failed') {
          Toast.show(`Job failed: ${res.error}`, 'error', 6000);
          return;
        }
      } catch {}
    }
  },
};

Upload.init();

/* ── Videos View ──────────────────────────────────────────────────────────── */
const Videos = {
  data: [],

  async load() {
    const grid = document.getElementById('videos-grid');
    grid.innerHTML = '<div class="empty-state"><p>Loading…</p></div>';
    try {
      this.data = await API.get('/api/videos/');
      this._render();
    } catch (e) {
      grid.innerHTML = `<div class="empty-state"><p>Error: ${e.message}</p></div>`;
    }
  },

  _render() {
    const grid = document.getElementById('videos-grid');
    if (!this.data.length) {
      grid.innerHTML = '<div class="empty-state"><p>No videos yet. Upload one to get started.</p></div>';
      return;
    }
    grid.innerHTML = '';
    this.data.forEach(v => {
      const phase = this._detectPhase(v);
      const card = document.createElement('div');
      card.className = 'video-card';
      card.innerHTML = `
        <div class="video-card-name" title="${v.source_path}">${v.name}</div>
        <div class="video-card-meta">
          <span class="status-badge ${v.status}">${v.status}</span>
          <span>${v.input_type}</span>
          ${v.frame_count != null ? `<span>${v.frame_count} frames</span>` : ''}
          <span>every ${v.interval_sec}s</span>
        </div>
        <div class="video-card-phase">Phase ${phase}: ${Phase.LABELS[phase]}</div>
      `;
      card.addEventListener('click', () => {
        if (v.status === 'done') {
          Annotate.loadVideo(v);
          Views.go('annotate');
        } else {
          Toast.show(`Video status is "${v.status}" — not ready to annotate`, 'info');
        }
      });
      grid.appendChild(card);
    });
  },

  _detectPhase(v) {
    if (v.yolo_model_path) return 4;   // model exists, auto-annotation possible
    if (v.status === 'done') return 1;
    return 0;
  },
};

document.getElementById('btn-refresh-videos').addEventListener('click', () => Videos.load());

/* ── Phase Manager ────────────────────────────────────────────────────────── */
const Phase = {
  LABELS: {
    0: 'Processing',
    1: 'Processed — Ready to Sample',
    2: 'Sampled — Ready to Annotate',
    3: 'Annotating — Ready to Train',
    4: 'Model Trained — Ready to Auto-Annotate',
    5: 'Auto-Annotated — Review Mode',
  },

  // Determine current phase from video record + sampled frame info
  // phase 1: done, no samples
  // phase 2: has sampled frames
  // phase 3: same as 2 (user annotating) — client-side only
  // phase 4: yolo_model_path set
  // phase 5: after auto-annotate triggered (tracked client-side)
  detect(video, sampledCount) {
    if (!video || video.status !== 'done') return 0;
    if (video.yolo_model_path) return 4;
    if (sampledCount > 0) return 2;
    return 1;
  },

  // Render the phase bar and action button for a given video
  render(video, sampledCount, currentPhase) {
    const bar = document.getElementById('phase-bar');
    bar.style.display = '';

    // Highlight steps
    for (let p = 1; p <= 5; p++) {
      const step = document.getElementById(`pstep-${p}`);
      if (!step) continue;
      step.classList.remove('done', 'active', 'pending');
      if (p < currentPhase) step.classList.add('done');
      else if (p === currentPhase) step.classList.add('active');
      else step.classList.add('pending');
    }

    // Render action button
    const action = document.getElementById('phase-action');
    action.innerHTML = '';

    if (currentPhase === 1) {
      // Sample frames
      const btn = this._makeBtn('🎯 Select Diverse Frames (FPS)', 'btn-phase-sample', async () => {
        btn.disabled = true;
        btn.textContent = '⏳ Sampling…';
        try {
          const res = await API.post(`/api/videos/${video.id}/sample`, {});
          Toast.show('Sampling started…', 'info');
          await Phase._pollPhaseJob(res.job_id, 'Sampling', async () => {
            Toast.show('Frames sampled! Annotate the highlighted frames.', 'success');
            await Annotate.refreshAfterPhase(video);
          });
        } catch (e) {
          Toast.show(`Sampling failed: ${e.message}`, 'error');
          btn.disabled = false;
          btn.textContent = '🎯 Select Diverse Frames (FPS)';
        }
      });
      action.appendChild(btn);

    } else if (currentPhase >= 2 && currentPhase < 4) {
      // Train model
      const btn = this._makeBtn('🚀 Train YOLOv8 on Annotations', 'btn-phase-train', async () => {
        btn.disabled = true;
        btn.textContent = '⏳ Training… (check worker terminal)';
        try {
          const res = await API.post(`/api/videos/${video.id}/train?epochs=50&batch=8`, {});
          Toast.show(`Training started — ${res.annotated_frames} frames, classes: ${res.classes?.join(', ')}`, 'info', 5000);
          await Phase._pollPhaseJob(res.job_id, 'Training', async () => {
            Toast.show('Model trained! Ready to auto-annotate.', 'success');
            await Annotate.refreshAfterPhase(video);
          });
        } catch (e) {
          Toast.show(`Training failed: ${e.message}`, 'error');
          btn.disabled = false;
          btn.textContent = '🚀 Train YOLOv8 on Annotations';
        }
      });
      // hint text
      const hint = document.createElement('span');
      hint.className = 'phase-hint';
      hint.textContent = `Annotate at least a few sampled frames first, then click Train`;
      action.appendChild(btn);
      action.appendChild(hint);

    } else if (currentPhase === 4) {
      // Auto-annotate
      const confRow = document.createElement('div');
      confRow.className = 'phase-conf-row';
      confRow.innerHTML = `
        <label class="phase-conf-label">Min confidence: <strong id="phase-conf-val">0.25</strong></label>
        <input type="range" id="phase-conf-slider" min="0.10" max="0.99" step="0.01" value="0.25" class="conf-slider" />
      `;
      confRow.querySelector('#phase-conf-slider').addEventListener('input', e => {
        confRow.querySelector('#phase-conf-val').textContent = parseFloat(e.target.value).toFixed(2);
      });

      const btn = this._makeBtn('🤖 Auto-Annotate All Frames', 'btn-phase-auto', async () => {
        const conf = parseFloat(confRow.querySelector('#phase-conf-slider').value);
        btn.disabled = true;
        btn.textContent = '⏳ Auto-annotating…';
        try {
          const res = await API.post(`/api/videos/${video.id}/auto-annotate?min_confidence=${conf}`, {});
          Toast.show('Auto-annotation started…', 'info');
          await Phase._pollPhaseJob(res.job_id, 'Auto-Annotation', async () => {
            Toast.show('Auto-annotation done! Use Review mode to check low-confidence boxes.', 'success', 5000);
            Annotate.currentPhase = 5;
            Phase.render(video, sampledCount, 5);
            await Annotate.setFilter('review');
          });
        } catch (e) {
          Toast.show(`Auto-annotation failed: ${e.message}`, 'error');
          btn.disabled = false;
          btn.textContent = '🤖 Auto-Annotate All Frames';
        }
      });
      action.appendChild(confRow);
      action.appendChild(btn);

    } else if (currentPhase === 5) {
      // Review complete hint
      const msg = document.createElement('span');
      msg.className = 'phase-hint phase-complete';
      msg.innerHTML = '✓ Auto-annotation complete — use <strong>Review</strong> mode below to correct low-confidence boxes';
      action.appendChild(msg);
    }
  },

  _makeBtn(label, id, onClick) {
    const btn = document.createElement('button');
    btn.id = id;
    btn.className = 'btn btn-primary';
    btn.textContent = label;
    btn.addEventListener('click', onClick);
    return btn;
  },

  async _pollPhaseJob(jobId, label, onDone) {
    for (let i = 0; i < 720; i++) {   // up to 2h (10s intervals)
      await sleep(10000);
      try {
        const res = await API.get(`/api/jobs/${jobId}`);
        if (res.status === 'finished') { await onDone(res.result); return; }
        if (res.status === 'failed') {
          Toast.show(`${label} failed: ${res.error}`, 'error', 8000);
          return;
        }
      } catch {}
    }
  },
};

/* ── Annotate View ────────────────────────────────────────────────────────── */
const Annotate = {
  // State
  videoId: null,
  video: null,            // full video record
  frames: [],             // current frame list (filtered or all)
  allFrameCount: 0,
  sampledCount: 0,
  currentPhase: 1,
  currentFilter: 'all',  // 'all' | 'sampled' | 'review'
  confidenceThreshold: 0.50,

  currentFrameIdx: 0,
  currentFrameId: null,
  annotations: [],
  localBoxes: [],         // [{id?, label, x, y, w, h, confidence, source, _color, _saved}]
  selectedBoxIdx: -1,

  // Drawing state
  tool: 'draw',           // 'draw' | 'select'
  isDrawing: false,
  drawStart: null,
  drawCurrent: null,

  // Canvas
  canvas: document.getElementById('annotation-canvas'),
  ctx: null,
  imgEl: null,
  scale: 1,

  // Colors: manual boxes use palette, auto boxes always orange-ish
  MANUAL_COLORS: ['#3b82f6','#22c55e','#a78bfa','#06b6d4','#ec4899','#f59e0b'],
  AUTO_COLOR: '#f97316',   // orange — clearly different from manual blue

  init() {
    this.ctx = this.canvas.getContext('2d');
    this._bindCanvas();
    this._bindToolbar();
    this._bindProps();
    this._bindKeys();
    this._bindFilters();
    this._bindConfSlider();
  },

  async initVideoSelect() {
    const sel = document.getElementById('video-select');
    try {
      const videos = await API.get('/api/videos/');
      const done = videos.filter(v => v.status === 'done');
      sel.innerHTML = '<option value="">Select a video...</option>';
      done.forEach(v => {
        const opt = document.createElement('option');
        opt.value = v.id;
        opt.textContent = v.name;
        sel.appendChild(opt);
      });
      if (this.videoId) sel.value = this.videoId;
    } catch {}
  },

  // Called from Videos view or via select dropdown
  async loadVideo(videoOrId, name) {
    // Accept either a full video object or just an ID
    let video;
    if (typeof videoOrId === 'string') {
      const videos = await API.get('/api/videos/');
      video = videos.find(v => v.id === videoOrId);
      if (!video) { Toast.show('Video not found', 'error'); return; }
    } else {
      video = videoOrId;
    }

    this.video = video;
    this.videoId = video.id;
    this.frames = [];
    this.allFrameCount = 0;
    this.sampledCount = 0;
    this.currentFrameIdx = 0;
    this.annotations = [];
    this.localBoxes = [];
    this.selectedBoxIdx = -1;
    this.currentFilter = 'all';

    document.getElementById('canvas-info').textContent = `Loading frames for "${video.name}"…`;
    document.getElementById('canvas-placeholder').classList.remove('hidden');

    try {
      // Load all frames to know total count
      const allFrames = await API.get(`/api/videos/${video.id}/frames`);
      this.allFrameCount = allFrames.length;

      // Check sampled frames
      const sampledFrames = await API.get(`/api/videos/${video.id}/frames?sampled_only=true`);
      this.sampledCount = sampledFrames.length;

      // Detect phase
      this.currentPhase = Phase.detect(video, this.sampledCount);

      // Render phase bar
      Phase.render(video, this.sampledCount, this.currentPhase);

      // Show/hide filter tabs
      const filtersEl = document.getElementById('strip-filters');
      if (this.sampledCount > 0) {
        filtersEl.style.display = '';
        // Start on sampled view if samples exist
        await this.setFilter('sampled');
      } else {
        filtersEl.style.display = 'none';
        this.frames = allFrames;
        this._renderStrip();
        if (this.frames.length > 0) await this.selectFrame(0);
      }

      // Show legend if any auto-annotations might exist
      if (video.yolo_model_path) {
        document.getElementById('annot-legend').style.display = '';
      }

      // Update video select dropdown
      document.getElementById('video-select').value = video.id;

    } catch (e) {
      Toast.show(`Failed to load frames: ${e.message}`, 'error');
    }
  },

  // Called after each phase action completes
  async refreshAfterPhase(video) {
    const freshVideo = await API.get(`/api/videos/${video.id}`);
    await this.loadVideo(freshVideo);
  },

  // Change frame filter
  async setFilter(filter) {
    this.currentFilter = filter;

    // Update tab active states
    ['all', 'sampled', 'review'].forEach(f => {
      const btn = document.getElementById(`filter-${f}`);
      if (btn) btn.classList.toggle('active', f === filter);
    });

    // Show/hide confidence slider
    const sliderRow = document.getElementById('review-slider-row');
    sliderRow.style.display = filter === 'review' ? '' : 'none';

    if (filter === 'all') {
      this.frames = await API.get(`/api/videos/${this.videoId}/frames`);
    } else if (filter === 'sampled') {
      this.frames = await API.get(`/api/videos/${this.videoId}/frames?sampled_only=true`);
    } else if (filter === 'review') {
      this.frames = await API.get(
        `/api/videos/${this.videoId}/frames?max_confidence=${this.confidenceThreshold}`
      );
      document.getElementById('review-hint').textContent = `${this.frames.length} frames`;
    }

    this._updateFrameCount();
    this._renderStrip();
    if (this.frames.length > 0) await this.selectFrame(0);
    else {
      document.getElementById('canvas-info').textContent = 'No frames match this filter';
    }
  },

  _updateFrameCount() {
    const label = document.getElementById('frame-count-label');
    const total = this.allFrameCount;
    const showing = this.frames.length;
    label.textContent = showing === total ? total : `${showing} / ${total}`;
  },

  _renderStrip() {
    const strip = document.getElementById('frame-strip');
    strip.innerHTML = '';

    if (!this.frames.length) {
      strip.innerHTML = '<div class="empty-state"><p>No frames in this view</p></div>';
      return;
    }

    this.frames.forEach((f, i) => {
      const thumb = document.createElement('div');
      thumb.className = 'frame-thumb';
      if (f.is_sampled) thumb.classList.add('sampled');
      thumb.id = `thumb-${i}`;
      thumb.innerHTML = `
        <img src="/api/frames/${f.id}/image" loading="lazy" alt="Frame ${f.frame_index}" />
        <div class="frame-thumb-label">#${f.frame_index}</div>
        ${f.is_sampled ? '<div class="frame-sampled-badge">●</div>' : ''}
      `;
      thumb.addEventListener('click', () => this.selectFrame(i));
      strip.appendChild(thumb);
    });
  },

  async selectFrame(idx) {
    this.currentFrameIdx = idx;
    this.currentFrameId = this.frames[idx].id;
    this.localBoxes = [];
    this.selectedBoxIdx = -1;

    document.querySelectorAll('.frame-thumb').forEach((t, i) => {
      t.classList.toggle('active', i === idx);
    });
    const thumb = document.getElementById(`thumb-${idx}`);
    if (thumb) thumb.scrollIntoView({ block: 'nearest' });

    document.getElementById('frame-nav-label').textContent = `${idx + 1} / ${this.frames.length}`;
    document.getElementById('btn-prev-frame').disabled = idx === 0;
    document.getElementById('btn-next-frame').disabled = idx === this.frames.length - 1;

    await this._loadImage(`/api/frames/${this.currentFrameId}/image`);
    await this._loadAnnotations();
  },

  async _loadImage(src) {
    return new Promise(resolve => {
      const img = new Image();
      img.onload = () => {
        this.imgEl = img;
        document.getElementById('canvas-placeholder').classList.add('hidden');
        this._fitCanvas();
        this._redraw();
        document.getElementById('canvas-info').textContent =
          `${img.naturalWidth} × ${img.naturalHeight}`;
        resolve();
      };
      img.onerror = () => { Toast.show('Failed to load frame image', 'error'); resolve(); };
      img.src = src;
    });
  },

  _fitCanvas() {
    if (!this.imgEl) return;
    const wrapper = document.getElementById('canvas-wrapper');
    const maxW = wrapper.clientWidth  - 32;
    const maxH = wrapper.clientHeight - 32;
    const scaleX = maxW / this.imgEl.naturalWidth;
    const scaleY = maxH / this.imgEl.naturalHeight;
    this.scale = Math.min(scaleX, scaleY, 1);
    this.canvas.width  = Math.round(this.imgEl.naturalWidth  * this.scale);
    this.canvas.height = Math.round(this.imgEl.naturalHeight * this.scale);
  },

  async _loadAnnotations() {
    try {
      this.annotations = await API.get(`/api/frames/${this.currentFrameId}/annotations`);

      let manualIdx = 0;
      this.localBoxes = this.annotations.map(a => ({
        ...a,
        _color: a.source === 'auto'
          ? this.AUTO_COLOR
          : this.MANUAL_COLORS[manualIdx++ % this.MANUAL_COLORS.length],
        _saved: true,
      }));

      this._redraw();
      this._renderAnnotList();
      document.getElementById('annot-count').textContent = this.localBoxes.length;
    } catch {}
  },

  // ── Canvas drawing ─────────────────────────────────────────────────────────

  _redraw() {
    if (!this.imgEl) return;
    const { ctx, canvas } = this;
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    ctx.drawImage(this.imgEl, 0, 0, canvas.width, canvas.height);

    this.localBoxes.forEach((b, i) => {
      this._drawBox(b, i === this.selectedBoxIdx);
    });

    // Draw in-progress box
    if (this.isDrawing && this.drawStart && this.drawCurrent) {
      const r = this._drawRect(this.drawStart, this.drawCurrent);
      ctx.strokeStyle = '#3b82f6';
      ctx.lineWidth = 2;
      ctx.setLineDash([6, 3]);
      ctx.strokeRect(r.x, r.y, r.w, r.h);
      ctx.setLineDash([]);
      ctx.fillStyle = 'rgba(59,130,246,0.08)';
      ctx.fillRect(r.x, r.y, r.w, r.h);
    }
  },

  _drawBox(b, selected) {
    const { ctx, canvas } = this;
    const x = b.x * canvas.width;
    const y = b.y * canvas.height;
    const w = b.w * canvas.width;
    const h = b.h * canvas.height;

    // Auto boxes: orange dashed border; manual boxes: solid colored border
    const isAuto = b.source === 'auto';
    const color = b._color || (isAuto ? this.AUTO_COLOR : '#3b82f6');

    ctx.strokeStyle = selected ? '#fff' : color;
    ctx.lineWidth = selected ? 2.5 : (isAuto ? 1.5 : 2);
    ctx.setLineDash(isAuto ? [5, 3] : []);   // dashed for auto
    ctx.strokeRect(x, y, w, h);
    ctx.setLineDash([]);
    ctx.fillStyle = selected ? 'rgba(255,255,255,0.1)' : `${color}18`;
    ctx.fillRect(x, y, w, h);

    // Label tag
    const label = b.label || 'object';
    ctx.font = '11px Inter, sans-serif';
    const tw = ctx.measureText(label).width;
    const tagH = 16;
    const tagY = y - tagH - 1 < 0 ? y + 1 : y - tagH - 1;
    ctx.fillStyle = selected ? '#fff' : color;
    ctx.fillRect(x, tagY, tw + 10, tagH);
    ctx.fillStyle = selected ? '#000' : '#fff';
    ctx.fillText(label, x + 5, tagY + 11);

    // Confidence badge for auto boxes
    if (isAuto && b.confidence < 1.0) {
      const confTxt = `${(b.confidence * 100).toFixed(0)}%`;
      const cw = ctx.measureText(confTxt).width + 8;
      ctx.fillStyle = 'rgba(249,115,22,0.85)';
      ctx.fillRect(x, y + h - 16, cw, 14);
      ctx.font = '10px Inter, sans-serif';
      ctx.fillStyle = '#fff';
      ctx.fillText(confTxt, x + 4, y + h - 5);
    }
  },

  _drawRect(p1, p2) {
    return {
      x: Math.min(p1.x, p2.x),
      y: Math.min(p1.y, p2.y),
      w: Math.abs(p2.x - p1.x),
      h: Math.abs(p2.y - p1.y),
    };
  },

  // ── Canvas event binding ───────────────────────────────────────────────────

  _bindCanvas() {
    const c = this.canvas;

    c.addEventListener('mousedown', e => {
      const pt = this._canvasPoint(e);
      if (this.tool === 'draw') {
        this.isDrawing = true;
        this.drawStart = pt;
        this.drawCurrent = pt;
      } else {
        const idx = this._hitTest(pt);
        this.selectedBoxIdx = idx;
        this._redraw();
        this._showBoxProps(idx);
      }
    });

    c.addEventListener('mousemove', e => {
      if (!this.isDrawing) return;
      this.drawCurrent = this._canvasPoint(e);
      this._redraw();
    });

    c.addEventListener('mouseup', e => {
      if (!this.isDrawing) return;
      this.isDrawing = false;
      const pt = this._canvasPoint(e);
      const r  = this._drawRect(this.drawStart, pt);
      if (r.w < 5 || r.h < 5) { this._redraw(); return; }

      const box = {
        label: 'object',
        x: r.x / this.canvas.width,
        y: r.y / this.canvas.height,
        w: r.w / this.canvas.width,
        h: r.h / this.canvas.height,
        confidence: 1.0,
        source: 'manual',
        _color: this.MANUAL_COLORS[this.localBoxes.filter(b => b.source === 'manual').length % this.MANUAL_COLORS.length],
        _saved: false,
      };
      this.localBoxes.push(box);
      this.selectedBoxIdx = this.localBoxes.length - 1;
      this._redraw();
      this._renderAnnotList();
      this._showBoxProps(this.selectedBoxIdx);
      document.getElementById('annot-count').textContent = this.localBoxes.length;
      document.getElementById('btn-delete-box').disabled = false;
    });
  },

  _canvasPoint(e) {
    const rect = this.canvas.getBoundingClientRect();
    return {
      x: (e.clientX - rect.left) * (this.canvas.width  / rect.width),
      y: (e.clientY - rect.top)  * (this.canvas.height / rect.height),
    };
  },

  _hitTest(pt) {
    for (let i = this.localBoxes.length - 1; i >= 0; i--) {
      const b = this.localBoxes[i];
      const bx = b.x * this.canvas.width;
      const by = b.y * this.canvas.height;
      const bw = b.w * this.canvas.width;
      const bh = b.h * this.canvas.height;
      if (pt.x >= bx && pt.x <= bx + bw && pt.y >= by && pt.y <= by + bh) {
        return i;
      }
    }
    return -1;
  },

  // ── Toolbar ────────────────────────────────────────────────────────────────

  _bindToolbar() {
    document.getElementById('tool-draw').addEventListener('click', () => this._setTool('draw'));
    document.getElementById('tool-select').addEventListener('click', () => this._setTool('select'));
    document.getElementById('btn-delete-box').addEventListener('click', () => this._deleteSelected());
    document.getElementById('btn-prev-frame').addEventListener('click', () => {
      if (this.currentFrameIdx > 0) this.selectFrame(this.currentFrameIdx - 1);
    });
    document.getElementById('btn-next-frame').addEventListener('click', () => {
      if (this.currentFrameIdx < this.frames.length - 1) this.selectFrame(this.currentFrameIdx + 1);
    });
  },

  _setTool(tool) {
    this.tool = tool;
    document.getElementById('tool-draw').classList.toggle('active', tool === 'draw');
    document.getElementById('tool-select').classList.toggle('active', tool === 'select');
    this.canvas.style.cursor = tool === 'draw' ? 'crosshair' : 'default';
  },

  async _deleteSelected() {
    if (this.selectedBoxIdx < 0) return;
    const box = this.localBoxes[this.selectedBoxIdx];
    if (box.id) {
      try {
        await API.del(`/api/annotations/${box.id}`);
      } catch (e) {
        Toast.show(`Delete failed: ${e.message}`, 'error');
        return;
      }
    }
    this.localBoxes.splice(this.selectedBoxIdx, 1);
    this.selectedBoxIdx = -1;
    this._redraw();
    this._renderAnnotList();
    this._showBoxProps(-1);
    document.getElementById('btn-delete-box').disabled = true;
    document.getElementById('annot-count').textContent = this.localBoxes.length;
  },

  // ── Properties panel ──────────────────────────────────────────────────────

  _bindProps() {
    document.getElementById('video-select').addEventListener('change', async e => {
      const vid = e.target.value;
      if (vid) await this.loadVideo(vid);
    });

    document.getElementById('btn-save-label').addEventListener('click', () => this._saveLabel());
    document.getElementById('btn-save-all').addEventListener('click', () => this._saveAll());

    // Confirm auto-annotation → promote to manual
    document.getElementById('btn-confirm-auto').addEventListener('click', () => {
      if (this.selectedBoxIdx < 0) return;
      const box = this.localBoxes[this.selectedBoxIdx];
      box.source = 'manual';
      box.confidence = 1.0;
      box._color = this.MANUAL_COLORS[
        this.localBoxes.filter(b => b.source === 'manual').length % this.MANUAL_COLORS.length
      ];
      box._saved = false;   // force re-save
      this._redraw();
      this._renderAnnotList();
      this._showBoxProps(this.selectedBoxIdx);
    });
  },

  _bindFilters() {
    ['all', 'sampled', 'review'].forEach(f => {
      const btn = document.getElementById(`filter-${f}`);
      if (btn) btn.addEventListener('click', () => this.setFilter(f));
    });
  },

  _bindConfSlider() {
    const slider = document.getElementById('conf-slider');
    const valEl  = document.getElementById('conf-val');
    slider.addEventListener('input', e => {
      this.confidenceThreshold = parseFloat(e.target.value);
      valEl.textContent = this.confidenceThreshold.toFixed(2);
    });
    slider.addEventListener('change', async () => {
      if (this.currentFilter === 'review') {
        await this.setFilter('review');
      }
    });
  },

  _showBoxProps(idx) {
    const section = document.getElementById('box-props');
    const del = document.getElementById('btn-delete-box');
    if (idx < 0 || !this.localBoxes[idx]) {
      section.style.display = 'none';
      del.disabled = true;
      return;
    }
    const b = this.localBoxes[idx];
    section.style.display = '';
    del.disabled = false;
    document.getElementById('box-label').value = b.label;
    document.getElementById('box-x').value = b.x.toFixed(4);
    document.getElementById('box-y').value = b.y.toFixed(4);
    document.getElementById('box-w').value = b.w.toFixed(4);
    document.getElementById('box-h').value = b.h.toFixed(4);

    // Show confirm button only for auto boxes
    const confirmRow = document.getElementById('btn-confirm-auto-row');
    confirmRow.style.display = b.source === 'auto' ? '' : 'none';
  },

  _saveLabel() {
    if (this.selectedBoxIdx < 0) return;
    const label = document.getElementById('box-label').value.trim() || 'object';
    this.localBoxes[this.selectedBoxIdx].label = label;
    this.localBoxes[this.selectedBoxIdx]._saved = false;
    this._redraw();
    this._renderAnnotList();
  },

  _renderAnnotList() {
    const list = document.getElementById('annotations-list');
    if (!this.localBoxes.length) {
      list.innerHTML = '<div class="empty-state" style="padding:12px"><p>No annotations</p></div>';
      return;
    }
    list.innerHTML = '';
    this.localBoxes.forEach((b, i) => {
      const isAuto = b.source === 'auto';
      const item = document.createElement('div');
      item.className = `annot-item${i === this.selectedBoxIdx ? ' active' : ''}${isAuto ? ' auto' : ''}`;
      item.innerHTML = `
        <div class="annot-color" style="background:${b._color};border-style:${isAuto ? 'dashed' : 'solid'}"></div>
        <span class="annot-label">${b.label}</span>
        <span class="annot-source ${isAuto ? 'source-auto' : 'source-manual'}">
          ${isAuto ? `auto ${(b.confidence * 100).toFixed(0)}%` : (b._saved ? '✓' : '●')}
        </span>
      `;
      item.addEventListener('click', () => {
        this.selectedBoxIdx = i;
        this._redraw();
        this._renderAnnotList();
        this._showBoxProps(i);
        document.getElementById('btn-delete-box').disabled = false;
      });
      list.appendChild(item);
    });
  },

  async _saveAll() {
    if (!this.currentFrameId) return;
    let saved = 0;
    for (const box of this.localBoxes) {
      if (box._saved) continue;
      try {
        const payload = {
          label: box.label, x: box.x, y: box.y, w: box.w, h: box.h,
          confidence: box.confidence, source: box.source,
        };
        if (box.id) {
          const res = await API.put(`/api/annotations/${box.id}`, payload);
          box.id = res.id;
        } else {
          const res = await API.post(`/api/frames/${this.currentFrameId}/annotations`, payload);
          box.id = res.id;
        }
        box._saved = true;
        saved++;
      } catch (e) {
        Toast.show(`Save failed: ${e.message}`, 'error');
      }
    }
    this._renderAnnotList();
    if (saved > 0) Toast.show(`Saved ${saved} annotation(s)`, 'success');
    else Toast.show('Nothing new to save', 'info');
  },

  // ── Keyboard shortcuts ─────────────────────────────────────────────────────

  _bindKeys() {
    document.addEventListener('keydown', e => {
      if (Views.current !== 'annotate') return;
      if (e.target.tagName === 'INPUT') return;
      if (e.key === 'd') this._setTool('draw');
      if (e.key === 's') this._setTool('select');
      if (e.key === 'Delete' || e.key === 'Backspace') this._deleteSelected();
      if (e.key === 'ArrowLeft')  { e.preventDefault(); if (this.currentFrameIdx > 0) this.selectFrame(this.currentFrameIdx - 1); }
      if (e.key === 'ArrowRight') { e.preventDefault(); if (this.currentFrameIdx < this.frames.length - 1) this.selectFrame(this.currentFrameIdx + 1); }
      // Shortcut: 'c' to confirm auto-annotation under cursor
      if (e.key === 'c' && this.selectedBoxIdx >= 0) {
        document.getElementById('btn-confirm-auto').click();
      }
    });
  },
};

Annotate.init();

/* ── Resize handler ───────────────────────────────────────────────────────── */
window.addEventListener('resize', () => {
  if (Annotate.imgEl) {
    Annotate._fitCanvas();
    Annotate._redraw();
  }
});

/* ── Utilities ────────────────────────────────────────────────────────────── */
function sleep(ms) { return new Promise(res => setTimeout(res, ms)); }
