"""Unit tests for the detection module (no GPU, no DART needed).  Run: python -m unittest discover tests"""
import json
import tempfile
import textwrap
import unittest
from pathlib import Path

from pipeline.modules.detection.config import ConfigError, load_config
from pipeline.modules.detection.detector import Detector
from pipeline.modules.detection.engines import EngineStore
from pipeline.modules.detection.hardware import hardware_key
from pipeline.modules.detection.outputs import frame_record, write_json

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "config" / "detection.toml"


class FakePredictor:
    """Stands in for DART: counts backbone calls and returns fixed detections (prompts as names)."""
    def __init__(self):
        self.set_image_calls = self.predict_calls = 0

    def set_image(self, image):
        self.set_image_calls += 1
        return {"state": 1}

    def predict(self, state, confidence_threshold, nms_threshold, per_class_nms):
        self.predict_calls += 1
        self.last_conf = confidence_threshold
        return {"boxes": [[0, 0, 10, 10], [5, 5, 50, 50], [1, 1, 2, 2], [9, 9, 99, 99]],
                "scores": [0.70, 0.62, 0.99, 0.30],
                "class_names": ["pothole", "tree", "unknown prompt", "building"]}


class ConfigTests(unittest.TestCase):
    def test_shipped_config_is_valid(self):
        cfg = load_config(CONFIG)
        self.assertEqual(len(cfg.classes), 11)
        self.assertEqual(cfg.imgsz, 1008)
        self.assertAlmostEqual(cfg.min_threshold, 0.50)

    def test_text_cache_name_changes_with_prompts(self):
        a = load_config(CONFIG)
        text = CONFIG.read_text().replace('prompt = "tree"', 'prompt = "large tree"')
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "c.toml"
            p.write_text(text)
            self.assertNotEqual(a.text_cache_name, load_config(p).text_cache_name)

    def test_bad_values_are_all_reported(self):
        bad = textwrap.dedent("""
            [model]
            imgsz = 1000
            [engine]
            backbone = "gpu"
            [classes.a]
            prompt = "x"
            threshold = 1.5
            group = "sky"
            [classes.b]
            prompt = "x"
            threshold = 0.5
        """)
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "c.toml"
            p.write_text(bad)
            with self.assertRaises(ConfigError) as cm:
                load_config(p)
        msg = str(cm.exception)
        for part in ("divisible by 14", "engine.backbone", "threshold", "group", "same prompt"):
            self.assertIn(part, msg)


class DetectorTests(unittest.TestCase):
    def setUp(self):
        self.cfg = load_config(CONFIG)
        self.fake = FakePredictor()
        self.det = Detector(self.cfg, self.fake)

    def test_backbone_runs_once_per_image_and_classes_share_it(self):
        self.det.detect(object())
        self.assertEqual((self.fake.set_image_calls, self.fake.predict_calls), (1, 1))

    def test_per_class_thresholds_and_label_mapping(self):
        dets = self.det.detect(object())
        # pothole 0.70>=0.65 keep | tree 0.62>=0.60 keep | unknown prompt dropped | building 0.30<0.56 dropped
        self.assertEqual([(d.label, d.score) for d in dets], [("pothole", 0.70), ("tree", 0.62)])
        self.assertEqual(self.fake.last_conf, self.cfg.min_threshold)


class OutputTests(unittest.TestCase):
    def test_json_schema_matches_previous_stage_format(self):
        cfg = load_config(CONFIG)
        dets = Detector(cfg, FakePredictor()).detect(object())
        rec = frame_record("frame_000000.jpg", dets, cfg)
        self.assertEqual(rec["class_count"], {"pothole": 1, "tree": 1})
        self.assertEqual(rec["detections"]["surrounding"][0]["label"], "tree")
        road = rec["detections"]["road"]
        self.assertEqual(road["objects"][0]["instances"][0], {"id": 1, "score": 0.7, "box_xyxy": [0.0, 0.0, 10.0, 10.0]})
        self.assertEqual(road["surface"], [])
        self.assertIsNone(road["geometry"])
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "job" / "job.json"
            write_json("job", [rec], path, cfg)
            doc = json.loads(path.read_text())
            self.assertEqual((doc["folder"], doc["num_frames"]), ("job", 1))
            self.assertEqual(doc["metadata"]["class_configuration"]["tree"], 0.6)
            self.assertFalse(list(path.parent.glob("*.tmp")))


