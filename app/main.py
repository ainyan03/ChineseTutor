"""ChineseTutor API サーバー (FastAPI)。

起動: scripts/start_server.sh（HTTP 8000 + HTTPS 8843、LAN / Tailscale 内のみ）
"""
from __future__ import annotations

import asyncio
import json
import math
import os
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import yaml
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import llm as L
from . import llm_proc
from . import lessons as LS
from . import pronounce as P
from .db import DB
from .seed import SEED

ROOT = Path(__file__).resolve().parent.parent
CFG = yaml.safe_load(open(ROOT / "config.yaml"))
DATA = ROOT / CFG.get("data_dir", "data")
(DATA / "audio").mkdir(parents=True, exist_ok=True)
(DATA / "ref").mkdir(parents=True, exist_ok=True)

db = DB(str(DATA / "tutor.sqlite3"))
DAILY_GOAL = 5  # 1 日のゴール（自己評価したカード枚数）。変更はここだけ（PWA は /api/stats の goal を使う）
llm = L.LLM(CFG["llm"])
llm_mgr = llm_proc.LLMProcess(ROOT, CFG["llm"]["base_url"])
app = FastAPI(title="ChineseTutor")

# 起動 ID: API サーバーが起動するたびに変わる。PWA はこれが変わったら自動で再読み込みする（古い画面のまま動かさない）
BOOT_ID = uuid.uuid4().hex[:12]
BOOT_AT = time.strftime("%Y-%m-%dT%H:%M:%S%z")


def _code_version() -> str | None:
    import subprocess
    try:
        v = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=str(ROOT), capture_output=True,
                           text=True, timeout=5).stdout.strip()
        dirty = subprocess.run(["git", "status", "--porcelain", "--untracked-files=no"], cwd=str(ROOT),
                               capture_output=True, text=True, timeout=5).stdout.strip()
        return (v + ("-dirty" if dirty else "")) or None
    except Exception:
        return None


CODE_VERSION = _code_version()
# 利用時刻の記録から除外する API（開いたままのページが定期的に叩く状態確認。これで LLM が解放されなくならないように）
_POLL_PATHS = {"/api/version", "/api/llm/status"}


@app.middleware("http")
async def _track_usage(request, call_next):
    path = request.url.path
    if path.startswith("/api/") and path not in _POLL_PATHS:
        llm_mgr.touch()
    return await call_next(request)


def pinyin_marks(hanzi: str) -> str:
    from pypinyin import Style, pinyin
    return " ".join(p[0] for p in pinyin(hanzi, style=Style.TONE) if any(c.isalpha() and c.isascii() or c in "āáǎàēéěèīíǐìōóǒòūúǔùǖǘǚǜü" for c in p[0]))


def pinyin_num(hanzi: str) -> str:
    from pypinyin import Style, pinyin
    return " ".join(p[0] for p in pinyin(hanzi, style=Style.TONE3, neutral_tone_with_five=True) if p[0][-1:].isdigit())


@app.on_event("startup")
def startup():
    # シード（深圳出張の実戦セット）
    for theme, scene, hanzi, ja, note in SEED:
        db.add_item(theme, scene, hanzi, pinyin_marks(hanzi), ja, note, source="seed")
    for r in db.q("SELECT id, hanzi FROM items"):
        db.x("UPDATE items SET pinyin=? WHERE id=?", (pinyin_marks(r["hanzi"]), r["id"]))
    bad = LS.verify()  # 発音レッスンの固定データの検算（読みが採点側の期待値と食い違う語があれば警告）
    if bad:
        print("[lessons] WARNING: " + "; ".join(bad), flush=True)
    # 重い発音モデルは裏で先読み（レッスンの語のお手本も）
    texts = [r["hanzi"] for r in db.q("SELECT hanzi FROM items")] + [it["hanzi"] for it in LS.ITEMS.values()]

    def _load_and_warm():
        P.load_model(str(ROOT / CFG["pronounce"]["ctc_model"]))
        # お題ごとのお手本ピッチ曲線を事前計算（TTS は決定的なのでキャッシュしても結果は同一）
        P.warm_references(texts, CFG["pronounce"]["ref_voice"], str(DATA / "ref"))
    loop = asyncio.get_event_loop()
    loop.run_in_executor(None, _load_and_warm)
    loop.create_task(llm_mgr.refresh())
    loop.create_task(llm_mgr.idle_watch())  # 一定時間使われなければ llama-server を止めてメモリを解放
    if CFG["asr"].get("enabled") and texts:
        loop.create_task(_warm_asr(texts[0]))


