"""Each plugin's own structure test, run on a planted offender in a checkout under a folder named `build`: the folder
a checkout sits in must not decide whether the test looks at its files."""
import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(params=["talk", "pages"])
def planted(request, tmp_path):
    real = ROOT / "plugins" / request.param
    root = tmp_path / "build" / "plugins" / request.param
    copy = root / "skills" / "tests" / "test_plugin_structure.py"
    copy.parent.mkdir(parents=True)
    copy.write_text((real / "skills" / "tests" / "test_plugin_structure.py").read_text())
    (root / ".claude-plugin").mkdir()
    (root / ".claude-plugin" / "plugin.json").write_text((real / ".claude-plugin" / "plugin.json").read_text())
    (root.parent / "other").mkdir()
    (root / "skills" / "reach.py").write_text("P = 'plugins/other/x.py'\n")
    (root / "hooks").mkdir()
    (root / "hooks" / "hooks.json").write_text(json.dumps(
        {"hooks": {"SessionStart": [{"hooks": [{"command": 'sh "${CLAUDE_PLUGIN_ROOT}/hooks/gone.sh"'}]}]}}))
    spec = importlib.util.spec_from_file_location("planted_structure", copy)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_a_reach_into_another_plugin_is_seen_in_a_checkout_under_build(planted):
    with pytest.raises(AssertionError, match="reach.py"):
        planted.test_no_skill_reaches_into_a_folder_outside_this_plugin()


def test_a_hook_with_no_script_is_seen_in_a_checkout_under_build(planted):
    with pytest.raises(AssertionError, match="gone.sh"):
        planted.test_every_hook_command_names_a_script_that_exists()
