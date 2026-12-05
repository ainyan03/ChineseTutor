// 中文 Tutor PWA（素の JS、ビルド不要）
const $ = (s) => document.querySelector(s);
const api = async (path, opt = {}) => {
  const r = await fetch(path, opt);
  if (!r.ok) throw new Error(`${r.status} ${await r.text()}`);
  return r.json();
};

// ---------------------------------------------------------------- ナビ
function show(v) {
  document.querySelectorAll('.view').forEach((e) => e.classList.toggle('active', e.id === `v-${v}`));
  document.querySelectorAll('nav button').forEach((b) => b.classList.toggle('active', b.dataset.v === v));
  window.scrollTo(0, 0);
}
document.querySelectorAll('nav button').forEach((b) => (b.onclick = () => show(b.dataset.v)));

// ---------------------------------------------------------------- TTS（iPhone 内蔵の中国語音声）
let zhVoice = null;
function pickVoice() {
  const vs = speechSynthesis.getVoices();
  zhVoice = vs.find((v) => v.lang === 'zh-CN') || vs.find((v) => v.lang.startsWith('zh')) || null;
}
if ('speechSynthesis' in window) { pickVoice(); speechSynthesis.onvoiceschanged = pickVoice; }
function speak(text, rate = 0.85) {
  if (!('speechSynthesis' in window)) { new Audio(`/api/ref_audio?text=${encodeURIComponent(text)}`).play(); return; }
  speechSynthesis.cancel();
  const u = new SpeechSynthesisUtterance(text);
  u.lang = 'zh-CN'; u.rate = rate; if (zhVoice) u.voice = zhVoice;
  speechSynthesis.speak(u);
}

// ---------------------------------------------------------------- ホーム
let today = null;
async function loadHome() {
  try {
    today = await api('/api/today');
    $('#s-review').textContent = today.review.length;
    $('#s-new').textContent = today.new.length;
    $('#s-done').textContent = today.answered_today;
    $('#s-pron').textContent = today.pronounce_today;
    $('#themes').innerHTML = today.themes.map((t) => `<li>${t.theme} › ${t.scene || '-'} <span class="small">(${t.n})</span></li>`).join('');
  } catch (e) { $('#status').textContent = 'サーバー接続エラー'; }
  try {
    const h = await api('/api/health');
    $('#status').textContent = h.llm.ok ? `LLM: ${h.llm_model_config}` : 'LLM 停止中';
  } catch (e) {}
  $('#secure-note').textContent = window.isSecureContext ? '（いまは HTTPS なので録音できます）'
    : '（いまは HTTP なので録音ボタンは使えません。https://<同じIP>:8843/ で開いてください）';
}
$('#btn-start').onclick = () => { startDrill(); show('drill'); };

$('#btn-gen').onclick = async () => {
  const btn = $('#btn-gen'); btn.disabled = true;
  $('#gen-out').textContent = '生成中…（ローカル LLM で生成→検算、数十秒かかります）';
  try {
    const r = await api('/api/generate', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ theme: $('#g-theme').value, scenes: $('#g-scenes').value.split(/[,、]/).map((s) => s.trim()).filter(Boolean), count: +$('#g-count').value }),
    });
    $('#gen-out').innerHTML = `追加 ${r.saved.length} 件 / 除外 ${r.rejected.length} 件（${r.elapsed_sec}s）<br>` +
      r.saved.map((s) => `・${s.hanzi}（${s.ja}）`).join('<br>') +
      (r.rejected.length ? '<br>除外: ' + r.rejected.map((s) => `${s.hanzi}: ${s.reason}`).join(' / ') : '');
    loadHome();
  } catch (e) { $('#gen-out').textContent = 'エラー: ' + e.message; }
  btn.disabled = false;
};

// ---------------------------------------------------------------- ドリル
let queue = [], cur = null, qi = 0;
async function startDrill() {
  if (!today) await loadHome();
  queue = [...today.review, ...today.new]; qi = 0;
  if (!queue.length) { const all = await api('/api/items'); queue = all.slice(0, 10); }
  showCard();
}
function showCard() {
  cur = queue[qi];
  $('#btn-next').classList.toggle('hidden', !cur);
  if (!cur) { $('#d-ja').textContent = '今日のドリルは完了です 🎉'; $('#d-answer').classList.add('hidden'); $('#grades').classList.add('hidden'); return; }
  $('#d-scene').textContent = `${cur.theme} › ${cur.scene || ''}`;
  $('#d-pos').textContent = `${qi + 1} / ${queue.length}`;
  $('#d-ja').textContent = cur.ja;
  $('#d-hanzi').textContent = cur.hanzi; $('#d-pinyin').textContent = cur.pinyin; $('#d-note').textContent = cur.note || '';
  $('#d-answer').classList.add('hidden'); $('#grades').classList.add('hidden'); $('#btn-reveal').classList.remove('hidden');
}
$('#btn-reveal').onclick = () => { $('#d-answer').classList.remove('hidden'); $('#grades').classList.remove('hidden'); $('#btn-reveal').classList.add('hidden'); speak(cur.hanzi); };
$('#btn-speak').onclick = () => cur && speak(cur.hanzi);
document.querySelectorAll('#grades button').forEach((b) => (b.onclick = async () => {
  await api('/api/answer', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ item_id: cur.id, quality: +b.dataset.q, mode: 'recall' }) });
  qi++; showCard();
}));

