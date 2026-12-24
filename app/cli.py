"""Command-line helpers for the job queue. Run them while the app is
running (it does the actual work); they only read the database or add jobs.

    python -m app.cli queue                   what's queued and running, and measured model speeds
    python -m app.cli songs                   every separated song, and the state of each step
    python -m app.cli steps                   the separation steps and the model each one uses
    python -m app.cli queue-missing [STEP…]   queue every missing/outdated step for every song

queue-missing with no step names queues all of them: songs separated with
an older instrument model get re-separated (adds guitar and piano), and
every song gets the optional splits (drum kit, lead/backing vocals). Jobs
run one at a time, in the order queued. Safe to run twice: a step already
waiting isn't added again.
"""
from __future__ import annotations

import argparse

from . import db, jobs
from .separation import STEPS

# Most useful first: the drum split fixes the drum MIDI and is quicker
# than the others (still roughly 10 minutes of work per minute of song on a
# laptop CPU); re-separating instruments adds guitar and piano; the vocal
# split takes about as long as the original vocal separation.
DEFAULT_ORDER = ["drum_kit", "instruments", "vocal_layers", "vocals"]


def _done_uploads() -> list[dict]:
    return db.fetch_all("SELECT id, original_filename FROM uploads WHERE status = 'done' ORDER BY id")


def cmd_queue(_args) -> None:
    rows = jobs.list_jobs()
    if not rows:
        print("Nothing queued or running.")
    for j in rows:
        what = j["step"] or j["kind"]
        print(f"#{j['id']:<5} {j['status']:<8} upload {j['upload_id']:<4} {what:<13} {j['original_filename']}"
              + (f"  — {j['progress']}" if j["progress"] else ""))
    speeds = jobs.speed_estimates()
    if speeds:
        print("\nMeasured speed on this machine (seconds of work per second of audio):")
        for model, ratio in sorted(speeds.items()):
            print(f"  {ratio:6.2f}×  {model}")


def cmd_steps(_args) -> None:
    for step in STEPS.values():
        source = f"splits {step.source}" if step.source else "reads the song"
        kind = "optional" if step.optional else "always"
        print(f"{step.name:<13} {kind:<8} {source:<15} {step.model}")
        print(f"{'':<13} {step.description}")


def cmd_songs(_args) -> None:
    for u in _done_uploads():
        states = jobs.step_states(u["id"])
        summary = ", ".join(f"{name}={s['state']}" for name, s in states.items())
        print(f"#{u['id']:<4} {u['original_filename'][:50]:<50} {summary}")


def cmd_queue_missing(args) -> None:
    wanted = args.steps or DEFAULT_ORDER
    unknown = [s for s in wanted if s not in STEPS]
    if unknown:
        raise SystemExit(f"Unknown step(s): {', '.join(unknown)}. Known: {', '.join(STEPS)}")
    uploads = _done_uploads()
    states = {u["id"]: jobs.step_states(u["id"]) for u in uploads}
    todo = {(u["id"], s) for u in uploads for s in wanted
            if states[u["id"]][s]["state"] in ("missing", "outdated", "error")}
    # A split of a stem that's about to be re-made would only be thrown
    # away (drums re-separated -> the old drum-kit split is stale), so it
    # waits until after the step that re-makes its source.
    makers = {name: step.name for step in STEPS.values() for name in step.outputs.values()}
    deferred = {(uid, s) for uid, s in todo if STEPS[s].source and (uid, makers[STEPS[s].source]) in todo}

    added = 0
    # Step by step across all songs (not song by song), so every song gets
    # the quick drum split before any song starts an hour-long re-separation.
    for phase in (todo - deferred, deferred):
        for step in wanted:
            for u in uploads:
                if (u["id"], step) in phase:
                    job_id = jobs.enqueue(u["id"], "step", step)
                    print(f"queued job #{job_id}: {step} for #{u['id']} {u['original_filename']}")
                    added += 1
    print(f"{added} job(s) queued. The server works through them one at a time.")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="command", required=True)
    sub.add_parser("queue", help="what's queued and running").set_defaults(func=cmd_queue)
    sub.add_parser("songs", help="each song's steps").set_defaults(func=cmd_songs)
    sub.add_parser("steps", help="the steps and their models").set_defaults(func=cmd_steps)
    q = sub.add_parser("queue-missing", help="queue missing/outdated steps for every song")
    q.add_argument("steps", nargs="*", help=f"step names (default: {' '.join(DEFAULT_ORDER)})")
    q.set_defaults(func=cmd_queue_missing)
    args = ap.parse_args()
    db.init_schema()
    args.func(args)


if __name__ == "__main__":
    main()