# ------------------------------------------------------------------ API

@app.get("/api/version")
def version():
    return {"boot_id": BOOT_ID, "boot_at": BOOT_AT, "version": CODE_VERSION}


@app.get("/api/llm/status")
async def llm_status():
    await llm_mgr.refresh()
    return llm_mgr.status()


@app.post("/api/llm/warm")
async def llm_warm():
    """先読み: LLM が停止中なら読み込みを始める（待たずに返る）。ドリル開始・録音開始時に PWA が呼ぶ。"""
    await llm_mgr.warm()
    return llm_mgr.status()


@app.get("/api/health")
async def health():
    return {"llm": await llm.health(), "llm_state": llm_mgr.state, "llm_model_config": CFG["llm"]["model"],
            "ctc_loaded": P._model is not None, "asr": CFG["asr"]}


@app.get("/api/today")
def today():
    return db.today()


@app.get("/api/stats")
def stats():
    return db.stats(DAILY_GOAL)


@app.get("/api/drill/state")
def drill_state(ids: str = "", since: str | None = None):
    try:
        id_list = [int(x) for x in ids.split(",") if x.strip()][:200]
    except ValueError:
        raise HTTPException(400, "ids はカンマ区切りの整数")
    return {"items": db.drill_state(id_list, since)}


@app.get("/api/items")
def items(theme: str | None = None):
    if theme:
        return db.q("SELECT * FROM items WHERE theme=? ORDER BY scene, id", (theme,))
    return db.q("SELECT * FROM items ORDER BY theme, scene, id")


class GenReq(BaseModel):
    theme: str = "深圳出張"
    scenes: list[str] = []
    count: int = 5


@app.post("/api/generate")
async def generate(req: GenReq):
    t0 = time.time()
    try:
        async with llm_mgr.session():  # LLM が停止中なら読み込み完了まで待つ。処理中はアンロードさせない
            return await _generate(req, t0)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(503, f"LLM を起動できません: {e}")


async def _generate(req: GenReq, t0: float):
    existing = [r["hanzi"] for r in db.q("SELECT hanzi FROM items WHERE theme=?", (req.theme,))]
    try:
        g = await llm.chat_json(L.GEN_SYSTEM, L.gen_prompt(req.theme, req.scenes, min(req.count, 10), existing),
                                L.gen_schema(req.scenes), effort=CFG["llm"].get("reasoning_effort_generate", "off"))
    except Exception as e:
        raise HTTPException(503, f"LLM 生成に失敗: {e}")
    cand = []
    for it in g.get("items", []):
        hz = it["hanzi"].strip()
        if not hz or hz in existing:
            continue
        cand.append({**it, "hanzi": hz, "pinyin": pinyin_marks(hz), "pinyin_num": pinyin_num(hz)})
    # 別プロンプトで検算（温度 0）
    try:
        v = await llm.chat_json(L.VERIFY_SYSTEM, L.verify_prompt(cand), L.VERIFY_SCHEMA,
                                effort=CFG["llm"].get("reasoning_effort_generate", "off"), temperature=0.0)
        vres = {r["index"]: r for r in v.get("results", [])}
    except Exception as e:
        vres, v = {}, {"error": str(e)}
    saved, rejected = [], []
    for i, it in enumerate(cand):
        r = vres.get(i)
        if r is None:
            rejected.append({**it, "reason": "検算結果なし"})
            continue
        hz, ja = it["hanzi"], it["ja"]
        fixed = False
        if not r["natural"] and r["fixed_hanzi"].strip():
            hz, fixed = r["fixed_hanzi"].strip(), True
        elif not r["natural"]:
            rejected.append({**it, "reason": r["comment"]})
            continue
        if not r["translation_ok"] and r["fixed_ja"].strip():
            ja, fixed = r["fixed_ja"].strip(), True
        elif not r["translation_ok"]:  # 訳が合わないと判定され、修正案も無い文は保存しない
            rejected.append({**it, "reason": r["comment"] or "訳が一致しない"})
            continue
        # ピンインは pypinyin で決定的に付与。LLM が pinyin_ok=False と言った場合は note に残す
        verify = {**r, "fixed": fixed}
        note = it.get("note", "")
        if fixed:
            note = (note + " ／検算で修正あり").strip(" ／")
        iid = db.add_item(req.theme, it.get("scene") or "", hz, pinyin_marks(hz), ja, note,
                          source=f"llm:{llm.model}", verify=verify)
        if iid:
            saved.append(db.item(iid))
    return {"saved": saved, "rejected": rejected, "elapsed_sec": round(time.time() - t0, 1),
            "model": llm.model, "usage": {"generate": g.get("_usage"), "verify": v.get("_usage")},
            "timings": {"generate": g.get("_timings"), "verify": v.get("_timings")}}


