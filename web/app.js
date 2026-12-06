// 中文 Tutor PWA（素の JS、ビルド不要）
const $ = (s) => document.querySelector(s);
const api = async (path, opt = {}) => {
  const r = await fetch(path, opt);
  if (!r.ok) {
    const t = await r.text();
    let msg = `${r.status} ${t}`;
    try { const d = JSON.parse(t).detail; if (typeof d === 'string') msg = d; } catch (e) {}
    throw new Error(msg);
  }
  return r.json();
};

// ---------------------------------------------------------------- ナビ
let currentView = 'home';
// この画面の表示中は自動の再読み込みを保留する（結果を読んでいる途中・レッスンの途中を消さない）
const HOLD_RELOAD_VIEWS = ['result', 'lesson'];
function show(v) {
  if (v !== 'result') stopPlayback();  // 結果画面を離れたら聞き比べの再生を止める
  if (v !== currentView && hold) recRelease();  // 押したまま別の画面へ移ったら、離したのと同じ扱い
  currentView = v;
  document.body.dataset.view = v;  // 録音ボタン（左下）はドリルとレッスンの練習中だけ表示する
  if (pendingReload && !HOLD_RELOAD_VIEWS.includes(v)) setTimeout(() => reloadOnce(pendingReload.reason, pendingReload.target), 0);
  document.querySelectorAll('.view').forEach((e) => e.classList.toggle('active', e.id === `v-${v}`));
  const tab = v === 'lesson' ? 'lessons' : v;  // レッスンの練習中は「レッスン」タブを選択中にする
  document.querySelectorAll('nav button').forEach((b) => b.classList.toggle('active', b.dataset.v === tab));
  window.scrollTo(0, 0);
}
document.querySelectorAll('nav button').forEach((b) => (b.onclick = () => {
  show(b.dataset.v);
  if (b.dataset.v === 'home') loadHome();
  if (b.dataset.v === 'lessons') loadLessons();
}));

// ---------------------------------------------------------------- 音声セッション（iOS のサイレントスイッチ対策）
// navigator.audioSession（Safari 17+）がある環境だけ設定する。'playback' は消音スイッチの影響を受けない。
// 録音中は 'play-and-record' にして、マイクと競合しないようにする。非対応環境では何もしない。
function setAudioSession(type) {
  try { if (navigator.audioSession && navigator.audioSession.type !== type) navigator.audioSession.type = type; } catch (e) {}
}
function setPlaybackSession() { if (!rec && !recStarting) setAudioSession('playback'); }

// ---------------------------------------------------------------- TTS（iPhone 内蔵の中国語音声）
let zhVoice = null;
function pickVoice() {
  const vs = speechSynthesis.getVoices();
  zhVoice = vs.find((v) => v.lang === 'zh-CN') || vs.find((v) => v.lang.startsWith('zh')) || null;
}
if ('speechSynthesis' in window) { pickVoice(); speechSynthesis.onvoiceschanged = pickVoice; }
function speak(text, rate = 0.85) {
  stopPlayback();  // 結果画面の聞き比べと重ねて鳴らさない
  setPlaybackSession();
  if (!('speechSynthesis' in window)) { new Audio(`/api/ref_audio?text=${encodeURIComponent(text)}`).play(); return; }
  speechSynthesis.cancel();
  const u = new SpeechSynthesisUtterance(text);
  u.lang = 'zh-CN'; u.rate = rate; if (zhVoice) u.voice = zhVoice;
  speechSynthesis.speak(u);
}

// ---------------------------------------------------------------- 版の確認（サーバー再起動・更新を検知して自動で再読み込み）
// サーバーが再起動すると起動 ID（boot_id）が変わる。古いページのままだと API と食い違うので、検知したら 1 回だけ再読み込みする。
// 録音中・解析待ち・発音結果の表示中は、それが終わってから（画面を移ったとき）再読み込みする。
let bootId = null, pendingReload = null, analyzing = false, swReg = null;
let grading = false;  // 自己評価の送信中（連打で同じカードを二重に記録し、次のカードを飛ばさない）
let fileBusy = false;  // 選んだ音声ファイルの読み込み・デコード中
// 録音・解析・自己評価・ファイル読み込みのどれかが進行中（カードの差し替えや別の入力を始めない）
const busy = () => rec || recStarting || analyzing || grading || fileBusy;
const RELOAD_KEY = 'ct-reload', VERSION_CHECK_MS = 45000;
function reloadOnce(reason, target) {
  let g = {};
  try { g = JSON.parse(sessionStorage.getItem(RELOAD_KEY)) || {}; } catch (e) {}
  // ループ防止: 同じ相手（boot_id）への再読み込みは 1 回だけ、30 秒以内に続けて再読み込みしない
  if (g.target === target || Date.now() - (g.at || 0) < 30000) return false;
  if (busy() || HOLD_RELOAD_VIEWS.includes(currentView)) { pendingReload = { reason, target }; return false; }
  sessionStorage.setItem(RELOAD_KEY, JSON.stringify({ target, reason, at: Date.now() }));
  location.reload();
  return true;
}
async function checkVersion() {
  try {
    const v = await api('/api/version');
    if (!bootId) bootId = v.boot_id;
    else if (v.boot_id !== bootId) reloadOnce('server', v.boot_id);
  } catch (e) {}  // サーバー停止中は何もしない（復帰後の確認で検知する）
  if (swReg) swReg.update().catch(() => {});
}
setInterval(checkVersion, VERSION_CHECK_MS);
document.addEventListener('visibilitychange', () => { if (!document.hidden) checkVersion(); });
window.addEventListener('focus', checkVersion);

