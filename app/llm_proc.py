"""llama-server プロセスの管理: 長時間使われなければ停止してメモリ（約 39GB の重み）を解放し、
次に LLM が必要になったら起動し直す。

- 起動は従来と同じ scripts/start_llm.sh、PID も従来と同じ logs/llm.pid に書くので
  scripts/start_all.sh / stop_all.sh の仕組みとそのまま共存する（start_all で起動済みならそれを使う）。
- 停止の判定は「最後の利用（/api/* リクエスト、状態確認用の定期ポーリングは除く）からの経過時間」と
  「LLM を使う処理が実行中でないこと（busy カウンタ）」の両方。
"""
from __future__ import annotations

import asyncio
import os
import signal
import subprocess
import time
from contextlib import asynccontextmanager
from pathlib import Path

import httpx

# アイドルでアンロードするまでの秒数（変更はここだけ。テスト時は環境変数 CT_LLM_IDLE_SEC で一時的に上書き可）
LLM_IDLE_UNLOAD_SEC = int(os.environ.get("CT_LLM_IDLE_SEC", 30 * 60))
LOAD_TIMEOUT_SEC = 300  # 起動〜読み込み完了を待つ上限（ページキャッシュに無い冷えた状態の読み込みも考慮）


class LLMProcess:
    def __init__(self, root: Path, base_url: str):
        self.root = root
        self.health_url = base_url.rstrip("/").removesuffix("/v1") + "/health"
        self.pid_file = root / "logs" / "llm.pid"
        self.state = "unknown"  # ready / loading / unloaded / stopping / error
        self.busy = 0
        self.last_used = time.time()
        self.last_error: str | None = None
        self.unloaded_at: float | None = None
        self._lock = asyncio.Lock()
        self._load_task: asyncio.Task | None = None
        self._child: subprocess.Popen | None = None

    # ---------------------------------------------------------------- 状態
    def touch(self):
        self.last_used = time.time()

    async def _healthy(self) -> bool:
        try:
            async with httpx.AsyncClient(timeout=3) as c:
                r = await c.get(self.health_url)
                return r.status_code == 200 and "ok" in r.text
        except Exception:
            return False

    def _pid(self) -> int | None:
        # 自分で起動した子が終了していれば回収する。回収前の子（ゾンビ）にも kill(pid, 0) は成功するため、
        # これをしないと終了済みのプロセスを生きていると誤認する（停止の待ちが毎回空回りし、異常終了後の起動を飛ばす）
        if self._child is not None and self._child.poll() is not None:
            dead = self._child.pid
            self._child = None
            try:  # PID ファイルが終了した子を指しているときだけ消す（別に起動された llama-server の記録は残す）
                if int(self.pid_file.read_text().strip()) == dead:
                    self.pid_file.unlink()
            except Exception:
                pass
        try:
            pid = int(self.pid_file.read_text().strip())
            os.kill(pid, 0)
            return pid
        except Exception:
            return None

    async def refresh(self) -> str:
        """実体（health）と突き合わせて状態を更新する。"""
        if self.state in ("loading", "stopping"):
            return self.state
        if await self._healthy():
            self.state = "ready"
        elif self._pid():
            self.state = "loading"  # プロセスはあるが読み込み中（start_all.sh 直後など）
            self._ensure_load_task()
        else:
            self.state = "unloaded"
        return self.state

    def status(self) -> dict:
        return {"state": self.state, "busy": self.busy,
                "idle_sec": round(time.time() - self.last_used),
                "idle_unload_sec": LLM_IDLE_UNLOAD_SEC, "last_error": self.last_error}

    # ---------------------------------------------------------------- 起動
    def _spawn(self):
        (self.root / "logs").mkdir(exist_ok=True)
        log = open(self.root / "logs" / "llm.log", "ab")
        # start_llm.sh は exec で llama-server になるので、この PID が llama-server 本体
        self._child = subprocess.Popen([str(self.root / "scripts" / "start_llm.sh")], cwd=str(self.root),
                                       stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
        self.pid_file.write_text(str(self._child.pid))

    async def _load(self):
        try:
            if not self._pid():
                self._spawn()
            t0 = time.time()
            while time.time() - t0 < LOAD_TIMEOUT_SEC:
                if await self._healthy():
                    self.state = "ready"
                    self.last_error = None
                    self.touch()
                    print(f"[llm] ready in {time.time() - t0:.1f}s", flush=True)
                    return
                if self._child is not None and self._child.poll() is not None:
                    raise RuntimeError(f"llama-server が終了しました (code {self._child.returncode})")
                await asyncio.sleep(1)
            raise TimeoutError("llama-server の読み込みがタイムアウトしました")
        except Exception as e:
            self.state = "error"
            self.last_error = str(e)
            print(f"[llm] load failed: {e}", flush=True)

    def _ensure_load_task(self):
        if self._load_task is None or self._load_task.done():
            self.state = "loading"
            self._load_task = asyncio.get_running_loop().create_task(self._load())
        return self._load_task

    async def warm(self):
        """先読み（待たない）。unloaded / error なら読み込みを始める。"""
        await self.refresh()
        if self.state in ("unloaded", "error"):
            async with self._lock:
                self._ensure_load_task()

    async def ensure_ready(self):
        st = await self.refresh()
        if st == "ready":
            return
        async with self._lock:
            if self.state != "ready":
                task = self._ensure_load_task()
            else:
                return
        await task
        if self.state != "ready":
            raise RuntimeError(self.last_error or "LLM を起動できませんでした")

    @asynccontextmanager
    async def session(self):
        """LLM を使う処理を囲む: 読み込み完了まで待ち、処理中はアンロードさせない。"""
        self.busy += 1
        self.touch()
        try:
            await self.ensure_ready()
            yield
        finally:
            self.busy -= 1
            self.touch()

    # ---------------------------------------------------------------- 停止（メモリ解放）
    async def unload(self, reason: str = "idle"):
        async with self._lock:
            if self.busy or self.state != "ready":
                return False
            pid = self._pid()
            if not pid:
                self.state = "unloaded"
                return False
            self.state = "stopping"
            try:
                os.kill(pid, signal.SIGTERM)
                # 待つ間に状態照会（_pid）が self._child を回収して None にし得るので、対象はローカルに持つ
                child = self._child if self._child is not None and self._child.pid == pid else None
                for _ in range(100):
                    await asyncio.sleep(0.1)
                    if child is not None:
                        if child.poll() is not None:  # 自分の子は poll() で終了を回収する
                            break
                    else:
                        try:
                            os.kill(pid, 0)
                        except ProcessLookupError:
                            break
                else:
                    os.kill(pid, signal.SIGKILL)
                if child is not None:
                    child.wait(timeout=5)  # ゾンビを残さない
                    if self._child is child:
                        self._child = None
            except ProcessLookupError:
                pass
            try:  # PID ファイルが止めたプロセスを指すときだけ消す（その間に別に起動された記録は残す）
                if int(self.pid_file.read_text().strip()) == pid:
                    self.pid_file.unlink()
            except Exception:
                pass
            self.state = "unloaded"
            self.unloaded_at = time.time()
            print(f"[llm] unloaded ({reason}, idle {time.time() - self.last_used:.0f}s)", flush=True)
            return True

    async def idle_watch(self):
        interval = max(5, min(60, LLM_IDLE_UNLOAD_SEC // 4))
        while True:
            await asyncio.sleep(interval)
            try:
                if self.state == "ready" and self.busy == 0 and time.time() - self.last_used >= LLM_IDLE_UNLOAD_SEC:
                    await self.unload("idle")
            except Exception as e:
                print(f"[llm] idle watch error: {e}", flush=True)