class AnsReq(BaseModel):
    item_id: int
    quality: int  # 0-5（UI: もう一度=1 / 難しい=3 / OK=4 / 簡単=5）
    mode: str = "recall"
    user_answer: str | None = None


@app.post("/api/answer")
def answer(req: AnsReq):
    try:
        return db.answer(req.item_id, req.quality, req.mode, req.user_answer)
    except KeyError:
        raise HTTPException(404, "item not found")


# Whisper(MLX) の推論は専用のワーカー 1 本で直列に走らせる。asyncio.Lock だと、待っている側のタスクが
# cancel されたとき推論中のスレッドを残したまま外れて推論が並行し得た。専用の executor なら共有のスレッドを
# 塞がず、まだ始まっていない推論は cancel で取り消される
_asr_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="asr")


def _asr(path: str) -> str | None:
    if not CFG["asr"].get("enabled"):
        return None
    import mlx_whisper
    audio = P.read_wav(path)  # ffmpeg を使わず numpy で渡す
    r = mlx_whisper.transcribe(audio, path_or_hf_repo=CFG["asr"]["model"], language="zh",
                               initial_prompt="以下是普通话的句子。")
    return r.get("text", "").strip()


async def _warm_asr(text: str):
    """起動時に Whisper の import・モデル読み込み・初回推論を済ませる（実測で初回のみ約2.4秒余計にかかるため）。
    お手本 TTS 音声を 1 回聞き取るだけで、発音履歴や data/audio には何も残さない。"""
    t = time.time()
    loop = asyncio.get_running_loop()
    try:
        ref = await loop.run_in_executor(None, P.synth_reference, text, CFG["pronounce"]["ref_voice"], str(DATA / "ref"))
        if ref:
            await loop.run_in_executor(_asr_pool, _asr, ref)
        print(f"[warmup] whisper ready in {time.time() - t:.2f}s", flush=True)
    except Exception as e:
        print(f"[warmup] whisper warmup failed: {e}", flush=True)


SILENT_PEAK = 0.001  # -60 dBFS。これ未満のピークは「録れていない」とみなす（PWA 側の SILENT_PEAK と同じ値）


MAX_TEXT_LEN = 500  # 採点・お手本音声の文の上限（同じ値にして、採点できた文のお手本は必ず再生できるようにする）
MIN_AUDIO_SEC = 0.3  # これより短い録音は音素の位置合わせができない（フレーム数が音素数に足りない）


def _audio_peak(raw: bytes) -> tuple[float, float] | None:
    """(ピーク, 秒数)。読めない形式は None。"""
    import io
    import numpy as np
    import soundfile as sf
    try:
        x, sr = sf.read(io.BytesIO(raw), dtype="float64", always_2d=True)
        if sr <= 0:
            return None
        m = x.mean(axis=1)  # 採点（read_wav）と同じくチャンネルを平均したモノラルで見る（逆相のステレオは無音になる）
        if m.size and not np.isfinite(m).all():
            return float("nan"), len(m) / sr
        return (float(np.abs(m).max()) if m.size else 0.0), len(m) / sr
    except Exception:
        return None  # 読めない形式は従来どおり後段のエラー処理に任せる