// ---------------------------------------------------------------- LLM の状態（長時間使わないと自動で休止し、使うときに読み込み直す）
let llmState = null, llmModel = '', llmPoll = null;
const LLM_POLL_MS = 3000;
const LLM_LOADING_MSG = 'LLMを読み込んでいます。少しお待ちください（読み込みが終わるとそのまま続きます）';
async function refreshLLMStatus() {
  try { llmState = (await api('/api/llm/status')).state; } catch (e) { llmState = null; }
  const label = { ready: `LLM: ${llmModel || 'ready'}`, loading: 'LLMを読み込んでいます…', stopping: 'LLM: 停止処理中…',
    unloaded: 'LLM: 休止中（使うときに自動で読み込み）', error: 'LLM: 起動エラー' }[llmState];
  $('#status').textContent = label || 'LLM: 状態不明';
  const busy = llmState === 'loading' || llmState === 'stopping';
  if (busy && !llmPoll) llmPoll = setInterval(refreshLLMStatus, LLM_POLL_MS);
  if (!busy && llmPoll) { clearInterval(llmPoll); llmPoll = null; }
  return llmState;
}
// LLM を先読み（停止中なら読み込みを始めるだけで待たない）。ドリル開始・録音開始時に呼ぶ
function warmLLM() {
  api('/api/llm/warm', { method: 'POST' }).then((s) => { if (s.state !== 'ready') refreshLLMStatus(); }).catch(() => {});
}
// LLM を使うリクエストの待ち時間中、読み込み中なら el にその旨を出す。戻り値の関数で監視を止める
function watchLLMLoading(el, normalText) {
  let stopped = false;
  const tick = async () => {
    if (stopped) return;
    const st = await refreshLLMStatus();
    if (stopped) return;
    el.textContent = st === 'loading' || st === 'stopping' || st === 'unloaded' ? LLM_LOADING_MSG : normalText;
    setTimeout(tick, 2000);
  };
  tick();
  return () => { stopped = true; };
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
    $('#themes').innerHTML = today.themes.map((t) => `<li>${esc(t.theme)} › ${esc(t.scene || '-')} <span class="small">(${t.n})</span></li>`).join('');
  } catch (e) { $('#status').textContent = 'サーバー接続エラー'; }
  try { llmModel = (await api('/api/health')).llm_model_config; } catch (e) {}
  refreshLLMStatus();
  loadStats();            // 今日の進捗・連続学習日数・カレンダー
  refreshResumeButton();  // 途中データがあるときだけ「つづきから」を出す
  $('#secure-note').textContent = window.isSecureContext ? '（いまは HTTPS なので録音できます）'
    : '（いまは HTTP なので録音ボタンは使えません。https://<同じIP>:8843/ で開いてください）';
}

// ---------------------------------------------------------------- 継続（今日の進捗・連続学習日数・カレンダー）
let stats = null;
async function loadStats() {
  try { stats = await api('/api/stats'); } catch (e) { return null; }
  renderStats();
  return stats;
}
function renderStats() {
  const s = stats; if (!s) return;
  $('#k-done').textContent = s.today_answers; $('#k-goal').textContent = s.goal;
  $('#k-bar').style.width = `${Math.min(100, (100 * s.today_answers) / s.goal)}%`;
  $('.dash').classList.toggle('done', s.goal_done);
  $('#goal-badge').classList.toggle('hidden', !s.goal_done);
  $('#k-streak').textContent = `${s.streak}日`;
  $('#k-review').textContent = s.review_due;
  $('#k-pron').textContent = s.today_pronunciations;
  renderCalendar(s);
  renderDrillGoal();
}
function renderCalendar(s) {
  const [y, m] = s.month.split('-').map(Number);
  const first = new Date(y, m - 1, 1).getDay(), days = new Date(y, m, 0).getDate();
  $('#cal-title').textContent = `今月の学習（${y}年${m}月）`;
  let h = ['日', '月', '火', '水', '木', '金', '土'].map((w) => `<div class="wd">${w}</div>`).join('');
  h += '<div></div>'.repeat(first);
  for (let d = 1; d <= days; d++) {
    const key = `${s.month}-${String(d).padStart(2, '0')}`, c = s.calendar[key];
    const cls = ['day', c && 'studied', c?.goal_met && 'goal', key === s.today && 'today', key > s.today && 'future'].filter(Boolean).join(' ');
    const tip = c ? `回答 ${c.answers} / 音読 ${c.pronunciations}${c.lessons ? ` / レッスン ${c.lessons}` : ''}` : '';
    h += `<div class="${cls}" title="${tip}">${d}<span class="m">${c ? (c.goal_met ? '✓' : '●') : ''}</span></div>`;
  }
  $('#calendar').innerHTML = h;
}
// ドリル画面のゴール表示（ゴールに届いても残りのカードは任意で続けられる）
function renderDrillGoal() {
  const s = stats, el = $('#d-goal'); if (!s) return;
  const finished = queue.length > 0 && !cur;
  if (s.goal_done) { el.textContent = `🎉 今日のゴール（${s.goal}枚）達成！ 残りは自由に続けられます`; el.className = 'goal-banner'; }
  else if (finished) { el.textContent = `今日のゴールまであと ${s.goal - s.today_answers} 枚`; el.className = 'goal-banner todo'; }
  else el.className = 'goal-banner hidden';
}

// ---------------------------------------------------------------- つづきから（出題キューと位置を localStorage に保存）
const DRILL_KEY = 'ct-drill-v1';
let drillMeta = null;  // { date: 開始した日 (JST), since: 開始時刻 (サーバー時刻) }
function saveDrill() {
  if (!drillMeta?.date) return;
  if (!queue.length || qi >= queue.length) { localStorage.removeItem(DRILL_KEY); return; }
  localStorage.setItem(DRILL_KEY, JSON.stringify({ ...drillMeta, ids: queue.map((q) => q.id), qi }));
}
// 保存データが使えるか確かめて { queue, qi, meta } を返す。日付が変わった・今の問題が評価済み/削除済みなら破棄して null。
async function checkResume() {
  let sv = null;
  try { sv = JSON.parse(localStorage.getItem(DRILL_KEY)); } catch (e) {}
  if (!sv || !Array.isArray(sv.ids) || !Number.isInteger(sv.qi)) { localStorage.removeItem(DRILL_KEY); return null; }
  const s = await loadStats();
  if (!s) return null;  // 通信できないときは破棄しない
  if (sv.date !== s.today || sv.qi >= sv.ids.length) { localStorage.removeItem(DRILL_KEY); return null; }
  let st, all;
  try {
    st = (await api(`/api/drill/state?ids=${sv.ids.join(',')}&since=${encodeURIComponent(sv.since || '')}`)).items;
    all = await api('/api/items');
  } catch (e) { return null; }
  const curState = st[String(sv.ids[sv.qi])];
  if (!curState?.exists || curState.answered_since) { localStorage.removeItem(DRILL_KEY); return null; }
  const byId = new Map(all.map((i) => [i.id, i]));
  const before = sv.ids.slice(0, sv.qi).filter((id) => byId.has(id)), after = sv.ids.slice(sv.qi).filter((id) => byId.has(id));
  return { queue: [...before, ...after].map((id) => byId.get(id)), qi: before.length, meta: { date: sv.date, since: sv.since } };
}
async function refreshResumeButton() {
  const r = await checkResume();
  $('#btn-resume').classList.toggle('hidden', !r);
  if (r) $('#btn-resume').textContent = `つづきからはじめる（${r.qi + 1}問目から）`;
}
async function openDrill() {
  show('drill');
  // 録音・解析・自己評価の途中でドリルを組み直すと、進行中の操作が別のカードに結び付いてしまう
  if (busy()) { $('#rec-status').textContent = '処理中です。録音・解析・自己評価が終わってから開始してください'; return; }
  await startDrill();
}
$('#btn-start').onclick = openDrill;
$('#btn-resume').onclick = openDrill;

