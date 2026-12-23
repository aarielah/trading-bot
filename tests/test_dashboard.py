from pathlib import Path

from streamlit.testing.v1 import AppTest

from bot import config


def test_dashboard_renders_in_demo_mode(monkeypatch, cfg):
    monkeypatch.setattr(config, "load_config", lambda *a, **k: cfg)
    app = AppTest.from_file(str(Path(__file__).parent.parent / "dashboard.py"), default_timeout=90).run()
    assert not app.exception
    assert len(app.tabs) == 5
    next(b for b in app.button if b.label == "Run backtest").click().run()
    assert not app.exception
