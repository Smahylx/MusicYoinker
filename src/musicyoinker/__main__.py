"""Allow launching MusicYoinker via `python -m musicyoinker`."""

from __future__ import annotations

from musicyoinker.app import main

if __name__ == "__main__":
    raise SystemExit(main())
