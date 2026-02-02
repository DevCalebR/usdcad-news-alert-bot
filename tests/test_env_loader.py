import os

from usdcad_alerts.env_loader import load_dotenv


def test_load_dotenv_sets_missing(monkeypatch, tmp_path):
    env_path = tmp_path / ".env"
    env_path.write_text("TE_API_KEY=from_file\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("TE_API_KEY", raising=False)

    load_dotenv()

    assert os.getenv("TE_API_KEY") == "from_file"


def test_load_dotenv_does_not_override(monkeypatch, tmp_path):
    env_path = tmp_path / ".env"
    env_path.write_text("TE_API_KEY=from_file\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TE_API_KEY", "from_shell")

    load_dotenv()

    assert os.getenv("TE_API_KEY") == "from_shell"
