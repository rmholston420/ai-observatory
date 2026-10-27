#!/usr/bin/env python3
"""Print the live AO DB URL, sourced at runtime from the ao_pg container env.

Usage: export AIO_DATABASE_URL="$(python3 ops/db_url.py)"

The password is read from the container's POSTGRES_PASSWORD env var at call
time — never hardcoded in prompts, scripts, or conversation.
"""

import subprocess


def main() -> None:
    def envvar(name: str) -> str:
        out = subprocess.run(
            ["docker", "exec", "ao_pg", "printenv", name],
            check=True,
            capture_output=True,
            text=True,
        )
        value = out.stdout.strip()
        if not value:
            raise SystemExit(f"ao_pg env var {name} is empty")
        return value

    user = envvar("POSTGRES_USER")
    password = envvar("POSTGRES_PASSWORD")
    database = envvar("POSTGRES_DB")
    print(f"postgresql+psycopg://{user}:{password}@172.17.0.1:8402/{database}")


if __name__ == "__main__":
    main()
