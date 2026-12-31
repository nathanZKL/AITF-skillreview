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
