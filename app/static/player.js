const uploadsList = document.getElementById('uploads');
const playerDiv = document.getElementById('player');
const form = document.getElementById('upload-form');
const fileInput = document.getElementById('file-input');
const uploadsHeading = document.getElementById('uploads-heading');
const playerHeading = document.getElementById('player-heading');

uploadsHeading.onclick = () => {
  uploadsList.classList.toggle('collapsed');
  uploadsHeading.classList.toggle('collapsed');
};

// Called once something is actually about to be shown in the player area
// (a selected upload, or a video's extraction status) — reveals the
// "Player" heading (hidden until then, since an empty section with nothing
// selected doesn't need a heading) and tucks the uploads list away so it
// doesn't compete for space with what the user just chose to look at.
// Still just a click away via the "Uploads" heading above.
function showPlayer() {
  playerHeading.style.display = '';
  uploadsList.classList.add('collapsed');
  uploadsHeading.classList.add('collapsed');
}

// stem_name -> { name, url, waveform, duration, loaded, inactive, muted, soloed, volume,
//                notes, lastSaved, dirty, synthOn, isDrum, roll, timeEl, trackEl, rollGrid, drumSamples }
// `inactive` marks split parts whose group is folded away: not heard, not drawn.
let tracks = {};
let pollTimer = null;
let tickTimer = null;
let transcribeTimer = null;
let masterTickTimer = null;
let stepsTimer = null;
let stepCatalog = {}; // step name -> {title, description, optional, default}, from /api/steps
let lastEditedRoll = null; // target of Ctrl+Z, whichever roll was most recently edited
let currentlyShownId = null; // last upload id we auto-collapsed the list for (see selectUpload)

const METHOD_LABEL = {
  basic_pitch: 'Basic Pitch (polyphonic)',
  pyin: 'pYIN (single melody line)',
  drum_parts: 'hits found in each drum\'s own stem',
  onset_classify: 'rough guess from the mixed drum stem — split the drum kit for better drum MIDI',
};

async function fetchUploads() {
  const res = await fetch('/api/uploads');
  return res.json();
}

function renderUploads(uploads, selectedId) {
  uploadsList.innerHTML = '';
  for (const u of uploads) {
    const li = document.createElement('li');
    li.textContent = `#${u.id} ${u.original_filename} — `;
    const status = document.createElement('span');
    status.className = `status-${u.status}`;
    status.textContent = u.status + (u.error ? `: ${u.error}` : '');
    li.appendChild(status);
    if (u.id === selectedId) li.classList.add('selected');
    li.onclick = () => selectUpload(u.id);
    uploadsList.appendChild(li);
  }
}

async function refreshList(selectedId) {
  const uploads = await fetchUploads();
  renderUploads(uploads, selectedId);
  return uploads;
}

function stopTimers() {
  for (const t of [pollTimer, tickTimer, transcribeTimer, masterTickTimer, stepsTimer]) if (t) clearInterval(t);
  pollTimer = tickTimer = transcribeTimer = masterTickTimer = stepsTimer = null;
}

// Without this, switching uploads leaves the previous song's audio playing invisibly.
function teardownPlayer() {
  synth.stop();
  engine.reset();
  for (const t of Object.values(tracks)) t.waveform.destroy();
  tracks = {};
  lastEditedRoll = null;
}

function metaRow(upload, extra = '') {
  return `
    <dl class="status-box-dl">
      <dt>File</dt><dd>${escapeHtml(upload.original_filename)} (${formatBytes(upload.file_size_bytes)})</dd>
      <dt>Started</dt><dd>${formatTime(upload.started_at)}</dd>
      ${extra}
    </dl>`;
}

async function selectUpload(id) {
  stopTimers();
  history.replaceState(null, '', `?upload=${id}`);
  const uploads = await refreshList(id);
  const upload = uploads.find((u) => u.id === id);
  if (!upload) return;
  // Only auto-collapse on an actual new selection, not on this same
  // function's own 3s self-poll while an upload is still processing —
  // otherwise a manual reopen to glance at the list mid-processing would
  // get fought shut again within a few seconds.
  if (id !== currentlyShownId) {
    currentlyShownId = id;
    showPlayer();
  }

  if (upload.status === 'pending' || upload.status === 'processing') {
    teardownPlayer();
    renderInProgress(upload);
    pollTimer = setInterval(() => selectUpload(id), 3000);
    return;
  }
  if (upload.status === 'error') {
    teardownPlayer();
    playerDiv.innerHTML = `
      <div class="status-box">
        ${metaRow(upload, `<dt>Failed</dt><dd>${formatTime(upload.finished_at)}</dd>`)}
        <p class="status-error">${escapeHtml(upload.error)}</p>
        <button id="retry-btn">Retry</button>
        <span class="caption hint">Picks up from the last finished step, so work already done isn't redone.</span>
      </div>`;
    document.getElementById('retry-btn').onclick = async (e) => {
      e.target.disabled = true;
      const res = await fetch(`/api/uploads/${id}/retry`, { method: 'POST' });
      if (!res.ok) {
        e.target.insertAdjacentHTML('afterend', `<p class="status-error">${escapeHtml((await res.json()).detail)}</p>`);
        return;
      }
      selectUpload(id);
    };
    return;
  }

  const detail = await fetch(`/api/uploads/${id}`).then((r) => r.json());
  renderDone(detail);
}

function renderInProgress(upload) {
  playerDiv.innerHTML = `
    <div class="status-box">
      ${metaRow(upload)}
      <p><strong>What's happening:</strong> <span id="progress-text">${escapeHtml(upload.progress ? formatProgress(upload.progress) : 'Waiting to start…')}</span></p>
      <p>Elapsed: <span id="elapsed-text">—</span></p>
    </div>`;

  const startedAt = upload.started_at ? new Date(upload.started_at) : null;
  const elapsedEl = document.getElementById('elapsed-text');
  const tick = () => {
    elapsedEl.textContent = startedAt ? formatDuration(Date.now() - startedAt) : 'not started yet';
  };
  tick();
  tickTimer = setInterval(tick, 1000);
}

