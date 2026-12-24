// Sample-accurate multitrack playback.
//
// Playing each stem through its own <audio> element (as the player first
// did, via WaveSurfer) gives each one its own playback clock, and they were
// measured drifting apart (~1.4 ms after 7.6 s). Here every stem is decoded
// once into an AudioBuffer, and all of them are started from
// AudioBufferSourceNodes scheduled on the same AudioContext clock in the
// same call, so they can't drift: there is only one clock. waveform.js
// draws each stem from the buffer decoded here, so nothing is decoded twice.
//
// A stem can be "hidden": loaded but silent, independent of mute/solo. The
// player uses that for split stems — when the drums are shown as kick,
// snare, toms…, the whole-drums stem is hidden so it isn't heard twice.
const engine = {
  ctx: null,
  stems: {},        // name -> { buffer, gain, source, muted, soloed, volume, hidden }
  startContextTime: 0,
  startOffset: 0,
  playing: false,
  duration: 0,
  generation: 0,    // bumped by reset(); see loadStem
  onTick: null,      // (time) => void, called on every animation frame while playing
  onEnded: null,     // () => void, called only when playback reaches the end on its own

  ensureContext() {
    this.ctx = this.ctx || new (window.AudioContext || window.webkitAudioContext)();
    return this.ctx;
  },

  // Resolves to the decoded AudioBuffer (waveform.js draws from it). A stem
  // loaded while the song is playing joins in at the current position.
  async loadStem(name, url, { hidden = false } = {}) {
    if (this.stems[name]) return this.stems[name].buffer;
    const ctx = this.ensureContext();
    const generation = this.generation;
    const res = await fetch(url);
    if (!res.ok) throw new Error(`Couldn't load ${name} (${res.status})`);
    const buffer = await ctx.decodeAudioData(await res.arrayBuffer());
    // Another song was opened while this one was downloading: drop it.
    if (generation !== this.generation) return buffer;
    if (this.stems[name]) return this.stems[name].buffer; // loaded twice at once
    const gain = ctx.createGain();
    gain.connect(ctx.destination);
    const stem = { buffer, gain, source: null, muted: false, soloed: false, volume: 1, hidden };
    this.stems[name] = stem;
    this.duration = Math.max(this.duration, buffer.duration);
    this._applyMix();
    if (this.playing) this._startSource(stem, ctx.currentTime + 0.05);
    return buffer;
  },

  hasStem(name) { return !!this.stems[name]; },

  reset() {
    this._stopSources();
    this.generation += 1; // orphans loads still in flight
    this.stems = {};
    this.playing = false;
    this.startOffset = 0;
    this.duration = 0;
  },

  _applyMix() {
    const visible = Object.values(this.stems).filter((s) => !s.hidden);
    const anySoloed = visible.some((s) => s.soloed);
    for (const s of Object.values(this.stems)) {
      const audible = !s.hidden && !s.muted && (!anySoloed || s.soloed);
      s.gain.gain.value = audible ? s.volume : 0;
    }
  },

  setHidden(name, hidden) { if (this.stems[name]) { this.stems[name].hidden = hidden; this._applyMix(); } },
  setMuted(name, muted) { if (this.stems[name]) { this.stems[name].muted = muted; this._applyMix(); } },
  setSoloed(name, soloed) { if (this.stems[name]) { this.stems[name].soloed = soloed; this._applyMix(); } },
  setVolume(name, volume) { if (this.stems[name]) { this.stems[name].volume = volume; this._applyMix(); } },

  currentTime() {
    if (!this.playing) return this.startOffset;
    return this.startOffset + (this.ctx.currentTime - this.startContextTime);
  },

  play() {
    if (this.playing || !Object.keys(this.stems).length) return;
    const ctx = this.ensureContext();
    ctx.resume();
    // Every stem's source node is created and .start()-ed with this same
    // `when` and the same offset, in the same synchronous pass below — that
    // shared scheduling call, against one clock, is what guarantees sync.
    const when = ctx.currentTime + 0.06;
    this.startContextTime = when;
    for (const s of Object.values(this.stems)) {
      const src = ctx.createBufferSource();
      src.buffer = s.buffer;
      src.connect(s.gain);
      src.start(when, Math.min(this.startOffset, s.buffer.duration));
      s.source = src;
    }
    this.playing = true;
    this._tick();
  },

  // A stem added mid-playback: start it on the same clock, at the song
  // position that `when` corresponds to, so it lands exactly in sync.
  _startSource(s, when) {
    const offset = this.startOffset + (when - this.startContextTime);
    if (offset >= s.buffer.duration) return;
    const src = this.ctx.createBufferSource();
    src.buffer = s.buffer;
    src.connect(s.gain);
    src.start(when, Math.max(0, offset));
    s.source = src;
  },

  pause() {
    if (!this.playing) return;
    this.startOffset = this.currentTime();
    this._stopSources();
    this.playing = false;
  },

  stop() {
    this._stopSources();
    this.playing = false;
    this.startOffset = 0;
    if (this.onTick) this.onTick(0);
  },

  seek(time) {
    const wasPlaying = this.playing;
    this._stopSources();
    this.playing = false;
    this.startOffset = Math.max(0, Math.min(time, this.duration));
    if (wasPlaying) this.play();
    else if (this.onTick) this.onTick(this.startOffset);
  },

  _stopSources() {
    for (const s of Object.values(this.stems)) {
      if (s.source) { try { s.source.stop(); } catch (e) {} s.source.disconnect(); s.source = null; }
    }
  },

  _tick() {
    if (!this.playing) return;
    const t = this.currentTime();
    if (t >= this.duration) {
      this.stop();
      if (this.onEnded) this.onEnded();
      return;
    }
    if (this.onTick) this.onTick(t);
    requestAnimationFrame(() => this._tick());
  },
};
