"""patchpilot live demo.

A small Flask app that runs the REAL repair agent on demand against the
self-authored fixture suite, using the free model route (Pollinations
anonymous tier, ~1 reply per 45 s per IP) and the local devmode executor.

Deliberate scope limits:
- Fixtures only. There is intentionally NO "paste your own code" mode:
  this executes code on a free host, and arbitrary visitor code would be an
  abuse vector. Every fixture is self-authored and shipped with the repo.
- One repair at a time, because the free model route is serial anyway.
- Job state is in-memory; a cold start (free tier spin-down) resets it.

Nothing here is simulated: a run shows the live agent log, the model's
actual patch, and the real pytest output before/after.
"""

from __future__ import annotations

import os
import queue
import sys
import threading
import time
import uuid

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from flask import Flask, jsonify, render_template_string, request

from patchpilot import seedbugs
from patchpilot.agent import repair
from patchpilot.llm import get_provider
from patchpilot.sandbox import LocalExecutor

app = Flask(__name__)

JOBS = {}
JOB_QUEUE = queue.Queue()
WORKER_STARTED = False
LOCK = threading.Lock()

PAGE = """<!doctype html>
<html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>patchpilot - live demo</title>
<style>
 body { font-family: system-ui, sans-serif; max-width: 860px; margin: 2rem auto; padding: 0 1rem; background: #0d1117; color: #e6edf3; }
 h1 { margin-bottom: 0.2rem; }
 .sub { color: #8b949e; margin-bottom: 1.5rem; }
 .task { border: 1px solid #30363d; border-radius: 8px; padding: 0.8rem 1rem; margin: 0.6rem 0; }
 .task h3 { margin: 0 0 0.3rem 0; font-size: 1rem; }
 .issue { color: #8b949e; font-size: 0.9rem; }
 button { background: #238636; color: white; border: 0; border-radius: 6px; padding: 0.4rem 0.9rem; cursor: pointer; }
 button:disabled { background: #30363d; cursor: wait; }
 pre { background: #161b22; border: 1px solid #30363d; border-radius: 8px; padding: 0.8rem; overflow-x: auto; font-size: 0.8rem; }
 .ok { color: #3fb950; } .bad { color: #f85149; }
 .note { color: #8b949e; font-size: 0.85rem; border-top: 1px solid #30363d; margin-top: 2rem; padding-top: 1rem; }
 a { color: #58a6ff; }
</style></head><body>
<h1>patchpilot</h1>
<div class="sub">Live demo of the real repair agent. Pick a seeded bug; the agent reproduces the failing test,
asks a free model for a patch, and validates it by re-running the whole test suite. Nothing is precomputed.</div>
{% for t in tasks %}
<div class="task">
  <h3>{{ t.name }}</h3>
  <div class="issue">{{ t.issue }}</div>
  <div style="margin-top:0.5rem"><button onclick="run('{{ t.name }}', this)">Run repair</button></div>
</div>
{% endfor %}
<h2 id="outhead" style="display:none">Run output</h2>
<pre id="out" style="display:none"></pre>
<div class="note">
Runs are real and uncached, so a repair takes 1-3 minutes: the demo uses a free best-effort model route
(about one reply per 45 s) and re-runs the test suite on every attempt. One repair runs at a time.
Code: <a href="https://github.com/Abhisheksinghh23/patchpilot">github.com/Abhisheksinghh23/patchpilot</a>.
Execution here uses the devmode executor (temp dir + resource limits); the Docker-isolated executor
is verified separately in CI.
</div>
<script>
async function run(name, btn) {
  btn.disabled = true;
  const out = document.getElementById('out');
  const head = document.getElementById('outhead');
  head.style.display = 'block'; out.style.display = 'block';
  out.textContent = 'starting ' + name + ' ...\\n';
  const r = await fetch('/run/' + encodeURIComponent(name), {method: 'POST'});
  const {job_id} = await r.json();
  const iv = setInterval(async () => {
    const s = await (await fetch('/status/' + job_id)).json();
    out.textContent = s.log.join('\\n') + (s.done ? '\\n\\n' + s.result_text : '\\n(working...)');
    out.scrollTop = out.scrollHeight;
    if (s.done) { clearInterval(iv); btn.disabled = false; }
  }, 3000);
}
</script>
</body></html>"""


def worker():
    while True:
        job_id, task_name = JOB_QUEUE.get()
        job = JOBS[job_id]
        try:
            task = next(t for t in seedbugs.TASKS if t["name"] == task_name)
            provider = get_provider("pollinations")

            def emit(msg):
                job["log"].append(f"[{time.strftime('%H:%M:%S')}] {msg}")

            res = repair(seedbugs.buggy_repo(task), task["issue"], provider,
                         mode="single", max_rounds=3, executor=LocalExecutor(),
                         on_event=emit)
            parts = [
                f"RESOLVED: {res.resolved}  (rounds: {res.rounds_used})",
                f"reason: {res.reason}",
                f"model calls: {res.llm_log.totals()}",
            ]
            if res.resolved:
                parts.append("\n--- WINNING PATCH ---\n" + res.patch)
            job["result_text"] = "\n".join(parts)
        except Exception as e:  # demo must never hang a job silently
            job["result_text"] = f"error: {type(e).__name__}: {e}"
        finally:
            job["done"] = True
            JOB_QUEUE.task_done()


@app.post("/run/<name>")
def run_job(name):
    if name not in {t["name"] for t in seedbugs.TASKS}:
        return jsonify({"error": "unknown fixture"}), 404
    global WORKER_STARTED
    with LOCK:
        if not WORKER_STARTED:
            threading.Thread(target=worker, daemon=True).start()
            WORKER_STARTED = True
        job_id = uuid.uuid4().hex[:10]
        JOBS[job_id] = {"log": [f"queued {name}"], "done": False,
                        "result_text": ""}
        JOB_QUEUE.put((job_id, name))
    return jsonify({"job_id": job_id})


@app.get("/status/<job_id>")
def status(job_id):
    job = JOBS.get(job_id)
    if not job:
        return jsonify({"error": "unknown job"}), 404
    return jsonify(job)


@app.get("/")
def index():
    return render_template_string(PAGE, tasks=seedbugs.TASKS)


@app.get("/healthz")
def healthz():
    return "ok"


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "8000"))
    app.run(host="0.0.0.0", port=port, threaded=True)
