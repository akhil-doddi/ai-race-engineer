"""The console path must run with no historical telemetry dependencies."""
import subprocess
import sys


def test_console_without_historical_imports(tmp_path):
    code = """
import sys
class RejectHistory:
    def find_spec(self, fullname, path=None, target=None):
        if fullname in ('fastf1', 'src.telemetry.fastf1_replay', 'pandas'):
            raise AssertionError('Unexpected replay import: ' + fullname)
sys.meta_path.insert(0, RejectHistory())
from src.telemetry import udp_listener
udp_listener.UDP_PORT = 0
from src.main import main
main(['--source', 'u', '--mode', 't', '--no-voice', '--transcript', sys.argv[1]])
"""
    result = subprocess.run(
        [sys.executable, "-c", code, str(tmp_path / "race.jsonl")],
        input="quit\n", capture_output=True, text=True, timeout=20,
    )
    assert result.returncode == 0, result.stderr
    assert "Console UDP" in result.stdout
    assert "Simulator mode" not in result.stdout


def test_replay_cannot_fall_back_to_simulator():
    result = subprocess.run(
        [sys.executable, "-m", "src.main", "--source", "f"],
        input="quit\n", capture_output=True, text=True, timeout=20,
    )
    assert result.returncode == 2
    assert "invalid choice" in result.stderr
    assert "Simulator mode" not in result.stdout
