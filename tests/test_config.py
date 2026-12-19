"""Settings survive invisible pasted characters (the first daily run failed on one)."""
import os, sys, tempfile, urllib.request
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from pipeline import config  # noqa: E402


def main():
    assert config.clean_value("\ufeffboaz@example.nl\u200b ") == "boaz@example.nl"
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "settings.env"
        p.write_text("CONTACT=\ufeff\u00a0test-contact@example.nl\n", encoding="utf-8")
        os.environ.pop("CONTACT", None)
        config._load_settings_file(p)
        assert os.environ["CONTACT"] == "test-contact@example.nl", repr(os.environ["CONTACT"])
    ua = f"X (+mailto:\ufeffa@b.nl)".encode("ascii", "ignore").decode()
    urllib.request.Request("http://example.org", headers={"User-Agent": ua})   # must not raise
    assert config.USER_AGENT.isascii()
    # importing with a real data/settings.env next to it (the admin crashed on this once)
    import shutil, subprocess
    with tempfile.TemporaryDirectory() as d:
        shutil.copytree(Path(__file__).resolve().parents[1] / "pipeline", Path(d) / "pipeline")
        (Path(d) / "data").mkdir()
        (Path(d) / "data" / "settings.env").write_text("CONTACT=\ufeffx@y.nl\n", encoding="utf-8")
        env = {k: v for k, v in os.environ.items() if k != "CONTACT"}
        out = subprocess.run([sys.executable, "-c", "from pipeline import config; print(config.CONTACT)"],
                             cwd=d, env=env, capture_output=True, text=True)
        assert out.returncode == 0 and out.stdout.strip() == "x@y.nl", out.stderr
    print("all config tests passed")


if __name__ == "__main__":
    main()