class EngineStoreTests(unittest.TestCase):
    def test_names_and_missing(self):
        cfg = load_config(CONFIG)
        with tempfile.TemporaryDirectory() as d:
            store = EngineStore(Path(d), "GPU_sm86_trt10.1")
            self.assertEqual(sorted(store.missing(cfg)), ["backbone", "enc_dec"])
            store.dir.mkdir(parents=True)
            for p in store.required(cfg).values():
                p.write_bytes(b"x")
            self.assertEqual(store.missing(cfg), [])
            self.assertEqual(store.enc_dec(1008, 4).name, "enc_dec_img1008_c4.engine")

    def test_workspace_cleans_up_and_publish_is_atomic(self):
        with tempfile.TemporaryDirectory() as d:
            store = EngineStore(Path(d), "k")
            final = store.backbone(1008)
            with self.assertRaises(RuntimeError):
                with store.workspace() as tmp:
                    (tmp / "partial.engine").write_bytes(b"half")
                    raise RuntimeError("build failed")
            self.assertFalse(final.exists())
            self.assertEqual([p.name for p in store.dir.iterdir()], [])
            with store.workspace() as tmp:
                built = tmp / "b.engine"
                built.write_bytes(b"done")
                store.publish(built, final, {"imgsz": 1008})
            self.assertEqual(final.read_bytes(), b"done")
            self.assertIn("backbone_img1008.engine", json.loads((store.dir / "manifest.json").read_text()))

    def test_hardware_key(self):
        probe = {"cuda_available": True, "gpu": "NVIDIA GeForce RTX 3080", "compute_capability": "86", "tensorrt": "10.16.1.11"}
        self.assertEqual(hardware_key(probe), "NVIDIA_GeForce_RTX_3080_sm86_trt10.16.1.11")
        with self.assertRaises(RuntimeError):
            hardware_key({**probe, "tensorrt": None})


