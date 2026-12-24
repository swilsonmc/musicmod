// Draws one stem's waveform from the AudioBuffer the audio engine already
// decoded, plus a playhead, and turns clicks into seeks.
//
// This replaced WaveSurfer.js (loaded from a CDN), which fetched and decoded
// every stem a second time just to draw it — two copies of every stem in
// memory, twice the decoding time — and stopped the player working offline.
// The engine has to decode each stem anyway to play it in sync, so drawing
// from its buffer costs nothing extra.
function createWaveform(container, { height = 60, color = '#9aa3d6', progressColor = '#3c46be', onSeek } = {}) {
  const canvas = document.createElement('canvas');
  canvas.className = 'waveform-canvas';
  canvas.style.width = '100%';
  canvas.style.height = `${height}px`;
  canvas.style.display = 'block';
  canvas.style.cursor = 'pointer';
  container.style.position = 'relative';
  container.appendChild(canvas);

  const playhead = document.createElement('div');
  playhead.className = 'waveform-playhead';
  Object.assign(playhead.style, {
    position: 'absolute', top: '0', bottom: '0', left: '0', width: '1px',
    background: '#c0392b', pointerEvents: 'none',
  });
  container.appendChild(playhead);

  let peaks = null;   // [min, max] pairs per pixel column, computed per width
  let buffer = null;
  let fraction = 0;

  function computePeaks(width) {
    const channels = [];
    for (let c = 0; c < buffer.numberOfChannels; c++) channels.push(buffer.getChannelData(c));
    const len = channels[0].length;
    const perPixel = Math.max(1, Math.floor(len / width));
    // Sampling every sample of a 4-minute stem per pixel is ~10 M reads;
    // a stride keeps redraws instant with no visible difference.
    const stride = Math.max(1, Math.floor(perPixel / 200));
    const out = new Float32Array(width * 2);
    for (let x = 0; x < width; x++) {
      let min = 0, max = 0;
      const start = x * perPixel, end = Math.min(len, start + perPixel);
      for (const data of channels) {
        for (let i = start; i < end; i += stride) {
          const v = data[i];
          if (v < min) min = v;
          if (v > max) max = v;
        }
      }
      out[2 * x] = min;
      out[2 * x + 1] = max;
    }
    return out;
  }

  function draw() {
    const width = Math.max(1, Math.round(canvas.clientWidth));
    const dpr = window.devicePixelRatio || 1;
    canvas.width = Math.round(width * dpr);
    canvas.height = Math.round(height * dpr);
    const ctx = canvas.getContext('2d');
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, width, height);
    if (!buffer) {
      ctx.fillStyle = '#999';
      ctx.font = '12px system-ui, sans-serif';
      ctx.fillText('loading audio…', 6, height / 2 + 4);
      return;
    }
    if (!peaks || peaks.length !== width * 2) peaks = computePeaks(width);
    // Scale to the stem's own loudest point, so a quiet part (a soft
    // backing vocal) is still visible instead of a flat line.
    let loudest = 0.01;
    for (let i = 0; i < peaks.length; i++) loudest = Math.max(loudest, Math.abs(peaks[i]));
    const mid = height / 2;
    const scale = (height / 2 - 1) / loudest;
    const playedUpTo = Math.round(fraction * width);
    for (let x = 0; x < width; x++) {
      ctx.fillStyle = x < playedUpTo ? progressColor : color;
      const top = mid - peaks[2 * x + 1] * scale;
      const bottom = mid - peaks[2 * x] * scale;
      ctx.fillRect(x, top, 1, Math.max(1, bottom - top));
    }
  }

  canvas.addEventListener('click', (e) => {
    if (!buffer || !onSeek) return;
    onSeek((e.offsetX / canvas.clientWidth) * buffer.duration);
  });

  return {
    setBuffer(audioBuffer) { buffer = audioBuffer; peaks = null; draw(); },
    // Called ~10x a second while playing: only the playhead moves; the
    // played/unplayed colouring is redrawn at most once per pixel step.
    setProgress(f) {
      const width = canvas.clientWidth;
      playhead.style.left = `${f * width}px`;
      const changed = Math.round(f * width) !== Math.round(fraction * width);
      fraction = f;
      if (changed && buffer) draw();
    },
    redraw() { peaks = null; draw(); },
    destroy() { container.innerHTML = ''; buffer = null; peaks = null; },
  };
}
