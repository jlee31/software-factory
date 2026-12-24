import pytest
from factory.config import ConfigError
from factory.integrations.tasks import parse_task
from factory.workers.prompts import PREAMBLE, implement_prompt, load_agent_systems


def test_implement_prompt_has_preamble_and_task():
    task = parse_task("a", "- Acceptance criteria: yes")
    prompt = implement_prompt(task, "work mode")
    assert prompt.startswith(PREAMBLE) and task.text in prompt and "work mode" in prompt


def test_missing_agent_systems_file_errors(tmp_path):
    with pytest.raises(ConfigError, match="modes/work/SKILL.md"):
        load_agent_systems(tmp_path)


def test_review_criteria_are_json():
    import json
    from factory.workers.prompts import review_prompt
    task = parse_task("t", r"- Acceptance criteria: match \d+")
    assert json.dumps(task.acceptance_criteria) in review_prompt(task, "", "")
