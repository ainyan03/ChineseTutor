"""ローカル LLM (llama-server, OpenAI 互換) クライアントとプロンプト群。"""
from __future__ import annotations

import json
import re

import httpx


class LLM:
    def __init__(self, cfg: dict):
        self.base = cfg["base_url"].rstrip("/")
        self.model = cfg["model"]
        self.cfg = cfg
        self.timeout = cfg.get("timeout_sec", 300)

    async def chat_json(self, system: str, user: str, schema: dict, effort: str = "off",
                        temperature: float | None = None, max_tokens: int = 3000) -> dict:
        body = {
            "model": self.model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "temperature": self.cfg.get("temperature", 0.7) if temperature is None else temperature,
            "top_p": 0.8, "top_k": 20, "presence_penalty": 1.0 if effort == "off" else 0.0,
            "max_tokens": max_tokens,
            "response_format": {"type": "json_schema", "json_schema": {"name": "out", "schema": schema}},
            "chat_template_kwargs": {"reasoning_effort": effort, "enable_thinking": effort != "off"},
        }
        async with httpx.AsyncClient(timeout=self.timeout) as c:
            r = await c.post(f"{self.base}/chat/completions", json=body)
            r.raise_for_status()
            d = r.json()
        txt = d["choices"][0]["message"].get("content") or ""
        txt = re.sub(r"<think>.*?</think>", "", txt, flags=re.S).strip()
        m = re.search(r"\{.*\}", txt, flags=re.S)
        out = json.loads(m.group(0) if m else txt)
        out["_usage"] = d.get("usage")
        out["_timings"] = d.get("timings")
        return out

    async def health(self) -> dict:
        try:
            async with httpx.AsyncClient(timeout=5) as c:
                r = await c.get(f"{self.base}/models")
                return {"ok": r.status_code == 200, "models": [m["id"] for m in r.json().get("data", [])]}
        except Exception as e:
            return {"ok": False, "error": str(e)}


# ------------------------------------------------------------------ 問題生成

GEN_SCHEMA = {
    "type": "object",
    "properties": {"items": {"type": "array", "items": {
        "type": "object",
        "properties": {
            "scene": {"type": "string"},
            "hanzi": {"type": "string"},
            "ja": {"type": "string"},
            "note": {"type": "string"},
        },
        "required": ["scene", "hanzi", "ja", "note"]}}},
    "required": ["items"],
}

GEN_SYSTEM = (
    "あなたは日本人ビジネスパーソン向けの中国語（普通话・簡体字）教師です。"
    "出張先で実際に口にする短く自然な一文を作ります。HSK3〜4程度、長くても20字以内。"
    "台湾式・広東語ではなく大陸の普通话。ピンインは書かない（システムが付与する）。"
    "note には使う場面や言い換えの一言ヒントを日本語で30字以内。JSON のみで答える。"
)


def gen_schema(scenes: list[str]) -> dict:
    sc = json.loads(json.dumps(GEN_SCHEMA))
    if scenes:
        sc["properties"]["items"]["items"]["properties"]["scene"] = {"type": "string", "enum": scenes}
    return sc


def gen_prompt(theme: str, scenes: list[str], count: int, avoid: list[str]) -> str:
    av = "、".join(avoid[:60])
    return (f"テーマ: {theme}\n場面: {', '.join(scenes) if scenes else '自由'}\n"
            f"{count}個の練習文を作ってください。各 item に scene（上の場面名のいずれか）, hanzi（中国語）, ja（自然な日本語訳）, note。\n"
            f"既にある文と重複しないこと: {av}")


VERIFY_SCHEMA = {
    "type": "object",
    "properties": {"results": {"type": "array", "items": {
        "type": "object",
        "properties": {
            "index": {"type": "integer"},
            "natural": {"type": "boolean"},
            "translation_ok": {"type": "boolean"},
            "pinyin_ok": {"type": "boolean"},
            "fixed_hanzi": {"type": "string"},
            "fixed_ja": {"type": "string"},
            "comment": {"type": "string"},
        },
        "required": ["index", "natural", "translation_ok", "pinyin_ok", "fixed_hanzi", "fixed_ja", "comment"]}}},
    "required": ["results"],
}

