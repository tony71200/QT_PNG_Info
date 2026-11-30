"""Create sample images for docs/20261130_manual_test_metadata_parser.html.

Usage: python docs\\make_test_images.py [output_folder]   (default: %TEMP%\\qt_png_info_test)
"""
import json
import os
import sys

from PIL import Image, PngImagePlugin

EXIF_IFD, EXIF_USER_COMMENT = 0x8769, 37510
A1111 = "a cat\nbody: slim\nNegative prompt: blurry\nSteps: 20, Sampler: Euler a, Size: 64x96"
GRAPH_OK = {
    "1": {"class_type": "CLIPTextEncode", "inputs": {"text": "a red fox in snow"}},
    "2": {"class_type": "CLIPTextEncode", "inputs": {"text": "blurry"}},
    "3": {"class_type": "KSampler", "inputs": {"positive": ["1", 0], "negative": ["2", 0]}},
}
GRAPH_LLM = {
    "1": {"class_type": "TextGenerate", "inputs": {"prompt": "x", "Preview Positive Prompt": "stale prompt"}},
    "2": {"class_type": "CLIPTextEncode", "inputs": {"text": ["1", 0]}},
    "3": {"class_type": "KSampler", "inputs": {"positive": ["2", 0]}},
}
WORKFLOW = json.dumps({"nodes": [{"widgets_values": ["workflow text must never show"]}]})


def png(folder, name, **chunks):
    info = PngImagePlugin.PngInfo()
    for key, value in chunks.items():
        info.add_text(key, value)
    Image.new("RGB", (64, 96), "gray").save(os.path.join(folder, name), pnginfo=info)


def main():
    folder = sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.environ.get("TEMP", "."), "qt_png_info_test")
    os.makedirs(folder, exist_ok=True)
    png(folder, "1_a1111.png", parameters=A1111)
    png(folder, "2_comfy_traced.png", prompt=json.dumps(GRAPH_OK), workflow=WORKFLOW)
    png(folder, "3_comfy_not_recoverable.png", prompt=json.dumps(GRAPH_LLM), workflow=WORKFLOW)
    png(folder, "4_no_metadata.png")
    exif = Image.Exif()
    exif.get_ifd(EXIF_IFD)[EXIF_USER_COMMENT] = b"UNICODE\0" + A1111.encode("utf-16-be")
    Image.new("RGB", (64, 96), "gray").save(os.path.join(folder, "5_a1111_exif.jpg"), exif=exif)
    print(folder)


if __name__ == "__main__":
    main()