function renderTranscribeBox(box, upload) {
  const s = upload.transcribe_status;
  const took = (upload.transcribe_started_at && upload.transcribe_finished_at)
    ? formatDuration(new Date(upload.transcribe_finished_at) - new Date(upload.transcribe_started_at)) : '—';
  let text, button = null;
  if (s === 'pending' || s === 'processing') {
    text = `<strong>Transcribing:</strong> ${escapeHtml(upload.transcribe_progress ? formatProgress(upload.transcribe_progress) : 'Queued')}`;
  } else if (s === 'done') {
    text = `<strong>Transcribed to MIDI</strong> in ${took} (${formatTime(upload.transcribe_finished_at)}).`;
    button = 'Re-transcribe';
  } else if (s === 'error') {
    text = `<span class="status-error">Transcription failed: ${escapeHtml(upload.transcribe_error)}</span>`;
    button = 'Try again';
  } else {
    text = 'Not transcribed to MIDI yet. Takes about a minute.';
    button = 'Transcribe to MIDI';
  }
  box.innerHTML = `<p>${text}</p>`;
  if (button) {
    const btn = document.createElement('button');
    btn.textContent = button;
    btn.onclick = () => startTranscription(upload.id, box);
    box.appendChild(btn);
  }
}

async function startTranscription(id, box) {
  const res = await fetch(`/api/uploads/${id}/transcribe`, { method: 'POST' });
  if (!res.ok) {
    box.insertAdjacentHTML('beforeend', `<p class="status-error">${escapeHtml((await res.json()).detail)}</p>`);
    return;
  }
  watchTranscription(id, box);
}

// Updates only the status box while running, so the waveforms aren't reloaded every few seconds.
function watchTranscription(id, box) {
  if (transcribeTimer) clearInterval(transcribeTimer);
  const check = async () => {
    const upload = await fetch(`/api/uploads/${id}`).then((r) => r.json());
    if (upload.transcribe_status === 'done') {
      clearInterval(transcribeTimer);
      transcribeTimer = null;
      renderDone(upload);
    } else {
      renderTranscribeBox(box, upload);
      if (upload.transcribe_status === 'error') { clearInterval(transcribeTimer); transcribeTimer = null; }
    }
  };
  check();
  transcribeTimer = setInterval(check, 3000);
}

// Playback position/state comes from `engine` (one shared AudioContext
// clock — see audioengine.js). Stems used to drift apart when each one
// played through its own <audio> element, each with its own clock.
function songDuration() {
  return engine.duration;
}

function songTime() {
  return engine.currentTime();
}

function anyPlaying() {
  return engine.playing;
}

function seekAll(time) {
  engine.seek(time);
  restartSynthIfPlaying();
}

function synthParts() {
  return Object.values(tracks)
    .filter((t) => t.synthOn && t.notes && !t.inactive)
    .map((t) => ({
      notes: t.notes, volume: t.volume, isDrum: t.isDrum,
      getDrumSample: t.getDrumSample,
    }));
}

function restartSynthIfPlaying() {
  synth.stop();
  if (anyPlaying() && synthParts().length) synth.start(songTime, anyPlaying, synthParts);
}

// Real recorded hits for the drum roll's Synth, so it plays this song's own
// kick, snare, toms… instead of a synthesized approximation. Once the kit
// is split, each comes from that drum's own stem (see /drum-sample in
// main.py). Fetched only for drums that actually occur in the notes, plus
// any drum the user adds later (fetched the first time it's played).
// Until a fetch lands — or when it 404s because the song has no such hit —
// drumVoice() falls back to the synthesized voice.
const DRUM_SAMPLE_PITCHES = new Set([36, 38, 42, 45, 47, 50, 49, 51]); // what the server can provide

function fetchDrumSample(uploadId, t, pitch) {
  t.drumSamples[pitch] = null; // asked for: don't ask again
  fetch(`/api/uploads/${uploadId}/drum-sample/${pitch}`)
    .then((res) => (res.ok ? res.arrayBuffer() : null))
    .then((data) => data && engine.ensureContext().decodeAudioData(data))
    .then((buffer) => { if (buffer) t.drumSamples[pitch] = buffer; })
    .catch(() => {}); // network hiccup or undecodable clip: keep the synth voice
}

function drumSampleGetter(uploadId, t) {
  t.drumSamples = {};
  return (pitch) => {
    if (!(pitch in t.drumSamples) && DRUM_SAMPLE_PITCHES.has(pitch)) fetchDrumSample(uploadId, t, pitch);
    return t.drumSamples[pitch] || undefined;
  };
}

// Shared by the merged Play/Pause button and the spacebar shortcut, so a
// click and a keypress always land on the same button-swap logic.
function togglePlayPause() {
  if (anyPlaying()) {
    synth.stop();
    engine.pause();
  } else {
    engine.play();
    if (synthParts().length) synth.start(songTime, anyPlaying, synthParts);
  }
  updateTimecodes(); // flips the button label immediately, not up to 100ms later
}

// Natural end-of-song (not a manual pause/stop, which already call
// synth.stop() themselves) needs its own hook to cut the synth off too.
engine.onEnded = () => synth.stop();

