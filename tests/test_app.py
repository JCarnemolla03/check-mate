from pathlib import Path

import pytest
from streamlit.runtime.uploaded_file_manager import UploadedFile, UploadedFileRec
from streamlit.testing.v1 import AppTest

import src.game_parser


APP_PATH = Path(__file__).resolve().parents[1] / "app.py"


def open_sample():
    app = AppTest.from_file(str(APP_PATH)).run()
    app.selectbox(key="sample_choice").select("immortal_game.pgn").run()
    assert not app.exception
    return app


def upload(app, content, name="game.pgn"):
    record = UploadedFileRec("test-file", name, "application/octet-stream", content)
    app.session_state["uploaded_pgn"] = UploadedFile(record, None)
    if app.session_state["source_kind"] != "upload":
        app.radio(key="source_kind").set_value("upload")
    return app.run()


def test_no_game_selected():
    app = AppTest.from_file(str(APP_PATH)).run()

    assert not app.exception
    assert app.title[0].value == "Check:primary[Mate]"
    assert app.session_state["game"] is None
    assert app.info


def test_game_details_and_move_labels_use_primary_color():
    app = open_sample()
    labels = [element.value for element in app.markdown]

    for label in ["White", "Black", "Event", "Date", "Result", "Total plies", "Current move"]:
        assert any(f":primary[**{label}:**]" in value for value in labels)
    assert any(":primary[**White to move**]" in value for value in labels)


def test_source_controls_and_switching_without_a_file():
    app = open_sample()
    app.slider[0].set_value(8).run()
    assert not app.selectbox(key="sample_choice").disabled

    app.radio(key="source_kind").set_value("upload").run()
    assert app.selectbox(key="sample_choice").disabled
    assert app.session_state["game"].total_plies == 45
    assert app.session_state["ply"] == 8

    app.radio(key="source_kind").set_value("sample").run()
    assert not app.selectbox(key="sample_choice").disabled
    assert app.session_state["ply"] == 8
    assert not app.exception


def test_invalid_upload_error_returns_after_switching_sources():
    app = AppTest.from_file(str(APP_PATH)).run()
    upload(app, b"1. e4 e9 e5 *")
    assert app.error
    error_message = app.error[0].value

    app.radio(key="source_kind").set_value("sample").run()
    assert not app.error

    app.radio(key="source_kind").set_value("upload").run()
    assert app.error[0].value == error_message
    assert not app.exception


def test_navigation_and_orientation_stay_synchronized():
    app = open_sample()
    assert app.session_state["ply"] == 0
    assert app.button[0].disabled and app.button[1].disabled

    app.button[2].click().run()
    assert app.session_state["ply"] == app.slider[0].value == app.radio(key="move_history").value == 1

    app.slider[0].set_value(10).run()
    assert app.session_state["ply"] == app.radio(key="move_history").value == 10

    app.radio(key="move_history").set_value(7).run()
    assert app.session_state["ply"] == app.slider[0].value == 7

    app.radio(key="orientation").set_value("Black").run()
    assert app.session_state["ply"] == 7
    assert app.session_state["orientation"] == "Black"
    assert app.radio(key="orientation").label == "Board orientation"

    app.button[3].click().run()
    assert app.session_state["ply"] == 45
    assert app.button[2].disabled and app.button[3].disabled
    app.button[1].click().run()
    assert app.session_state["ply"] == 44
    app.button[0].click().run()
    assert app.session_state["ply"] == 0
    assert not app.exception


def test_game_replacement_and_source_switching():
    app = open_sample()
    app.slider[0].set_value(12).run()

    upload(app, b"\xef\xbb\xbf1. d4 d5 *")
    assert not app.exception
    assert app.session_state["game"].total_plies == 2
    assert app.session_state["ply"] == 0
    assert app.slider[0].value == app.radio(key="move_history").value == 0

    app.radio(key="source_kind").set_value("sample").run()
    assert app.session_state["game"].total_plies == 45
    assert app.session_state["ply"] == 0
    app.radio(key="source_kind").set_value("upload").run()
    assert app.session_state["game"].total_plies == 2
    assert not app.exception


@pytest.mark.parametrize("content, message", [
    (b"", "This PGN has no moves."),
    (b"1. e4 e9 e5 *", "Invalid PGN."),
    (b"\xff", "This file isn't UTF-8 encoded."),
    (b'[Variant "Atomic"]\n\n1. e4 *', "This game uses an unsupported variant."),
])
def test_failed_upload_preserves_previous_game(content, message):
    app = open_sample()
    app.slider[0].set_value(8).run()
    source = app.session_state["game_source"]

    upload(app, content)
    assert not app.exception
    assert message in app.error[0].value
    assert "ValueError" not in app.error[0].value
    assert app.session_state["game"].total_plies == 45
    assert app.session_state["game_source"] == source
    assert app.session_state["ply"] == app.slider[0].value == 8


def test_black_to_move_custom_start():
    app = AppTest.from_file(str(APP_PATH)).run()
    upload(app, b'[SetUp "1"]\n[FEN "7k/8/8/8/8/8/8/K7 b - - 0 37"]\n\n37... Kg7 38. Kb2 *')

    assert not app.exception
    assert app.radio(key="move_history").options == ["Starting position", "37... Kg7", "38. Kb2"]
    assert any("Black to move" in element.value for element in app.markdown)
    app.button[2].click().run()
    assert any("White to move" in element.value for element in app.markdown)


def test_sample_is_not_reparsed_on_reruns(monkeypatch):
    calls = []
    original = src.game_parser.load_pgn

    def track_load(path):
        calls.append(path)
        return original(path)

    monkeypatch.setattr(src.game_parser, "load_pgn", track_load)
    app = open_sample()
    app.button[2].click().run()
    app.radio(key="orientation").set_value("Black").run()
    app.run()

    assert len(calls) == 1
    assert not app.exception


def test_missing_sample_directory_still_allows_upload(monkeypatch):
    original = Path.is_dir

    def is_dir(path):
        return False if path.name == "sample_games" else original(path)

    monkeypatch.setattr(Path, "is_dir", is_dir)
    app = AppTest.from_file(str(APP_PATH)).run()
    assert app.warning
    upload(app, b"1. e4 e5 *")
    assert app.session_state["game"].total_plies == 2
    assert not app.exception