$('#btn-gen').onclick = async () => {
  const btn = $('#btn-gen'); btn.disabled = true;
  const genMsg = '生成中…（ローカル LLM で生成→検算、数十秒かかります）';
  $('#gen-out').textContent = genMsg;
  const stopWatch = watchLLMLoading($('#gen-out'), genMsg);
  try {
    const r = await api('/api/generate', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ theme: $('#g-theme').value, scenes: $('#g-scenes').value.split(/[,、]/).map((s) => s.trim()).filter(Boolean), count: +$('#g-count').value }),
    });
    stopWatch();
    $('#gen-out').innerHTML = `追加 ${r.saved.length} 件 / 除外 ${r.rejected.length} 件（${r.elapsed_sec}s）<br>` +
      r.saved.map((s) => `・${esc(s.hanzi)}（${esc(s.ja)}）`).join('<br>') +
      (r.rejected.length ? '<br>除外: ' + r.rejected.map((s) => `${esc(s.hanzi)}: ${esc(s.reason)}`).join(' / ') : '');
    loadHome();
  } catch (e) { stopWatch(); $('#gen-out').textContent = 'エラー: ' + e.message; }
  btn.disabled = false;
};

// ---------------------------------------------------------------- ドリル
let queue = [], cur = null, qi = 0;
async function startDrill() {
  warmLLM();  // 音読の指導文に備えて、休止中なら先に読み込みを始めておく
  // 途中データがあれば最初に戻らず再開する
  const r = await checkResume();
  if (r) { queue = r.queue; qi = r.qi; drillMeta = r.meta; showCard(); return; }
  today = await api('/api/today');  // 押し直しでも最新の一覧から作る（出題順のルールは従来どおり）
  queue = [...today.review, ...today.new]; qi = 0;
  if (!queue.length) { const all = await api('/api/items'); queue = all.slice(0, 10); }
  const s = await loadStats();  // 開始時刻はサーバー時刻（再開時の「評価済み」判定に使う）
  drillMeta = s ? { date: s.today, since: s.now } : null;
  showCard();
}
function showCard() {
  cur = queue[qi];
  if (rec && !rec.item.lesson && rec.item !== cur) discardRec('カードが変わったため、録音を破棄しました');
  saveDrill();
  loadStats();  // 自己評価の直後にゴールの達成を反映（完了画面にもゴール状況を出す）
  $('#btn-next').classList.toggle('hidden', !cur);
  if (!cur) { $('#d-ja').textContent = '今日のドリルは完了です 🎉'; $('#d-answer').classList.add('hidden'); $('#grades').classList.add('hidden'); return; }
  $('#d-scene').textContent = `${cur.theme} › ${cur.scene || ''}`;
  $('#d-pos').textContent = `${qi + 1} / ${queue.length}`;
  $('#d-ja').textContent = cur.ja;
  $('#d-hanzi').textContent = cur.hanzi; $('#d-pinyin').textContent = cur.pinyin; $('#d-note').textContent = cur.note || '';
  $('#d-answer').classList.add('hidden'); $('#grades').classList.add('hidden'); $('#btn-reveal').classList.remove('hidden');
}
$('#btn-reveal').onclick = () => {
  if (!cur) return;  // 完了画面
  $('#d-answer').classList.remove('hidden'); $('#grades').classList.remove('hidden'); $('#btn-reveal').classList.add('hidden'); playRef(cur.hanzi); };
$('#btn-speak').onclick = () => cur && playRef(cur.hanzi);
document.querySelectorAll('#grades button').forEach((b) => (b.onclick = async () => {
  if (grading || analyzing || !cur) return;
  if (rec || recStarting || fileBusy) { $('#rec-status').textContent = '録音中は自己評価できません。録音ボタンから指を離してから押してください'; return; }
  const item = cur, pos = qi;
  grading = true;
  document.querySelectorAll('#grades button').forEach((x) => (x.disabled = true));
  try {
    await api('/api/answer', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ item_id: item.id, quality: +b.dataset.q, mode: 'recall' }) });
    if (cur === item && qi === pos) { qi++; showCard(); }
  } catch (e) {
    $('#rec-status').textContent = '自己評価を記録できませんでした: ' + e.message;
  } finally {
    grading = false;
    document.querySelectorAll('#grades button').forEach((x) => (x.disabled = false));
    if (pendingReload) setTimeout(() => reloadOnce(pendingReload.reason, pendingReload.target), 0);  // 送信中に保留した再読み込み
  }
}));

// 次へ（スキップ）: 自己評価を送らずに次のカードへ。/api/answer を呼ばないので SRS は変わらず、
// 未回答の問題は次回 /api/today（再読み込み時など）でまた出題される。
function nextCard() {
  if (!cur || grading) return;
  if (analyzing) { $('#rec-status').textContent = '解析中です。結果が出てから次へ進んでください'; return; }
  qi++; $('#rec-status').textContent = ''; showCard();
}
$('#btn-next').onclick = nextCard;
$('#btn-next-result').onclick = () => { show('drill'); nextCard(); };

// ---------------------------------------------------------------- 録音 → 16kHz mono WAV（ブラウザ内で変換、サーバーに ffmpeg 不要）
let rec = null, recStarting = false;  // recStarting: マイクの許可・起動を待っている間
// 録音は「ボタンを押している間だけ」。hold は押している間だけ非 null（{ pointerId }）
let hold = null, recTick = null;
const MIN_REC_MS = 500;    // これ未満で離したら誤タップとみなして送らない
const MAX_REC_MS = 60000;  // 押しっぱなしの取りこぼし対策: 60 秒で自動停止して解析に送る
const HOLD_LABEL = '🎙 押して話す';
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
// 無音判定のしきい値（ピーク振幅）。実測: 録れていなかった録音は全サンプルが 0（ピーク -∞ dBFS）、
// 正常に録れた iPhone の録音は小声でもピーク -31 dBFS。その約 30dB 下の -60 dBFS（0.001）未満を「録れていない」とする。
const SILENT_PEAK = 0.001;
const SILENT_MSG = '音声が録れていませんでした（マイクの入力が無音でした）。もう一度お試しください';
const REC_SESSION_KEY = 'ct-rec-session';  // 録音時の audioSession.type（無音を検知したら 'auto' に切り替えて端末に記憶）
function peakOf(samples) { let p = 0; for (let i = 0; i < samples.length; i++) { const v = Math.abs(samples[i]); if (v > p) p = v; } return p; }

