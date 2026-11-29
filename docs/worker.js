// patchpilot browser demo worker: real agent code (fetched from the repo) in Pyodide.
importScripts("https://cdn.jsdelivr.net/pyodide/v0.27.7/full/pyodide.js");
const RAW = "https://raw.githubusercontent.com/Abhisheksinghh23/patchpilot/main/";
const FILES = ["patchpilot/__init__.py","patchpilot/agent.py","patchpilot/llm.py",
  "patchpilot/repotools.py","patchpilot/edits.py","patchpilot/context.py","patchpilot/sandbox.py","patchpilot/seedbugs.py",
  "demo/pyodide_executor.py"];
let py = null;
const send = (o) => postMessage(o);

const BOOT = `
import sys, json, time, js
sys.path.insert(0, "/home/pyodide/app")
from patchpilot import seedbugs
from patchpilot.llm import BaseProvider, LLMResponse, LLMError
from patchpilot.agent import repair
from pyodide_executor import PyodideExecutor

URL = "https://text.pollinations.ai/openai"

def emit(msg):
    js.postMessage(js.JSON.parse(json.dumps({"type": "log", "msg": msg})))

class BrowserProvider(BaseProvider):
    name = "pollinations-browser"
    def __init__(self):
        super().__init__()
        self.model = "openai-fast"
    def complete(self, system, user, purpose="general"):
        t0 = time.time()
        payload = json.dumps({"model": self.model, "messages": [
            {"role": "system", "content": system}, {"role": "user", "content": user}]})
        last = ""
        for attempt in range(8):
            x = js.XMLHttpRequest.new()
            x.open("POST", URL, False)
            x.setRequestHeader("Content-Type", "application/json")
            try:
                x.send(payload)
            except Exception as e:
                last = "network error: %s" % e
                emit("model call failed (%s), retrying" % last)
                time.sleep(5)
                continue
            if x.status == 200:
                d = json.loads(x.responseText)
                u = d.get("usage") or {}
                return LLMResponse(
                    content=d["choices"][0]["message"].get("content") or "",
                    model=d.get("model", self.model),
                    prompt_tokens=u.get("prompt_tokens", 0),
                    completion_tokens=u.get("completion_tokens", 0),
                    latency_s=time.time() - t0)
            last = "HTTP %s" % x.status
            if x.status in (402, 429, 502, 503, 504):
                emit("free model tier busy (%s), waiting 20s (anonymous tier: 1 reply per 45s per IP)" % last)
                time.sleep(20)
                continue
            raise LLMError("model call failed: " + last + " " + (x.responseText or "")[:200])
        raise LLMError("model unavailable after retries: " + last)

def fixtures():
    return json.dumps([{"i": i, "name": t["name"], "issue": t["issue"],
        "files": seedbugs.buggy_repo(t)} for i, t in enumerate(seedbugs.TASKS)])

def run_repair(i):
    t = seedbugs.TASKS[int(i)]
    res = repair(seedbugs.buggy_repo(t), t["issue"], BrowserProvider(), mode="single",
                 max_rounds=3, executor=PyodideExecutor(), on_event=emit)
    return json.dumps({"resolved": res.resolved, "rounds": res.rounds_used,
        "reason": res.reason, "patch": res.patch, "totals": res.llm_log.totals(),
        "wall": round(res.wall_time_s, 1), "executor": res.executor})
`;

async function init() {
  send({type: "status", msg: "Loading Python (Pyodide) and pytest in your browser..."});
  py = await loadPyodide();
  await py.loadPackage(["pytest"]);
  py.FS.mkdirTree("/home/pyodide/app/patchpilot");
  for (const f of FILES) {
    const r = await fetch(RAW + f, {cache: "no-store"});
    if (!r.ok) throw new Error("fetch " + f + " -> " + r.status);
    const dest = f.startsWith("demo/") ? "/home/pyodide/app/" + f.slice(5) : "/home/pyodide/app/" + f;
    py.FS.writeFile(dest, await r.text());
  }
  await py.runPythonAsync(BOOT);
  const fx = py.runPython("fixtures()");
  send({type: "ready", fixtures: JSON.parse(fx)});
}

onmessage = async (e) => {
  const m = e.data;
  try {
    if (m.cmd === "init") await init();
    if (m.cmd === "repair") {
      py.globals.set("_i", m.i);
      const out = py.runPython("run_repair(_i)");
      send({type: "result", result: JSON.parse(out)});
    }
  } catch (err) { send({type: "error", msg: String(err)}); }
};