@app.post("/api/pronounce")
async def pronounce(audio: UploadFile = File(...), text: str = Form(""), item_id: int | None = Form(None),
                    feedback: bool = Form(True), lesson_item: str | None = Form(None)):
    """音読モード: WAV(16kHz mono 推奨) をアップロード → CTC 強制アライメント+GOP、F0 比較、LLM 指導文。
    lesson_item（発音レッスンの語 id）を渡すと、その語を目標文として採点し、履歴にレッスン分として残す。"""
    if lesson_item is not None:
        if item_id is not None:
            raise HTTPException(400, "item_id と lesson_item は同時に指定できません")
        lit = LS.ITEMS.get(lesson_item)
        if not lit:
            raise HTTPException(404, "lesson item not found")
        text = lit["hanzi"]
    if item_id is not None:
        it = db.item(item_id)
        if not it:
            raise HTTPException(404, "item not found")
        text = it["hanzi"]
    if not text:
        raise HTTPException(400, "text か item_id が必要")
    raw = await audio.read()
    if len(raw) > 20 * 1024 * 1024:
        raise HTTPException(413, "音声が大きすぎます")
    # 安全弁: マイク入力が無音（全サンプル 0 など）の録音は採点に回さず、履歴にも残さない。
    # 実測: 録れていなかった録音はピーク -∞ dBFS（全 0）、正常な iPhone 録音は小声でもピーク -31 dBFS → しきい値 -60 dBFS
    if len(text) > MAX_TEXT_LEN:
        raise HTTPException(400, f"text は {MAX_TEXT_LEN} 文字まで")
    if not P.text_to_syllables(text):
        raise HTTPException(422, "漢字を含む目標文が必要です")
    # 安全弁: マイク入力が無音（全サンプル 0 など）の録音は採点に回さず、履歴にも残さない。
    # 実測: 録れていなかった録音はピーク -∞ dBFS（全 0）、正常な iPhone 録音は小声でもピーク -31 dBFS → しきい値 -60 dBFS
    info = _audio_peak(raw)
    if info is None:
        raise HTTPException(422, "音声を読めません（WAV 形式か確認）")
    peak, dur = info
    if not math.isfinite(peak):
        raise HTTPException(422, "音声データが不正です（数値でないサンプルを含みます）")
    if peak < SILENT_PEAK:
        print(f"[pronounce] rejected silent audio (peak={peak:.6f}, {len(raw)} bytes)", flush=True)
        raise HTTPException(422, "音声が録れていませんでした（マイクの入力が無音でした）。もう一度お試しください")
    if dur < MIN_AUDIO_SEC:
        raise HTTPException(422, "録音が短すぎます。文全体を読んでください")
    if P._model is None:
        await asyncio.get_running_loop().run_in_executor(None, P.load_model, str(ROOT / CFG["pronounce"]["ctc_model"]))
    fn = DATA / "audio" / f"{time.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}.wav"
    try:
        fn.write_bytes(raw)  # 音声はこの Mac 内にのみ保存
        return await _score(fn, text, item_id, feedback, lesson_item)
    except BaseException:
        fn.unlink(missing_ok=True)  # 履歴に保存できなかった録音は残さない（解析の失敗・切断を含む）
        raise


async def _score(fn: Path, text: str, item_id: int | None, feedback: bool, lesson_item: str | None = None) -> dict:
    """保存済みの録音を採点し、指導文を付けて履歴に保存する。"""
    t0 = time.time()
    loop = asyncio.get_running_loop()
    tm: dict = {}

    async def run_asr():
        # Whisper(MLX/GPU) は wav2vec2(CPU) の全文採点と独立なので並列に走らせる
        t1 = time.time()
        try:
            return await loop.run_in_executor(_asr_pool, _asr, str(fn)), None
        except Exception as e:
            return None, f"ASR 失敗: {e}"
        finally:
            tm["whisper"] = round(time.time() - t1, 3)

    asr_task = asyncio.create_task(run_asr())
    try:
        return await _score_with_asr(fn, text, item_id, feedback, tm, t0, asr_task, lesson_item)
    finally:
        if not asr_task.done():  # 採点の失敗・取り消しで待たなくなった聞き取りを取り消す
            asr_task.cancel()