class BBoxFilterTests(unittest.TestCase):
    def test_edge_cases_and_degenerate_boxes(self):
        from pipeline.modules.detection.bbox_filter import BBoxFilter
        from pipeline.modules.detection.detector import Detection
        f = BBoxFilter()
        # Inverted coords [100, 100, 50, 50] should be fixed
        # Sliver [10, 10, 11, 12] should be dropped (<4px)
        # Out of bounds [-10, -10, 2000, 2000] should be clamped
        # Tiny area box should be dropped by normalized area threshold
        dets = [
            Detection("building", 0.9, [100.0, 100.0, 50.0, 50.0]),
            Detection("tree", 0.8, [10.0, 10.0, 11.0, 12.0]),
            Detection("shop", 0.85, [-10.0, -10.0, 500.0, 400.0]),
        ]
        filtered = f.filter(dets, 1000, 1000)
        # Only shop survives (building was 50x50 = 2500 < 4000 min_normalized_area for building)
        labels = [d.label for d in filtered]
        self.assertNotIn("tree", labels)
        self.assertIn("shop", labels)
        # Empty inputs should not crash
        self.assertEqual(f.filter([], 1000, 1000), [])
        self.assertEqual(f.filter(dets, 0, 0), dets)

    def test_same_class_nms_and_containment_merge(self):
        from pipeline.modules.detection.bbox_filter import BBoxFilter
        from pipeline.modules.detection.detector import Detection
        f = BBoxFilter()
        dets = [
            Detection("tree", 0.90, [100.0, 100.0, 300.0, 300.0]),
            Detection("tree", 0.70, [110.0, 110.0, 290.0, 290.0]), # heavily nested in parent -> merged & suppressed
            Detection("tree", 0.85, [500.0, 500.0, 700.0, 700.0]), # separate tree -> kept
        ]
        res = f.filter(dets, 1000, 1000)
        self.assertEqual(len(res), 2)
        self.assertEqual(res[0].score, 0.90)

    def test_cross_class_containment_and_ground_depth_guard(self):
        from pipeline.modules.detection.bbox_filter import BBoxFilter
        from pipeline.modules.detection.detector import Detection
        f = BBoxFilter()
        # 1. Hoarding on a shopfront -> dropped
        dets1 = [
            Detection("shop", 0.80, [100.0, 200.0, 400.0, 500.0]),
            Detection("hoarding", 0.75, [150.0, 220.0, 350.0, 300.0]), # inside shop
        ]
        res1 = f.filter(dets1, 1000, 1000)
        self.assertEqual([d.label for d in res1], ["shop"])

        # 2. Pothole inside manhole cover -> dropped
        dets2 = [
            Detection("manhole", 0.85, [200.0, 600.0, 280.0, 680.0]),
            Detection("pothole", 0.70, [210.0, 610.0, 270.0, 670.0]),
        ]
        res2 = f.filter(dets2, 1000, 1000)
        self.assertEqual([d.label for d in res2], ["manhole"])

        # 3. Hoarding on building facade vs Foreground billboard with lower ground base
        dets3 = [
            # Building in background: y1=100, y2=500
            Detection("building", 0.88, [100.0, 100.0, 600.0, 500.0]),
            # Facade sign: base at y2=300 (well within building) -> dropped
            Detection("hoarding", 0.70, [200.0, 200.0, 300.0, 300.0]),
            # Foreground billboard: base at y2=550 (lower ground contact) -> PROTECTED!
            Detection("hoarding", 0.92, [350.0, 200.0, 480.0, 550.0]),
        ]
        res3 = f.filter(dets3, 1000, 1000)
        hoardings = [d for d in res3 if d.label == "hoarding"]
        self.assertEqual(len(hoardings), 1)
        self.assertEqual(hoardings[0].score, 0.92)

    def test_commercial_building_relabeling(self):
        from pipeline.modules.detection.bbox_filter import BBoxFilter
        from pipeline.modules.detection.detector import Detection
        from pipeline.modules.detection.outputs import frame_record
        cfg = load_config(CONFIG)
        f = BBoxFilter()
        dets = [
            # Building with shop inside
            Detection("building", 0.90, [100.0, 100.0, 800.0, 700.0]),
            Detection("shop", 0.85, [200.0, 400.0, 400.0, 600.0]),
        ]
        res = f.filter(dets, 1000, 1000)
        labels = [d.label for d in res]
        self.assertIn("commercial building", labels)
        self.assertNotIn("building", labels)
        self.assertIn("shop", labels)
        # Verify JSON serialization works without error
        rec = frame_record("frame_000000.jpg", res, cfg)
        surrounding_labels = [g["label"] for g in rec["detections"]["surrounding"]]
        self.assertIn("commercial building", surrounding_labels)

    def test_drainage_gutter_vs_puddle(self):
        from pipeline.modules.detection.bbox_filter import BBoxFilter
        from pipeline.modules.detection.detector import Detection
        f = BBoxFilter()
        dets = [
            # Road surface: x1=100, x2=900 (width=800, central corridor 220 to 780)
            Detection("road", 0.90, [100.0, 400.0, 900.0, 900.0]),
            # 1. Roadside linear gutter (high aspect ratio 50x500 -> AR=10): KEPT
            Detection("drainage", 0.80, [110.0, 400.0, 160.0, 900.0]),
            # 2. Central water puddle (low aspect ratio 100x80 -> AR=1.25, cx=500 in center): DROPPED
            Detection("drainage", 0.75, [450.0, 600.0, 550.0, 680.0]),
        ]
        res = f.filter(dets, 1000, 1000)
        drainage_dets = [d for d in res if d.label == "drainage"]
        self.assertEqual(len(drainage_dets), 1)
        self.assertEqual(drainage_dets[0].box_xyxy[0], 110.0)

    def test_hoarding_35_percent_lower_end_filter(self):
        from pipeline.modules.detection.bbox_filter import BBoxFilter
        from pipeline.modules.detection.detector import Detection
        f = BBoxFilter()
        dets = [
            # 1. Overhead/mid-level billboard (y1=200, y2=400): KEPT
            Detection("hoarding", 0.88, [200.0, 200.0, 500.0, 400.0]),
            # 2. Unipole with pillar starting lower but head high (y1=250, y2=750, yc=500): KEPT
            Detection("hoarding", 0.90, [600.0, 250.0, 750.0, 750.0]),
            # 3. Ground-level fence banner in bottom 35% (y1=700, y2=850, yc=775 >= 650): DROPPED
            Detection("hoarding", 0.72, [100.0, 700.0, 300.0, 850.0]),
        ]
        res = f.filter(dets, 1000, 1000)
        hoardings = [d for d in res if d.label == "hoarding"]
        self.assertEqual(len(hoardings), 2)
        boxes = [d.box_xyxy for d in hoardings]
        self.assertNotIn([100.0, 700.0, 300.0, 850.0], boxes)


if __name__ == "__main__":
    unittest.main()
