"""Run versioned control-plane migrations."""

from __future__ import annotations

import os
import sys

from alembic import command
from alembic.config import Config


def main() -> None:
    revision = sys.argv[1] if len(sys.argv) > 1 else "upgrade"
    config = Config(os.getenv("ALEMBIC_CONFIG", "alembic.ini"))
    if revision == "upgrade":
        command.upgrade(config, "head")
    elif revision == "downgrade":
        command.downgrade(config, "-1")
    else:
        raise SystemExit(f"unsupported migration command: {revision}")


if __name__ == "__main__":
    main()