// マイクを開く。audioSession は getUserMedia・AudioContext の生成より前に録音用へ切り替える
async function openCapture(sessionType) {
  setAudioSession(sessionType);
  const stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: false, noiseSuppression: false, autoGainControl: true } });
  const ctx = new (window.AudioContext || window.webkitAudioContext)();
  if (ctx.state === 'suspended') { try { await ctx.resume(); } catch (e) {} }
  const src = ctx.createMediaStreamSource(stream);
  const proc = ctx.createScriptProcessor(4096, 1, 1);
  return { stream, ctx, src, proc, sessionType };
}
function closeCapture(c) {
  try { c.proc.disconnect(); c.src.disconnect(); } catch (e) {}
  c.stream.getTracks().forEach((t) => t.stop());
  c.ctx.close().catch(() => {});
}
function attachCapture(c) {
  const chunks = [];
  rec = { ...c, chunks, t0: Date.now(), heard: false };
  const mine = rec;
  c.proc.onaudioprocess = (e) => {
    if (rec !== mine) return;
    const d = new Float32Array(e.inputBuffer.getChannelData(0));
    chunks.push(d);
    if (!mine.heard && peakOf(d) > 0) mine.heard = true;  // 本物のマイク入力には必ず微小なノイズが乗る
  };
  c.src.connect(c.proc); c.proc.connect(c.ctx.destination);
  setTimeout(() => checkLiveSilence(mine), 1500);
}
// 録音開始から 1.5 秒たっても入力がすべて 0 なら、マイクが無音になっている。
// audioSession を 'play-and-record' にしていた場合は一度だけ 'auto'（ブラウザ任せ）で開き直し、この端末ではそれを使う。
// 録音の対象: レッスンの練習画面ならその語、それ以外はドリルのカード
function recTarget() { return currentView === 'lesson' ? lessonItem() : cur; }
// 録音まわりの表示先（レッスンの練習画面ならレッスン側）
function recStatus() { return currentView === 'lesson' ? $('#ls-status') : $('#rec-status'); }
async function checkLiveSilence(mine) {
  if (rec !== mine || mine.heard) return;
  if (navigator.audioSession && mine.sessionType !== 'auto' && !mine.retried) {
    recStatus().textContent = 'マイクの音が入らないため設定を切り替えています…';
    closeCapture(mine);
    recStarting = true; rec = null;
    try {
      const c = await openCapture('auto');
      if (recTarget() !== mine.item) {  // 開き直しを待つ間にカードが変わった
        closeCapture(c); setAudioSession('playback');
        setRecUI(false);
        recStatus().textContent = 'カードが変わったため、録音を破棄しました';
        return;
      }
      localStorage.setItem(REC_SESSION_KEY, 'auto');  // 開き直した録音を使うときだけ、この端末の既定にする
      attachCapture(c); rec.retried = true; rec.item = mine.item;
      if (!hold) { discardRec('マイクの設定を切り替えました。もう一度ボタンを押して、押している間に話してください'); return; }
      recStatus().textContent = '録音中…（録り直しています。押したまま最初から読んでください）';
    } catch (e) {
      setRecUI(false);
      recStatus().textContent = 'マイク取得失敗: ' + e.message; setAudioSession('playback');
    } finally { recStarting = false; }
    return;
  }
  recStatus().textContent = '⚠ マイクの音が入っていません（無音）。指を離して、マイクの許可や他のアプリの使用状況を確認してください';
}
async function startRec() {
  stopPlayback();  // 再生中の音を録音に混ぜない
  if ('speechSynthesis' in window) speechSynthesis.cancel();
  if (!navigator.mediaDevices?.getUserMedia) { recStatus().textContent = 'この接続ではマイクが使えません（HTTPS で開くか、音声ファイルを選択）'; return; }
  const item = recTarget();
  if (!item) { recStatus().textContent = '先にドリルの文を表示してください'; return; }
  if (grading || fileBusy) { recStatus().textContent = '処理中です。終わってから録音してください'; return; }
  if (!item.lesson) warmLLM();  // レッスンは指導文（LLM）を使わない
  // recStarting〜rec の間は再生系の処理が audioSession を 'playback' に変えない（setPlaybackSession のガード）
  recStarting = true;
  let c;
  try { c = await openCapture(localStorage.getItem(REC_SESSION_KEY) || 'play-and-record'); }
  catch (e) { recStarting = false; setAudioSession('playback'); throw e; }
  if (recTarget() !== item) { closeCapture(c); recStarting = false; setAudioSession('playback'); recStatus().textContent = 'カードが変わったため、録音を開始しませんでした'; return; }
  attachCapture(c);
  rec.item = item;  // 録音した文。停止時のカードでなく、これで採点する
  recStarting = false;
  if (!hold) { finishHold(); return; }  // マイクの起動を待つ間に指を離していた
  setRecUI(true); recStatus().textContent = '録音中…（指を離すと解析します）';
}
// 録音を送らずに捨てる（録音中にカードが変わったとき）
function discardRec(msg) {
  const cap = rec; rec = null;
  closeCapture(cap);
  setAudioSession('playback');
  setRecUI(false);
  recStatus().textContent = msg;
}
async function stopRec() {
  const { chunks, ctx, item } = rec; const cap = rec; rec = null;
  const sr = ctx.sampleRate;
  closeCapture(cap);
  setAudioSession('playback');
  const len = chunks.reduce((a, c) => a + c.length, 0), all = new Float32Array(len);
  let o = 0; for (const c of chunks) { all.set(c, o); o += c.length; }
  setRecUI(false);
  await sendAudio(resample(all, sr), item);
}
const BUSY_MSG = '解析中です。結果が出てから録音してください';
// ---- 押している間だけ録音（左下の固定ボタン）
function setRecUI(on) {
  const b = $('#btn-rec');
  b.classList.toggle('on', on || !!hold);
  if (on || hold) {
    if (!recTick) recTick = setInterval(tickRec, 100);
    tickRec();
  } else {
    clearInterval(recTick); recTick = null;
    b.textContent = HOLD_LABEL;
  }
}
function tickRec() {
  const b = $('#btn-rec');
  if (!rec) { b.textContent = hold ? '🎙 準備中…' : HOLD_LABEL; return; }
  const ms = Date.now() - rec.t0;
  b.textContent = `● 録音中 ${(ms / 1000).toFixed(1)}s`;
  if (ms >= MAX_REC_MS) {  // 押しっぱなしの取りこぼし対策
    hold = null;
    recStatus().textContent = `${MAX_REC_MS / 1000} 秒の上限に達したため録音を止めました`;
    stopRec();
  }
}
// 録音を終える: 短すぎれば捨て、そうでなければ解析に送る
function finishHold() {
  if (!rec) { if (!recStarting) setRecUI(false); return; }  // 起動中なら、起動完了時に startRec 側で呼び直す
  if (Date.now() - rec.t0 < MIN_REC_MS) discardRec('短すぎます。ボタンを押している間、話してください（0.5 秒以上）');
  else stopRec();
}
function recPress(e) {
  e.preventDefault();
  if (hold) return;
  if (e.button != null && e.button !== 0) return;  // マウスの右クリック等は無視
  if (recStarting || rec) return;  // 起動中・録音中（直前の録音の後始末中）に重ねて始めない
  if (analyzing) { recStatus().textContent = BUSY_MSG; return; }
  // タッチは押した要素に暗黙にキャプチャされ、指が外へ出ても pointerleave が来ないので解除する
  try { e.currentTarget.releasePointerCapture(e.pointerId); } catch (err) {}
  hold = { pointerId: e.pointerId };
  setRecUI(true);
  startRec().then(() => { if (!rec && !recStarting) { hold = null; setRecUI(false); } })  // 開始できなかった（カード未表示・処理中など）
    .catch((err) => { hold = null; setRecUI(false); recStatus().textContent = 'マイク取得失敗: ' + err.message; });
}
// 指を離した・外へずらした・キャンセルされた・画面が背面へ回った → すべて「離した」として止める
function recRelease(e) {
  if (!hold) return;
  if (e && e.pointerId != null && hold.pointerId != null && e.pointerId !== hold.pointerId) return;
  hold = null;
  finishHold();
}
{
  const b = $('#btn-rec');
  b.addEventListener('pointerdown', recPress);
  for (const t of ['pointerup', 'pointercancel', 'pointerleave']) b.addEventListener(t, recRelease);
  window.addEventListener('pointerup', recRelease);  // 取りこぼし対策（ボタン外で離した場合）
  window.addEventListener('pointercancel', recRelease);
  window.addEventListener('blur', () => recRelease());
  window.addEventListener('pagehide', () => recRelease());
  document.addEventListener('visibilitychange', () => { if (document.hidden) recRelease(); });
  b.addEventListener('contextmenu', (e) => e.preventDefault());  // 長押しメニューを出さない
  b.addEventListener('touchstart', (e) => e.preventDefault(), { passive: false });  // 長押しの拡大鏡・選択・スクロールを抑止
  b.addEventListener('click', (e) => e.preventDefault());
}
$('#btn-retry').onclick = () => {
  show('drill');
  if (!busy()) $('#rec-status').textContent = '左下の 🎙 ボタンを押している間、話してください（離すと解析します）';
};
$('#btn-back').onclick = () => show('drill');
$('#file-audio').onchange = async (ev) => {
  const f = ev.target.files[0]; if (!f) return;
  const item = cur;
  ev.target.value = '';  // 同じファイルを選び直せるように
  if (analyzing) { $('#rec-status').textContent = BUSY_MSG; return; }
  if (rec || recStarting || grading || fileBusy) { $('#rec-status').textContent = '処理中です。録音・自己評価・読み込みが終わってからファイルを選んでください'; return; }
  if (!item) { $('#rec-status').textContent = '先にドリルの文を表示してください'; return; }
  let ch, sr;
  const ctx = new (window.AudioContext || window.webkitAudioContext)();
  fileBusy = true;
  try {
    const ab = await ctx.decodeAudioData(await f.arrayBuffer());
    ch = ab.getChannelData(0); sr = ab.sampleRate;
  } catch (e) {
    $('#rec-status').textContent = '音声ファイルを読めませんでした: ' + (e?.message || e); return;
  } finally { ctx.close().catch(() => {}); fileBusy = false; }
  if (cur !== item) { $('#rec-status').textContent = 'カードが変わったため、ファイルの音声は送信しませんでした'; return; }
  await sendAudio(resample(ch, sr), item);
};