function updateTimecodes() {
  const master = document.getElementById('master-time');
  if (!master) return;
  const duration = songDuration();
  const now = songTime();
  master.textContent = `${formatTimecode(now)} / ${formatTimecode(duration)}`;
  const fill = document.getElementById('master-bar-fill');
  if (fill) fill.style.width = duration ? `${(now / duration) * 100}%` : '0%';
  for (const t of Object.values(tracks)) {
    if (!t.loaded || t.inactive) continue;
    // Every stem shows the SAME `now` — the whole point of the shared clock
    // is that there's no longer a per-stem position to disagree about.
    if (t.timeEl) t.timeEl.textContent = formatTimecode(now);
    if (t.roll) t.roll.setPlayheadFraction(duration ? now / duration : 0);
    t.waveform.setProgress(t.duration ? Math.min(1, now / t.duration) : 0);
  }
  // Runs on every tick (not just on click/spacebar), so the button stays
  // correct no matter what changed the play state — Stop all, the song
  // ending naturally, or anything else.
  const playPauseBtn = document.getElementById('play-pause-all');
  if (playPauseBtn) {
    const playing = anyPlaying();
    playPauseBtn.textContent = playing ? 'Pause all' : 'Play all';
    playPauseBtn.classList.toggle('is-playing', playing);
  }
}

// Undo targets whichever roll was edited most recently, regardless of which
// stem's canvas has focus — simpler and more predictable than per-element undo.
document.addEventListener('keydown', (e) => {
  if ((e.ctrlKey || e.metaKey) && !e.shiftKey && e.key.toLowerCase() === 'z') {
    if (lastEditedRoll && lastEditedRoll.hasUndo()) {
      e.preventDefault();
      lastEditedRoll.undo();
    }
    return;
  }

  // Spacebar play/pause, so you can keep your eye on a waveform instead of
  // hunting for the right button — except while actually typing or while a
  // button has focus (there, Space should do its normal job: insert a
  // space, or activate that focused button — which fires this same toggle
  // anyway if it's the play/pause button itself, so it's never skipped).
  if (e.code === 'Space' || e.key === ' ') {
    const tag = document.activeElement && document.activeElement.tagName;
    if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || tag === 'BUTTON') return;
    if (!Object.keys(tracks).length) return; // nothing loaded yet
    e.preventDefault();
    togglePlayPause();
  }
});

function renderDone(upload) {
  teardownPlayer();
  playerDiv.innerHTML = '';

  const durationMs = (upload.started_at && upload.finished_at)
    ? new Date(upload.finished_at) - new Date(upload.started_at)
    : null;

  const summary = document.createElement('div');
  summary.className = 'status-box';
  summary.innerHTML = metaRow(upload, `
    <dt>Finished</dt><dd>${formatTime(upload.finished_at)}</dd>
    <dt>Took</dt><dd>${formatDuration(durationMs)}</dd>
    <dt>Original file</dt><dd><a href="${upload.original_url}" download>Download</a>${
      upload.video_url ? ` · <a href="${upload.video_url}" download>Download original video</a>` : ''
    }</dd>
  `);
  const stepsBox = document.createElement('div');
  stepsBox.className = 'steps-box';
  summary.appendChild(stepsBox);
  renderStepsPanel(stepsBox, upload);
  if (stepsActive(upload)) watchSteps(upload, stepsBox);

  const transcribeBox = document.createElement('div');
  transcribeBox.className = 'transcribe-box';
  summary.appendChild(transcribeBox);
  renderTranscribeBox(transcribeBox, upload);
  playerDiv.appendChild(summary);
  if (upload.transcribe_status === 'pending' || upload.transcribe_status === 'processing') {
    watchTranscription(upload.id, transcribeBox);
  }

  // --- Master transport: controls in one row, the seek bar in its own row
  // directly below, inset to line up with every stem's waveform/roll. ---
  const transport = document.createElement('div');
  transport.className = 'master-transport';
  transport.innerHTML = `
    <div class="master-buttons">
      <button id="play-pause-all">Play all</button>
      <button id="stop-all">Stop all</button>
      <span class="time-readout" id="master-time">0:00.00 / 0:00.00</span>
    </div>
    <div class="master-bar-row" id="master-bar"><div class="master-bar-fill" id="master-bar-fill"></div></div>
  `;
  playerDiv.appendChild(transport);
  transport.querySelector('#play-pause-all').onclick = togglePlayPause;
  transport.querySelector('#stop-all').onclick = () => {
    synth.stop();
    engine.stop();
    updateTimecodes();
  };
  transport.querySelector('#master-bar').onclick = (e) => {
    const rect = e.currentTarget.getBoundingClientRect();
    seekAll(((e.clientX - rect.left) / rect.width) * songDuration());
  };

  // Split stems (kick, snare… or lead/backing vocals) sit folded under the
  // stem they were split from, and only download once unfolded: a song
  // with every split done has 17 stems, and decoding them all up front
  // would take a long time and a lot of memory for parts often not wanted.
  const parts = {};
  for (const info of upload.stem_info) {
    if (info.parent && upload.stems[info.parent]) (parts[info.parent] ||= []).push(info);
  }

  const engineLoads = [];
  for (const info of upload.stem_info) {
    if (info.parent && upload.stems[info.parent]) continue; // drawn under its parent
    const t = buildTrack(upload, info);
    playerDiv.appendChild(t.trackEl);
    if (t.rollGrid) alignRollKeys(t);
    engineLoads.push(t.audioReady);
    if (parts[info.name]) addPartsToggle(upload, t, parts[info.name]);
  }

  alignMasterBar();

  const transportButtons = transport.querySelectorAll('button');
  transportButtons.forEach((b) => { b.disabled = true; });
  const readout = transport.querySelector('.time-readout');
  readout.textContent = 'Loading audio…';
  Promise.all(engineLoads).then(() => {
    transportButtons.forEach((b) => { b.disabled = false; });
    updateTimecodes();
    masterTickTimer = setInterval(updateTimecodes, 100);
  }).catch((err) => {
    readout.textContent = `Couldn't load the audio: ${err.message}`;
  });
}

