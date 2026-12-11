from wefik import cli


def test_status_and_dry_run_stage(tmp_path, monkeypatch, capsys):
    cfgf = tmp_path / "config.yaml"
    from conftest import BASE_CFG
    import yaml
    raw = dict(BASE_CFG, data_dir=str(tmp_path / "data"), log_dir=str(tmp_path / "logs"))
    cfgf.write_text(yaml.safe_dump(raw))
    assert cli.main(["--config", str(cfgf), "status"]) == 0
    assert cli.main(["--config", str(cfgf), "stage", "score", "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert len(out.splitlines()) <= 4                     # console output stays short
    assert cli.main(["--config", str(cfgf), "stage", "nope"]) == 2
