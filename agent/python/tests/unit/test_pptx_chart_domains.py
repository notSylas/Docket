"""RI-020: chart values keep their own categories; X values of a scatter chart are read."""

from __future__ import annotations

from pptx import Presentation
from pptx.chart.data import CategoryChartData, XyChartData
from pptx.enum.chart import XL_CHART_TYPE
from pptx.util import Inches

from docket.documents.parsing.pptx_chunker import _chart_text
from docket.documents.parsing.pptx_wrapper import PptxParser


def test_each_series_is_paired_with_its_own_x_values(tmp_path):
    deck = Presentation()
    slide = deck.slides.add_slide(deck.slide_layouts[6])
    box = (Inches(1), Inches(1), Inches(4), Inches(3))
    xy = XyChartData()
    for name, points in (("Alpha", [(1, 10), (2, 20)]), ("Beta", [(7, 70), (9, 90)])):
        series = xy.add_series(name)
        for x, y in points:
            series.add_data_point(x, y)
    slide.shapes.add_chart(XL_CHART_TYPE.XY_SCATTER, *box, xy)
    bars = CategoryChartData()
    bars.categories = ["North", "South"]
    bars.add_series("Sales", [1, 2])
    slide.shapes.add_chart(XL_CHART_TYPE.COLUMN_CLUSTERED, *box, bars)
    path = tmp_path / "deck.pptx"
    deck.save(path)

    scatter, column = PptxParser().parse("src", path).slides[0].charts
    text = _chart_text(1, scatter)
    assert "Alpha: 1" in text and "Beta: 7" in text and "=70.0" in text
    assert "Beta: 1" not in text and "Categories:" not in text
    assert "Categories: North, South" in _chart_text(1, column) and "North=1.0, South=2.0" in _chart_text(1, column)
