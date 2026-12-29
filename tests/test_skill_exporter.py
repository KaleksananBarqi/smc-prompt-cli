"""Unit tests untuk ``skill_exporter`` dan opsi CLI ``--export-skill``."""

from __future__ import annotations

from pathlib import Path

from click.testing import CliRunner

from smc_prompt import cli, config as cfg
from smc_prompt.skill_exporter import export_skill_file, render_analyst_skill

REPO_ROOT = Path(__file__).resolve().parent.parent
INTEGRATION_SKILL_PATH = REPO_ROOT / "integrations" / "skill" / "smc-analyst" / "SKILL.md"


def test_render_analyst_skill_with_and_without_frontmatter() -> None:
    with_fm = render_analyst_skill(include_frontmatter=True)
    assert with_fm.startswith("---\nname: smc-analyst\n")
    assert cfg.SKILL_PROTOCOL_VERSION in with_fm
    assert "Mode A — Full MTF Analysis" in with_fm
    assert "Mode B — Setup Validator" in with_fm
    assert "Version Guard" in with_fm
    assert "\r" not in with_fm
    assert with_fm.endswith("\n") and not with_fm.endswith("\n\n")

    without_fm = render_analyst_skill(include_frontmatter=False)
    assert not without_fm.startswith("---")
    assert without_fm.startswith(
        f"# SMC & Quarterly Theory Analyst (Protocol: {cfg.SKILL_PROTOCOL_VERSION})"
    )


def test_integration_skill_artifact_is_in_sync() -> None:
    assert INTEGRATION_SKILL_PATH.is_file()
    expected = render_analyst_skill(include_frontmatter=True)
    actual = INTEGRATION_SKILL_PATH.read_text(encoding="utf-8")
    assert actual == expected


def test_cli_export_skill_to_file_and_stdout(tmp_path: Path) -> None:
    runner = CliRunner()
    target = tmp_path / "skills" / "smc-analyst" / "SKILL.md"

    res_file = runner.invoke(cli.main, ["--export-skill", str(target)])
    assert res_file.exit_code == 0
    assert target.is_file()
    assert target.read_text(encoding="utf-8") == render_analyst_skill(include_frontmatter=True)

    # Tanpa nama file di akhir, path direktori otomatis menjadi SKILL.md.
    target_dir = tmp_path / "dir_export"
    res_dir = runner.invoke(cli.main, ["--export-skill", f"{target_dir}/"])
    assert res_dir.exit_code == 0
    assert (target_dir / "SKILL.md").is_file()

    # --no-frontmatter --stdout tanpa path menulis ke stdout tanpa YAML frontmatter.
    res_stdout_no_fm = runner.invoke(
        cli.main, ["--export-skill", "--no-frontmatter", "--stdout"]
    )
    assert res_stdout_no_fm.exit_code == 0
    assert res_stdout_no_fm.output == render_analyst_skill(include_frontmatter=False)

    # '-' mencetak skill lengkap dengan frontmatter ke stdout.
    res_dash = runner.invoke(cli.main, ["--export-skill", "-"])
    assert res_dash.exit_code == 0
    assert res_dash.output == render_analyst_skill(include_frontmatter=True)


def test_export_skill_file_helper_expands_dir(tmp_path: Path) -> None:
    written = export_skill_file(tmp_path, include_frontmatter=False)
    assert written == tmp_path / "SKILL.md"
    assert written.read_text(encoding="utf-8") == render_analyst_skill(include_frontmatter=False)