// 次へ（スキップ）: 自己評価を送らずに次のカードへ。/api/answer を呼ばないので SRS は変わらず、
// 未回答の問題は次回 /api/today（再読み込み時など）でまた出題される。
function nextCard() {
  if (!cur) return;
  qi++; $('#rec-status').textContent = ''; showCard();
}
$('#btn-next').onclick = nextCard;
$('#btn-next-result').onclick = () => { show('drill'); nextCard(); };

// ---------------------------------------------------------------- 録音 → 16kHz mono WAV（ブラウザ内で変換、サーバーに ffmpeg 不要）
let rec = null;
function encodeWav(samples, sr) {
  const buf = new ArrayBuffer(44 + samples.length * 2), v = new DataView(buf);
  const w = (o, s) => [...s].forEach((c, i) => v.setUint8(o + i, c.charCodeAt(0)));
  w(0, 'RIFF'); v.setUint32(4, 36 + samples.length * 2, true); w(8, 'WAVE'); w(12, 'fmt ');
  v.setUint32(16, 16, true); v.setUint16(20, 1, true); v.setUint16(22, 1, true); v.setUint32(24, sr, true);
  v.setUint32(28, sr * 2, true); v.setUint16(32, 2, true); v.setUint16(34, 16, true); w(36, 'data'); v.setUint32(40, samples.length * 2, true);
  for (let i = 0; i < samples.length; i++) { const s = Math.max(-1, Math.min(1, samples[i])); v.setInt16(44 + i * 2, s < 0 ? s * 0x8000 : s * 0x7fff, true); }
  return new Blob([buf], { type: 'audio/wav' });
}
function resample(data, from, to = 16000) {
  if (from === to) return data;
  const n = Math.round(data.length * to / from), out = new Float32Array(n);
  for (let i = 0; i < n; i++) { const x = i * from / to, i0 = Math.floor(x), f = x - i0; out[i] = (data[i0] || 0) * (1 - f) + (data[i0 + 1] || 0) * f; }
  return out;
}
async function startRec() {
  if (!navigator.mediaDevices?.getUserMedia) { $('#rec-status').textContent = 'この接続ではマイクが使えません（HTTPS で開くか、音声ファイルを選択）'; return; }
  const stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: false, noiseSuppression: false, autoGainControl: true } });
  const ctx = new (window.AudioContext || window.webkitAudioContext)();
  const src = ctx.createMediaStreamSource(stream);
  const proc = ctx.createScriptProcessor(4096, 1, 1);
  const chunks = [];
  proc.onaudioprocess = (e) => chunks.push(new Float32Array(e.inputBuffer.getChannelData(0)));
  src.connect(proc); proc.connect(ctx.destination);
  rec = { stream, ctx, proc, chunks, t0: Date.now() };
  $('#btn-rec').textContent = '■ 停止'; $('#btn-rec').classList.add('on'); $('#rec-status').textContent = '録音中…';
}
async function stopRec() {
  const { stream, ctx, proc, chunks } = rec; rec = null;
  proc.disconnect(); stream.getTracks().forEach((t) => t.stop());
  const len = chunks.reduce((a, c) => a + c.length, 0), all = new Float32Array(len);
  let o = 0; for (const c of chunks) { all.set(c, o); o += c.length; }
  const sr = ctx.sampleRate; await ctx.close();
  $('#btn-rec').textContent = '● 録音'; $('#btn-rec').classList.remove('on');
  await sendAudio(encodeWav(resample(all, sr), 16000));
}
$('#btn-rec').onclick = () => (rec ? stopRec() : startRec().catch((e) => ($('#rec-status').textContent = 'マイク取得失敗: ' + e.message)));
$('#btn-retry').onclick = () => { show('drill'); startRec().catch((e) => ($('#rec-status').textContent = e.message)); };
$('#btn-back').onclick = () => show('drill');
$('#file-audio').onchange = async (ev) => {
  const f = ev.target.files[0]; if (!f) return;
  const ctx = new (window.AudioContext || window.webkitAudioContext)();
  const ab = await ctx.decodeAudioData(await f.arrayBuffer());
  const ch = ab.getChannelData(0); const sr = ab.sampleRate; await ctx.close();
  await sendAudio(encodeWav(resample(ch, sr), 16000));
  ev.target.value = '';
};

