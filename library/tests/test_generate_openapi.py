import json
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LANGUAGE_SLOT = "infrastructure/cli/language"


def test_a_product_without_services_has_an_empty_contract(tmp_path: Path) -> None:
    shutil.copytree(ROOT / LANGUAGE_SLOT, tmp_path / LANGUAGE_SLOT)
    (tmp_path / "services").mkdir()

    generated = subprocess.run(
        [f"{LANGUAGE_SLOT}/generate-openapi"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )

    assert generated.returncode == 0, generated.stderr
    assert json.loads(generated.stdout) == {
        "openapi": "3.1.0",
        "info": {"title": "Unified API", "version": "0.1.0"},
        "paths": {},
    }
