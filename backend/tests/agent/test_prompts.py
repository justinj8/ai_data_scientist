from adsci.agent.prompts import build_system_prompt


def test_headline_rule_present(session):
    assert "one-sentence headline in bold" in build_system_prompt(session, [])


def test_kernel_note_only_when_kernel_is_new(session):
    assert "kernel was restarted" not in build_system_prompt(session, [])
    session.questions.append(object())
    session.kernel = None
    assert "kernel was restarted" in build_system_prompt(session, [])


RULE = ('- When a combined dataset already joins the tables a question needs, query it (source "combined") instead of '
        "joining in Python.")


def test_prompt_lists_combined_recipe_and_rule(settings):
    from adsci.app.sessions import SessionManager
    from adsci.combine.recipe import Recipe
    from tests.combine.conftest import (
        RECIPE_ORDERS_SUMMED_JOIN_TARGETS,
        RECIPE_STACK_2025_SHEET_AND_2024_DB,
        sample_workspace,
    )

    mgr = SessionManager(settings)
    s = sample_workspace(mgr)
    d = s.combine.create(Recipe.model_validate(RECIPE_ORDERS_SUMMED_JOIN_TARGETS))
    s.combine.create(Recipe.model_validate(RECIPE_STACK_2025_SHEET_AND_2024_DB))
    prompt = build_system_prompt(s, [])
    assert RULE in prompt
    stamp = d.snapshots[0].taken_at.strftime("%Y-%m-%d %H:%M UTC")
    want = ("orders + targets: orders where order_date between 2025-01-01 and 2025-12-31, summed per month and "
            "region, joined to retail_workbook__targets on order_date_month = month and region (all orders kept); "
            f"snapshot {stamp}")
    assert f"  {want}" in prompt
    section = prompt.split("Source `combined`", 1)[1]
    assert section.lstrip(" —").startswith("combined, SQL dialect: duckdb")
    assert "- orders_targets, ~48 rows: order_date_month" in section
    assert ("orders 2024 and 2025: retail_workbook__orders_2025 stacked with orders where order_date between "
            "2024-01-01 and 2024-12-31; snapshot ") in section
    mgr.close_all()


def test_prompt_rule_is_always_present(session):
    assert RULE in build_system_prompt(session, [])


def test_describe_never_waits_for_the_workspace_lock(settings):
    """The prompt is built while a save may hold the workspace lock for a long database pull."""
    import threading

    from adsci.app.sessions import SessionManager
    from adsci.combine.recipe import Recipe
    from tests.combine.conftest import RECIPE_ORDERS_SUMMED_JOIN_TARGETS, sample_workspace

    mgr = SessionManager(settings)
    s = sample_workspace(mgr)
    s.combine.create(Recipe.model_validate(RECIPE_ORDERS_SUMMED_JOIN_TARGETS))
    held, release = threading.Event(), threading.Event()

    def hold():
        with s.combine._lock:
            held.set()
            release.wait(30)

    t = threading.Thread(target=hold)
    t.start()
    try:
        assert held.wait(5)
        done: list[dict] = []
        reader = threading.Thread(target=lambda: done.append(s.combine.describe()))
        reader.start()
        reader.join(5)
        assert done and "orders_targets" in done[0], "describe() blocked on the workspace lock"
        assert "orders + targets: " in build_system_prompt(s, [])
    finally:
        release.set()
        t.join()
        mgr.close_all()
