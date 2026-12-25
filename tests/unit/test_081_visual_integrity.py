import unittest
from ai_studio.core.production.image_contract import expected_canvas

def node(cls, **fields):
    return {"class_type": cls, "inputs": fields}


class ImageContract(unittest.TestCase):
    def test_only_pixel_chain_counts_and_downstream_scaling_wins(self):
        graph = {"out":node("SaveImage", images=["invert",0]),
                 "invert":node("ImageInvert", image=["scale",0]),
                 "scale":node("ImageScale", image=["decode",0], width=120, height=80),
                 "decode":node("VAEDecode", samples=["sample",0]),
                 "sample":node("KSampler", latent_image=["empty",0], positive=["ref",0]),
                 "empty":node("EmptyLatentImage", width=64, height=96),
                 "ref":node("EmptyLatentImage", width=384, height=640)}
        out = {"media_type":"image","node":"out"}
        self.assertEqual(expected_canvas(graph, out, {}, {}), (120,80))
        graph["invert"]["inputs"]["image"] = ["decode",0]
        self.assertEqual(expected_canvas(graph, out, {}, {}), (64,96))
        graph["decode"]["inputs"]["samples"] = ["unknown",0]
        graph["unknown"] = node("VAEEncode", pixels=["ref",0])
        self.assertIsNone(expected_canvas(graph, out, {}, {}))

    def test_mask_contract_uses_source_not_edit_patch(self):
        graph={"out":node("SaveImage", images=["scale",0]),
               "scale":node("ImageScale", width=64,height=96)}
        binds={"source":{"node":"src","input":"image"},"mask":{"node":"mask","input":"image"}}
        self.assertEqual(expected_canvas(graph,{"node":"out","media_type":"image"}, binds,
                                         {"source":(128,256), "mask":(128,256)}),(128,256))

    def test_unknown_or_wrong_slot_does_not_claim_dimensions(self):
        graph={"out":node("SaveImage", images=["source",1]),
               "source":node("LoadImage", image="mock")}
        out={"node":"out","media_type":"image"}
        binds={"ref_1":{"node":"source","input":"image"}}
        self.assertIsNone(expected_canvas(graph,out,binds,{"ref_1":(24,36)}))
        graph["out"]["inputs"]["images"]=["source",0]
        self.assertEqual(expected_canvas(graph,out,binds,{"ref_1":(24,36)}),(24,36))


class RepairMaskContract(unittest.TestCase):
    @staticmethod
    def data(image, fmt="PNG"):
        import io
        buf = io.BytesIO()
        image.save(buf, format=fmt)
        return buf.getvalue()

    def test_direct_route_mask_must_be_grayscale_png_with_retain_and_edit_pixels(self):
        from PIL import Image
        from ai_studio.core.production.qwen_visual import check_repair_input
        color = Image.new("RGB", (8, 8), "black")
        color.putpixel((1, 1), (255, 0, 0))
        for mask, fmt in ((color, "PNG"), (Image.new("L", (8, 8), 0), "PNG"),
                          (Image.new("L", (8, 8), 255), "PNG")):
            with self.subTest(mode=mask.mode, extrema=mask.getextrema()):
                with self.assertRaisesRegex(ValueError, "mask"):
                    check_repair_input(self.data(mask, fmt), "mask")
        valid = Image.new("L", (8, 8), 0)
        valid.putpixel((1, 1), 255)
        check_repair_input(self.data(valid), "mask")
