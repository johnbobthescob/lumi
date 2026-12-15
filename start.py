import sys

if __name__ == "__main__":
    if "--practice" in sys.argv:
        from windfall.practice import practice

        sys.exit(practice())
    from windfall.app import main

    sys.exit(main())
