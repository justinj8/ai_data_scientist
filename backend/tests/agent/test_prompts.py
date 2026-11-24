from adsci.agent.prompts import build_system_prompt


def test_headline_rule_present(session):
    assert "one-sentence headline in bold" in build_system_prompt(session, [])


def test_kernel_note_only_when_kernel_is_new(session):
    assert "kernel was restarted" not in build_system_prompt(session, [])
    session.questions.append(object())
    session.kernel = None
    assert "kernel was restarted" in build_system_prompt(session, [])