// One stem's row: controls, waveform, and (if it has MIDI) its piano roll.
// Starts downloading the stem's audio straight away; t.audioReady settles
// once the engine has it decoded. `hidden` loads it silent (see
// addPartsToggle, which swaps a parent for its parts only once all of
// them are ready, so nothing is heard twice or drops out meanwhile).
function buildTrack(upload, info, { hidden = false } = {}) {
  const stemName = info.name;
  const url = info.url;
  const midi = upload.midi[stemName];
  const isDrum = stemName === 'drums';
  const track = document.createElement('div');
  track.className = info.parent ? 'track child' : 'track';
  track.dataset.stem = stemName;

  // Appended before .track-main so it renders to the left of the roll, as requested.
  const side = document.createElement('div');
  side.className = 'track-side';
  track.appendChild(side);

  const main = document.createElement('div');
  main.className = 'track-main';
  track.appendChild(main);

  const controls = document.createElement('div');
  controls.className = 'track-controls';
  const label = document.createElement('span');
  label.className = 'stem-label';
  label.textContent = info.label || stemName;
  if (info.model) label.title = `Made by ${info.model}`;
  const timeEl = document.createElement('span');
  timeEl.className = 'track-time';
  timeEl.textContent = '0:00.00';
  const muteBtn = document.createElement('button');
  muteBtn.textContent = 'Mute';
  muteBtn.className = 'toggle-btn mute-btn';
  const soloBtn = document.createElement('button');
  soloBtn.textContent = 'Solo';
  soloBtn.className = 'toggle-btn solo-btn';
  const volume = document.createElement('input');
  Object.assign(volume, { type: 'range', min: 0, max: 1, step: 0.01, value: 1 });
  const download = document.createElement('a');
  download.href = `${url}?download=1`;
  download.textContent = 'WAV ↓';
  download.title = 'Download this stem as a WAV file';
  controls.append(label, timeEl, muteBtn, soloBtn, volume, download);

  let synthBtn = null;
  if (midi) {
    synthBtn = document.createElement('button');
    synthBtn.textContent = 'Synth';
    synthBtn.className = 'toggle-btn synth-btn';
    synthBtn.title = isDrum
      ? 'Also play the transcribed hits, using this song\'s own recorded drums where it can'
      : 'Also play the transcribed notes through a simple synth, to compare against the real audio';
    const link = document.createElement('a');
    link.href = midi.url;
    link.textContent = 'MIDI ↓';
    link.title = 'Download this stem as a standard MIDI file';
    controls.append(synthBtn, link);
  }

  const waveformDiv = document.createElement('div');
  waveformDiv.className = 'track-waveform';
  main.append(controls, waveformDiv);

  const t = tracks[stemName] = {
    name: stemName, url, waveform: null, duration: 0, loaded: false, inactive: false,
    muted: false, soloed: false, volume: 1, notes: null, lastSaved: null, dirty: false,
    synthOn: false, isDrum, roll: null, timeEl, trackEl: track, rollGrid: null, drumSamples: null,
  };
  if (isDrum) t.getDrumSample = drumSampleGetter(upload.id, t);
  // Clicking any waveform moves every stem, so they stay in sync.
  t.waveform = createWaveform(waveformDiv, { height: info.parent ? 48 : 60, onSeek: (time) => seekAll(time) });
  t.audioReady = engine.loadStem(stemName, url, { hidden }).then((buffer) => {
    t.duration = buffer.duration;
    t.loaded = true;
    t.waveform.setBuffer(buffer);
    return buffer;
  });

  if (midi) {
    const rollContainer = document.createElement('div');
    const caption = document.createElement('div');
    caption.className = 'caption';
    caption.textContent = 'loading…';
    const hint = document.createElement('div');
    hint.className = 'caption hint';
    hint.textContent = 'Click empty space to add a note, drag to move/resize, Ctrl+drag to select many, Delete to remove, Ctrl+Z to undo.';
    main.append(rollContainer, caption, hint);

    const saveBtn = document.createElement('button');
    saveBtn.textContent = 'Save';
    saveBtn.disabled = true; // nothing to save until notes are loaded and edited
    const revertBtn = document.createElement('button');
    revertBtn.textContent = 'Revert';
    revertBtn.disabled = true;
    const zoomInBtn = document.createElement('button');
    zoomInBtn.textContent = '🔍+';
    zoomInBtn.title = 'Zoom in on this piano roll';
    const zoomOutBtn = document.createElement('button');
    zoomOutBtn.textContent = '🔍−';
    zoomOutBtn.title = 'Zoom out on this piano roll';
    zoomOutBtn.disabled = true; // starts at zoom=1, already fully zoomed out
    side.append(saveBtn, revertBtn, zoomInBtn, zoomOutBtn);

    const roll = createPianoRoll(rollContainer, {
      getDuration: () => engine.duration,
      isDrum,
      getDrumSample: t.getDrumSample,
      onChange: (notes) => {
        t.notes = notes;       // live, so Synth hears edits immediately — no server round trip needed
        t.dirty = true;
        lastEditedRoll = roll;
        updateCaption();
      },
    });
    t.roll = roll;
    t.rollGrid = rollContainer.querySelector('.roll-grid');

    function updateCaption() {
      const base = describeNotes(stemName, t.notes || [], midi.method, isDrum);
      caption.textContent = t.dirty ? `${base} · unsaved changes (Save to keep, Revert to discard)` : `${base} · saved`;
      caption.classList.toggle('dirty', t.dirty);
      // Grey out Save/Revert with nothing to act on; highlight them the
      // moment there's an edit sitting unsaved, so it's obvious at a
      // glance whether this stem's roll has pending changes.
      saveBtn.disabled = !t.dirty;
      revertBtn.disabled = !t.dirty;
      saveBtn.classList.toggle('highlight', t.dirty);
      revertBtn.classList.toggle('highlight', t.dirty);
    }

    function updateZoomButtons() {
      const { atMin, atMax } = roll.zoomState();
      zoomOutBtn.disabled = atMin;
      zoomInBtn.disabled = atMax;
    }

    saveBtn.onclick = async () => {
      caption.textContent = 'Saving…';
      try {
        const res = await fetch(`/api/uploads/${upload.id}/midi/${stemName}/notes`, {
          method: 'PUT',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ notes: t.notes }),
        });
        if (!res.ok) throw new Error(await res.text());
        t.lastSaved = t.notes.map((n) => n.slice());
        t.dirty = false;
        updateCaption();
      } catch (err) {
        caption.textContent = 'Save failed — try again.';
      }
    };
    revertBtn.onclick = () => {
      if (!t.lastSaved) return;
      roll.setNotes(t.lastSaved);
      t.notes = t.lastSaved.map((n) => n.slice());
      t.dirty = false;
      updateCaption();
    };
    zoomInBtn.onclick = () => { roll.zoomIn(); updateZoomButtons(); };
    zoomOutBtn.onclick = () => { roll.zoomOut(); updateZoomButtons(); };

    // The roll's time axis is the song's length, known once the audio is in.
    Promise.all([fetch(midi.notes_url).then((r) => r.json()), t.audioReady]).then(([{ notes }]) => {
      t.notes = notes;
      t.lastSaved = notes.map((n) => n.slice());
      roll.setNotes(notes);
      updateCaption();
      updateZoomButtons();
      if (isDrum) new Set(notes.map((n) => n[0])).forEach((pitch) => t.getDrumSample(pitch)); // prefetch
    }).catch(() => { caption.textContent = 'Couldn\'t load the notes — reload the page to try again.'; });

    synthBtn.onclick = () => {
      t.synthOn = !t.synthOn;
      synthBtn.classList.toggle('active', t.synthOn);
      restartSynthIfPlaying();
    };
  } else if (upload.untranscribable.includes(stemName) && upload.transcribe_status === 'done') {
    const caption = document.createElement('div');
    caption.className = 'caption';
    caption.textContent = info.parent === 'drums'
      ? 'No MIDI of its own: its hits are in the drums\' MIDI above.'
      : 'No MIDI for this stem.';
    main.appendChild(caption);
  }

  muteBtn.onclick = () => {
    t.muted = !t.muted;
    muteBtn.classList.toggle('active', t.muted);
    engine.setMuted(stemName, t.muted);
  };
  soloBtn.onclick = () => {
    t.soloed = !t.soloed;
    soloBtn.classList.toggle('active', t.soloed);
    engine.setSoloed(stemName, t.soloed);
  };
  volume.oninput = () => {
    t.volume = parseFloat(volume.value);
    engine.setVolume(stemName, t.volume);
  };
  return t;
}