// 再生用の音声だけを整える（採点に送る音声は加工しない）。
// - 前後の無音を削る: 録音の前後には操作の間の無音が入り、前後の無音がほぼ無いお手本と交互に聞くと間延びする。
//   10ms ごとのエネルギーを 50ms で平滑化し、閾値を 100ms 以上続けて超えた最初と最後の区間を発話とみなす
//   （平滑化で広がった単発のクリック音や雑音のゆらぎを発話と誤判定しないため。音節は 100ms より長い）。
//   閾値は「雑音の床 +12dB」と「雑音と最大の中間」の低い方（静かな部屋でも騒がしい部屋でも発話の尾を残すため）。
//   雑音の床と最大の差が 15dB 未満なら発話なしとみなす。
//   子音の立ち上がりを切らないよう先頭に 0.15 秒、弱く減衰する語尾を切らないよう末尾に 0.25 秒の余白を付ける。
//   採点側の入力は変えない（採点結果への影響を避けるため）。
// - 音量をそろえる: マイクの録音レベルはお手本より大幅に小さいことがある。ピーク -3dBFS まで、増幅は最大 40dB（100 倍）。
function trimSilence(samples, sr = 16000, padHead = 0.15, padTail = 0.25) {
  const f = Math.round(sr / 100), n = Math.floor(samples.length / f), W = 5, MIN_RUN = 10;
  if (n < 2 * W) return null;
  const e = new Float64Array(n);
  for (let i = 0; i < n; i++) { let s = 0; for (let k = i * f; k < (i + 1) * f; k++) s += samples[k] * samples[k]; e[i] = s / f; }
  const db = new Float64Array(n);
  for (let i = 0; i < n; i++) {
    let s = 0, c = 0;
    for (let k = Math.max(0, i - (W >> 1)); k <= Math.min(n - 1, i + (W >> 1)); k++) { s += e[k]; c++; }
    db[i] = 10 * Math.log10(s / c + 1e-12);
  }
  const sorted = Float64Array.from(db).sort(), noise = sorted[Math.floor(n * 0.1)], top = sorted[n - 1];
  if (top - noise < 15) return null;  // 雑音の床と最大の差が小さい録音は、雑音の揺れを発話と取り違えないよう未検出とする
  const th = Math.min(noise + 12, (noise + top) / 2);
  let a = -1, b = -1, run = 0;
  for (let i = 0; i < n; i++) {
    run = db[i] > th ? run + 1 : 0;
    if (run >= MIN_RUN) { if (a < 0) a = i - run + 1; b = i; }
  }
  if (a < 0) return null;  // 発話が見つからない
  return samples.subarray(Math.max(0, (a - Math.round(padHead * 100)) * f),
                          Math.min(samples.length, (b + 1 + Math.round(padTail * 100)) * f));
}
function normalizeForPlayback(samples) {
  const voiced = trimSilence(samples);
  if (!voiced) return samples;  // 発話が見つからなければ削りも増幅もしない（雑音だけを大音量にしない）
  samples = voiced;
  let peak = 0; for (const v of samples) peak = Math.max(peak, Math.abs(v));
  if (!peak) return samples;
  const gain = Math.min(0.7 / peak, 100);
  return samples.map((v) => v * gain);
}

