"""Dylem proof samples (sales): for a company's public repository, check its last merged changes with Dylem's
"same" and count what is proved: changes proved to keep behaviour exactly, changes proved to change it (with the
input), and the rest (not settled, a difference only read from the code, or a file Dylem cannot build alone). Only public code is read. The public log
shows counts only, never names or results; those go encrypted to the Dylem service."""
import json, os, subprocess, sys, tempfile
from pathlib import Path
from runner import call, DYLEM

EXT = {".c", ".cc", ".cpp", ".rs", ".go", ".py", ".js", ".zig"}
MAX_LINES, MAX_PAIRS, COMMITS, PER_PAIR = 300, 15, 80, 600


def git(*a, cwd):
    return subprocess.run(["git", *a], cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace").stdout


def same(old, new, out):
    try:
        p = subprocess.run([sys.executable, "-m", "xylem", str(old), "same", "--with", str(new), "--out", str(out)], cwd=DYLEM,
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=PER_PAIR,
                           env={**os.environ, "PYTHONPATH": str(DYLEM), "XYLEM_CHECK": "1"})
    except subprocess.TimeoutExpired:
        return "NOT SETTLED: took too long for a sample"
    line = next((l for l in reversed(p.stdout.splitlines()) if l.startswith("RESULT ")), None)
    r = json.loads(line[7:]) if line else {}
    return r.get("verdict") or r.get("error") or "no answer"


def sample(repo, work):
    src = work / "repo"
    subprocess.run(["git", "clone", "-q", "--filter=blob:none", "--single-branch", f"https://github.com/{repo}.git", str(src)],
                   check=True, timeout=900, env={**os.environ, "GIT_TERMINAL_PROMPT": "0"})
    pairs = []
    for c in git("log", "--first-parent", f"-{COMMITS}", "--format=%H", cwd=src).split():
        for row in git("diff", "--name-status", "--no-renames", c + "^1", c, cwd=src).splitlines():
            st, _, name = row.partition("\t")
            if st != "M" or Path(name).suffix.lower() not in EXT: continue
            old, new = git("show", f"{c}^1:{name}", cwd=src), git("show", f"{c}:{name}", cwd=src)
            if old and new and old != new and max(old.count("\n"), new.count("\n")) <= MAX_LINES:
                pairs.append((c, name, old, new))
            if len(pairs) >= MAX_PAIRS: break
        if len(pairs) >= MAX_PAIRS: break
    kept, changed, open_ = [], [], 0
    for i, (c, name, old, new) in enumerate(pairs):
        d = work / f"p{i}"; (d / "old").mkdir(parents=True); (d / "new").mkdir()
        a, b = d / "old" / Path(name).name, d / "new" / Path(name).name
        a.write_text(old, encoding="utf-8"); b.write_text(new, encoding="utf-8")
        v = same(a, b, d / "same.txt")
        print(f"  change {i + 1}/{len(pairs)}: {v.split(':')[0].split(chr(10))[0][:30]}", flush=True)
        if v.startswith("FITS exactly"): kept.append({"commit": c[:10], "file": name})
        elif v.startswith("DOES NOT FIT") and "read from the code" not in v and "not proved" not in v: changed.append({"commit": c[:10], "file": name, "verdict": v[:600]})
        else: open_ += 1
    return {"repo": repo, "checked": len(pairs), "kept": len(kept), "changed": len(changed), "open": open_,
            "kept_examples": kept[:5], "changed_examples": changed[:3]}


def main():
    for _ in range(3):
        t = call("/runner/sample-next")
        if not t:
            print("no samples waiting", flush=True); return
        print("sample: start", flush=True)
        with tempfile.TemporaryDirectory() as w:
            try:
                res = sample(t["repo"], Path(w))
            except Exception as e:
                print(f"sample: problem ({type(e).__name__})", flush=True)
                call("/runner/sample-done", {"company": t["company"], "ok": False}); continue
        print(f"sample: {res['checked']} checked, {res['kept']} kept, {res['changed']} changed, {res['open']} open", flush=True)
        call("/runner/sample-done", {"company": t["company"], "ok": True, "result": res})


if __name__ == "__main__":
    main()