// "Parts ▸" on a stem that has been split. Unfolding shows the parts and
// plays them INSTEAD of the stem they came from (which is then silent, or
// you would hear e.g. the snare twice); folding swaps back.
function addPartsToggle(upload, parentTrack, partInfos) {
  const btn = document.createElement('button');
  btn.className = 'toggle-btn parts-btn';
  const names = partInfos.map((p) => p.label || p.name).join(', ');
  btn.title = `Show this stem split into: ${names}`;
  const setLabel = (open) => { btn.textContent = `${open ? '▾' : '▸'} ${partInfos.length} parts`; };
  setLabel(false);
  parentTrack.trackEl.querySelector('.stem-label').after(btn);

  const group = document.createElement('div');
  group.className = 'track-parts';
  group.hidden = true;
  parentTrack.trackEl.after(group);
  const note = document.createElement('div');
  note.className = 'caption parts-note';
  note.textContent = `Playing as its ${partInfos.length} parts below — fold them away to hear this stem whole again.`;
  note.hidden = true;
  parentTrack.trackEl.querySelector('.track-waveform').after(note);

  let open = false;
  let built = null; // the part tracks, made on first unfold

  btn.onclick = async () => {
    open = !open;
    setLabel(open);
    group.hidden = !open;
    parentTrack.trackEl.classList.toggle('split-open', open);
    note.hidden = !open;
    if (!built) {
      built = partInfos.map((info) => {
        const t = buildTrack(upload, info, { hidden: true });
        group.appendChild(t.trackEl);
        return t;
      });
      built.forEach((t) => { if (t.rollGrid) alignRollKeys(t); });
      btn.disabled = true;
      const loaded = await Promise.allSettled(built.map((t) => t.audioReady));
      btn.disabled = false;
      if (loaded.some((r) => r.status === 'rejected')) note.textContent = 'Some parts failed to load — reload the page to try again.';
    }
    for (const t of built) {
      t.inactive = !open;
      engine.setHidden(t.name, !open);
      if (open) { t.waveform.redraw(); if (t.roll) { alignRollKeys(t); t.roll.redraw(); } }
    }
    engine.setHidden(parentTrack.name, open);
    restartSynthIfPlaying();
    updateTimecodes();
  };
}

// --- "More stems": which separation steps this song has had ---------------

const STEP_ACTIVE = new Set(['queued', 'running']);

function stepsActive(upload) {
  return Object.values(upload.steps || {}).some((s) => STEP_ACTIVE.has(s.state));
}

// What the player shows depends on which steps have finished. A running
// step counts as unfinished even once its stems exist: their MIDI is still
// being made (and the drums' MIDI is rebuilt from the kit pieces last).
function stepsSignature(upload) {
  return JSON.stringify(Object.entries(upload.steps || {}).map(([name, s]) =>
    (STEP_ACTIVE.has(s.state) ? [name, 'active'] : [name, s.state, s.stems])));
}

