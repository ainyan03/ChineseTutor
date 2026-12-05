"""llama-server の生成速度・メモリ実測。usage: python scripts/bench_llm.py [runs]"""
import json, subprocess, sys, time, urllib.request
URL = "http://127.0.0.1:8081/v1/chat/completions"
PID = open("logs/llm.pid").read().strip()

def mem():
    out = {}
    try:
        f = subprocess.run(["footprint", "-p", PID], capture_output=True, text=True, timeout=60).stdout
        for line in f.splitlines():
            if "phys_footprint:" in line or "Footprint" in line and ":" in line:
                out.setdefault("footprint_lines", []).append(line.strip())
    except Exception as e:
        out["footprint_err"] = str(e)
    rss = subprocess.run(["ps", "-o", "rss=", "-p", PID], capture_output=True, text=True).stdout.strip()
    out["rss_GiB"] = round(int(rss) / 1024 / 1024, 2) if rss else None
    return out

def run(prompt, effort, max_tokens):
    body = {"messages": [{"role": "user", "content": prompt}], "max_tokens": max_tokens,
            "chat_template_kwargs": {"reasoning_effort": effort, "enable_thinking": effort != "off"},
            "temperature": 0.7, "top_p": 0.8, "top_k": 20}
    req = urllib.request.Request(URL, json.dumps(body).encode(), {"Content-Type": "application/json"})
    t0 = time.time(); d = json.load(urllib.request.urlopen(req, timeout=600)); dt = time.time() - t0
    t = d.get("timings", {})
    msg = d["choices"][0]["message"]
    return {"effort": effort, "wall_s": round(dt, 2), "prompt_n": t.get("prompt_n"), "prompt_tps": round(t.get("prompt_per_second", 0), 1),
            "gen_n": t.get("predicted_n"), "gen_tps": round(t.get("predicted_per_second", 0), 1),
            "has_reasoning": bool(msg.get("reasoning_content")), "content_head": (msg.get("content") or "")[:120]}

print("mem_before", mem())
res = []
P1 = "用中文写一段300字左右的介绍，主题是深圳的电子市场华强北，适合中级学习者阅读。"
P2 = "请把下面这句话翻译成日语并解释语法：师傅，去这个地址，大概要多长时间？"
for i in range(int(sys.argv[1]) if len(sys.argv) > 1 else 2):
    res.append(run(P1, "off", 600)); print(res[-1])
    res.append(run(P2, "off", 400)); print(res[-1])
res.append(run(P2, "low", 1500)); print(res[-1])
# 長めのプロンプト（~8k tokens）でプリフィル速度
long = ("深圳是中国广东省的一个城市，以电子制造业闻名。" * 400) + "\n请用一句话总结上文。"
res.append(run(long, "off", 100)); print(res[-1])
print("mem_after", mem())
json.dump(res, open("logs/bench_llm.json", "w"), ensure_ascii=False, indent=1)
