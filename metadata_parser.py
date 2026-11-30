"""Read prompts from AI image metadata (A1111 / Forge / ComfyUI).

Ported from PersonalTools checkDuplicate3.py (docs/20261130_metadata_parser_handoff.md there).
Entry point: read_generation_metadata(img) with an image opened by PIL.Image.open.
"""
import json
import re
from collections import OrderedDict

A1111_PARAM_KEYS = ("Steps", "Size", "Seed", "Sampler", "CFG scale", "Model", "Model hash", "Lora hashes", "Version")
_PARAM_LINE_RE = re.compile(r"^(?:%s): " % "|".join(re.escape(k) for k in A1111_PARAM_KEYS))
NEGATIVE_MARK = "Negative prompt:"

_SOURCE_INPUTS = ("positive", "conditioning", "negative")
_TEXT_INPUTS = ("text", "text_g", "value")
MAX_TRACE_DEPTH = 25
EXIF_IFD = 0x8769
EXIF_USER_COMMENT = 37510


def _split_a1111(text):
    """Return (body_lines, params_line). params_line is '' when there is none."""
    lines = text.replace("\r\n", "\n").split("\n")
    for idx in range(len(lines) - 1, -1, -1):
        line = lines[idx].strip()
        if not line:
            continue
        if _PARAM_LINE_RE.match(line):
            return lines[:idx], line
        break
    return lines, ""


def parse_a1111(text):
    """Split A1111 `parameters` text into (positive, negative)."""
    body, _ = _split_a1111(text)

    # The real marker is the LAST line starting with it; LLM prompts may contain it mid-line.
    neg_idx = None
    for idx in range(len(body) - 1, -1, -1):
        if body[idx].lstrip().startswith(NEGATIVE_MARK):
            neg_idx = idx
            break
    if neg_idx is None:
        return "\n".join(body).strip(), ""

    positive = "\n".join(body[:neg_idx]).strip()
    first_negative = body[neg_idx].lstrip()[len(NEGATIVE_MARK):]
    negative = "\n".join([first_negative] + body[neg_idx + 1:]).strip()
    return positive, negative


def a1111_params(text):
    """Key/value pairs of the A1111 params line (`Steps: 25, Sampler: ..., Size: ...`)."""
    _, line = _split_a1111(text)
    pairs = OrderedDict()
    for segment in _split_top_level_commas(line):
        if ":" in segment:
            key, value = segment.split(":", 1)
            pairs[key.strip()] = value.strip()
    return pairs


def _split_top_level_commas(line):
    """Split on commas outside brackets and double quotes (`Lora hashes: "a: 1, b: 2"`)."""
    segments, current, depth, in_quote = [], [], 0, False
    for ch in line:
        if ch == '"':
            in_quote = not in_quote
        elif not in_quote and ch in "([{":
            depth += 1
        elif not in_quote and ch in ")]}":
            depth = max(0, depth - 1)
        elif ch == "," and depth == 0 and not in_quote:
            segments.append("".join(current).strip())
            current = []
            continue
        current.append(ch)
    segments.append("".join(current).strip())
    return [s for s in segments if s]


def _is_link(value):
    return isinstance(value, list) and len(value) == 2 and isinstance(value[0], (str, int))


def _resolve_text(graph, value, depth=0, seen=frozenset()):
    """Rebuild the string behind a ComfyUI input, or None if any node on the way is unknown.

    Never falls back to preview widgets: they can hold the prompt of an earlier run.
    """
    if isinstance(value, str):
        return value
    if not _is_link(value) or depth > MAX_TRACE_DEPTH:
        return None
    node_id = str(value[0])
    node = graph.get(node_id)
    if node_id in seen or not isinstance(node, dict):
        return None
    seen = seen | {node_id}
    inputs = node.get("inputs", {})

    if node.get("class_type") == "StringConcatenate":
        parts = [_resolve_text(graph, inputs.get(k, ""), depth + 1, seen) for k in ("string_a", "string_b")]
        if None in parts:
            return None
        delimiter = inputs.get("delimiter", "")
        return (delimiter if isinstance(delimiter, str) else "").join(p for p in parts if p)

    for key in _TEXT_INPUTS:
        if key in inputs:
            return _resolve_text(graph, inputs[key], depth + 1, seen)
    links = [v for v in inputs.values() if _is_link(v)]
    if len(links) == 1:  # reroute / single-branch switch
        return _resolve_text(graph, links[0], depth + 1, seen)
    return None


def trace_comfy_prompt(graph):
    """Return (positive, negative) traced from sampler/guider inputs; '' when not recoverable."""
    positives, negatives = [], []
    for node in graph.values():
        inputs = node.get("inputs", {}) if isinstance(node, dict) else {}
        for key in _SOURCE_INPUTS:
            if _is_link(inputs.get(key)):
                text = _resolve_text(graph, inputs[key])
                if text and text.strip():
                    (negatives if key == "negative" else positives).append(text.strip())
    return max(positives, key=len, default=""), max(negatives, key=len, default="")


def _decode_user_comment(raw):
    """Decode an EXIF UserComment (how A1111 stores prompts in JPEG/WebP)."""
    if isinstance(raw, str):
        return raw
    if not isinstance(raw, bytes):
        return ""
    if raw.startswith(b"UNICODE\0"):
        body = raw[8:]
        # Wrong byte order decodes without error into garbage, so guess it from the first byte.
        encoding = "utf-16-be" if body[:1] == b"\0" else "utf-16-le"
        return body.decode(encoding, errors="ignore")
    if raw.startswith(b"ASCII\0\0\0"):
        return raw[8:].decode("ascii", errors="ignore")
    return ""


def _comfy_graph(info):
    raw = info.get("prompt")
    if not isinstance(raw, str):
        return None
    try:
        graph = json.loads(raw)
    except ValueError:
        return None
    if isinstance(graph, dict) and any(isinstance(n, dict) and "class_type" in n for n in graph.values()):
        return graph
    return None


def read_generation_metadata(img):
    """Return {"format", "positive", "negative", "text"} or None. Never reads the `workflow` chunk.

    `text` is the raw A1111 text (from `parameters` or EXIF UserComment); '' for ComfyUI-only images.
    """
    info = getattr(img, "info", None) or {}
    graph = _comfy_graph(info)

    text = info.get("parameters")
    if not isinstance(text, str) or not text.strip():
        try:
            text = _decode_user_comment(img.getexif().get_ifd(EXIF_IFD).get(EXIF_USER_COMMENT))
        except Exception:
            text = ""

    if text.strip():
        positive, negative = parse_a1111(text)
        fmt = "ComfyUI+A1111" if graph is not None else "A1111"
    elif graph is not None:
        positive, negative = trace_comfy_prompt(graph)
        fmt, text = "ComfyUI", ""
    else:
        return None
    return {"format": fmt, "positive": positive, "negative": negative, "text": text}
