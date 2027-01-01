"""Run one private game server or a single isolated AI test on loopback."""
import argparse
import asyncio
import msvcrt
import os
from pathlib import Path
import sys
import traceback

from games.catalog import read_games, session_caches
from games.host import Host
from games.pool import Pool
from games.session import Session

RUNTIME = Path(os.environ['LOCALAPPDATA'])/'RemoteLive'


async def serve(pool, shutdown):
    tasks = {}
    try:
        while not (RUNTIME/'stop').exists():
            games = read_games()
            pool.caches.update(session_caches(games))
            for route, config in games.items():
                previous = tasks.get(route)
                if previous and not previous.done():
                    continue
                if previous and previous.exception():
                    print('Session failed:', route, flush=True)
                    traceback.print_exception(previous.exception())
                session = Session(Host(route, config), pool)
                tasks[route] = asyncio.create_task(session.serve(shutdown), name=route)
            await asyncio.sleep(2)
    finally:
        shutdown.set()
        await asyncio.gather(*tasks.values(), return_exceptions=True)


def main():
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--ai', metavar='ROUTE')
    mode.add_argument('--private', action='store_true')
    args = parser.parse_args()
    games = read_games()
    pool = Pool(RUNTIME, session_caches(games))
    shutdown = asyncio.Event()
    if args.private:
        asyncio.run(serve(pool, shutdown))
        return

    if args.ai not in games:
        sys.exit('Unknown game')
    host = Host(args.ai, games[args.ai], ai=True)
    if host.cache.resolve() != host.cache:
        sys.exit('Redirected AI cache')
    host.cache.mkdir(parents=True, exist_ok=True)
    with (host.cache/'server.lock').open('a+b') as lock:
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except PermissionError:
            sys.exit('AI session already in use: '+args.ai)
        asyncio.run(Session(host, pool).serve(shutdown))


if __name__ == '__main__':
    try:
        main()
    except KeyboardInterrupt:
        pass
