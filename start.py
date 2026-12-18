import sys

if __name__ == "__main__":
    if "--mcp" in sys.argv:
        # Model Context Protocol server over stdio for Claude Code / Codex. No Qt.
        from windfall.mcp import main as mcp_main

        sys.exit(mcp_main())
    if "--practice" in sys.argv:
        from windfall.practice import practice

        sys.exit(practice())
    if "--selftest" in sys.argv:
        # Packaging check: load every native piece, write the result to a file.
        import traceback

        out = sys.argv[sys.argv.index("--selftest") + 1]
        try:
            from windfall import elements, ink, instant, launcher, listen, update  # noqa: F401

            loaded = listen.ready() and listen._recognizer(0.6) is not None
            text = f"ok speech_model={'loaded' if loaded else 'not downloaded'}"
        except Exception:  # noqa: BLE001
            text = traceback.format_exc()
        with open(out, "w", encoding="utf-8") as f:
            f.write(text)
        sys.exit(0 if text.startswith("ok") else 1)
    from windfall.app import main

    sys.exit(main())