function stemLabels(upload, names) {
  const byName = Object.fromEntries(upload.stem_info.map((i) => [i.name, i.label || i.name]));
  return names.map((n) => byName[n] || n.replace('_', ' ')).join(', ');
}

function renderStepsPanel(box, upload) {
  box.innerHTML = '<p class="steps-heading"><strong>Separation steps</strong> <span class="caption">— each one runs a different AI model; extras split a stem further</span></p>';
  const list = document.createElement('ul');
  list.className = 'steps-list';
  for (const [name, s] of Object.entries(upload.steps || {})) {
    const li = document.createElement('li');
    li.className = `step step-${s.state}`;
    const about = s.estimate_seconds ? ` · about ${formatDuration(s.estimate_seconds * 1000)}` : '';
    let html;
    let action = null;
    const title = `<strong>${escapeHtml(s.title)}</strong>`;
    switch (s.state) {
      case 'done':
        html = `✓ ${title}: ${escapeHtml(stemLabels(upload, s.stems))}`;
        break;
      case 'outdated':
        html = `${title}: made with an older model (${escapeHtml(s.used_models.join(', ') || 'unknown')}).`
          + (s.adds.length ? ` Re-running adds <em>${escapeHtml(stemLabels(upload, s.adds))}</em>.` : ' The current model is better.');
        action = { text: `Re-run${about}`, run: () => startStep(upload.id, name) };
        break;
      case 'missing':
        html = `${title}: ${escapeHtml(s.description)}`;
        action = { text: `Run it${about}`, run: () => startStep(upload.id, name) };
        break;
      case 'unavailable':
        html = `${title}: needs the ${escapeHtml(s.source)} stem first.`;
        break;
      case 'queued':
        html = `⏳ ${title}: waiting its turn (one job runs at a time; see the queue at the top).`;
        action = { text: 'Cancel', run: () => cancelJob(s.job_id) };
        break;
      case 'running':
        html = `⚙️ ${title}: ${escapeHtml(s.progress ? formatProgress(s.progress) : 'starting…')}`;
        action = { text: 'Cancel', run: () => cancelJob(s.job_id) };
        break;
      case 'error':
        html = `${title}: <span class="status-error">failed — ${escapeHtml(s.error || 'unknown error')}</span>`;
        action = { text: `Try again${about}`, run: () => startStep(upload.id, name) };
        break;
      default:
        html = `${title}: ${escapeHtml(s.state)}`;
    }
    li.innerHTML = `<span>${html}</span>`;
    if (action) {
      const btn = document.createElement('button');
      btn.textContent = action.text;
      btn.onclick = async () => {
        btn.disabled = true;
        const problem = await action.run();
        if (problem) {
          btn.insertAdjacentHTML('afterend', ` <span class="status-error">${escapeHtml(problem)}</span>`);
          btn.disabled = false;
          return;
        }
        refreshSteps(upload.id, box);
      };
      li.appendChild(btn);
    }
    list.appendChild(li);
  }
  box.appendChild(list);
  if (box.dataset.newStems) {
    const p = document.createElement('p');
    p.innerHTML = '<strong>New stems are ready.</strong> ';
    const btn = document.createElement('button');
    btn.textContent = 'Reload the player to see them';
    btn.onclick = () => selectUpload(upload.id);
    p.appendChild(btn);
    box.appendChild(p);
  }
}

async function startStep(uploadId, step) {
  const res = await fetch(`/api/uploads/${uploadId}/steps/${step}`, { method: 'POST' });
  if (!res.ok) return (await res.json().catch(() => ({}))).detail || res.statusText;
  refreshQueue();
  return null;
}

async function cancelJob(jobId) {
  const res = await fetch(`/api/jobs/${jobId}`, { method: 'DELETE' });
  if (!res.ok) return (await res.json().catch(() => ({}))).detail || res.statusText;
  refreshQueue();
  return null;
}

async function refreshSteps(uploadId, box) {
  const fresh = await fetch(`/api/uploads/${uploadId}`).then((r) => r.json());
  renderStepsPanel(box, fresh);
  if (stepsActive(fresh) && !stepsTimer) watchSteps(fresh, box);
  return fresh;
}

// While a step runs, update just the panel. When one finishes, rebuild the
// player to show its stems and MIDI — unless that would throw something
// away (unsaved note edits, or the song playing): then offer a button.
function watchSteps(upload, box) {
  if (stepsTimer) clearInterval(stepsTimer);
  const shown = stepsSignature(upload);
  stepsTimer = setInterval(async () => {
    if (currentlyShownId !== upload.id) { clearInterval(stepsTimer); stepsTimer = null; return; }
    const fresh = await fetch(`/api/uploads/${upload.id}`).then((r) => r.json()).catch(() => null);
    if (!fresh) return;
    const changed = stepsSignature(fresh) !== shown;
    if (!stepsActive(fresh)) { clearInterval(stepsTimer); stepsTimer = null; }
    if (changed) {
      const busy = engine.playing || Object.values(tracks).some((t) => t.dirty);
      if (!busy) { stopTimers(); renderDone(fresh); return; }
      box.dataset.newStems = '1';
    }
    renderStepsPanel(box, fresh);
  }, 4000);
}

// --- The job queue, shown at the top of every page view ---------------------

const queueBanner = document.getElementById('queue-banner');
let queueTimer = null;

function describeJob(job) {
  if (job.kind === 'separate') return 'separating stems';
  if (job.kind === 'transcribe') return 'transcribing to MIDI';
  return (stepCatalog[job.step] && stepCatalog[job.step].title.toLowerCase()) || job.step;
}

