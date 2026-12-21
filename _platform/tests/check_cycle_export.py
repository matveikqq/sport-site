#!/usr/bin/env python3
"""Offline regression: python3 test_cycle_export.py [path/to/sport-cycle.yml].
Two temporary clones, local Git only; external calls replaced by shell functions.
"""
import os
import pathlib
import re
import subprocess
import sys
import tempfile
import textwrap

Path = pathlib.Path
workflow = Path(sys.argv[1] if len(sys.argv) > 1 else ".github/workflows/sport-cycle.yml")
body_raw = workflow.read_text().split("      - name: Run 5-hour loop", 1)[1].split("run: |", 1)[1]
body = textwrap.dedent(re.split(r"\n      - name: ", body_raw, maxsplit=1)[0])
# macOS ships Bash 3: emulate only the stage counter indices for the local test.
if int(subprocess.check_output(["bash", "-c", 'echo "$BASH_VERSINFO"'])) < 4:
    counters = re.findall(r"\[(\w+)\]=0", body.split("tg_note()", 1)[0])
    body = "\n".join(f"{key}={i}" for i, key in enumerate(counters)) + "\n" + body.replace("declare -A FAILS", "declare -a FAILS")
    print("Bash 3: indexed stage counters (no change to workflow file).", flush=True)

mocks = r"""
set -e
date() {
  case "$1" in
    +%s) echo $(( (i - 1) * 300 ));;
    +%H) echo 15;;
    +%Y-%m-%d) echo 2026-12-13;;
    *) echo "2026-12-13 15:00:00";;
  esac
}
sleep() { echo "sleep:$1" >> "$TRACE"; }
curl() { echo unexpected-curl >> "$TRACE"; return 1; }
git() {
  if [ "$1" = pull ] && [ -n "$(command git status --porcelain)" ]; then echo dirty-pull >> "$TRACE"; fi
  if [ "$1" = push ]; then
    expected="$(tail -n1 _data/log)/$(cat _platform/ver)"
    if [ "$(cat index.html)" != "$expected" ] || [ "$(cat _bot/screens.json)" != "$expected" ]; then
      echo partial-push >> "$TRACE"
      return 1
    fi
    echo "push:$i:$expected" >> "$TRACE"
  fi
  command git "$@"
}
python() {
  case "$*" in
    "-m sport.run tick")
      echo "tick:$i" >> "$TRACE"; echo "$i" >> _data/log;;
    "-m sport.run settle")
      echo "settle:$i" >> "$TRACE";;
    "-m sport.run tick --closing-only")
      echo "closing:$i" >> "$TRACE"
      if [ "$i" = 60 ]; then echo "$i" >> _data/log; fi;;
    *sport.web.export*)
      echo "web:$i" >> "$TRACE"
      echo "$(tail -n1 _data/log)/$(cat _platform/ver)" > "$5/index.html"
      if [ "$SCENARIO" = permanent ] || { [ "$i" = 1 ] && [ "$SCENARIO" = recover ]; }; then
        echo partial > "$5/index.html"; echo temp > "$5/part.tmp"
        return 42
      fi;;
    *sport.bot.export_screens*)
      echo "bot:$i" >> "$TRACE"; mkdir -p "$(dirname "$5")"
      if [ "$i" = 60 ] && [ "$SCENARIO" = recover ] && [ ! -e "$RUNNER_TEMP/failed-last" ]; then
        touch "$RUNNER_TEMP/failed-last"; echo partial > "$5"
        return 43
      fi
      echo "$(tail -n1 _data/log)/$(cat _platform/ver)" > "$5"
      if [ "$SCENARIO" = recover ] && [ "$i" = 2 ] && [ ! -e "$RUNNER_TEMP/updated" ]; then
        touch "$RUNNER_TEMP/updated"
        (cd ../editor; echo v2 > _platform/ver; echo preserved > note; command git add _platform/ver note
          command git commit -qm concurrent; command git push -q origin main)
      fi;;
    *) echo unexpected-python >> "$TRACE"; return 1;;
  esac
}
"""

def simulate(mode):
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        editor = root / "editor"
        clone = root / "collector"
        remote = root / "origin.git"
        trace = root / "trace"
        sentinel = root / "sport-views.00000000"
        sentinel.mkdir()
        env = dict(PATH=os.environ["PATH"], HOME=str(root), LC_ALL="C", GIT_ALLOW_PROTOCOL="file",
                   GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1",
                   GIT_AUTHOR_EMAIL="offline@localhost", GIT_COMMITTER_EMAIL="offline@localhost",
                   GIT_AUTHOR_NAME="offline", GIT_COMMITTER_NAME="offline",
                   SPORT_DATA=str(clone / "_data"), RUNNER_TEMP=work, TRACE=str(trace), SCENARIO=mode)
        def git(*args, cwd=editor):
            return subprocess.check_output(["git", *args], env=env, cwd=cwd, text=True).strip()
        git("init", "--bare", "-q", "--initial-branch=main", str(remote), cwd=root)
        git("init", "-q", "--initial-branch=main", str(editor), cwd=root)
        git("remote", "add", "origin", str(remote))
        for name in ("_platform/ver", "_data/log", "_data/days/2026-12-13/day.json", "_bot/screens.json",
                     "index.html", ".nojekyll", "bets/index", "day/index", "reports/index", "static/style", "status/index", "tactics/index"):
            p = editor / name
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text("v1\n")
        git("add", ".")
        git("commit", "-qm", "seed")
        git("push", "-q", "origin", "main")
        git("clone", "-q", str(remote), str(clone), cwd=root)
        actual = body if mode == "recover" else body.replace("seq 1 60", "seq 1 3")
        p = subprocess.run(["bash", "-e", "-c", mocks + actual], cwd=clone, env=env,
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=120)
        events = trace.read_text().splitlines()
        assert list(root.glob("sport-views.*")) == [sentinel], "leaked or removed the wrong directory"
        assert not set(events).intersection({"dirty-pull", "partial-push", "unexpected-python", "unexpected-curl"}), p.stdout[-1800:]
        def remote_file(path):
            return git("show", "main:" + path, cwd=remote)
        if mode == "permanent":
            assert p.returncode == 1 and "неопубликованными данными" in p.stdout, p.stdout[-1800:]
            assert remote_file("_data/log") == "v1" and not any(e.startswith("push:") for e in events)
            print("PASS: persistent error signalled, no remote publication.")
            return
        assert p.returncode == 1 and "зафиксированы сбои" in p.stdout, p.stdout[-1800:]
        assert events.count("sleep:300") == 59, events
        for tag, start in (("tick", 1), ("settle", 1), ("closing", 2)):
            assert [e for e in events if e.startswith(tag + ":")] == [f"{tag}:{n}" for n in range(start, 61, 2)], events
        assert "push:2:1/v2" in events and "push:60:60/v2" in events, events
        assert events.count("web:2") == 2 and events.count("bot:60") == 2
        assert remote_file("_data/log").splitlines() == ["v1", *map(str, range(1, 61, 2)), "60"]
        assert remote_file("note") == "preserved"
        assert remote_file("_bot/screens.json") == remote_file("index.html") == "60/v2"
        assert "partial" not in git("log", "-p", "main", "--", "_bot/screens.json", "index.html", cwd=remote)
        assert not git("status", "--porcelain", cwd=clone)
        print("PASS: early web failure, concurrent source change, final bot failure; 30 ticks, 30 settlements, 30 closing passes. No partial data.")

if __name__ == "__main__":
    simulate("recover")
    simulate("permanent")
