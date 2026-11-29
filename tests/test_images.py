"""The car's pictures from GetImageUrlCollections (the module has no Home Assistant imports)."""

import importlib.util
from pathlib import Path

_SPEC = importlib.util.spec_from_file_location(
    "images", Path(__file__).parents[1] / "custom_components" / "volvo_au" / "images.py"
)
images = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(images)

_URL = "https://cas.volvocars.com/image/dynamic/MY23_2217/536/exterior-v5/RB/default.png?angle={}&w=1920"

# Shaped like the raw reply in an XC40 diagnostics dump (29 Nov 2026), links shortened.
REPLY = {
    "unknown_1": "eyJzeW5jVGltZSI6MTc5NTk1MzkzOX0",
    "unknown_2": {"unknown_1": 1796039939, "unknown_2": 144799746},
    "unknown_3": [
        {"unknown_1": "exterior-studio-side-left", "unknown_2": _URL.format(5)},
        {"unknown_1": "exterior-studio-rear", "unknown_2": _URL.format(3)},
        {"unknown_1": "exterior-studio-three-quarters-front-left", "unknown_2": _URL.format(4)},
        {"unknown_1": "top-view-component-cooling", "unknown_2": [_URL.format(10), _URL.format(11)]},
        {"unknown_1": "top-view-component-lfdo", "unknown_2": _URL.format(20)},
        {"unknown_1": "broken", "unknown_2": "not a link"},
    ],
    "unknown_4": {"unknown_1": "#677F9C", "unknown_2": {"unknown_1": "#B1B8C1"}},
}


def test_parse_names_every_picture_in_snake_case():
    parsed = images.parse(REPLY)
    assert list(parsed["images"]) == [
        "exterior_studio_rear",
        "exterior_studio_side_left",
        "exterior_studio_three_quarters_front_left",
        "top_view_component_cooling",
        "top_view_component_lfdo",
    ]
    assert parsed["images"]["top_view_component_cooling"] == [_URL.format(10), _URL.format(11)]
    assert parsed["refresh_at"] == 1796039939
    assert parsed["paint_colour"] == "#677F9C"


def test_attributes_add_the_card_names_and_the_paint():
    attrs = images.attributes(images.parse(REPLY))
    assert attrs["exterior_back"] == attrs["exterior_studio_rear"] == _URL.format(3)
    assert attrs["exterior_side_left"] == _URL.format(5)
    assert "exterior_front" not in attrs  # the car sent no front picture
    assert attrs["paint_colour"] == "#677F9C"
    assert images.picture(images.parse(REPLY)) == _URL.format(4)


def test_nothing_usable_gives_none():
    assert images.parse(None) is None
    assert images.parse("no reply message") is None
    assert images.parse({"unknown_3": []}) is None
    assert images.parse({"unknown_3": {"unknown_1": "exterior-studio-front", "unknown_2": _URL.format(1)}})["images"] == {
        "exterior_studio_front": _URL.format(1)  # a single picture comes back as one entry, not a list
    }
    assert images.attributes(None) == {} and images.picture(None) is None
