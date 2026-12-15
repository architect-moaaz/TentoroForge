"""Milestone 2: code measures how alike the built page and the Figma picture are."""
from PIL import Image, ImageDraw

from services.figma_pipeline.compare import compare_react_to_figma, layer_at


def _page(path, *, missing_button=False, shifted=0):
    """A white 400x200 'page' with a blue 160x48 button at (24, 72)."""
    image = Image.new("RGB", (400, 200), "white")
    if not missing_button:
        ImageDraw.Draw(image).rectangle([24 + shifted, 72, 184 + shifted, 120], fill=(4, 67, 250))
    image.save(path)
    return path


FRAME = {"id": "1:1", "name": "Job details", "absoluteBoundingBox": {"x": 1000, "y": 500, "width": 400, "height": 200},
         "children": [{"id": "1:3", "name": "Apply button",
                       "absoluteBoundingBox": {"x": 1024, "y": 572, "width": 160, "height": 48}}]}


def test_identical_pictures_score_a_perfect_match(tmp_path):
    report = compare_react_to_figma(_page(tmp_path / "a.png"), _page(tmp_path / "b.png"))
    assert report.pixel_match == 1.0
    assert report.ssim > 0.999
    assert report.worst_regions == []


def test_a_missing_button_is_found_and_named_by_its_figma_layer(tmp_path):
    report = compare_react_to_figma(_page(tmp_path / "built.png", missing_button=True), _page(tmp_path / "figma.png"),
                                    frame=FRAME, diff_to=tmp_path / "diff.png")
    assert report.pixel_match < 0.95
    assert report.ssim < 0.99
    assert report.worst_regions[0].layer == "Apply button"
    assert (tmp_path / "diff.png").exists()


def test_a_tiny_colour_difference_is_tolerated(tmp_path):
    figma = _page(tmp_path / "figma.png")
    near = Image.open(figma).point(lambda v: min(255, v + 10))  # every channel 10 lighter
    near.save(tmp_path / "built.png")
    assert compare_react_to_figma(tmp_path / "built.png", figma).pixel_match == 1.0


def test_a_shift_lowers_the_score_less_than_a_missing_part(tmp_path):
    figma = _page(tmp_path / "figma.png")
    shifted = compare_react_to_figma(_page(tmp_path / "s.png", shifted=3), figma)
    missing = compare_react_to_figma(_page(tmp_path / "m.png", missing_button=True), figma)
    assert shifted.pixel_match > missing.pixel_match


def test_a_one_pixel_nudge_is_not_a_difference_but_strict_still_sees_it(tmp_path):
    report = compare_react_to_figma(_page(tmp_path / "b.png", shifted=1), _page(tmp_path / "f.png"))
    assert report.pixel_match == 1.0          # text and edges drawn a pixel apart: same page
    assert report.pixel_match_strict < 1.0    # the strict number still shows the nudge


def test_something_extra_on_the_built_page_is_caught(tmp_path):
    built = _page(tmp_path / "b.png")
    image = Image.open(built)
    ImageDraw.Draw(image).rectangle([250, 20, 330, 60], fill=(230, 30, 30))  # a box Figma does not draw
    image.save(built)
    report = compare_react_to_figma(built, _page(tmp_path / "f.png"))
    assert report.pixel_match < 1.0
    assert (report.worst_regions[0].x, report.worst_regions[0].y) in {(240, 0), (240, 40), (280, 0), (280, 40)}


def test_a_built_page_of_another_size_is_cropped_or_padded(tmp_path):
    Image.new("RGB", (500, 260), "white").save(tmp_path / "big.png")
    Image.new("RGB", (400, 200), "white").save(tmp_path / "figma.png")
    report = compare_react_to_figma(tmp_path / "big.png", tmp_path / "figma.png")
    assert (report.width, report.height) == (400, 200)
    assert report.pixel_match == 1.0


def test_the_same_pictures_always_give_the_same_numbers(tmp_path):
    built, figma = _page(tmp_path / "b.png", shifted=5), _page(tmp_path / "f.png")
    assert compare_react_to_figma(built, figma) == compare_react_to_figma(built, figma)


def test_layer_at_picks_the_smallest_layer_under_a_point():
    assert layer_at(FRAME, 50, 90) == "Apply button"
    assert layer_at(FRAME, 300, 20) == "Job details"
