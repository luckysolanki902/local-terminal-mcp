import sys

from cmdjet.__main__ import main

if __name__ == "__main__":
    raise SystemExit(main(["--lite", *sys.argv[1:]]))
