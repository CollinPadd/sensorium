"""Command line: the operator's half of the protocol.

The agent files requests and schedules wakes; the person approves, denies,
runs the loop, and reads what the agent noticed. Nothing here needs API
credentials except ``wake`` and ``run``.
"""

from __future__ import annotations

import argparse
import sys
import time

from sensorium import __version__
from sensorium.config import Config
from sensorium.observations import summarize


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(
        prog="sensorium", description="An agent harness for devices that grow their own senses."
    )
    p.add_argument("--version", action="version", version=f"sensorium {__version__}")
    p.add_argument("--root", help="state directory (default: $SENSORIUM_ROOT or ./var)")
    p.add_argument(
        "--sim-elapsed",
        type=float,
        default=None,
        metavar="SECS",
        help="pretend the simulated world started SECS ago (>=180 makes the dongle present)",
    )
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("init", help="create the state directory and print status")
    sub.add_parser("status", help="sensors, transports, memory, requests, wakes, spend")

    w = sub.add_parser("wake", help="run one wake now (needs API credentials)")
    w.add_argument("--nudge", help="a note from you, shown to the agent this wake")
    w.add_argument("--intent", help="override the intent for this wake")

    r = sub.add_parser("run", help="fire wakes as they come due, forever")
    r.add_argument("--poll", type=float, default=30.0, help="seconds between checks when idle")
    r.add_argument("--max-wakes", type=int, default=None)

    rq = sub.add_parser("requests", help="see and decide capability requests")
    rqs = rq.add_subparsers(dest="rcmd", required=True)
    rl = rqs.add_parser("list")
    rl.add_argument("--status", choices=["open", "approved", "denied", "fulfilled", "withdrawn"])
    for name in ("approve", "deny"):
        x = rqs.add_parser(name)
        x.add_argument("id")
        x.add_argument("--note", default="")

    o = sub.add_parser("observe", help="query recorded observations")
    o.add_argument("--kind", default="", help="kind prefix, e.g. env.")
    o.add_argument("--entity", default="")
    o.add_argument("--hours", type=float, default=24.0)
    o.add_argument("--limit", type=int, default=40)

    d = sub.add_parser("discover", help="enumerate endpoints on available transports")
    d.add_argument("--timeout", type=float, default=5.0)

    mt = sub.add_parser("material", help="things you leave for the agent to find")
    mts = mt.add_subparsers(dest="mcmd", required=True)
    mta = mts.add_parser("add", help="copy a file into the material directory")
    mta.add_argument("path", nargs="+")
    mts.add_parser("list", help="what is in there, and what has been surfaced")

    sub.add_parser("adapters", help="list installed adapters")
    sub.add_parser("wakes", help="list pending wakes")
    sub.add_parser("memory", help="print all memory tiers")

    wt = sub.add_parser("watches", help="list the conditions the agent set for itself")
    wt.add_argument("--all", action="store_true", help="include retired watches")

    args = p.parse_args(argv)
    cfg = Config()
    if args.root:
        from pathlib import Path

        cfg.root = Path(args.root)

    # Import here so `--help` and the offline commands stay fast.
    from sensorium.agent.runtime import Runtime

    rt = Runtime(cfg, sim_elapsed=args.sim_elapsed)
    try:
        return _dispatch(args, rt)
    finally:
        rt.close()


def _dispatch(args: argparse.Namespace, rt) -> int:  # type: ignore[no-untyped-def]
    if args.cmd in ("init", "status"):
        print(rt.status_text())
        print(f"\n## material\n  {rt.config.material_dir.resolve()}")
        print("  things you leave for it to find; one is surfaced each wake")
        print(f"\n## provisioner\n  {rt.config.provisioner_path.resolve()}")
        print("  your standing note to the agent -- edit between wakes, read on every wake")
        return 0

    if args.cmd == "wake":
        wake = None
        if args.intent:
            wake = rt.wakes.schedule(args.intent, in_secs=-1)
        else:
            due = rt.wakes.due()
            wake = due[0] if due else None
        print(rt.wake(wake, nudge=args.nudge).render())
        return 0

    if args.cmd == "run":
        print(f"sensorium {__version__} running; state in {rt.config.root.resolve()}", flush=True)
        try:
            rt.run_forever(poll_secs=args.poll, max_wakes=args.max_wakes)
        except KeyboardInterrupt:
            print("\nstopped")
        return 0

    if args.cmd == "material":
        import json
        import shutil
        from pathlib import Path

        root = rt.config.material_dir
        root.mkdir(parents=True, exist_ok=True)
        if args.mcmd == "add":
            for raw in args.path:
                src = Path(raw)
                if not src.is_file():
                    print(f"not a file: {src}")
                    return 1
                shutil.copy2(src, root / src.name)
                print(f"added {src.name}")
            return 0
        try:
            seen = json.loads(rt.config.material_ledger.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            seen = {}
        files = [p for p in sorted(root.rglob("*")) if p.is_file() and not p.name.startswith(".")]
        if not files:
            print(f"nothing in {root.resolve()}")
            print("drop anything in: a recording, an archive, someone else's data, a page of text")
            return 0
        for f in files:
            rel = f.relative_to(root).as_posix()
            when = seen.get(rel)
            stamp = time.strftime("%Y-%m-%d %H:%M", time.localtime(when)) if when else "never"
            print(f"  {rel}  {f.stat().st_size}B  surfaced: {stamp}")
        return 0

    if args.cmd == "requests":
        if args.rcmd == "list":
            reqs = rt.requests.list(args.status)
            print("\n\n".join(r.render() for r in reqs) if reqs else "no requests")
            return 0
        try:
            req = rt.requests.decide(args.id, approve=(args.rcmd == "approve"), note=args.note)
        except (KeyError, ValueError) as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
        print(req.render())
        return 0

    if args.cmd == "observe":
        since = time.time() - args.hours * 3600 if args.hours > 0 else None
        rows = rt.observations.query(
            kind_prefix=args.kind or None, entity=args.entity or None, since=since, limit=args.limit
        )
        print(summarize(rows, limit=len(rows)))
        return 0

    if args.cmd == "discover":
        for e in rt.discover(timeout=args.timeout):
            import json

            print(f"{e.id}\n    {json.dumps(e.descriptor, default=str)[:300]}")
        return 0

    if args.cmd == "adapters":
        from sensorium.sensors.synthesized import AdapterSensor

        ads = [s for s in rt.sensors.all() if isinstance(s, AdapterSensor)]
        print("\n".join(s.describe() for s in ads) if ads else "no adapters installed")
        return 0

    if args.cmd == "wakes":
        ws = rt.wakes.pending()
        if not ws:
            print("no pending wakes")
        for w in ws:
            when = time.strftime("%Y-%m-%d %H:%M", time.localtime(w.fire_at))
            rec = f"  every {w.recur_secs / 3600:g}h" if w.recur_secs else ""
            print(f"{w.id}  {when}{rec}\n    {w.intent}")
        return 0

    if args.cmd == "memory":
        print(rt.memory.render())
        return 0

    if args.cmd == "watches":
        ws = rt.watches.list(active_only=not args.all)
        print("\n\n".join(w.render() for w in ws) if ws else "no watches")
        return 0

    return 2


if __name__ == "__main__":
    sys.exit(main())
