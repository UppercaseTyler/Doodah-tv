"""Mac bundle entry point. Helpers run without starting a second editor."""
import os
from pathlib import Path
import sys


if __name__ == "__main__":
    bundle = Path(sys._MEIPASS)
    os.environ["PATH"] = os.pathsep.join([
        str(bundle / "helpers"), os.environ.get("PATH", "/usr/bin:/bin"),
        "/opt/homebrew/bin", "/usr/local/bin", str(Path.home() / ".deno/bin"),
    ])
    if sys.argv[1:2] == ["--worker"]:
        from zookeeper.worker import run
        run()
    elif sys.argv[1:2] == ["--extract"]:
        import yt_dlp
        yt_dlp.main(sys.argv[2:])
    else:
        from zookeeper.__main__ import main
        main()
