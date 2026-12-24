"""Start the musicmod web app:

    venv/bin/python -m app                # http://127.0.0.1:8000/
    venv/bin/python -m app --port 8001

It serves to this computer only. --host 0.0.0.0 would let other devices on
your network open it too, but there is no login, so anyone on that network
could then use it: only do that on a network you trust.
"""
import argparse

import uvicorn


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m app", description="Start the musicmod web app.")
    parser.add_argument("--host", default="127.0.0.1", help="address to listen on (default: this computer only)")
    parser.add_argument("--port", type=int, default=8000, help="port (default: 8000)")
    args = parser.parse_args()
    print(f"musicmod: open http://{'127.0.0.1' if args.host in ('0.0.0.0', '::') else args.host}:{args.port}/ "
          "in your browser. Press Ctrl+C to stop.", flush=True)
    uvicorn.run("app.main:app", host=args.host, port=args.port)


if __name__ == "__main__":
    main()
