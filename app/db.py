"""SQLite 永続化と簡易 SRS (SM-2 変形)。"""
from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime, timedelta, timezone

JST = timezone(timedelta(hours=9))
_lock = threading.Lock()

SCHEMA = """
CREATE TABLE IF NOT EXISTS items (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  theme TEXT NOT NULL,
  scene TEXT,
  hanzi TEXT NOT NULL,
  pinyin TEXT NOT NULL,
  ja TEXT NOT NULL,
  note TEXT,
  source TEXT,            -- seed / llm:<model>
  verify_json TEXT,       -- 検算結果
  created_at TEXT NOT NULL,
  UNIQUE(theme, hanzi)
);
CREATE TABLE IF NOT EXISTS srs (
  item_id INTEGER PRIMARY KEY REFERENCES items(id),
  ease REAL NOT NULL DEFAULT 2.5,
  interval_days REAL NOT NULL DEFAULT 0,
  reps INTEGER NOT NULL DEFAULT 0,
  lapses INTEGER NOT NULL DEFAULT 0,
  due_at TEXT NOT NULL,
  last_quality INTEGER
);
CREATE TABLE IF NOT EXISTS answers (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  item_id INTEGER NOT NULL REFERENCES items(id),
  mode TEXT NOT NULL,
  user_answer TEXT,
  quality INTEGER NOT NULL,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS pronunciations (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  item_id INTEGER REFERENCES items(id),
  text TEXT NOT NULL,
  audio_path TEXT NOT NULL,
  asr_text TEXT,
  overall REAL,
  result_json TEXT,
  feedback_json TEXT,
  created_at TEXT NOT NULL,
  lesson_item TEXT        -- 発音レッスンの語 id（app/lessons.py）。ドリルの音読は NULL
);
"""


def now() -> datetime:
    return datetime.now(JST)


