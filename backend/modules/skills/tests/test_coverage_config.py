from modules.ai.services import _get_config


def test_the_match_prompt_asks_for_a_verbatim_assessment_quote():
    prompt = _get_config()["prompts"]["syllabus_skill_match"]
    schema = prompt["json_schema"]

    assert schema["properties"]["assessment_quote"] == {
        "type": "string",
        "maxLength": 300,
    }
    assert set(schema["required"]) == {"status", "quote", "assessment_quote"}
    assert "assessment_quote" in prompt["instructions"]


def test_the_prompt_hash_changes_with_the_prompt(monkeypatch):
    from modules.ai import services

    config = _get_config()
    before = services.prompt_sha("syllabus_skill_match")
    assert before == services.prompt_sha("syllabus_skill_match")
    assert len(before) == 64

    prompt = dict(config["prompts"]["syllabus_skill_match"])
    prompt["instructions"] += "\nOne more rule."
    prompts = {**config["prompts"], "syllabus_skill_match": prompt}
    monkeypatch.setattr(services, "_config", {**config, "prompts": prompts})

    assert services.prompt_sha("syllabus_skill_match") != before
