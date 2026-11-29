from __future__ import annotations

from pathlib import Path


def make_fixture(temp_dir: Path) -> Path:
    """Create a minimal Steam root with a game, a tool and an incomplete app."""
    root = temp_dir / "Steam"
    steamapps = root / "steamapps"
    steamapps.mkdir(parents=True)
    (steamapps / "libraryfolders.vdf").write_text(
        f'"libraryfolders" {{ "0" {{ "path" "{root}" }} }}',
        encoding="utf-8",
    )

    def manifest(appid: int, name: str, state: int) -> None:
        (steamapps / f"appmanifest_{appid}.acf").write_text(
            f'''"AppState"
{{
    "appid"       "{appid}"
    "name"        "{name}"
    "StateFlags"  "{state}"
    "installdir"  "{name}"
    "LastUpdated" "1700000000"
    "LastPlayed"  "1700000100"
    "SizeOnDisk"  "1048576"
}}
''',
            encoding="utf-8",
        )

    manifest(440, "Team Fortress 2", 4)
    manifest(1070560, "Steam Linux Runtime 1.0 (scout)", 4)
    manifest(730, "Counter-Strike 2", 2)
    return root


def make_rune_factory_fixture(temp_dir: Path) -> Path:
    """Create a Steam root containing the Rune Factory install target."""
    root = temp_dir / "Steam"
    steamapps = root / "steamapps"
    steamapps.mkdir(parents=True)
    (steamapps / "libraryfolders.vdf").write_text(
        f'"libraryfolders" {{ "0" {{ "path" "{root}" }} }}',
        encoding="utf-8",
    )
    (steamapps / "appmanifest_2864560.acf").write_text(
        '''"AppState"
{
    "appid"       "2864560"
    "name"        "Rune Factory: Guardians of Azuma"
    "StateFlags"  "4"
    "installdir"  "Rune Factory Guardians of Azuma"
    "LastUpdated" "1700000000"
    "LastPlayed"  "1700000100"
    "SizeOnDisk"  "1048576"
}
''',
        encoding="utf-8",
    )
    install = steamapps / "common" / "Rune Factory Guardians of Azuma"
    (install / "Game" / "Content" / "Paks").mkdir(parents=True)
    return root
