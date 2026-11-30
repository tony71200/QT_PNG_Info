"""Tests for metadata_parser. Run: python -m unittest test_metadata_parser -v"""
import io
import json
import os
import unittest

from PIL import Image, PngImagePlugin

import metadata_parser as mp


def png_with(**chunks):
    info = PngImagePlugin.PngInfo()
    for key, value in chunks.items():
        info.add_text(key, value)
    buf = io.BytesIO()
    Image.new("RGB", (8, 8)).save(buf, format="PNG", pnginfo=info)
    buf.seek(0)
    return Image.open(buf)


def jpeg_with_user_comment(raw):
    exif = Image.Exif()
    exif.get_ifd(mp.EXIF_IFD)[mp.EXIF_USER_COMMENT] = raw
    buf = io.BytesIO()
    Image.new("RGB", (8, 8)).save(buf, format="JPEG", exif=exif)
    buf.seek(0)
    return Image.open(buf)


CAT_GRAPH = {
    "1": {"class_type": "PrimitiveString", "inputs": {"value": "photo of a cat"}},
    "2": {"class_type": "StringConcatenate", "inputs": {"string_a": "Trigger", "string_b": ["1", 0], "delimiter": ". "}},
    "3": {"class_type": "CLIPTextEncode", "inputs": {"text": ["2", 0], "clip": ["9", 1]}},
    "4": {"class_type": "CLIPTextEncode", "inputs": {"text": "blurry", "clip": ["9", 1]}},
    "5": {"class_type": "KSampler", "inputs": {"positive": ["3", 0], "negative": ["4", 0], "model": ["9", 0]}},
}


class ParseA1111Test(unittest.TestCase):
    def test_basic(self):
        text = ("<lora:leon:0.8>, (jieowon:1.2), 1boy, solo\nNegative prompt: logo, beard\n"
                "Steps: 25, Sampler: Euler a, CFG scale: 5, Seed: 2677294275, Size: 980x1216, Model: kage")
        self.assertEqual(mp.parse_a1111(text), ("<lora:leon:0.8>, (jieowon:1.2), 1boy, solo", "logo, beard"))

    def test_size_line_and_blank_lines(self):
        text = "IvanRyo, a guy.photo by pool\n<lora:Ivan:1>\n\nNegative prompt: \nSize: 896x1216, Lora hashes: \"Ivan: 98aedf61d415\""
        self.assertEqual(mp.parse_a1111(text), ("IvanRyo, a guy.photo by pool\n<lora:Ivan:1>", ""))

    def test_negative_marker_mid_line_is_prompt(self):
        text = ("Aust1n. A 25yo man. Negative prompt: Anime, CGI. He wears brief.\n<lora:(Aust1n)Krea2_90:1>\n\n"
                "Negative prompt: \nSteps: 8, Seed: 121")
        positive, negative = mp.parse_a1111(text)
        self.assertIn("Negative prompt: Anime", positive)
        self.assertEqual(negative, "")

    def test_unknown_key_line_stays_in_prompt(self):
        self.assertEqual(mp.parse_a1111("a cat\nAppearance: tall"), ("a cat\nAppearance: tall", ""))

    def test_multiline_negative(self):
        self.assertEqual(mp.parse_a1111("a\nNegative prompt: x\ny\nSteps: 1"), ("a", "x\ny"))

    def test_crlf(self):
        self.assertEqual(mp.parse_a1111("a\r\nNegative prompt: x\r\nSteps: 1"), ("a", "x"))


class A1111ParamsTest(unittest.TestCase):
    def test_params_line(self):
        text = "a\nNegative prompt: x\nSteps: 25, Sampler: Euler a, Size: 980x1216, Lora hashes: \"Ivan: 98ae, Leo: 12\""
        self.assertEqual(dict(mp.a1111_params(text)),
                         {"Steps": "25", "Sampler": "Euler a", "Size": "980x1216", "Lora hashes": "\"Ivan: 98ae, Leo: 12\""})

    def test_no_params_line(self):
        self.assertEqual(dict(mp.a1111_params("a cat\nAppearance: tall")), {})


