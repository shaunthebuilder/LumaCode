from lumacode.memory import ensure_project


def test_exclude_line_added_once(tmp_path):
    proj = tmp_path / "proj"
    (proj / ".git" / "info").mkdir(parents=True)
    ensure_project(proj)
    exclude = (proj / ".git" / "info" / "exclude").read_text()
    assert ".luma/" in exclude.splitlines()
    assert not (proj / ".gitignore").exists()
    ensure_project(proj)
    assert (proj / ".git" / "info" / "exclude").read_text().count(".luma/") == 1


def test_no_git_folder_ok(tmp_path):
    proj = tmp_path / "plain"
    ensure_project(proj)
    assert (proj / ".luma" / "project.md").exists()
    assert not (proj / ".gitignore").exists()