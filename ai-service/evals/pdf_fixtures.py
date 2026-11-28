"""评测语料使用的跨平台确定性 PDF 样本生成器。

@author 称霸幼儿园
"""

import io
from typing import Any

from PIL import Image, ImageDraw, ImageFont

DEFAULT_PAGE_WIDTH = 612
DEFAULT_PAGE_HEIGHT = 792
COLOR_MAP: dict[str, tuple[int, int, int]] = {
    "white": (255, 255, 255),
    "black": (20, 20, 20),
    "red": (220, 53, 69),
    "blue": (37, 99, 235),
    "green": (22, 163, 74),
    "yellow": (234, 179, 8),
    "orange": (234, 88, 12),
    "gray": (100, 116, 139),
    "light_gray": (241, 245, 249),
}


def _rgb(color: Any) -> tuple[int, int, int]:
    """将颜色名或 RGB 三元组转为整数元组。

    :param color: 预置颜色名或长度为 3 的 RGB 序列
    :return: RGB 三元组
    """
    if isinstance(color, str):
        return COLOR_MAP.get(color.lower(), COLOR_MAP["gray"])
    if isinstance(color, (list, tuple)) and len(color) == 3:
        return int(color[0]), int(color[1]), int(color[2])
    return COLOR_MAP["gray"]


def _escape_pdf_text(text: str) -> str:
    """转义 PDF 字面字符串中的括号与反斜杠。

    :param text: ASCII 文本
    :return: 转义后的字符串
    """
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _render_image_spec(spec: dict[str, Any]) -> tuple[bytes, int, int]:
    """根据声明式图形规格绘制 JPEG 图像字节。

    :param spec: 图像尺寸、背景色、文字行、卡片或柱状图定义
    :return: （JPEG 字节, 宽度像素, 高度像素）
    """
    width = int(spec.get("width", 900))
    height = int(spec.get("height", 360))
    background = _rgb(spec.get("background", "white"))
    image = Image.new("RGB", (width, height), background)
    draw = ImageDraw.Draw(image)

    for box in spec.get("boxes", []):
        x0, y0, x1, y1 = (int(value) for value in box["rect"])
        fill = _rgb(box.get("fill", "light_gray"))
        outline = _rgb(box.get("outline", "black"))
        draw.rectangle([x0, y0, x1, y1], fill=fill, outline=outline, width=3)
        label = box.get("label")
        if label:
            font_size = int(box.get("fontSize", 32))
            text_color = _rgb(box.get("textColor", "white"))
            font = ImageFont.load_default(size=font_size)
            draw.text((x0 + 18, y0 + 22), str(label), fill=text_color, font=font)

    for bar in spec.get("bars", []):
        x0, y0, x1, y1 = (int(value) for value in bar["rect"])
        draw.rectangle([x0, y0, x1, y1], fill=_rgb(bar.get("fill", "blue")), outline=(30, 30, 30), width=2)
        label = bar.get("label")
        if label:
            font = ImageFont.load_default(size=int(bar.get("fontSize", 28)))
            draw.text((x0, max(4, y0 - 36)), str(label), fill=(20, 20, 20), font=font)

    cursor_y = int(spec.get("startY", 36))
    for line in spec.get("lines", []):
        if isinstance(line, str):
            text = line
            font_size = int(spec.get("fontSize", 42))
            text_color = (20, 20, 20)
            x = int(spec.get("startX", 32))
            y = cursor_y
            cursor_y += font_size + 26
        else:
            text = str(line["text"])
            font_size = int(line.get("fontSize", spec.get("fontSize", 42)))
            text_color = _rgb(line.get("color", "black"))
            x = int(line.get("x", spec.get("startX", 32)))
            y = int(line.get("y", cursor_y))
            cursor_y = y + font_size + 24
        font = ImageFont.load_default(size=font_size)
        draw.text((x, y), text, fill=text_color, font=font)

    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", quality=92)
    return buffer.getvalue(), image.width, image.height


