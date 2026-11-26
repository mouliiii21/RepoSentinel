"""Run the server: `python -m reposentinel.api`."""

import argparse
import asyncio
import sys

import uvicorn

from reposentinel.api.app import create_app


def main() -> None:
    """Start uvicorn.

    The server runs inside `asyncio.run`, because the tools start subprocesses and on Windows only
    the default Proactor loop can do that. Some uvicorn modes select a different loop.
    """
    parser = argparse.ArgumentParser(prog="reposentinel-api")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    config = uvicorn.Config(
        create_app(),
        host=args.host,
        port=args.port,
        log_level="warning",
        # An open event stream would otherwise hold up Ctrl+C until its run ends.
        timeout_graceful_shutdown=2,
    )
    print(f"RepoSentinel is running at http://{args.host}:{args.port} (Ctrl+C to stop)", flush=True)
    try:
        asyncio.run(uvicorn.Server(config).serve())
    except KeyboardInterrupt:
        sys.exit(0)


if __name__ == "__main__":
    main()