async function sendAudio(samples, item = cur) {  // samples: 16kHz mono Float32Array、item: 読んだ文（ドリルのカードかレッスンの語）
  if (item && item.lesson) return sendLessonAudio(samples, item);
  if (analyzing) { $('#rec-status').textContent = BUSY_MSG; return; }
  if (!item) { $('#rec-status').textContent = '先にドリルの文を表示してください'; return; }
  // 安全弁: 無音（マイク入力が入っていない）なら採点に回さない（でたらめなスコアと指導文を出さない）
  if (samples.length < 1600 || peakOf(samples) < SILENT_PEAK) { $('#rec-status').textContent = '⚠ ' + SILENT_MSG; return; }
  const wav = encodeWav(samples, 16000);
  const anaMsg = '解析中…（音素アライメント → ピッチ比較 → 指導文生成）';
  $('#rec-status').textContent = anaMsg;
  const fd = new FormData(); fd.append('audio', wav, 'rec.wav'); fd.append('item_id', item.id);
  analyzing = true;
  const stopWatch = watchLLMLoading($('#rec-status'), anaMsg);
  try {
    const r = await api('/api/pronounce', { method: 'POST', body: fd }).finally(() => { stopWatch(); analyzing = false; });
    $('#rec-status').textContent = `解析完了 ${r.elapsed.total_sec}s`;
    setPlayback(r.result.text, encodeWav(normalizeForPlayback(samples), 16000));
    renderResult(r); show('result');
  } catch (e) { $('#rec-status').textContent = 'エラー: ' + e.message; }
}

// ---------------------------------------------------------------- 結果画面の聞き比べ
// お手本は採点・ピッチ曲線の基準と同じサーバー側 TTS 音声（/api/ref_audio）を鳴らす。
// ドリル画面の speak() は端末内蔵 TTS で声も抑揚も異なるため、聞き比べには使わない。
// 自分の音声は送信した WAV をブラウザ内でそのまま再生する（サーバーから音声を取り直さない）。
// iOS Safari はユーザー操作で再生した audio 要素なら後続の再生も許すので、要素を 1 つだけ使い回す。
const player = new Audio();
// ドリル画面の「お手本」: 採点基準・聞き比べと同じサーバー側お手本音声を <audio> で鳴らす。
// 取得・再生できなければ端末内蔵 TTS（speechSynthesis）にフォールバックする。
const refPlayer = new Audio();
let refGen = 0;
function playRef(text) {
  stopPlayback();
  if ('speechSynthesis' in window) speechSynthesis.cancel();
  if (rec || recStarting) return;  // 再生音を録音に混ぜない
  setPlaybackSession();
  const gen = ++refGen;
  const fallback = () => { if (gen !== refGen) return; refGen++; speak(text); };
  refPlayer.onerror = fallback;
  refPlayer.src = `/api/ref_audio?text=${encodeURIComponent(text)}`;
  refPlayer.play().catch(fallback);  // 停止・差し替えで中断された古い再生は gen が一致しないので無視される
}
let playRefUrl = null, playUserUrl = null, playSeq = [], playGen = 0;
function setPlayback(text, wav) {
  stopPlayback();
  if (playUserUrl) URL.revokeObjectURL(playUserUrl);
  playRefUrl = `/api/ref_audio?text=${encodeURIComponent(text)}`;
  playUserUrl = URL.createObjectURL(wav);
  playStatus('');  // 前の結果での再生エラーを残さない
  document.querySelectorAll('#r-play button').forEach((b) => (b.disabled = false));
}
function stopPlayback() {
  playSeq = []; playGen++; player.pause();
  refGen++; refPlayer.pause();
  document.querySelectorAll('#r-play button').forEach((b) => b.classList.remove('on'));
}
function playStatus(msg) { $('#r-play-status').textContent = msg; }
// 再生を始める。pause() や src の差し替えで保留中の play() は AbortError で後から失敗するので、
// 失敗の処理は始めたときの世代と一致する場合だけ行う（新しく始めた再生を古い失敗で止めない）。
function startPlay(url) {
  const gen = playGen;
  player.src = url;
  player.play().catch((e) => {
    if (gen !== playGen) return;
    stopPlayback(); playStatus('再生できません: ' + e.message);
  });
}
function playUrls(urls, btn) {
  const playing = btn.classList.contains('on');
  stopPlayback(); playStatus('');
  if ('speechSynthesis' in window) speechSynthesis.cancel();
  if (playing || !urls.every(Boolean)) return;  // 再生中のボタンをもう一度押したら停止
  if (rec || recStarting) { playStatus('録音中は再生できません'); return; }  // 再生音を録音に混ぜない
  btn.classList.add('on'); playSeq = urls.slice(1);
  setPlaybackSession();
  startPlay(urls[0]);
}
player.onended = () => {
  if (!playSeq.length) { stopPlayback(); return; }
  const next = playSeq.shift(), gen = playGen;
  setTimeout(() => {  // 間の途中で停止された場合は鳴らさない
    if (gen === playGen && !rec && !recStarting) startPlay(next);
  }, 400);  // 聞き分けやすいよう間を空ける
};
// 着信や画面ロックなどで OS が再生を止めたらボタンの表示を戻す。終端に達したとき（ended が続く）と、
// 停止の直後に次の再生を始めたとき（pause イベントの時点で paused が false に戻っている）は対象外。
player.onpause = () => { if (player.paused && !player.ended) stopPlayback(); };
// 画面ロック・アプリ切替で隠れたら止める（交互再生の間や読み込み待ちは pause イベントが来ないため）。
document.addEventListener('visibilitychange', () => { if (document.hidden) stopPlayback(); });
player.onerror = () => {
  if (!document.querySelector('#r-play button.on')) return;  // 停止済みの古い読み込みの失敗は無視する
  stopPlayback(); playStatus('再生できません（音声を読み込めませんでした）');
};
document.querySelectorAll('#r-play button').forEach((b) => (b.disabled = true));
$('#btn-play-ref').onclick = (e) => playUrls([playRefUrl], e.currentTarget);
$('#btn-play-user').onclick = (e) => playUrls([playUserUrl], e.currentTarget);
$('#btn-play-both').onclick = (e) => playUrls([playRefUrl, playUserUrl], e.currentTarget);