def build_pdf_document(pages: list[dict[str, Any]]) -> bytes:
    """按页规格生成多页 PDF 二进制内容，支持文本层、字号标题与嵌入图像。

    :param pages: 页面定义列表，每页支持 width、height、textLines、images
    :return: PDF 二进制字节
    """
    if not pages:
        raise ValueError("pages must not be empty")

    objects: dict[int, bytes] = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        3: b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    }
    next_id = 4
    page_ids: list[int] = []

    for page in pages:
        page_width = int(page.get("width", DEFAULT_PAGE_WIDTH))
        page_height = int(page.get("height", DEFAULT_PAGE_HEIGHT))
        page_id = next_id
        content_id = next_id + 1
        next_id += 2
        page_ids.append(page_id)

        commands: list[str] = []
        cursor_y = page_height - 60
        for item in page.get("textLines", []):
            if isinstance(item, str):
                text, size, x, y = item, 12, 48, cursor_y
                cursor_y -= 20
            else:
                text = str(item["text"])
                size = int(item.get("size", 12))
                x = int(item.get("x", 48))
                y = int(item.get("y", cursor_y))
                cursor_y = y - max(18, size + 8)
            escaped = _escape_pdf_text(text)
            commands.append(f"BT /F1 {size} Tf {x} {y} Td ({escaped}) Tj ET")

        xobjects: list[str] = []
        for idx, image_spec in enumerate(page.get("images", []), start=1):
            image_bytes, pixel_w, pixel_h = _render_image_spec(image_spec)
            img_obj_id = next_id
            next_id += 1
            objects[img_obj_id] = (
                f"<< /Type /XObject /Subtype /Image /Width {pixel_w} /Height {pixel_h} "
                f"/ColorSpace /DeviceRGB /BitsPerComponent 8 /Filter /DCTDecode "
                f"/Length {len(image_bytes)} >>\nstream\n".encode("latin1")
                + image_bytes
                + b"\nendstream"
            )
            name = f"Im{idx}"
            xobjects.append(f"/{name} {img_obj_id} 0 R")
            place = image_spec.get("place", [48, 120, page_width - 96, 300])
            px, py, pw, ph = (int(value) for value in place)
            commands.append(f"q {pw} 0 0 {ph} {px} {py} cm /{name} Do Q")

        resources = "/Font << /F1 3 0 R >>"
        if xobjects:
            resources += f" /XObject << {' '.join(xobjects)} >>"

        stream_bytes = "\n".join(commands).encode("latin1")
        objects[page_id] = (
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {page_width} {page_height}] "
            f"/Resources << {resources} >> /Contents {content_id} 0 R >>"
        ).encode("latin1")
        objects[content_id] = (
            f"<< /Length {len(stream_bytes)} >>\nstream\n".encode("latin1")
            + stream_bytes
            + b"\nendstream"
        )

    kids = " ".join(f"{pid} 0 R" for pid in page_ids)
    objects[2] = f"<< /Type /Pages /Kids [{kids}] /Count {len(page_ids)} >>".encode("latin1")

    output = bytearray(b"%PDF-1.4\n")
    offsets: dict[int, int] = {0: 0}
    max_id = max(objects)
    for object_id in range(1, max_id + 1):
        offsets[object_id] = len(output)
        output.extend(f"{object_id} 0 obj\n".encode("latin1"))
        output.extend(objects[object_id])
        output.extend(b"\nendobj\n")
    xref_offset = len(output)
    output.extend(f"xref\n0 {max_id + 1}\n0000000000 65535 f \n".encode("latin1"))
    for object_id in range(1, max_id + 1):
        output.extend(f"{offsets[object_id]:010d} 00000 n \n".encode("latin1"))
    output.extend(
        f"trailer << /Size {max_id + 1} /Root 1 0 R >>\nstartxref\n{xref_offset}\n%%EOF\n".encode("latin1")
    )
    return bytes(output)


def build_corpus_pdf(doc_spec: dict[str, Any]) -> bytes:
    """根据语料文档项的页面定义生成对应的 PDF 字节。

    :param doc_spec: 语料中 docs 列表的单条定义
    :return: PDF 二进制字节
    """
    return build_pdf_document(list(doc_spec["pages"]))


def build_placeholder_png(label: str = "EVAL") -> bytes:
    """生成用于对话 369 补种场景的小尺寸受控 PNG 图像。

    :param label: 图像上的短标签文字
    :return: PNG 二进制字节
    """
    image = Image.new("RGB", (320, 120), (240, 244, 248))
    draw = ImageDraw.Draw(image)
    draw.rectangle([8, 8, 312, 112], outline=(37, 99, 235), width=3)
    draw.text((28, 42), label, fill=(20, 20, 20), font=ImageFont.load_default(size=28))
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()
