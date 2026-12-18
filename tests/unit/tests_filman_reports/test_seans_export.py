import json
import re

from filman_reports.seans_export import PLACEHOLDER, TEMPLATE_PATH, embed_json, export_seans_html
from filman_reports.seans_service import build_seans_data

HOSTILE_TITLE = '</script><script>alert("x")</script><!-- & "quoted" \'single\''


def _data():
    return build_seans_data(
        {
            "test_user_a": {"watchlist": [{"id": 1, "media_type": "film", "title": HOSTILE_TITLE}], "movies": []},
            "test_user_b": {"watchlist": [], "movies": []},
        }
    )


def _embedded_json(html: str) -> dict:
    match = re.search(r'<script id="seans-data" type="application/json">(.*?)</script>', html, re.S)
    assert match, "data block not found"
    return json.loads(match.group(1))


def test_template_has_exactly_one_placeholder():
    assert TEMPLATE_PATH.read_text(encoding="utf-8").count(PLACEHOLDER) == 1


def test_embed_json_never_contains_a_raw_angle_bracket():
    assert "<" not in embed_json({"title": HOSTILE_TITLE})


def test_hostile_titles_cannot_break_out_of_the_data_block(tmp_path):
    data = _data()
    html = export_seans_html(data, tmp_path).read_text(encoding="utf-8")

    # the page has its own two <script> blocks; a title must not add or close one
    assert html.count("<script") == 2
    assert html.count("</script>") == 2
    assert PLACEHOLDER not in html
    assert _embedded_json(html) == data  # and it round-trips unchanged
    assert _embedded_json(html)["candidates"][0]["title"] == HOSTILE_TITLE


def test_file_name_uses_participants_and_date(tmp_path):
    data = _data()
    data["meta"]["generated_at"] = "2026-12-18T10:00:00"
    path = export_seans_html(data, tmp_path)
    assert path.name == "seans_test-user-a_test-user-b_2026-12-18.html"


def test_many_participants_are_abbreviated_in_the_file_name(tmp_path):
    data = _data()
    data["meta"]["participants"] = [f"user{i}" for i in range(6)]
    assert export_seans_html(data, tmp_path).name.startswith("seans_user0_user1_user2_user3_plus2_")


def test_output_directory_is_created(tmp_path):
    target = tmp_path / "nested" / "dir"
    assert export_seans_html(_data(), target).exists()