async function refreshQueue() {
  if (!queueBanner) return;
  clearTimeout(queueTimer);
  let jobs = [];
  try {
    jobs = (await fetch('/api/jobs').then((r) => r.json())).jobs;
  } catch (err) {
    queueTimer = setTimeout(refreshQueue, 15000);
    return;
  }
  if (!jobs.length) {
    queueBanner.hidden = true;
    queueTimer = setTimeout(refreshQueue, 15000);
    return;
  }
  const running = jobs.find((j) => j.status === 'running');
  const waiting = jobs.filter((j) => j.status === 'queued');
  const head = running
    ? `⚙️ Working on <a href="?upload=${running.upload_id}" data-upload="${running.upload_id}">${escapeHtml(running.original_filename)}</a> — ${escapeHtml(describeJob(running))}: ${escapeHtml(running.progress ? formatProgress(running.progress) : 'starting…')}`
    : `⏳ ${waiting.length === 1 ? 'A job is' : `${waiting.length} jobs are`} waiting to start…`
      // Set when the computer that runs the models (SEPARATION_HOST) can't be reached.
      + (waiting[0]?.progress?.startsWith('Waiting:') ? ` ${escapeHtml(waiting[0].progress)}` : '');
  const rows = jobs.map((j) => `<li>${j.status === 'running' ? '⚙️' : '⏳'} #${j.upload_id} ${escapeHtml(j.original_filename)} — ${escapeHtml(describeJob(j))}
      <button class="link-btn" data-cancel="${j.id}" title="Cancel this job">cancel</button></li>`).join('');
  queueBanner.innerHTML = `<div>${head}${running && waiting.length ? ` · ${waiting.length} more waiting` : ''}</div>
    <details><summary>Show the queue (${jobs.length})</summary><ul>${rows}</ul></details>`;
  const wasOpen = queueBanner.dataset.open === '1';
  const details = queueBanner.querySelector('details');
  details.open = wasOpen;
  details.ontoggle = () => { queueBanner.dataset.open = details.open ? '1' : ''; };
  queueBanner.hidden = false;
  queueBanner.querySelectorAll('a[data-upload]').forEach((a) => {
    a.onclick = (e) => { e.preventDefault(); selectUpload(Number(a.dataset.upload)); };
  });
  queueBanner.querySelectorAll('button[data-cancel]').forEach((b) => {
    b.onclick = async () => { b.disabled = true; await cancelJob(Number(b.dataset.cancel)); };
  });
  queueTimer = setTimeout(refreshQueue, 4000);
}

// --- Which extra splits to run on a new upload ------------------------------

async function loadStepCatalog() {
  try {
    const steps = await fetch('/api/steps').then((r) => r.json());
    stepCatalog = Object.fromEntries(steps.map((s) => [s.name, s]));
  } catch (err) {
    return;
  }
  const holder = document.getElementById('extras-choices');
  if (!holder) return;
  const optional = Object.values(stepCatalog).filter((s) => s.optional);
  holder.innerHTML = optional.length ? '<span class="caption">Also split:</span>' : '';
  for (const s of optional) {
    const label = document.createElement('label');
    label.title = s.description;
    label.innerHTML = `<input type="checkbox" value="${escapeHtml(s.name)}"${s.default ? ' checked' : ''}> ${escapeHtml(s.title)}`;
    holder.appendChild(label);
  }
}

// The server reads an empty form field as "not sent" and would apply its
// own defaults, so "none" says explicitly that nothing was ticked.
function chosenExtras() {
  const holder = document.getElementById('extras-choices');
  if (!holder || !holder.querySelector('input')) return '';
  const ticked = [...holder.querySelectorAll('input:checked')].map((i) => i.value);
  return ticked.length ? ticked.join(',') : 'none';
}


// The .track-side button column's width depends on its content (font,
// emoji rendering), not a fixed number — so instead of a hardcoded CSS
// margin, measure where a real waveform actually starts/ends and match
// the master seek bar to it exactly.
function alignMasterBar() {
  const bar = document.getElementById('master-bar');
  const waveform = document.querySelector('.track:not(.child) .track-waveform');
  if (!bar || !waveform) return;
  const barParentLeft = bar.parentElement.getBoundingClientRect().left;
  const wfRect = waveform.getBoundingClientRect();
  bar.style.marginLeft = `${wfRect.left - barParentLeft}px`;
  bar.style.marginRight = `${bar.parentElement.getBoundingClientRect().right - wfRect.right}px`;
}

// Same idea as alignMasterBar() above, applied to a stem's piano roll: the
// key-label column reuses the Save/Revert/zoom button column's actual
// rendered width (plus the row's own gap) instead of a fixed guess, and the
// whole roll is pulled left by exactly that much and widened to match — so
// the roll's note content still starts at the same x as the waveform above
// it (lining up every playhead), while the key labels end up sitting under
// those buttons instead of needing a second reserved gutter of their own.
function alignRollKeys(t) {
  const side = t.trackEl.querySelector('.track-side');
  const waveform = t.trackEl.querySelector('.track-waveform');
  if (!side || !waveform || !t.rollGrid) return;
  // Measuring the real gap between the two rendered boxes (rather than
  // parsing .track's CSS `gap` and adding it to .track-side's own width)
  // avoids a stray 1px from subpixel flex-layout rounding — same reasoning
  // as alignMasterBar() above, which measures rendered rects instead of
  // re-deriving a position from CSS.
  const keysWidth = waveform.getBoundingClientRect().left - side.getBoundingClientRect().left;
  t.rollGrid.style.marginLeft = `-${keysWidth}px`;
  t.rollGrid.style.width = `calc(100% + ${keysWidth}px)`;
  t.rollGrid.style.setProperty('--keys-width', `${keysWidth}px`);
}