class TraceComfyPromptTest(unittest.TestCase):
    def test_concat_chain(self):
        self.assertEqual(mp.trace_comfy_prompt(CAT_GRAPH), ("Trigger. photo of a cat", "blurry"))

    def test_unknown_node_drops_whole_source_and_ignores_preview(self):
        graph = {
            "1": {"class_type": "Text_Splitter", "inputs": {"file": "list.txt", "Preview Positive Prompt": "stale"}},
            "2": {"class_type": "StringConcatenate", "inputs": {"string_a": "IvanRyo", "string_b": ["1", 0], "delimiter": ", "}},
            "3": {"class_type": "CLIPTextEncode", "inputs": {"text": ["2", 0], "clip": ["9", 1]}},
            "4": {"class_type": "KSampler", "inputs": {"positive": ["3", 0]}},
        }
        self.assertEqual(mp.trace_comfy_prompt(graph)[0], "")

    def test_reroute_cycle_terminates(self):
        graph = {
            "1": {"class_type": "Reroute", "inputs": {"input": ["2", 0]}},
            "2": {"class_type": "Reroute", "inputs": {"input": ["1", 0]}},
            "3": {"class_type": "KSampler", "inputs": {"positive": ["1", 0], "negative": ["2", 0]}},
        }
        self.assertEqual(mp.trace_comfy_prompt(graph), ("", ""))


class DecodeUserCommentTest(unittest.TestCase):
    def test_unicode_both_byte_orders(self):
        self.assertEqual(mp._decode_user_comment(b"UNICODE\0" + "a dog".encode("utf-16-be")), "a dog")
        self.assertEqual(mp._decode_user_comment(b"UNICODE\0" + "a dog".encode("utf-16-le")), "a dog")

    def test_ascii_and_unknown(self):
        self.assertEqual(mp._decode_user_comment(b"ASCII\0\0\0a dog"), "a dog")
        self.assertEqual(mp._decode_user_comment(b"JIS\0\0\0\0\0a dog"), "")


class ReadGenerationMetadataTest(unittest.TestCase):
    A1111 = "a cat\nNegative prompt: blurry\nSteps: 20, Size: 8x8"

    def test_a1111(self):
        meta = mp.read_generation_metadata(png_with(parameters=self.A1111))
        self.assertEqual(meta, {"format": "A1111", "positive": "a cat", "negative": "blurry", "text": self.A1111})

    def test_comfy_plus_a1111_uses_parameters(self):
        meta = mp.read_generation_metadata(png_with(parameters=self.A1111, prompt=json.dumps(CAT_GRAPH)))
        self.assertEqual((meta["format"], meta["positive"]), ("ComfyUI+A1111", "a cat"))

    def test_comfy_only_traces_graph(self):
        meta = mp.read_generation_metadata(png_with(prompt=json.dumps(CAT_GRAPH)))
        self.assertEqual(meta, {"format": "ComfyUI", "positive": "Trigger. photo of a cat", "negative": "blurry", "text": ""})

    def test_workflow_chunk_is_never_read(self):
        workflow = json.dumps({"nodes": [{"widgets_values": ["a cat\nNegative prompt: x\nSteps: 1"]}]})
        self.assertIsNone(mp.read_generation_metadata(png_with(workflow=workflow)))

    def test_no_metadata(self):
        self.assertIsNone(mp.read_generation_metadata(png_with()))

    def test_jpeg_user_comment(self):
        raw = b"UNICODE\0" + self.A1111.encode("utf-16-be")
        meta = mp.read_generation_metadata(jpeg_with_user_comment(raw))
        self.assertEqual((meta["format"], meta["positive"], meta["negative"]), ("A1111", "a cat", "blurry"))


SAMPLES = {
    r"H:\90_Archive\91_Generate_Image_Video\00060-20260102123420_66e3c1cf0a_2677294275.png":
        ("A1111", "<lora:leon_hart_style_r1:0.8>, (jieowon:1.2)"),
    r"H:\004_Learn\stablediff\ZImage_2026_09_18\ZImage_IvanRyo_2026_09_18_134006_00001.png":
        ("ComfyUI+A1111", "IvanRyo, a 25-year-olds asian guy.ultra HD 16K"),
    r"H:\004_Learn\stablediff\ZImage_2026_09_18\ZImage_IvanRyo_2026_09_18_160709_00001.png":
        ("ComfyUI+A1111", "IvanRyo, a 25-year-olds asian guy.photograph from a distance"),
    r"H:\00_Inbox\Krea2_2026_11_21_2\Krea2_T2I_v4_Aust1n_0_261121_121_00001.png":
        ("ComfyUI+A1111", "Aust1n. A 25yo young dude man."),
}


class RealSampleTest(unittest.TestCase):
    def test_formats_and_prompt_starts(self):
        for path, (fmt, start) in SAMPLES.items():
            with self.subTest(path=path):
                if not os.path.exists(path):
                    self.skipTest("sample image missing: " + path)
                with Image.open(path) as img:
                    meta = mp.read_generation_metadata(img)
                self.assertEqual(meta["format"], fmt)
                self.assertTrue(meta["positive"].startswith(start), meta["positive"][:120])
                self.assertLess(len(meta["positive"]), 5000)


if __name__ == "__main__":
    unittest.main()