VERIFY_SYSTEM = (
    "あなたは中国語ネイティブの校閲者です。各文について厳しく検算してください: "
    "(1) 大陸の普通话として自然で文法的に正しいか (natural) "
    "(2) 日本語訳が意味的に一致しているか (translation_ok) "
    "(3) 付与されたピンイン（声調数字、軽声=5、変調前の本来声調）が正しいか (pinyin_ok)。"
    "問題があれば fixed_hanzi / fixed_ja に修正版を、なければ空文字。comment は日本語で短く。JSON のみ。"
)


def verify_prompt(items: list[dict]) -> str:
    # VERIFY_SYSTEM のとおり声調数字（軽声=5）のピンインを渡す
    lines = [f"{i}. {it['hanzi']} | {it.get('pinyin_num') or it['pinyin']} | {it['ja']}" for i, it in enumerate(items)]
    return "次の練習文を検算してください（index は先頭の番号）:\n" + "\n".join(lines)


# ------------------------------------------------------------------ 発音フィードバック

# 指導文は「良くない箇所」を最大2点に絞った短文。キー構成は従来どおり（PWA 後方互換）。
# maxItems / maxLength は llama-server の JSON スキーマ文法で生成時に強制される（max_tokens 超過で JSON が切れるのを防ぐ）
FEEDBACK_SCHEMA = {
    "type": "object",
    "properties": {
        "summary": {"type": "string", "maxLength": 110},
        "points": {"type": "array", "maxItems": 2, "items": {
            "type": "object",
            "properties": {
                "target": {"type": "string", "maxLength": 16},
                "status": {"type": "string", "enum": ["指摘", "要確認"]},
                "advice": {"type": "string", "maxLength": 120},
            },
            "required": ["target", "status", "advice"]}},
        "drills": {"type": "array", "maxItems": 1, "items": {
            "type": "object",
            "properties": {
                "a": {"type": "string", "maxLength": 8}, "a_pinyin": {"type": "string", "maxLength": 30},
                "b": {"type": "string", "maxLength": 8}, "b_pinyin": {"type": "string", "maxLength": 30},
                "focus": {"type": "string", "maxLength": 30},
            },
            "required": ["a", "a_pinyin", "b", "b_pinyin", "focus"]}},
    },
    "required": ["summary", "points", "drills"],
}
FEEDBACK_MAX_TOKENS = 600

def contamination(fb: dict) -> list[str]:
    """日本語の指導文に英単語・ハングル等が混入していないか（Qwen 系で時々起きる）。"""
    txt = " ".join([fb.get("summary", "")] + [p.get("advice", "") + p.get("target", "") for p in fb.get("points", [])]
                   + [d.get("focus", "") for d in fb.get("drills", [])])
    bad = re.findall(r"[\uac00-\ud7af]+", txt)  # ハングル
    # ピンイン・音素記号以外の英単語（4文字以上の小文字語）
    for w in re.findall(r"\b[a-zA-Z]{4,}\b", txt):
        if not re.fullmatch(r"[a-z]*[1-5]?", w.lower()) or w.lower() in ("sharply", "subsequently", "beginnings", "flat", "alveolar", "ridge"):
            bad.append(w)
        elif w.lower() not in {"zhang", "chang", "shang", "zhuang", "chuang", "shuang", "zheng", "cheng", "sheng", "zhong", "chong", "xiang", "qiang", "jiang", "xiong", "qiong", "jiong", "guang", "kuang", "huang"} and not re.fullmatch(r"(zh|ch|sh|[bpmfdtnlgkhjqxrzcsyw])?[aeiouv:]+n?g?r?[1-5]?", w.lower()):
            bad.append(w)
    return bad


