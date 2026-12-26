"""python -m avault serve | worker | reset-password NAME"""
import asyncio
import getpass
import os
import sys

from . import auth, config, db, library


async def serve() -> None:
    import uvicorn
    from . import api, content
    options = dict(host="0.0.0.0", log_level="warning", proxy_headers=False, server_header=False)
    servers = [uvicorn.Server(uvicorn.Config(api.app, port=int(os.environ.get("PORT", "8480")), **options)),
               uvicorn.Server(uvicorn.Config(content.app, port=int(os.environ.get("CONTENT_LISTEN", "8481")), **options))]
    print("A-Vault ready", flush=True)
    tasks = [asyncio.create_task(s.serve()) for s in servers]
    await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    for s in servers:
        s.should_exit = True
    await asyncio.gather(*tasks)


def main() -> None:
    command = sys.argv[1] if len(sys.argv) > 1 else "serve"
    db.init()
    if command == "serve":
        library.seed_cards()
        if not (config.LIBRARY / "library.xml").exists():
            from . import zims
            zims.write_library()
        asyncio.run(serve())
    elif command == "worker":
        from . import worker
        worker.main()
    elif command == "reset-password" and len(sys.argv) == 3:
        if not db.row("SELECT 1 FROM users WHERE name=?", (sys.argv[2],)):
            sys.exit("No account has that name.")
        password = getpass.getpass("New password (10 characters or more): ")
        if len(password) < 10:
            sys.exit("Too short.")
        db.run("UPDATE users SET password=? WHERE name=?", (auth.hash_password(password), sys.argv[2]))
        db.run("DELETE FROM sessions WHERE user_id=(SELECT id FROM users WHERE name=?)", (sys.argv[2],))
        print("Password changed.")
    else:
        sys.exit(__doc__)


main()
