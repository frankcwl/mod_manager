from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from modmanager.vdf import VDFError, load_vdf, parse_vdf


class VDFTests(unittest.TestCase):
    def test_parses_nested_objects_and_comments(self) -> None:
        document = parse_vdf(
            '''
            // a comment
            "libraryfolders"
            {
                "0"
                {
                    "path"  "/home/me/.local/share/Steam"
                    "apps"
                    {
                        "440" "123456"
                    }
                }
                "1" { "path" "/mnt/games/SteamLibrary" }
            }
            '''
        )
        self.assertEqual(
            document["libraryfolders"]["0"]["path"],
            "/home/me/.local/share/Steam",
        )
        self.assertEqual(document["libraryfolders"]["0"]["apps"]["440"], "123456")
        self.assertEqual(
            document["libraryfolders"]["1"]["path"], "/mnt/games/SteamLibrary"
        )

    def test_decodes_escapes(self) -> None:
        document = parse_vdf(r'"x" { "path" "C:\\Games\\Steam" "quote" "a\"b" }')
        self.assertEqual(document["x"]["path"], r"C:\Games\Steam")
        self.assertEqual(document["x"]["quote"], 'a"b')

    def test_accepts_unquoted_tokens(self) -> None:
        document = parse_vdf("root { key value }")
        self.assertEqual(document, {"root": {"key": "value"}})

    def test_rejects_unterminated_object(self) -> None:
        with self.assertRaises(VDFError):
            parse_vdf('"root" { "key" "value"')

    def test_loads_utf8_bom(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "sample.acf"
            path.write_text('\ufeff"AppState" { "appid" "1" }', encoding="utf-8")
            self.assertEqual(load_vdf(path)["AppState"]["appid"], "1")


if __name__ == "__main__":
    unittest.main()
