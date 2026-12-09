"""
system_prompt.py unit tests: MDDOAI's system prompt. The declared tools
this prompt refers to live in tools/ (see test_tools.py); add_page_to_docs's
own real behavior is tested in cicd_platform_builder's own test suite,
alongside the real logic backing it.
"""
import system_prompt


def test_system_prompt_lists_every_stage_in_order_with_its_description():
    prompt = system_prompt.get_system_prompt_template()

    assert "through 7 fixed stages" in prompt
    assert "1. docs: fetches the platform's real documentation" in prompt
    assert "7. generation: actually runs the real ATL transformation and Acceleo template to produce the real generated CI/CD configuration." in prompt


def test_system_prompt_has_a_current_stage_placeholder_to_fill_in():
    prompt = system_prompt.get_system_prompt_template()

    assert "{current_stage}" in prompt
    formatted = prompt.format(current_stage="atl")
    assert "is: atl" in formatted


def test_system_prompt_tells_the_model_about_versions_and_the_platform_tools():
    prompt = " ".join(system_prompt.get_system_prompt_template().split())

    assert "output_filename or version when the human gave them" in prompt
    assert "list_platforms" in prompt and "purge_platform" in prompt
    assert "only when the human clearly asked" in prompt