async def _score_with_asr(fn: Path, text: str, item_id: int | None, feedback: bool, tm: dict, t0: float,
                          asr_task: asyncio.Task, lesson_item: str | None = None) -> dict:
    loop = asyncio.get_running_loop()
    try:
        res = await loop.run_in_executor(None, lambda: P.evaluate(str(fn), text, CFG["pronounce"]["ref_voice"],
                                                                  str(DATA / "ref"), timings=tm))
    except Exception as e:
        asr_task.cancel()
        raise HTTPException(422, f"音声を解析できません（WAV 形式か確認）: {e}")
    if "error" in res:  # 録音が短すぎて音素の位置合わせができない等、採点の前提を満たさない
        asr_task.cancel()
        raise HTTPException(422, res["error"])
    t_eval = time.time() - t0
    asr_text, asr_err = await asr_task
    if asr_err:
        res.setdefault("warnings", []).append(asr_err)
    tm["eval_plus_whisper_parallel"] = round(time.time() - t0, 3)
    res["asr_text"] = asr_text
    fb = None
    t2 = time.time()
    if feedback:
        try:
            t_wait = time.time()
            async with llm_mgr.session():  # 停止中なら読み込みを待つ
                tm["llm_wait"] = round(time.time() - t_wait, 3)
                for attempt in range(2):
                    fb = await llm.chat_json(L.FEEDBACK_SYSTEM, L.feedback_prompt(text, res), L.FEEDBACK_SCHEMA,
                                             effort=CFG["llm"].get("reasoning_effort_feedback", "off"),
                                             temperature=0.3 if attempt == 0 else 0.1,
                                             max_tokens=L.FEEDBACK_MAX_TOKENS)
                    bad = L.contamination(fb)
                    fb["_contamination"] = bad
                    tm["llm_attempts"] = attempt + 1
                    if not bad:
                        break
        except Exception as e:
            fb = {"error": f"LLM 指導文の生成に失敗: {e}"}
    tm["llm_feedback"] = round(time.time() - t2, 3)
    if fb and fb.get("_usage"):
        tm["llm_completion_tokens"] = fb["_usage"].get("completion_tokens")
    pid = db.add_pronunciation(item_id, text, str(fn), asr_text, res.get("overall"), res, fb, lesson_item)
    total = round(time.time() - t0, 2)
    try:  # 履歴の登録は済んでいるので、ログの失敗で録音を消さない
        print(f"[pronounce timings] total={total}s " + json.dumps(tm, ensure_ascii=False), flush=True)
    except Exception:
        pass
    return {"id": pid, "lesson_item": lesson_item, "result": res, "feedback": fb,
            "elapsed": {"analysis_sec": round(t_eval, 2), "total_sec": total, "stages": tm}}


@app.get("/api/pronounce/history")
def pron_history(limit: int = 20):
    limit = max(1, min(100, limit))  # SQLite は負の LIMIT を「上限なし」と解釈する
    rows = db.q("SELECT id,item_id,lesson_item,text,asr_text,overall,created_at FROM pronunciations"
                " ORDER BY id DESC LIMIT ?", (limit,))
    return rows


# ------------------------------------------------------------------ 発音レッスン（固定カリキュラム。items / SRS とは別）

def _lesson_progress(ls: dict, st: dict) -> dict:
    """レッスンの実施状況: 練習した語の数、各語のベストの平均、各語の最新の平均。"""
    ids = [it["id"] for it in ls["items"]]
    done = [st[i] for i in ids if i in st]
    avg = lambda xs: round(sum(xs) / len(xs), 1) if xs else None
    return {"items_total": len(ids), "items_done": len(done), "completed": len(done) == len(ids),
            "attempts": sum(d["attempts"] for d in done),
            "best_avg": avg([d["best"] for d in done if d["best"] is not None]),
            "latest_avg": avg([d["latest"] for d in done if d.get("latest") is not None]),
            "last_at": max((d["last_at"] for d in done), default=None)}


@app.get("/api/lessons")
def lessons():
    st = db.lesson_item_stats()
    return [{"id": ls["id"], "title": ls["title"], "target": ls["target"], "desc": ls["desc"],
             "item_count": len(ls["items"]), "progress": _lesson_progress(ls, st)} for ls in LS.LESSONS]


@app.get("/api/lessons/{lesson_id}")
def lesson(lesson_id: str):
    ls = next((x for x in LS.LESSONS if x["id"] == lesson_id), None)
    if not ls:
        raise HTTPException(404, "lesson not found")
    st = db.lesson_item_stats()
    items = [{**it, "progress": st.get(it["id"])} for it in ls["items"]]
    return {**{k: ls[k] for k in ("id", "title", "target", "desc")}, "items": items,
            "progress": _lesson_progress(ls, st)}


@app.get("/api/ref_audio")
def ref_audio(text: str):
    if not text.strip() or len(text) > MAX_TEXT_LEN:
        raise HTTPException(400, f"text は 1〜{MAX_TEXT_LEN} 文字")
    p = P.synth_reference(text, CFG["pronounce"]["ref_voice"], str(DATA / "ref"))
    if not p:
        raise HTTPException(500, "TTS 失敗")
    return FileResponse(p, media_type="audio/wav")


@app.get("/ca.crt")
def ca_cert():
    p = ROOT / "certs" / "ca.crt"
    if not p.exists():
        raise HTTPException(404)
    return FileResponse(p, media_type="application/x-x509-ca-cert", filename="ChineseTutor-LocalCA.crt")


app.mount("/", StaticFiles(directory=str(ROOT / "web"), html=True), name="web")
