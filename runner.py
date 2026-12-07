"""Dylem Proof Services runner. Takes requests from the Dylem service (Cloudflare) and answers them with Dylem.
Runs on GitHub's free machines for public repositories. It prints only request ids and states: never code, never
results (this repository and its logs are public; the code and results travel encrypted and only over HTTPS)."""
import json, os, re, subprocess, sys, tempfile, urllib.error, urllib.request
from pathlib import Path

URL = os.environ.get("DYLEM_HOOKS", "https://dylem-hooks.ablit.workers.dev")
TOKEN = os.environ["RUNNER_TOKEN"]
DYLEM = Path(os.environ.get("DYLEM_DIR", "dylem")).resolve()
EXT = {"python": ".py", "c": ".c", "js": ".js", "rust": ".rs"}


def call(path, body=None):
    req = urllib.request.Request(URL + path, data=json.dumps(body or {}).encode(), method="POST",
                                 headers={"Authorization": "Bearer " + TOKEN, "Content-Type": "application/json", "User-Agent": "Dylem-runner"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read()) if r.status != 204 else None


def dylem(*args, cwd):
    """Dylem's RESULT line as a dict (its other output is kept out of the public log)"""
    p = subprocess.run([sys.executable, "-m", "xylem", *map(str, args)], cwd=DYLEM, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=1800, env={**os.environ, "PYTHONPATH": str(DYLEM), "XYLEM_CHECK": "1"})
    line = next((l for l in reversed(p.stdout.splitlines()) if l.startswith("RESULT ")), None)
    if line is None:
        raise RuntimeError(f"Dylem gave no RESULT (exit {p.returncode})")
    return json.loads(line[7:])


def text(p):
    try:
        return Path(p).read_text(encoding="utf-8")
    except (OSError, TypeError):
        return ""


def safe(name, i):
    n = re.sub(r"[^\w.\-]", "_", Path(name).name)[:100] or "file"
    return f"{i}_{n}"


def answer(job, work):
    files = []
    for i, f in enumerate(job["files"]):
        p = work / safe(f["name"], i)
        p.write_text(f["text"], encoding="utf-8")
        files.append(p)
    if job["kind"] == "ends":
        r = dylem(files[0], "ends", "--out", work / "ends.txt", cwd=work)
        return {"verdict": r.get("verdict") or r.get("error", ""), "report": text(r.get("out")) or r.get("error", ""), "files": []}
    if job["kind"] == "port":
        name, to = job["files"][0]["name"], job["to"]
        if name.lower().endswith(".py"):
            # Python: Dylem's clean form is proved equal to the original by Python's rules; the port in the other
            # language is written from that same form (and checked on inputs), so it is small and readable
            plain = work / (Path(name).stem + "_proved.py")
            r = dylem(files[0], "clean", "--out", plain, cwd=work)
            proof = dylem(files[0], "same", "--with", plain, "--out", work / "same.txt", cwd=work) if r.get("code") == 0 and plain.exists() else r
            kind = {"python": "clean", "c": "clean-c", "js": "clean-js", "rust": "clean-rust"}[to]
            out = plain if to == "python" else work / (Path(name).stem + EXT[to])
            made = r if to == "python" else dylem(files[0], kind, "--out", out, cwd=work)
            check = made.get("check", "")
            v = proof.get("verdict") or proof.get("error", "")
            report = (f"Proved Port of {name} into {to}\n\n1. Dylem's form of the program, in Python ({plain.name}), against your file:\n"
                      + (text(proof.get("out")) or v)
                      + (f"\n2. The {to} port is written from that same form. Behaviour check: {check}\n" if to != "python" else ""))
            files_out = [{"name": plain.name, "text": text(plain)}] + ([{"name": out.name, "text": text(out)}] if to != "python" and out.exists() else [])
            return {"verdict": v, "report": report, "files": files_out}
        out = work / (Path(name).stem + EXT[to])
        r = dylem(files[0], to, "--out", out, cwd=work)
        if r.get("code") != 0 or not out.exists():
            why = r.get("error") or "Dylem could not write this program in " + to
            return {"verdict": "NO ANSWER: " + why, "report": "Proved Port: no answer\n\n" + why + "\n", "files": []}
        s = dylem(files[0], "same", "--with", out, "--out", work / "same.txt", cwd=work)
        report = (f"Proved Port of {name} into {to}\n\nWhat this proves: for compiled programs (C, C++, Rust, Go and others) "
                  "the port is checked on test inputs, but the proof for every input is not built yet, so the "
                  "proof answer below is usually \"not settled\" (never a false \"same\"). Python originals are proved "
                  "in full.\n\n" + (text(s.get("out")) or s.get("error", "")))
        return {"verdict": s.get("verdict") or s.get("error", ""), "report": report, "files": [{"name": out.name, "text": text(out)}]}
    parts, said = [], []
    for k in range(0, len(files), 2):
        s = dylem(files[k], "same", "--with", files[k + 1], "--out", work / f"same{k // 2}.txt", cwd=work)
        v = s.get("verdict") or s.get("error", "")
        said.append(v.split(":")[0].split("\n")[0][:40])
        parts.append(f"Change {k // 2 + 1}: {job['files'][k]['name']} -> {job['files'][k + 1]['name']}\n{text(s.get('out')) or v}")
    head = "Same-Behaviour Review\n" + "\n".join(f"  change {i + 1}: {v}" for i, v in enumerate(said))
    return {"verdict": head, "report": head + "\n\n" + "\n\n".join(parts), "files": []}


def clean(res, work, job):   # the runner's own folders never reach the customer: only their file names
    names = [(safe(f["name"], i), f["name"]) for i, f in enumerate(job["files"])]
    def fix(t):
        for n, v in names:
            t = re.sub(r"[^\s'\"]*[\\/]" + re.escape(n), lambda m: v, t)
        t = t.replace(str(work) + os.sep, "").replace(str(work.resolve()) + os.sep, "")
        return re.sub(r"[A-Za-z]:[\\/]Users[\\/]runneradmin[\\/][^\s'\"]*[\\/]", "", t)
    return {**res, "verdict": fix(res.get("verdict", "")), "report": fix(res.get("report", ""))}


def main():
    for _ in range(20):   # a few requests per run; the next run goes on
        job = call("/runner/next")
        if not job:
            print("queue empty", flush=True)
            return
        print(f"{job['id']}: {job['kind']}", flush=True)
        with tempfile.TemporaryDirectory() as t:
            try:
                res = clean(answer(job, Path(t)), Path(t), job)
            except Exception as e:   # our side failed: the service retries it (3 tries), never counts it as delivered
                print(f"{job['id']}: runner problem ({type(e).__name__})", flush=True)
                call("/runner/done", {"id": job["id"], "ok": False, "why": f"{type(e).__name__}: {str(e)[:150]}"})
                continue
        print(f"{job['id']}: {call('/runner/done', {'id': job['id'], 'ok': True, 'result': res})['status']}", flush=True)


if __name__ == "__main__":
    main()
