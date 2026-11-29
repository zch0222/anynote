"""RapidOCR 本地识别适配与行排序。

@author 称霸幼儿园
"""

from dataclasses import dataclass
from typing import Any


CTC_SPACE_CONFIDENCE_THRESHOLD = 0.001


class OcrEngineError(RuntimeError):
    """本地 OCR 引擎初始化或识别失败。

    @author 称霸幼儿园
    """


@dataclass(slots=True)
class OcrLine:
    """一行 OCR 文本及其在输入图像中的像素边界框。

    @author 称霸幼儿园
    """

    text: str
    bbox: tuple[float, float, float, float]


def _restore_ctc_spaces(text: str, predictions: Any, characters: list[str]) -> str:
    """按 CTC 原始空格概率恢复 ASCII 单词间未解码出的空格。

    :param text: CTC 解码文本
    :param predictions: 单条文本的 CTC 概率矩阵
    :param characters: 与概率矩阵列对应的字符表
    :return: 保留已有文本并补齐高置信英文空格后的文本
    """
    import numpy as np

    if " " not in characters:
        return text
    indices = predictions.argmax(axis=1)
    selection = np.ones(len(indices), dtype=bool)
    selection[1:] = indices[1:] != indices[:-1]
    selection &= indices != 0
    columns = np.flatnonzero(selection)
    decoded = "".join(characters[index] for index in indices[selection])
    if decoded != text or len(columns) < 2:
        return text

    space_index = characters.index(" ")
    insertions: list[int] = []
    for index in range(len(columns) - 1):
        left_char = text[index]
        right_char = text[index + 1]
        if not (left_char.isascii() and left_char.isalnum()
                and right_char.isascii() and right_char.isalnum()):
            continue
        left = int(columns[index])
        right = int(columns[index + 1])
        confidence = float(predictions[left:right + 1, space_index].max())
        if confidence >= CTC_SPACE_CONFIDENCE_THRESHOLD:
            insertions.append(index + 1)

    for position in reversed(insertions):
        text = f"{text[:position]} {text[position:]}"
    return text


def _box_span(points: Any) -> tuple[float, float, float, float]:
    """返回文本边界框的横纵坐标范围。"""
    xs = [float(point[0]) for point in points]
    ys = [float(point[1]) for point in points]
    return min(xs), min(ys), max(xs), max(ys)


class RapidOCREngine:
    """封装随 Python 包离线提供的 RapidOCR ONNX 模型。

    @author 称霸幼儿园
    """

    def __init__(self):
        try:
            from rapidocr_onnxruntime import RapidOCR

            self._engine = RapidOCR(
                intra_op_num_threads=4,
                inter_op_num_threads=2,
            )
        except Exception as error:
            raise OcrEngineError(type(error).__name__) from error

    def _recognize_text(self, images: list[Any]) -> list[tuple[str, float]]:
        """按原批处理顺序识别文本并恢复高置信英文空格。

        :param images: 已检测并矫正方向的文本行图像
        :return: 文本与置信度列表
        """
        import numpy as np

        recognizer = self._engine.text_rec
        width_list = [image.shape[1] / float(image.shape[0]) for image in images]
        indices = np.argsort(np.array(width_list))
        results: list[tuple[str, float]] = [("", 0.0)] * len(images)
        for begin in range(0, len(images), recognizer.rec_batch_num):
            end = min(begin + recognizer.rec_batch_num, len(images))
            _channels, height, width = recognizer.rec_image_shape[:3]
            max_wh_ratio = width / height
            normalized_batch = []
            for position in range(begin, end):
                image = images[indices[position]]
                image_height, image_width = image.shape[:2]
                ratio = image_width / float(image_height)
                max_wh_ratio = max(max_wh_ratio, ratio)
            for position in range(begin, end):
                normalized = recognizer.resize_norm_img(images[indices[position]], max_wh_ratio)
                normalized_batch.append(normalized[np.newaxis, :])
            batch = np.concatenate(normalized_batch).astype(np.float32)
            predictions = recognizer.session(batch)[0]
            for offset in range(end - begin):
                original_index = indices[begin + offset]
                prediction = predictions[offset:offset + 1]
                text, confidence = recognizer.postprocess_op(prediction, False)[0]
                text = _restore_ctc_spaces(
                    text,
                    predictions[offset],
                    recognizer.postprocess_op.character,
                )
                results[original_index] = (text, confidence)
        return results

    def _recognize(self, image: bytes) -> Any:
        """执行文本检测、方向矫正、识别与原始坐标还原。

        :param image: JPEG 图像字节
        :return: RapidOCR 行结果
        """
        raw_image = self._engine.load_img(image)
        raw_height, raw_width = raw_image.shape[:2]
        operation_record: dict[str, Any] = {}
        processed, ratio_h, ratio_w = self._engine.preprocess(raw_image)
        operation_record["preprocess"] = {"ratio_h": ratio_h, "ratio_w": ratio_w}
        processed, operation_record = self._engine.maybe_add_letterbox(processed, operation_record)
        boxes, _elapsed = self._engine.auto_text_det(processed)
        if boxes is None:
            return []
        images = self._engine.get_crop_img_list(processed, boxes)
        images, class_results, _elapsed = self._engine.text_cls(images)
        results = self._recognize_text(images)
        original_boxes = self._engine._get_origin_points(
            boxes,
            operation_record,
            raw_height,
            raw_width,
        )
        rows, _elapsed = self._engine.get_final_res(
            original_boxes,
            class_results,
            results,
            0.0,
            0.0,
            0.0,
        )
        return rows

    def recognize(self, image: bytes) -> list[OcrLine]:
        """识别一张图像并按纵坐标、横坐标返回有效文字行。

        :param image: JPEG 图像字节
        :return: 阅读顺序排列的 OCR 行
        """
        try:
            result = self._recognize(image)
        except Exception as error:
            raise OcrEngineError(type(error).__name__) from error
        return normalize_ocr_result(result)


def normalize_ocr_result(result: Any) -> list[OcrLine]:
    """将 RapidOCR 响应转换为稳定的行模型并过滤空文本。

    :param result: RapidOCR 原始识别结果
    :return: 排序后的 OCR 行
    """
    lines: list[OcrLine] = []
    for item in result or []:
        try:
            points, text = item[0], str(item[1]).strip()
            if not text or len(points) < 4:
                continue
            bbox = _box_span(points)
            if bbox[2] <= bbox[0] or bbox[3] <= bbox[1]:
                continue
            lines.append(OcrLine(text=text, bbox=bbox))
        except (TypeError, ValueError, IndexError) as error:
            raise OcrEngineError("invalid OCR response") from error
    lines.sort(key=lambda line: (line.bbox[1], line.bbox[0]))
    return lines
