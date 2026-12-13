"""Unit tests for Layer 2 OCR coordinate mapping, graceful fallback, and Layer 3 annotations."""

from __future__ import annotations

from PIL import Image

from win_uia_mcp.config import OcrConfig
from win_uia_mcp.perception import ocr_engine
from win_uia_mcp.perception.annotate import annotate_screenshot
from win_uia_mcp.perception.capture import CaptureResult
from win_uia_mcp.perception.windows import WindowInfo
from win_uia_mcp.state import OcrElementNode, SnapshotStore, UIElementNode


def _dummy_window() -> WindowInfo:
    return WindowInfo(
        hwnd=555,
        title="Mock Canvas App",
        process_name="canvas.exe",
        pid=1234,
        is_foreground=True,
        rect=(100, 200, 740, 680),
        is_minimized=False,
    )


def test_ocr_scan_maps_absolute_coords_and_populates_store(monkeypatch) -> None:
    def _fake_capture(_hwnd: int) -> CaptureResult:
        return CaptureResult(
            image=Image.new("RGB", (640, 480), color=(255, 255, 255)),
            bbox=(100, 200, 740, 680),
        )

    def _fake_engine(_arr):
        raw = [
            [[[10, 20], [90, 20], [90, 50], [10, 50]], "确认提交", 0.96],
            [[[10, 80], [90, 80], [90, 110], [10, 110]], "低置信噪点", 0.20],
            [[[120, 22], [200, 22], [200, 52], [120, 52]], "取消", 0.91],
        ]
        return (raw, [0.01, 0.01, 0.01])

    monkeypatch.setattr(ocr_engine, "capture_window", _fake_capture)
    monkeypatch.setattr(ocr_engine, "get_ocr_engine", lambda: (_fake_engine, ""))

    store = SnapshotStore()
    out = ocr_engine.run_ocr_scan(
        _dummy_window(), store, OcrConfig(engine="rapidocr", min_confidence=0.5)
    )

    assert "blocks=2" in out
    assert '#ocr1 "确认提交" (150,235)' in out
    assert '#ocr2 "取消" (260,237)' in out
    assert "低置信噪点" not in out

    kind, node = store.resolve("ocr1")
    assert kind == "ocr"
    assert node.center == (150, 235)
    assert node.bbox == (110, 220, 190, 250)


def test_ocr_scan_downscales_2k_frame_and_rescales_coords(monkeypatch) -> None:
    seen_shapes = []

    def _fake_capture(_hwnd: int) -> CaptureResult:
        return CaptureResult(
            image=Image.new("RGB", (2560, 1600), color=(255, 255, 255)),
            bbox=(0, 0, 2560, 1600),
        )

    def _fake_engine(arr):
        seen_shapes.append(arr.shape)
        # Coordinates on downscaled 1280x800 image: (500..600, 700..740) -> physical (1000..1200, 1400..1480)
        raw = [[[[500, 700], [600, 700], [600, 740], [500, 740]], "输入框", 0.99]]
        return (raw, [0.01])

    monkeypatch.setattr(ocr_engine, "capture_window", _fake_capture)
    monkeypatch.setattr(ocr_engine, "get_ocr_engine", lambda: (_fake_engine, ""))

    store = SnapshotStore()
    out = ocr_engine.run_ocr_scan(
        _dummy_window(),
        store,
        OcrConfig(engine="rapidocr", min_confidence=0.5, max_width=1280),
    )
    assert seen_shapes == [(800, 1280, 3)]
    assert '#ocr1 "输入框" (1100,1440)' in out
    _, node = store.resolve("#ocr1")
    assert node.bbox == (1000, 1400, 1200, 1480)


def test_winrt_column_split_and_cjk_space_collapse() -> None:
    class _Rect:
        def __init__(self, x, y, w, h):
            self.x, self.y, self.width, self.height = x, y, w, h

    class _Word:
        def __init__(self, text, x, y, w, h):
            self.text = text
            self.bounding_rect = _Rect(x, y, w, h)

    class _Line:
        def __init__(self, words):
            self.words = words

    # Sidebar item "杂 活" at x=40..90 and main content "已经 完成" far right at x=800..900
    line = _Line(
        [
            _Word("杂", 40, 200, 22, 22),
            _Word("活", 65, 200, 22, 22),
            _Word("已", 800, 200, 22, 22),
            _Word("经", 825, 200, 22, 22),
        ]
    )
    segs = ocr_engine._split_winrt_line_words(line, origin_x=0, origin_y=0, inv_scale=1.0)
    assert len(segs) == 2
    assert segs[0][2] == "杂活"
    assert segs[1][2] == "已经"


def test_ocr_scan_graceful_degradation_when_unavailable(monkeypatch) -> None:
    monkeypatch.setattr(ocr_engine, "_get_winrt_engine", lambda: (None, "no winrt"))
    monkeypatch.setattr(
        ocr_engine,
        "get_ocr_engine",
        lambda: (None, "未安装 rapidocr-onnxruntime"),
    )
    store = SnapshotStore()
    out = ocr_engine.run_ocr_scan(_dummy_window(), store, OcrConfig())
    assert "[OCR_UNAVAILABLE]" in out
    assert "win_screenshot" in out


def test_annotate_screenshot_draws_grid_and_som_boxes() -> None:
    img = Image.new("RGB", (640, 480), color=(250, 250, 250))
    uia_nodes = [
        UIElementNode(
            node_id=1,
            control_type="Button",
            name="OK",
            bbox=(150, 250, 230, 290),
            center=(190, 270),
            hwnd=555,
        )
    ]
    ocr_nodes = [
        OcrElementNode(
            node_id=1,
            text="Start",
            confidence=0.95,
            bbox=(300, 300, 380, 330),
            center=(340, 315),
            hwnd=555,
        )
    ]

    annotated, mode = annotate_screenshot(
        image=img,
        capture_bbox=(100, 200, 740, 680),
        uia_nodes=uia_nodes,
        ocr_nodes=ocr_nodes,
        grid_step=100,
    )
    assert annotated.size == (640, 480)
    assert "grid(100px)" in mode
    assert "som_uia=1" in mode
    assert "som_ocr=1" in mode
    # Image must have been modified visually
    assert annotated.tobytes() != img.tobytes()
