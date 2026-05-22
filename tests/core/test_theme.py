from war3_tool.core.theme import ThemeMode, build_stylesheet


def test_build_stylesheet_substitutes_theme_tokens() -> None:
    stylesheet = build_stylesheet(ThemeMode.DARK)

    assert "$text" not in stylesheet
    assert "#0f172a" in stylesheet