function describeNotes(stemName, notes, method, isDrum) {
  const label = METHOD_LABEL[method] || method;
  if (isDrum) {
    const kinds = new Set(notes.map((n) => drumName(n[0])));
    return `${notes.length} hits (${[...kinds].join(', ') || 'none'}) · ${label}`;
  }
  const pitches = notes.map((n) => n[0]);
  return `${notes.length} notes · ${label}` +
    (notes.length ? ` · range ${noteName(Math.min(...pitches))}–${noteName(Math.max(...pitches))}` : '');
}


let resizeTimer = null;
window.addEventListener('resize', () => {
  clearTimeout(resizeTimer);
  resizeTimer = setTimeout(() => {
    Object.values(tracks).forEach((t) => {
      if (t.inactive) return;
      t.waveform.redraw();
      if (!t.roll) return;
      alignRollKeys(t); // button column's width can reflow at a new viewport width
      t.roll.redraw();
    });
    alignMasterBar();
  }, 150);
});

// Shared by the file-input form and whole-page drag-and-drop below, so
// there's one upload code path regardless of how the file arrived. The
// server tells us what it actually turned out to be (ffprobe, not the
// filename) — audio goes straight into the player, video needs its audio
// extracted first.
async function handleFileUpload(file) {
  const body = new FormData();
  body.append('file', file);
  body.append('extras', chosenExtras());
  const res = await fetch('/api/uploads', { method: 'POST', body });
  if (!res.ok) {
    const problem = await res.json().catch(() => ({}));
    alert('Could not upload: ' + (problem.detail || res.statusText));
    return;
  }
  const result = await res.json();
  if (result.kind === 'video') {
    watchVideoExtraction(result.download_id, file.name);
  } else {
    await refreshList(result.id);
    await selectUpload(result.id);
  }
}

// Mirrors downloads.js's extracted-audio -> "Separate stems" step, just
// surfaced right here instead of sending the user to the Downloads page —
// extraction is quick, but committing to a full separation run is a
// deliberate second click either way, so it stays a button, not automatic.
function watchVideoExtraction(downloadId, filename) {
  stopTimers();
  teardownPlayer();
  showPlayer();
  playerDiv.innerHTML = `
    <div class="status-box" id="video-extract-box">
      <p><strong>${escapeHtml(filename)}</strong> is a video — extracting its audio first.</p>
      <p id="extract-status">Starting…</p>
    </div>`;
  const statusEl = document.getElementById('extract-status');

  const check = async () => {
    const d = await fetch(`/api/downloads/${downloadId}`).then((r) => r.json());
    if (d.status === 'error') {
      clearInterval(pollTimer);
      pollTimer = null;
      document.getElementById('video-extract-box').innerHTML =
        `<p><strong>${escapeHtml(filename)}</strong></p><p class="status-error">Couldn't extract audio: ${escapeHtml(d.error || 'unknown error')}</p>`;
      return;
    }
    if (d.status !== 'done') {
      statusEl.textContent = d.progress ? formatProgress(d.progress) : 'Extracting…';
      return;
    }
    clearInterval(pollTimer);
    pollTimer = null;
    const box = document.getElementById('video-extract-box');
    box.innerHTML = `<p><strong>${escapeHtml(filename)}</strong> — audio extracted (${formatBytes(d.file_size_bytes)}).</p>`;
    const btn = document.createElement('button');
    btn.textContent = 'Separate stems';
    btn.onclick = async () => {
      btn.disabled = true;
      btn.textContent = 'Starting…';
      const res = await fetch(`/api/downloads/${downloadId}/separate`, { method: 'POST' });
      if (!res.ok) {
        const problem = await res.json().catch(() => ({}));
        alert('Could not start separation: ' + (problem.detail || res.statusText));
        btn.disabled = false;
        btn.textContent = 'Separate stems';
        return;
      }
      const { upload_id } = await res.json();
      await refreshList(upload_id);
      await selectUpload(upload_id);
    };
    box.appendChild(btn);
  };
  check();
  pollTimer = setInterval(check, 2000);
}

form.onsubmit = async (e) => {
  e.preventDefault();
  const file = fileInput.files[0];
  if (!file) return;
  fileInput.value = '';
  await handleFileUpload(file);
};

// Whole-page drag-and-drop. dragenter/dragleave fire on every child element
// crossed while dragging, not just once on the page as a whole — a depth
// counter (instead of a bare boolean) is what keeps the overlay from
// flickering on and off as the drag passes over child elements.
const dropOverlay = document.getElementById('drop-overlay');
let dragDepth = 0;

function dragHasFiles(e) {
  return e.dataTransfer && Array.from(e.dataTransfer.types || []).includes('Files');
}

window.addEventListener('dragenter', (e) => {
  if (!dragHasFiles(e)) return;
  dragDepth++;
  dropOverlay.classList.add('active');
});
window.addEventListener('dragleave', () => {
  dragDepth = Math.max(0, dragDepth - 1);
  if (dragDepth === 0) dropOverlay.classList.remove('active');
});
window.addEventListener('dragover', (e) => {
  // Without preventDefault() here, the browser's default is to refuse the
  // drop and navigate to the file instead.
  if (dragHasFiles(e)) e.preventDefault();
});
window.addEventListener('drop', (e) => {
  if (!dragHasFiles(e)) return;
  e.preventDefault();
  dragDepth = 0;
  dropOverlay.classList.remove('active');
  if (e.dataTransfer.files.length) handleFileUpload(e.dataTransfer.files[0]);
});

loadStepCatalog();
refreshQueue();

const initialId = new URLSearchParams(location.search).get('upload');
if (initialId) {
  selectUpload(Number(initialId));
} else {
  refreshList(null);
}
