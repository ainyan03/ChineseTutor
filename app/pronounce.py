"""発音評価: wav2vec2 ピンイン CTC による強制アライメント + GOP、Parselmouth による F0 比較。

モデル: snu-nia-12/wav2vec2-large-xlsr-53_nia12_phone-pinyin_chinese
  語彙 = 声母(b p m f ... zh ch sh r z c s w) + 声調付き韻母(a1, ian3, u:4 ...) + y系音節(yi1, yan2 ...)
すべてローカル推論。音声はこの Mac から外に出さない。
"""
from __future__ import annotations

import json
import math
import os
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass

import numpy as np

SR = 16000
INITIALS = ["zh", "ch", "sh", "b", "p", "m", "f", "d", "t", "n", "l", "g", "k", "h",
            "j", "q", "x", "r", "z", "c", "s", "w"]

_lock = threading.Lock()
_model = None
_proc = None
_vocab: dict[str, int] = {}
_inv: dict[int, str] = {}


def load_model(model_id: str):
    """model_id: scripts/convert_ctc_model.py で変換したローカルディレクトリ。"""
    global _model, _proc, _vocab, _inv
    with _lock:
        if _model is not None:
            return
        import torch
        from transformers import Wav2Vec2FeatureExtractor, Wav2Vec2ForCTC
        _proc = Wav2Vec2FeatureExtractor.from_pretrained(model_id)
        _model = Wav2Vec2ForCTC.from_pretrained(model_id).eval()
        _vocab = json.load(open(os.path.join(model_id, "vocab.json")))
        _inv = {v: k for k, v in _vocab.items()}
        torch.set_num_threads(max(1, os.cpu_count() // 2))


# ---------------------------------------------------------------- pinyin → token

def _apply_third_tone_sandhi(cit: list[str]) -> list[str]:
    """フレーズ内で 3声+3声 → 2声+3声（3声の連続は最後以外を2声に。簡易規則）。"""
    out = list(cit)
    for i in range(len(cit) - 1):
        if cit[i].endswith("3") and cit[i + 1].endswith("3"):
            out[i] = cit[i][:-1] + "2"
    return out


def _is_han(c: str) -> bool:
    return "\u4e00" <= c <= "\u9fff"


def text_to_syllables(text: str) -> list[dict]:
    """句読点で区切ったフレーズごとにピンインと変調後の声調を求める。"""
    from pypinyin import Style, pinyin
    phrases, cur = [], ""
    for c in text:
        if _is_han(c):
            cur += c
        elif cur:
            phrases.append(cur)
            cur = ""
    if cur:
        phrases.append(cur)
    out = []
    for ph in phrases:
        cit = [p[0] for p in pinyin(ph, style=Style.TONE3, neutral_tone_with_five=True)]
        cit = [c if c[-1].isdigit() else c + "5" for c in cit]
        spoken = _apply_third_tone_sandhi(cit)
        # 一・不 の変調（簡易）: 不+4声→bu2、一+4声→yi2、一+1/2/3声→yi4（文末・序数は対象外）
        for i, ch in enumerate(ph[:-1]):
            nt = cit[i + 1][-1]
            if ch == "不" and nt == "4":
                spoken[i] = "bu2"
            elif ch == "一" and nt == "4":
                spoken[i] = "yi2"
            elif ch == "一" and nt in "123":
                spoken[i] = "yi4"
        out += [{"char": c, "pinyin": s, "citation": ct, "phrase_final": i == len(ph) - 1}
                for i, (c, s, ct) in enumerate(zip(ph, spoken, cit))]
    return out


def _final_token(final: str, tone: str) -> tuple[str | None, bool]:
    """韻母+声調を語彙トークンに。見つからなければ同韻母の別声調で代用し tone_ok=False。"""
    final = final.replace("v", "u:")
    cand = final + tone
    if cand in _vocab:
        return cand, True
    if final in _vocab:  # 声調なし 'a'
        return final, False
    for t in "12345":
        if final + t in _vocab:
            return final + t, False
    return None, False


def syllable_tokens(syl: str) -> list[dict]:
    tone = syl[-1] if syl[-1].isdigit() else "5"
    base = syl[:-1] if syl[-1].isdigit() else syl
    if base.startswith("y"):
        tok, ok = _final_token(base, tone)
        if tok:
            return [{"tok": tok, "kind": "final", "tone_ok": ok, "tone": tone}]
        base = base[1:] or "i"
    ini = next((i for i in INITIALS if base.startswith(i) and len(base) > len(i)), None)
    toks = []
    fin = base
    if ini:
        toks.append({"tok": ini, "kind": "initial", "tone_ok": False, "tone": None})
        fin = base[len(ini):]
        # ju/qu/xu の u は ü だが、このモデルの語彙は j+u4 のように u で表記する（実測で確認）
    tok, ok = _final_token(fin, tone)
    if tok:
        toks.append({"tok": tok, "kind": "final", "tone_ok": ok, "tone": tone})
    return toks


# ---------------------------------------------------------------- CTC 推論・アライメント

def log_posteriors(wav: np.ndarray) -> np.ndarray:
    import torch
    with _lock:
        x = _proc(wav, sampling_rate=SR, return_tensors="pt").input_values
        with torch.no_grad():
            logits = _model(x).logits[0]
    return torch.log_softmax(logits, -1).numpy()  # (T, V)


def ctc_force_align(lp: np.ndarray, targets: list[int], blank: int) -> list[tuple[int, int]]:
    """CTC Viterbi 強制アライメント。各ターゲットの (開始フレーム, 終了フレーム+1) を返す。"""
    T = lp.shape[0]
    S = 2 * len(targets) + 1
    ext = [blank if s % 2 == 0 else targets[s // 2] for s in range(S)]
    NEG = -1e30
    dp = np.full((T, S), NEG)
    bp = np.zeros((T, S), dtype=np.int32)
    dp[0, 0] = lp[0, ext[0]]
    if S > 1:
        dp[0, 1] = lp[0, ext[1]]
    for t in range(1, T):
        for s in range(S):
            best, arg = dp[t - 1, s], s
            if s >= 1 and dp[t - 1, s - 1] > best:
                best, arg = dp[t - 1, s - 1], s - 1
            if s >= 2 and ext[s] != blank and ext[s] != ext[s - 2] and dp[t - 1, s - 2] > best:
                best, arg = dp[t - 1, s - 2], s - 2
            dp[t, s] = best + lp[t, ext[s]]
            bp[t, s] = arg
    s = S - 1 if S == 1 or dp[T - 1, S - 1] >= dp[T - 1, S - 2] else S - 2
    path = [0] * T
    for t in range(T - 1, -1, -1):
        path[t] = s
        s = bp[t, s]
    spans: list[list[int]] = [[-1, -1] for _ in targets]
    for t, s in enumerate(path):
        if s % 2 == 1:
            k = s // 2
            if spans[k][0] < 0:
                spans[k][0] = t
            spans[k][1] = t + 1
    # 未割当(フレーム不足)は前後から補間
    for k, sp in enumerate(spans):
        if sp[0] < 0:
            # 区間は常に 1 フレーム以上にする（[T, T] の空区間は平均が NaN になり、採点結果が壊れる）
            a = min(spans[k - 1][1] if k > 0 and spans[k - 1][1] > 0 else 0, T - 1)
            spans[k] = [a, a + 1]
    return [tuple(s) for s in spans]


def _sigmoid(x: float) -> float:
    return 1 / (1 + math.exp(-x))


# ---------------------------------------------------------------- F0

def pitch_track(wav: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    import parselmouth
    snd = parselmouth.Sound(wav.astype(np.float64), sampling_frequency=SR)
    p = snd.to_pitch(time_step=0.01, pitch_floor=60, pitch_ceiling=500)
    f0 = p.selected_array["frequency"]
    return p.xs(), f0


def _semitones(f0: np.ndarray) -> np.ndarray:
    v = f0[f0 > 0]
    ref = np.median(v) if len(v) else 100.0
    st = np.full_like(f0, np.nan, dtype=float)
    st[f0 > 0] = 12 * np.log2(f0[f0 > 0] / ref)
    return st


def _syllable_contour(times, st, t0, t1, n=10):
    m = (times >= t0) & (times < t1) & ~np.isnan(st)
    voiced_ratio = float(m.sum()) / max(1, ((times >= t0) & (times < t1)).sum())
    if m.sum() < 3:
        return [None] * n, voiced_ratio
    xs = np.linspace(t0, t1, n)
    ys = np.interp(xs, times[m], st[m])
    return [round(float(y), 2) for y in ys], voiced_ratio


# ---------------------------------------------------------------- 参照音声 (macOS say)

def synth_reference(text: str, voice: str, out_dir: str) -> str | None:
    """macOS 内蔵の中国語 TTS でお手本音声を作る（ローカル、ネット不要）。"""
    os.makedirs(out_dir, exist_ok=True)
    import hashlib
    # キャッシュ名に合成方式の版を含める（文を引数で渡していた旧版の合成物を使わない）
    h = hashlib.sha1(("stdin1:" + voice + text).encode()).hexdigest()[:16]
    wav_path = os.path.join(out_dir, f"ref_{h}.wav")
    if os.path.exists(wav_path):
        return wav_path
    with tempfile.TemporaryDirectory() as td:
        aiff = os.path.join(td, "r.aiff")
        try:
            # 文は標準入力で渡す（引数に置くと "-f<path>" 等が say のオプションとして解釈され、任意のファイルを読み上げてしまう）
            # "[[slnc 3000]]" 等の埋め込みコマンドは標準入力でも解釈されるので、角括弧を取り除く
            spoken = text.replace("[", " ").replace("]", " ")
            subprocess.run(["say", "-v", voice, "-o", aiff, "-f", "-"], input=spoken.encode("utf-8"),
                           check=True, timeout=30)
            # 一時ファイルに書き上げてから置き換える（並行して同じ文を合成しても、書き途中のファイルを渡さない）
            tmp = f"{wav_path}.{os.getpid()}.{threading.get_ident()}.tmp"
            try:
                subprocess.run(["afconvert", "-f", "WAVE", "-d", "LEI16@16000", "-c", "1", aiff, tmp],
                               check=True, timeout=30)
                os.replace(tmp, wav_path)
            finally:
                if os.path.exists(tmp):
                    os.unlink(tmp)
        except Exception:
            return None
    return wav_path


def read_wav(path: str) -> np.ndarray:
    import soundfile as sf
    # float64 で読み・平均・正規化する（入力検査と同じ型。float32 では大きな値が桁あふれする）
    x, sr = sf.read(path, dtype="float64", always_2d=True)
    x = x.mean(axis=1)
    if sr != SR:
        n = int(len(x) * SR / sr)
        x = np.interp(np.linspace(0, len(x) - 1, n), np.arange(len(x)), x).astype(np.float32)
    # 先頭末尾の無音を軽くトリム & 正規化
    peak = np.max(np.abs(x)) or 1.0
    return (x / peak * 0.9).astype(np.float32)


# ---------------------------------------------------------------- メイン

def _syl_bounds(phones: list[dict], si: int, n: int, dur: float):
    """CTC はスパイク状に発火するため、音節区間 = 自分の最初のスパイク〜次音節の最初のスパイク。"""
    mine = [p for p in phones if p["syl"] == si]
    if not mine:
        return None, None
    a = mine[0]["start"]
    nxt = [p for p in phones if p["syl"] > si]
    b = nxt[0]["start"] if nxt else min(dur, mine[-1]["end"] + 0.35)
    return round(a, 3), round(max(b, a + 0.05), 3)


# ---------------------------------------------------------------- 声調スコア（総合点への組み入れ）
# 音節の点 = 音素(声母・韻母)の点 × (1 - TONE_WEIGHT + TONE_WEIGHT × 声調の点/100)
#   声調が正しければ音素の点のまま、外れるほど最大 TONE_WEIGHT(30%) まで割り引く。
#   重みと方式は正解の分かっている録音（お手本 TTS・声調だけを変えた TTS・iPhone 実録音）で較正した。
TONE_WEIGHT = 0.3
TONE_23_CREDIT = 0.5  # 2声⇄3声の取り違えは半分だけ正しい扱い（モデルが混同しやすい。お手本 TTS でも起きる）


def tone_score(syl: dict, tone: dict | None) -> float | None:
    """声調の点（0〜100）。同じ韻母の 1〜5 声の事後確率を正規化した「期待声調らしさ」。
    None = 声調を採点しない（軽声＝第5声、声調付きの語彙が無い音節）。その音節は音素の点だけで総合点に入る。"""
    if not tone or tone.get("expected") == "5":
        return None
    cand = tone.get("candidates") or {}
    if not cand:
        return None
    v = np.array(list(cand.values()), dtype=float)
    pr = np.exp(v - v.max())
    pr = dict(zip(cand.keys(), pr / pr.sum()))
    exp_t, cit = tone["expected"], syl["citation"][-1]
    ok = pr.get(exp_t, 0.0)
    if cit != exp_t:  # 変調前の本来声調で読んだ場合は許容（指摘の判定と同じ扱い）
        ok += pr.get(cit, 0.0)
    if exp_t in "23":
        other = "3" if exp_t == "2" else "2"
        if other != cit:
            # 句の途中の 3 声（半 3 声）はモデルが 2 声と判定しやすい（お手本 TTS で確率 0.97）ので全額、その他は半分
            credit = 1.0 if (exp_t == "3" and not syl.get("phrase_final", True)) else TONE_23_CREDIT
            ok += credit * pr.get(other, 0.0)
    return round(100 * min(1.0, ok), 1)


@dataclass
class Thresholds:
    phone_low: float = 50.0      # これ未満を「要練習」候補
    confident_margin: float = 1.0  # 対数事後確率差。これ未満の指摘は「要確認」
    min_frames: int = 1
    tone_margin: float = 2.0       # 声調の『指摘』に必要な対数事後確率差
    unreliable_overall: float = 35.0  # 総合がこれ未満ならアライメント自体が不確実


def _align_audio(wav: np.ndarray, syls: list[dict], tm: dict | None = None, prefix: str = "user_"):
    t0 = time.perf_counter()
    lp = log_posteriors(wav)
    t1 = time.perf_counter()
    blank = _vocab.get("<pad>", 0)
    flat = []
    for si, s in enumerate(syls):
        for tk in syllable_tokens(s["pinyin"]):
            tk["syl"] = si
            flat.append(tk)
    ids = [_vocab[t["tok"]] for t in flat]
    spans = ctc_force_align(lp, ids, blank) if ids else []
    if tm is not None:
        tm[prefix + "wav2vec2"] = round(t1 - t0, 3)
        tm[prefix + "force_align"] = round(time.perf_counter() - t1, 3)
    frame_dur = len(wav) / SR / lp.shape[0]
    return lp, flat, spans, frame_dur, blank


def _greedy(lp, blank):
    ids = lp.argmax(-1)
    out, prev = [], None
    for i in ids:
        if i != prev and i != blank:
            out.append(_inv.get(int(i), "?"))
        prev = i
    return " ".join(t for t in out if not t.startswith("<"))


_ref_cache: dict[tuple[str, str], list | None] = {}
_ref_lock = threading.Lock()


def reference_contours(text: str, ref_voice: str, ref_dir: str, syls: list[dict] | None = None):
    """お手本音声（macOS TTS、決定的）の音節ピッチ曲線。お題文ごとに一度だけ計算してメモリにキャッシュする。
    計算内容は従来と同一（同じ wav2vec2 アライメント + Parselmouth）。"""
    key = (ref_voice, text)
    if key in _ref_cache:
        return _ref_cache[key]
    with _ref_lock:
        if key in _ref_cache:
            return _ref_cache[key]
        syls = syls or text_to_syllables(text)
        ref_path = synth_reference(text, ref_voice, ref_dir)
        ref_c = None
        if ref_path and syls:
            rw = read_wav(ref_path)
            _, rflat, rspans, rfdur, _ = _align_audio(rw, syls)
            rt, rf0 = pitch_track(rw)
            rst = _semitones(rf0)
            rph = [{"syl": t["syl"], "start": sp[0] * rfdur, "end": sp[1] * rfdur} for t, sp in zip(rflat, rspans)]
            ref_c = []
            for si in range(len(syls)):
                a, b = _syl_bounds(rph, si, len(syls), len(rw) / SR)
                ref_c.append(_syllable_contour(rt, rst, a, b)[0] if a is not None else [None] * 10)
        if ref_path:  # TTS 失敗時はキャッシュしない（次回再試行）
            _ref_cache[key] = ref_c
        return ref_c


def warm_references(texts: list[str], ref_voice: str, ref_dir: str):
    """起動時にお題全文のお手本データを裏で事前計算（失敗しても無視）。"""
    for t in texts:
        try:
            reference_contours(t, ref_voice, ref_dir)
        except Exception:
            pass


def evaluate(wav_path: str, text: str, ref_voice: str = "Tingting", ref_dir: str = "data/ref",
             th: Thresholds = Thresholds(), timings: dict | None = None) -> dict:
    tm = timings if timings is not None else {}
    _t = [time.perf_counter()]

    def lap(name):
        now = time.perf_counter()
        tm[name] = round(now - _t[0], 3)
        _t[0] = now
    wav = read_wav(wav_path)
    lap("read_wav")
    syls = text_to_syllables(text)
    lap("text_to_syllables")
    if not syls:
        return {"error": "漢字を含む目標文が必要です"}
    lp, flat, spans, fdur, blank = _align_audio(wav, syls, tm)
    lap("user_align_total")
    T = lp.shape[0]
    # CTC は「音素数 + 同じ音素が隣り合う数」以上のフレームが無いと全音素を並べられない。
    # 足りない録音は位置合わせが成り立たず、点数が意味を持たないので採点しない
    ids = [_vocab[t["tok"]] for t in flat]
    need = len(ids) + sum(1 for i in range(1, len(ids)) if ids[i] == ids[i - 1])
    if T < need:
        return {"error": "録音が短すぎます。文全体を読んでください"}
    special = {_vocab[k] for k in ("<pad>", "<s>", "</s>", "<unk>") if k in _vocab}

    phones = []
    for tk, (a, b) in zip(flat, spans):
        tid = _vocab[tk["tok"]]
        seg = lp[a:b]
        nfr = b - a
        tgt = float(seg[:, tid].mean())
        # 競合: 区間内の平均対数事後確率が最大の非特殊トークン
        mean_all = seg.mean(0).copy()
        for sid in special:
            mean_all[sid] = -1e9
        mean_all[tid] = -1e9
        if tk["kind"] == "final" and tk["tok"][-1].isdigit():
            # 声調違いは声調スコアで別評価するので、音素(分節音)スコアの競合からは除外
            for t in "12345":
                if tk["tok"][:-1] + t in _vocab:
                    mean_all[_vocab[tk["tok"][:-1] + t]] = -1e9
        alt_id = int(mean_all.argmax())
        alt = float(mean_all[alt_id])
        gop = tgt - alt  # >0 なら目標音が優勢
        score = round(100 * _sigmoid(1.2 * gop + 1.0), 1)
        item = {"tok": tk["tok"], "kind": tk["kind"], "syl": tk["syl"],
                "start": round(a * fdur, 3), "end": round(b * fdur, 3),
                "frames": nfr, "gop": round(gop, 2), "score": score,
                "heard_alt": _inv[alt_id]}
        # 声調: 同じ韻母の各声調の事後確率を比較
        if tk["kind"] == "final" and tk["tok"][-1].isdigit():
            fin = tk["tok"][:-1]
            tone_lp = {}
            for t in "12345":
                k = fin + t
                if k in _vocab:
                    tone_lp[t] = float(np.logaddexp.reduce(seg[:, _vocab[k]]) - math.log(max(1, nfr)))
            if tone_lp:
                best = max(tone_lp, key=tone_lp.get)
                exp_t = tk["tok"][-1]
                srt = sorted(tone_lp.values(), reverse=True)
                margin = srt[0] - srt[1] if len(srt) > 1 else 9.9
                item["tone"] = {"expected": exp_t, "detected": best, "margin": round(margin, 2),
                                "candidates": {k: round(v, 2) for k, v in tone_lp.items()}}
        conf = "high"
        if nfr < th.min_frames or abs(gop) < th.confident_margin:
            conf = "low"
        item["confidence"] = conf
        phones.append(item)

    # 音節単位に集約
    syl_out = []
    for si, s in enumerate(syls):
        ps = [p for p in phones if p["syl"] == si]
        if not ps:
            syl_out.append({**s, "score": None, "status": "要確認", "note": "語彙に対応する音素がありません"})
            continue
        sc = round(float(np.mean([p["score"] for p in ps])), 1)
        s_start, s_end = _syl_bounds(phones, si, len(syls), len(wav) / SR)
        issues = []
        for p in ps:
            if p["score"] < th.phone_low:
                issues.append({"type": "phone", "tok": p["tok"], "heard": p["heard_alt"],
                               "status": "要確認" if p["confidence"] == "low" else "指摘"})
            tn = p.get("tone")
            if tn and tn["detected"] != tn["expected"]:
                cit = s["citation"][-1]
                if tn["detected"] == cit:
                    continue  # 変調前の本来声調で読んだ場合は許容
                pair = {tn["detected"], tn["expected"]}
                weak = tn["margin"] < th.tone_margin or (pair == {"2", "3"} and tn["margin"] < 3.0) \
                    or "5" in pair
                issues.append({"type": "tone", "expected": tn["expected"], "detected": tn["detected"],
                               "margin": tn["margin"], "status": "要確認" if weak else "指摘"})
        fin_tone = next((p["tone"] for p in reversed(ps) if p.get("tone")), None)
        ts = tone_score(s, fin_tone)
        total = sc if ts is None else round(sc * (1 - TONE_WEIGHT + TONE_WEIGHT * ts / 100), 1)
        # score = 総合点に使う音節の点（音素×声調）。内訳は phone_score / tone_score
        syl_out.append({**s, "start": s_start, "end": s_end, "score": total, "phone_score": sc, "tone_score": ts,
                        "issues": issues})

    lap("gop_tone_scoring")
    # ---- ピッチ（本人 vs お手本）
    times, f0 = pitch_track(wav)
    st = _semitones(f0)
    user_c = []
    for s in syl_out:
        if s.get("start") is None:
            user_c.append(([None] * 10, 0.0))
            continue
        user_c.append(_syllable_contour(times, st, s["start"], s["end"]))
    lap("user_pitch")
    ref_c = reference_contours(text, ref_voice, ref_dir, syls)
    lap("ref_total")
    pitch_cmp = []
    for si, s in enumerate(syl_out):
        uc, vr = user_c[si]
        entry = {"syl": si, "user": uc, "ref": ref_c[si] if ref_c else None, "voiced_ratio": round(float(vr), 2)}
        if ref_c and None not in uc and None not in ref_c[si]:
            u, r = np.array(uc), np.array(ref_c[si])
            du, dr = u[-1] - u[0], r[-1] - r[0]
            corr = float(np.corrcoef(u, r)[0, 1]) if np.std(u) > 0.2 and np.std(r) > 0.2 else None
            entry.update({"user_slope_st": round(float(du), 2), "ref_slope_st": round(float(dr), 2),
                          "shape_corr": None if corr is None else round(corr, 2),
                          "mean_offset_st": round(float(u.mean() - r.mean()), 2)})
            entry["confidence"] = "low" if vr < 0.5 else "high"
        else:
            entry["confidence"] = "low"
        pitch_cmp.append(entry)

    lap("pitch_compare")
    overall = round(float(np.mean([s["score"] for s in syl_out if s.get("score") is not None] or [0])), 1)
    overall_phone = round(float(np.mean([s["phone_score"] for s in syl_out if s.get("phone_score") is not None] or [0])), 1)
    tone_vals = [s["tone_score"] for s in syl_out if s.get("tone_score") is not None]
    overall_tone = round(float(np.mean(tone_vals)), 1) if tone_vals else None
    reliability = []
    if overall_phone < th.unreliable_overall:  # 位置合わせの信頼性は従来どおり音素の点で判定する
        reliability.append("総合スコアが低く、目標文と違う音声・雑音・無音の可能性があるため音素の位置合わせ自体が不確実。個別の音素指摘はすべて『要確認』扱い。")
        for s in syl_out:
            for i in s.get("issues", []):
                i["status"] = "要確認"
    if len(wav) / SR < 0.4 * len(syls) * 0.15 or np.sqrt(np.mean(wav ** 2)) < 0.01:
        reliability.append("音声が短すぎる/小さすぎる可能性。")
    return {
        "text": text,
        "duration": round(len(wav) / SR, 2),
        "overall": overall,
        "overall_phone": overall_phone,
        "overall_tone": overall_tone,
        "scoring": {"method": "syllable = phone × (1 - w + w × tone/100), overall = mean(syllables)",
                    "tone_weight": TONE_WEIGHT, "tone_23_credit": TONE_23_CREDIT},
        "syllables": syl_out,
        "phones": phones,
        "pitch": pitch_cmp,
        "ref_available": ref_c is not None,
        "reliability_notes": reliability,
        "free_decode": _greedy(lp, blank),
        "frames": T,
        "notes": [
            "スコアは CTC 事後確率に基づく GOP 近似。話者・録音環境で変動するため絶対値より相対比較向き。",
            "第3声の連続は簡易変調規則で 2声+3声 として評価。",
            "確信度の低い指摘は『要確認』。",
            "総合点 = 各音節の『音素の点 × 声調の係数』の平均。声調が外れると音節の点が最大 30% 下がる。軽声は声調を採点しない。",
        ],
    }