// ---------------------------------------------------------------- 結果表示
function esc(s) { return String(s ?? '').replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c])); }
// 音節ごとのスコアと指摘（発音結果とレッスンで共通）
function sylBoxes(syls) {
  return syls.map((s) => {
    const cls = s.score == null ? '' : s.score >= 75 ? 'good' : s.score >= 50 ? 'mid' : 'bad';
    const iss = (s.issues || []).map((i) => i.type === 'tone'
      ? `<div class="issue">${esc(i.status)}: ${esc(i.expected)}声→${esc(i.detected)}声?</div>`
      : `<div class="issue">${esc(i.status)}: ${esc(i.tok)}→${esc(i.heard)}?</div>`).join('');
    return `<div class="syl ${cls}"><div class="c">${esc(s.char)}</div><div class="p">${esc(s.pinyin)}</div><div class="s">${s.score == null ? '-' : Math.round(s.score)}</div>${s.phone_score != null ? `<div class="sb">音${Math.round(s.phone_score)} 声${s.tone_score == null ? '–' : Math.round(s.tone_score)}</div>` : ''}${iss}</div>`;
  }).join('');
}
function breakdownText(res) {
  return res.overall_phone != null
    ? `内訳: 音素 ${Math.round(res.overall_phone)}${res.overall_tone != null ? ` ・ 声調 ${Math.round(res.overall_tone)}` : ''}（各音節 = 音素 × 声調の係数、声調が外れると最大 30% 減）` : '';
}
function renderResult(r) {
  const res = r.result;
  $('#r-text').textContent = res.text;
  $('#r-overall').textContent = Math.round(res.overall);
  // 総合点の内訳（音素＝声母・韻母、声調）。旧形式の結果には無い
  $('#r-breakdown').textContent = breakdownText(res);
  $('#r-asr').textContent = res.asr_text ? `聞き取り（Whisper）: ${res.asr_text}` : '';
  $('#r-syls').innerHTML = sylBoxes(res.syllables);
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

// ---------------------------------------------------------------- 発音レッスン
// 固定カリキュラム（サーバーの app/lessons.py）。語はドリルの items / SRS とは別で、採点は /api/pronounce に
// lesson_item を渡す（指導文の LLM は使わない）。進捗はサーバーの発音履歴から集計され、一覧に出る。
// この回の得点（まとめ用）はページ内だけに持つ。
let lesson = null;  // { data: /api/lessons/{id}, idx, scores: { 語id: 最新の総合点 } }
// 語の意味の表示形式（レッスンの全画面で共通）: 「日本語: いちご」
function jaLabel(ja) { return `<span class="ja-lbl">日本語:</span> <b>${esc(ja)}</b>`; }
function lessonItem() {
  if (!lesson || lesson.idx >= lesson.data.items.length) return null;
  return lesson.data.items[lesson.idx];
}
function lessonProgressText(p) {
  if (!p.items_done) return '<span class="pill">未実施</span>';
  const cls = p.completed ? 'done' : 'part';
  const label = p.completed ? '実施済み' : `途中 ${p.items_done}/${p.items_total} 語`;
  return `<span class="pill ${cls}">${label}</span> <span class="small">ベスト平均 ${Math.round(p.best_avg)} ・ 最新平均 ${Math.round(p.latest_avg)}</span>`;
}
async function loadLessons() {
  try {
    const ls = await api('/api/lessons');
    $('#ls-list').innerHTML = ls.map((l) => `<div class="card lesson-card">
      <h2>${esc(l.title)}</h2><div class="tgt">${esc(l.target)}</div>
      <div class="small">${esc(l.desc)}</div>
      <div class="st"><div>${lessonProgressText(l.progress)}</div><button class="primary" data-lesson="${esc(l.id)}">${l.item_count} 語を練習 ›</button></div>
    </div>`).join('');
    document.querySelectorAll('#ls-list [data-lesson]').forEach((b) => (b.onclick = () => startLesson(b.dataset.lesson)));
  } catch (e) { $('#ls-list').innerHTML = `<div class="card small">レッスンを読み込めませんでした: ${esc(e.message)}</div>`; }
}
async function startLesson(id) {
  if (busy()) { $('#ls-status').textContent = '処理中です。録音・解析が終わってから開始してください'; return; }
  try { lesson = { data: await api(`/api/lessons/${encodeURIComponent(id)}`), idx: 0, scores: {} }; }
  catch (e) { alert('レッスンを開けませんでした: ' + e.message); return; }
  lesson.data.items.forEach((it) => (it.lesson = lesson.data.id));  // 録音の対象がレッスンの語であることの印
  show('lesson');
  $('#lp-title').textContent = lesson.data.title;
  $('#lp-target').textContent = `対象の音: ${lesson.data.target}（説明）`;
  $('#lp-desc').textContent = lesson.data.desc;
  $('#lp-desc-box').open = true;
  showLessonItem();
}
function showLessonItem() {
  const it = lessonItem();
  if (rec && rec.item.lesson && rec.item !== it) discardRec('次の語に進んだため、録音を破棄しました');
  $('#lp-result').classList.add('hidden');
  $('#ls-status').textContent = '';
  if (!it) { showLessonSummary(); return; }
  document.body.classList.remove('lesson-done');
  $('#lp-item').classList.remove('hidden'); $('#lp-nav').classList.remove('hidden'); $('#lp-summary').classList.add('hidden');
  $('#lp-pos').textContent = `${lesson.idx + 1} / ${lesson.data.items.length}`;
  $('#lp-hanzi').textContent = it.hanzi; $('#lp-pinyin').textContent = it.pinyin;
  $('#lp-ja').textContent = it.ja; $('#lp-focus').textContent = `ポイント: ${it.focus}`;
  $('#lp-next').textContent = lesson.idx + 1 < lesson.data.items.length ? '次へ ›' : 'まとめへ ›';
  $('#ls-status').textContent = '🔊 でお手本を聞き、左下の 🎙 を押している間に読んでください';
}
async function sendLessonAudio(samples, item) {
  const st = $('#ls-status');
  if (analyzing) { st.textContent = BUSY_MSG; return; }
  if (samples.length < 1600 || peakOf(samples) < SILENT_PEAK) { st.textContent = '⚠ ' + SILENT_MSG; return; }  // 安全弁（無音は採点しない）
  const fd = new FormData();
  fd.append('audio', encodeWav(samples, 16000), 'rec.wav'); fd.append('lesson_item', item.id); fd.append('feedback', 'false');
  st.textContent = '解析中…（音素アライメント → 声調）';
  analyzing = true;
  try {
    const r = await api('/api/pronounce', { method: 'POST', body: fd }).finally(() => { analyzing = false; });
    if (lessonItem() !== item) return;  // 解析中に別の語・画面へ移った（履歴には残っている）
    const res = r.result;
    lesson.scores[item.id] = res.overall;
    $('#lp-score').textContent = Math.round(res.overall);
    $('#lp-res-word').innerHTML = `<span class="zh">${esc(item.hanzi)}</span> ${esc(item.pinyin)} ・ ${jaLabel(item.ja)}`;
    $('#lp-breakdown').textContent = breakdownText(res);
    $('#lp-syls').innerHTML = sylBoxes(res.syllables);
    $('#lp-result').classList.remove('hidden');
    st.textContent = `採点しました（${r.elapsed.total_sec}s）。「もう一度」で録り直し、「次へ」で次の語へ`;
  } catch (e) { st.textContent = 'エラー: ' + e.message; }
  finally { if (pendingReload) setTimeout(() => reloadOnce(pendingReload.reason, pendingReload.target), 0); }
}
function showLessonSummary() {
  document.body.classList.add('lesson-done');  // まとめでは録音ボタンを隠す
  $('#lp-item').classList.add('hidden'); $('#lp-nav').classList.add('hidden'); $('#lp-result').classList.add('hidden');
  $('#lp-pos').textContent = '完了';
  const items = lesson.data.items, scored = items.filter((it) => lesson.scores[it.id] != null);
  let html, low = null;
  if (!scored.length) html = '<p>この回は採点した語がありませんでした。</p>';
  else {
    const avg = scored.reduce((a, it) => a + lesson.scores[it.id], 0) / scored.length;
    low = scored.reduce((a, it) => (lesson.scores[it.id] < lesson.scores[a.id] ? it : a));
    html = `<p>平均 <b class="score">${Math.round(avg)}</b>（${scored.length}/${items.length} 語を採点、各語は最後の採点）</p>
      <p>一番低かった語: <b>${esc(low.hanzi)}</b> ${esc(low.pinyin)}（${jaLabel(low.ja)}）… ${Math.round(lesson.scores[low.id])} 点・${esc(low.focus)}</p>`;
  }
  // 振り返り: 練習した全ての語を「漢字・ピンイン・意味」で一覧（採点しなかった語も含める。🔊 でお手本）
  html += `<h2 style="margin-top:12px">振り返り（語と意味）</h2>
    <table class="vocab"><tbody>${items.map((it) => `<tr class="${it === low ? 'low' : ''}">
      <td class="zh">${esc(it.hanzi)}</td><td class="py">${esc(it.pinyin)}</td><td class="ja">${jaLabel(it.ja)}</td>
      <td class="sc">${lesson.scores[it.id] == null ? '<span class="small">未採点</span>' : Math.round(lesson.scores[it.id])}</td>
      <td><button class="say" data-say="${esc(it.hanzi)}" aria-label="お手本">🔊</button></td></tr>`).join('')}</tbody></table>`;
  $('#lp-sum-body').innerHTML = html;
  document.querySelectorAll('#lp-sum-body [data-say]').forEach((b) => (b.onclick = () => playRef(b.dataset.say)));
  $('#lp-summary').classList.remove('hidden');
  $('#ls-status').textContent = '';
}
$('#lp-ref').onclick = () => { const it = lessonItem(); if (it) playRef(it.hanzi); };
$('#lp-again').onclick = () => {
  if (busy()) return;
  $('#lp-result').classList.add('hidden');
  $('#ls-status').textContent = 'もう一度: 左下の 🎙 を押している間に読んでください';
};
$('#lp-next').onclick = () => {
  if (!lesson) return;
  if (analyzing) { $('#ls-status').textContent = '解析中です。結果が出てから次へ進んでください'; return; }
  if (rec || recStarting) return;
  lesson.idx++; showLessonItem();
};
$('#lp-restart').onclick = () => lesson && startLesson(lesson.data.id);
$('#lp-to-list').onclick = () => { show('lessons'); loadLessons(); };

if ('serviceWorker' in navigator && window.isSecureContext) {
  // 新しい Service Worker が有効になったら（すでに旧版が制御していた場合だけ）再読み込みして新しい画面にする
  const hadController = !!navigator.serviceWorker.controller;
  navigator.serviceWorker.addEventListener('controllerchange', () => { if (hadController) reloadOnce('sw', `sw-${Date.now()}`); });
  navigator.serviceWorker.register('sw.js').then((r) => { swReg = r; }).catch(() => {});
}
// 固定表示の「もう一度音読」を下部ナビの真上に置くため、ナビの実際の高さ（セーフエリア込み）を CSS 変数に入れる
function syncNavHeight() { document.documentElement.style.setProperty('--nav-h', `${document.querySelector('nav').offsetHeight}px`); }
syncNavHeight();
window.addEventListener('resize', syncNavHeight);
checkVersion();
loadHome();
