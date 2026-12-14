from box_agent.tools.setup import build_sandbox_info_prompt


def test_docx_readback_guidance_routes_tracked_changes_to_pandoc():
    """python-docx skips w:ins / w:delText, so readback needs pandoc for revisions."""
    text = build_sandbox_info_prompt()
    assert "python-docx" in text
    assert "pandoc --track-changes=all" in text
    assert "w:ins" in text and "修订未核对" in text