async function sendAudio(wav) {
  if (!cur) { $('#rec-status').textContent = '先にドリルの文を表示してください'; return; }
  $('#rec-status').textContent = '解析中…（音素アライメント → ピッチ比較 → 指導文生成）';
  const fd = new FormData(); fd.append('audio', wav, 'rec.wav'); fd.append('item_id', cur.id);
  try {
    const r = await api('/api/pronounce', { method: 'POST', body: fd });
    $('#rec-status').textContent = `解析完了 ${r.elapsed.total_sec}s`;
    renderResult(r); show('result');
  } catch (e) { $('#rec-status').textContent = 'エラー: ' + e.message; }
}

// ---------------------------------------------------------------- 結果表示
function esc(s) { return String(s ?? '').replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c])); }
function renderResult(r) {
  const res = r.result;
  $('#r-text').textContent = res.text;
  $('#r-overall').textContent = Math.round(res.overall);
  $('#r-asr').textContent = res.asr_text ? `聞き取り（Whisper）: ${res.asr_text}` : '';
  $('#r-syls').innerHTML = res.syllables.map((s) => {
    const cls = s.score == null ? '' : s.score >= 75 ? 'good' : s.score >= 50 ? 'mid' : 'bad';
    const iss = (s.issues || []).map((i) => i.type === 'tone'
      ? `<div class="issue">${i.status}: ${i.expected}声→${i.detected}声?</div>`
      : `<div class="issue">${i.status}: ${esc(i.tok)}→${esc(i.heard)}?</div>`).join('');
    return `<div class="syl ${cls}"><div class="c">${esc(s.char)}</div><div class="p">${esc(s.pinyin)}</div><div class="s">${s.score == null ? '-' : Math.round(s.score)}</div>${iss}</div>`;
  }).join('');
  drawPitch(res);
  const fb = r.feedback;
  if (!fb) $('#r-fb').textContent = '';
  else if (fb.error) $('#r-fb').innerHTML = `<p class="small">${esc(fb.error)}</p>`;
  else $('#r-fb').innerHTML = `<p>${esc(fb.summary)}</p>` + (fb.points || []).map((p) => `<div class="point"><span class="tag ${esc(p.status)}">${esc(p.status)}</span><b>${esc(p.target)}</b> ${esc(p.advice)}</div>`).join('');
  $('#r-drills').innerHTML = (fb?.drills || []).map((d, i) => `<li><b>${esc(d.a)}</b> ${esc(d.a_pinyin)} <button data-say="${esc(d.a)}">🔊</button> ／ <b>${esc(d.b)}</b> ${esc(d.b_pinyin)} <button data-say="${esc(d.b)}">🔊</button><div class="small">${esc(d.focus)}</div></li>`).join('');
  document.querySelectorAll('#r-drills [data-say]').forEach((b) => (b.onclick = () => speak(b.dataset.say, 0.7)));
}
function drawPitch(res) {
  const cv = $('#pitch'), g = cv.getContext('2d'), W = cv.width, H = cv.height, pad = 30;
  g.clearRect(0, 0, W, H);
  const n = res.pitch.length; if (!n) return;
  const vals = res.pitch.flatMap((p) => [...(p.user || []), ...(p.ref || [])]).filter((v) => v != null);
  const lo = Math.min(-6, ...vals), hi = Math.max(6, ...vals);
  const X = (si, k) => pad + (W - 2 * pad) * (si + k / 9) / n, Y = (v) => H - pad - (H - 2 * pad) * (v - lo) / (hi - lo);
  g.strokeStyle = 'rgba(128,128,128,.4)'; g.lineWidth = 1; g.font = '18px sans-serif'; g.fillStyle = '#888';
  for (let i = 0; i <= n; i++) { const x = pad + (W - 2 * pad) * i / n; g.beginPath(); g.moveTo(x, pad); g.lineTo(x, H - pad); g.stroke(); }
  g.beginPath(); g.moveTo(pad, Y(0)); g.lineTo(W - pad, Y(0)); g.stroke();
  res.syllables.forEach((s, i) => g.fillText(s.char, X(i, 4), H - 8));
  const line = (key, color) => {
    g.strokeStyle = color; g.lineWidth = 3;
    res.pitch.forEach((p, si) => {
      const a = p[key]; if (!a) return; g.beginPath(); let started = false;
      a.forEach((v, k) => { if (v == null) { started = false; return; } const x = X(si, k), y = Y(v); started ? g.lineTo(x, y) : g.moveTo(x, y); started = true; });
      g.setLineDash(p.confidence === 'low' && key === 'user' ? [6, 6] : []); g.stroke();
    });
    g.setLineDash([]);
  };
  line('ref', getComputedStyle(document.documentElement).getPropertyValue('--ref') || '#2f6fd6');
  line('user', getComputedStyle(document.documentElement).getPropertyValue('--user') || '#e0621b');
}

if ('serviceWorker' in navigator && window.isSecureContext) navigator.serviceWorker.register('sw.js').catch(() => {});
loadHome();