class DB:
    def __init__(self, path: str):
        self.conn = sqlite3.connect(path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        with _lock:
            self.conn.executescript(SCHEMA)
            # 既存の DB への列追加（発音レッスン）。レッスンの録音はこの列で区別し、ドリルの集計から除外する
            cols = {r[1] for r in self.conn.execute("PRAGMA table_info(pronunciations)")}
            if "lesson_item" not in cols:
                self.conn.execute("ALTER TABLE pronunciations ADD COLUMN lesson_item TEXT")
            self.conn.commit()

    def q(self, sql, args=()):
        with _lock:
            return [dict(r) for r in self.conn.execute(sql, args).fetchall()]

    def x(self, sql, args=()):
        with _lock:
            cur = self.conn.execute(sql, args)
            self.conn.commit()
            return cur.lastrowid

    # ---- items
    def add_item(self, theme, scene, hanzi, pinyin, ja, note="", source="", verify=None) -> int | None:
        with _lock:
            cur = self.conn.execute(
                "INSERT OR IGNORE INTO items(theme,scene,hanzi,pinyin,ja,note,source,verify_json,created_at)"
                " VALUES (?,?,?,?,?,?,?,?,?)",
                (theme, scene, hanzi, pinyin, ja, note, source,
                 json.dumps(verify, ensure_ascii=False) if verify else None, now().isoformat()))
            if cur.rowcount == 0:
                self.conn.commit()
                return None
            iid = cur.lastrowid
            self.conn.execute("INSERT OR IGNORE INTO srs(item_id, due_at) VALUES (?,?)", (iid, now().isoformat()))
            self.conn.commit()
            return iid

    def item(self, iid: int):
        r = self.q("SELECT * FROM items WHERE id=?", (iid,))
        return r[0] if r else None

    # ---- today
    def today(self, limit_new=10, limit_review=30):
        n = now().isoformat()
        review = self.q(
            "SELECT i.*, s.reps, s.interval_days, s.due_at, s.ease FROM items i JOIN srs s ON s.item_id=i.id"
            " WHERE s.reps>0 AND s.due_at<=? ORDER BY s.due_at LIMIT ?", (n, limit_review))
        new = self.q(
            "SELECT i.*, s.reps, s.interval_days, s.due_at, s.ease FROM items i JOIN srs s ON s.item_id=i.id"
            " WHERE s.reps=0 ORDER BY i.theme, i.id LIMIT ?", (limit_new,))
        start = now().replace(hour=0, minute=0, second=0, microsecond=0).isoformat()
        done = self.q("SELECT COUNT(*) c FROM answers WHERE created_at>=?", (start,))[0]["c"]
        pron = self.q("SELECT COUNT(*) c, AVG(overall) a FROM pronunciations WHERE created_at>=? AND lesson_item IS NULL",
                      (start,))[0]
        themes = self.q("SELECT theme, scene, COUNT(*) n FROM items GROUP BY theme, scene ORDER BY theme, scene")
        total = self.q("SELECT COUNT(*) c FROM items")[0]["c"]
        return {"review": review, "new": new, "answered_today": done,
                "pronounce_today": pron["c"], "pronounce_avg_today": pron["a"],
                "themes": themes, "total_items": total}

    # ---- SRS (SM-2 変形)
    def answer(self, iid: int, quality: int, mode: str, user_answer: str | None):
        quality = max(0, min(5, int(quality)))
        s = self.q("SELECT * FROM srs WHERE item_id=?", (iid,))
        if not s:
            raise KeyError(iid)
        s = s[0]
        ease, interval, reps, lapses = s["ease"], s["interval_days"], s["reps"], s["lapses"]
        if quality < 3:
            reps, lapses = 1, lapses + 1  # 学習中扱いに戻す（新規枠からは外れる）
            interval = 10 / (24 * 60)  # 10 分後に再出題
        else:
            # 「もう一度」の直後の正解は学び直しの 1 回目として 1 日後にする（reps=1 のまま。
            # 失敗時に reps=1 へ戻しているので、そのまま +1 すると初見の正解より長い 3 日後になってしまう）
            relearning = s["last_quality"] is not None and s["last_quality"] < 3
            reps = 1 if relearning else reps + 1
            if reps == 1:
                interval = 1
            elif reps == 2:
                interval = 3
            else:
                interval = round(interval * ease, 2)
            if quality == 5:
                interval *= 1.3
        ease = max(1.3, ease + (0.1 - (5 - quality) * (0.08 + (5 - quality) * 0.02)))
        due = (now() + timedelta(days=interval)).isoformat()
        self.x("UPDATE srs SET ease=?, interval_days=?, reps=?, lapses=?, due_at=?, last_quality=? WHERE item_id=?",
               (ease, interval, reps, lapses, due, quality, iid))
        self.x("INSERT INTO answers(item_id,mode,user_answer,quality,created_at) VALUES (?,?,?,?,?)",
               (iid, mode, user_answer, quality, now().isoformat()))
        return {"item_id": iid, "next_due": due, "interval_days": interval, "ease": round(ease, 2)}

    # ---- 学習の継続（ダッシュボード用の集計。記録済みの answers / pronunciations だけを使う）
    def stats(self, goal: int) -> dict:
        n = now()
        today = n.date()
        # created_at は JST の ISO 文字列なので先頭 10 文字が JST の日付
        ans = {r["d"]: r["c"] for r in self.q(
            "SELECT substr(created_at,1,10) d, COUNT(*) c FROM answers GROUP BY d")}
        # ドリルの音読（レッスンの録音は除く）。レッスンは別に数え、学習した日には含める
        pron = {r["d"]: (r["c"], r["a"]) for r in self.q(
            "SELECT substr(created_at,1,10) d, COUNT(*) c, AVG(overall) a FROM pronunciations"
            " WHERE lesson_item IS NULL GROUP BY d")}
        les = {r["d"]: r["c"] for r in self.q(
            "SELECT substr(created_at,1,10) d, COUNT(*) c FROM pronunciations WHERE lesson_item IS NOT NULL GROUP BY d")}
        days = set(ans) | set(pron) | set(les)
        # 連続学習日数: 今日学習していれば今日から、まだなら昨日から遡る（今日の途中で 0 にしない）
        d = today if today.isoformat() in days else today - timedelta(days=1)
        streak = 0
        while d.isoformat() in days:
            streak += 1
            d -= timedelta(days=1)
        t = today.isoformat()
        month = t[:7]
        cal = {}
        for day in sorted(x for x in days if x.startswith(month)):
            a = ans.get(day, 0)
            pc, pa = pron.get(day, (0, None))
            cal[day] = {"answers": a, "pronunciations": pc, "lessons": les.get(day, 0),
                        "pronounce_avg": None if pa is None else round(pa, 1), "goal_met": a >= goal}
        review_due = self.q("SELECT COUNT(*) c FROM srs WHERE reps>0 AND due_at<=?", (n.isoformat(),))[0]["c"]
        new_left = self.q("SELECT COUNT(*) c FROM srs WHERE reps=0")[0]["c"]
        today_answers = ans.get(t, 0)
        return {"today": t, "now": n.isoformat(), "goal": goal, "today_answers": today_answers,
                "goal_done": today_answers >= goal, "today_pronunciations": pron.get(t, (0, None))[0],
                "studied_today": t in days, "streak": streak, "study_days_total": len(days),
                "review_due": review_due, "new_left": new_left, "month": month, "calendar": cal}

    def drill_state(self, ids: list[int], since: str | None) -> dict:
        """再開用: 保存したキューの問題がまだ存在するか、保存時刻以降に自己評価されたか。"""
        out = {}
        for iid in ids:
            exists = bool(self.q("SELECT 1 FROM items WHERE id=?", (iid,)))
            answered = bool(since) and bool(self.q(
                "SELECT 1 FROM answers WHERE item_id=? AND created_at>=? LIMIT 1", (iid, since)))
            out[str(iid)] = {"exists": exists, "answered_since": answered}
        return out

    def add_pronunciation(self, item_id, text, audio_path, asr_text, overall, result, feedback, lesson_item=None):
        return self.x(
            "INSERT INTO pronunciations(item_id,text,audio_path,asr_text,overall,result_json,feedback_json,created_at,"
            "lesson_item) VALUES (?,?,?,?,?,?,?,?,?)",
            (item_id, text, audio_path, asr_text, overall, json.dumps(result, ensure_ascii=False),
             json.dumps(feedback, ensure_ascii=False), now().isoformat(), lesson_item))

    # ---- 発音レッスンの進捗（発音履歴の lesson_item 付きの行から求める。別の保存先は持たない）
    def lesson_item_stats(self) -> dict:
        rows = self.q("SELECT lesson_item, COUNT(*) n, MAX(overall) best, MAX(created_at) last FROM pronunciations"
                      " WHERE lesson_item IS NOT NULL GROUP BY lesson_item")
        latest = self.q("SELECT p.lesson_item, p.overall FROM pronunciations p JOIN ("
                        " SELECT lesson_item, MAX(id) mid FROM pronunciations WHERE lesson_item IS NOT NULL"
                        " GROUP BY lesson_item) m ON p.id=m.mid")
        out = {r["lesson_item"]: {"attempts": r["n"], "best": r["best"], "last_at": r["last"]} for r in rows}
        for r in latest:
            out[r["lesson_item"]]["latest"] = r["overall"]
        return out
