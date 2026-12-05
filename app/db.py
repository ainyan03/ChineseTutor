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
  created_at TEXT NOT NULL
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
        pron = self.q("SELECT COUNT(*) c, AVG(overall) a FROM pronunciations WHERE created_at>=?", (start,))[0]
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
            reps += 1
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

    def add_pronunciation(self, item_id, text, audio_path, asr_text, overall, result, feedback):
        return self.x(
            "INSERT INTO pronunciations(item_id,text,audio_path,asr_text,overall,result_json,feedback_json,created_at)"
            " VALUES (?,?,?,?,?,?,?,?)",
            (item_id, text, audio_path, asr_text, overall, json.dumps(result, ensure_ascii=False),
             json.dumps(feedback, ensure_ascii=False), now().isoformat()))