FEEDBACK_SYSTEM = (
    "あなたは日本語話者向けの中国語発音コーチです。音響分析システムの測定結果だけを根拠に、良くない箇所だけを短く指導します。"
    "測定は全文・全音節を採点済みで、入力にはその集計と、スコアの低い箇所（悪い順）が渡されます。"
    "測定にない問題を想像で付け加えない。原因を推測で断定しない。良かった点・褒め言葉の項目は書かない。"
    "points は『低スコア箇所』の中から影響の大きい順に最大2件だけ。全箇所を網羅しない。同じ音節の問題は1件にまとめる。"
    "『指摘』は正しい発音のコツ（口の形・舌の位置・声の高さの動き）を1文で。"
    "『要確認』は断定せず『〜の可能性。お手本と聞き比べを』程度に書く。"
    "summary は1文・60字以内。advice は各70字以内で言い切る（文を途中で終えない）。target は1〜2音節（例『见』『初・次』）。『全体評価』が『全体的に崩れている』なら summary でまずそれを一言伝える。信頼度メモに警告があれば summary で一言触れる。"
    "低スコア箇所が無ければ points と drills は空配列、summary で問題なしと伝える。"
    "summary と points の advice を合わせて150〜200字程度に収める。"
    "drills は1件目の指摘に対応するミニマルペアを1組だけ（a/b は簡体字の単語のみ、a_pinyin/b_pinyin は声調記号付きピンイン）。"
    "文章は必ず日本語のみ。英語・韓国語・中国語の説明文を混ぜない（中国語は例示の単語とピンインだけ）。JSON のみ。"
)

LOW_SCORE = 70.0     # 指導文の候補に入れる音節スコアの上限（採点そのものには影響しない）
MAX_CANDIDATES = 4   # LLM に渡す低スコア箇所の数（出力はこのうち最大2件）


def _syllable_severity(s: dict) -> tuple:
    iss = s.get("issues", [])
    n_strong = sum(1 for i in iss if i.get("status") == "指摘")
    return (-n_strong, s.get("score") if s.get("score") is not None else 0.0)


def feedback_prompt(text: str, measure: dict) -> str:
    """全文採点の集計 + 低スコア上位の箇所だけを渡す（解析は全文で済んでいる。ここはコメント入力の絞り込みのみ）。"""
    sylls = measure["syllables"]
    scored = [s for s in sylls if s.get("score") is not None]
    pitch_by = {p["syl"]: p for p in measure.get("pitch", [])}
    bad_idx = [i for i, s in enumerate(sylls)
               if s.get("score") is None or s["score"] < LOW_SCORE or s.get("issues")]
    bad_idx.sort(key=lambda i: _syllable_severity(sylls[i]))
    n_bad = len(bad_idx)
    collapsed = measure["overall"] < 50 or (len(sylls) >= 3 and n_bad >= 0.6 * len(sylls))
    cands = []
    for i in bad_idx[:MAX_CANDIDATES]:
        s = sylls[i]
        c = {"字": s["char"], "期待ピンイン": s["pinyin"], "スコア": s.get("score"),
             "問題": [{k: v for k, v in it.items() if k != "margin"} for it in s.get("issues", [])]}
        p = pitch_by.get(i)
        if p and p.get("ref_slope_st") is not None and p.get("confidence") == "high":
            c["音高変化(半音) 本人/お手本"] = [p["user_slope_st"], p["ref_slope_st"]]
        cands.append(c)
    m = {"目標文": text, "総合": measure["overall"], "音節数": len(sylls),
         "低スコア音節数": n_bad, "全体評価": "全体的に崩れている" if collapsed else ("部分的に問題" if n_bad else "大きな問題なし"),
         "最低音節スコア": min((s["score"] for s in scored), default=None),
         "低スコア箇所(悪い順)": cands,
         "ASR聞き取り": measure.get("asr_text"), "信頼度メモ": measure.get("reliability_notes", [])}
    return ("以下は音読の全文採点の集計と低スコア箇所です。phone=声母/韻母の発音、tone=声調（1〜4声、5=軽声）。"
            "status『指摘』は確信度が高い、『要確認』は確信度が低い指摘です。\n"
            + json.dumps(m, ensure_ascii=False))
