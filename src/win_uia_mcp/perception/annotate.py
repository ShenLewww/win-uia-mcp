"""Layer 3 visual helper: Set-of-Mark element boxes + physical coordinate grid overlay."""

from __future__ import annotations

from PIL import Image, ImageDraw, ImageFont

from win_uia_mcp.state import OcrElementNode, UIElementNode


def _load_font(size: int = 13) -> ImageFont.ImageFont:
    for candidate in ("consola.ttf", "arial.ttf", "msyh.ttc", "segoeui.ttf"):
        try:
            return ImageFont.truetype(candidate, size=size)
        except Exception:
            continue
    return ImageFont.load_default()


def annotate_screenshot(
    image: Image.Image,
    capture_bbox: tuple[int, int, int, int],
    uia_nodes: list[UIElementNode] | None = None,
    ocr_nodes: list[OcrElementNode] | None = None,
    grid_step: int = 100,
) -> tuple[Image.Image, str]:
    """Overlay translucent physical coordinate grid and Set-of-Mark (#id / #ocrN) boxes."""
    base = image.convert("RGBA")
    overlay = Image.new("RGBA", base.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)

    w, h = base.size
    origin_x, origin_y = capture_bbox[0], capture_bbox[1]
    font_small = _load_font(12)
    font_badge = _load_font(13)

    # 1. Lightweight translucent physical-coordinate grid
    if grid_step > 0:
        grid_color = (0, 180, 255, 65)
        ruler_bg = (15, 23, 42, 175)
        ruler_fg = (248, 250, 252, 235)

        for gx in range(grid_step, w, grid_step):
            draw.line([(gx, 0), (gx, h)], fill=grid_color, width=1)
            label = str(origin_x + gx)
            draw.rectangle([gx + 2, 2, gx + 2 + len(label) * 7 + 4, 17], fill=ruler_bg)
            draw.text((gx + 4, 3), label, fill=ruler_fg, font=font_small)

        for gy in range(grid_step, h, grid_step):
            draw.line([(0, gy), (w, gy)], fill=grid_color, width=1)
            label = str(origin_y + gy)
            draw.rectangle([2, gy + 2, 2 + len(label) * 7 + 4, gy + 17], fill=ruler_bg)
            draw.text((4, gy + 3), label, fill=ruler_fg, font=font_small)

    # 2. Set-of-Mark bounding boxes for cached UIA / OCR nodes
    uia_count = 0
    ocr_count = 0

    def _draw_box(
        bbox: tuple[int, int, int, int],
        tag: str,
        box_color: tuple[int, int, int, int],
        badge_bg: tuple[int, int, int, int],
    ) -> bool:
        l = max(0, min(w - 1, bbox[0] - origin_x))
        t = max(0, min(h - 1, bbox[1] - origin_y))
        r = max(0, min(w - 1, bbox[2] - origin_x))
        b = max(0, min(h - 1, bbox[3] - origin_y))
        bw, bh = r - l, b - t
        if bw < 4 or bh < 4:
            return False
        # Skip giant full-window containers so badges don't clutter the whole frame
        if bw > w * 0.92 and bh > h * 0.92:
            return False

        draw.rectangle([l, t, r, b], outline=box_color, width=2)
        text_w = len(tag) * 7 + 8
        text_h = 16
        bx = max(0, min(w - text_w - 1, l))
        by = t - text_h if t >= text_h else min(h - text_h - 1, t + 1)
        draw.rectangle([bx, by, bx + text_w, by + text_h], fill=badge_bg)
        draw.text((bx + 3, by + 1), tag, fill=(255, 255, 255, 255), font=font_badge)
        return True

    if uia_nodes:
        for node in uia_nodes[:80]:
            if _draw_box(
                node.bbox,
                node.ref_id,
                box_color=(239, 68, 68, 210),
                badge_bg=(220, 38, 38, 230),
            ):
                uia_count += 1

    if ocr_nodes:
        for node in ocr_nodes[:80]:
            if _draw_box(
                node.bbox,
                node.ref_id,
                box_color=(14, 165, 233, 210),
                badge_bg=(2, 132, 199, 230),
            ):
                ocr_count += 1

    composed = Image.alpha_composite(base, overlay).convert("RGB")
    parts = [f"grid({grid_step}px)"] if grid_step > 0 else []
    if uia_count:
        parts.append(f"som_uia={uia_count}")
    if ocr_count:
        parts.append(f"som_ocr={ocr_count}")
    mode = "+".join(parts) if parts else "annotated"
    return (composed, mode)
