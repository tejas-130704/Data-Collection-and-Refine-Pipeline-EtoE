"""Unit tests verifying the BBoxFilterNode algorithms."""

import unittest
from bbox_filter_node import (
    BBoxContainmentRule,
    BBoxFilterConfig,
    BBoxFilterNode,
    BBoxRelabelRule,
    Detection,
    DrainagePuddleRule,
    FrameResult,
    bbox_aspect_ratio,
    bbox_containment_ratio,
    bbox_iou,
)


class TestBBoxFilterNode(unittest.TestCase):
    def setUp(self):
        self.config = BBoxFilterConfig()
        self.node = BBoxFilterNode(self.config)
        self.frame_w = 3840
        self.frame_h = 1920

    def test_min_area_and_sliver_filter(self):
        # 1. 2px sliver -> should be dropped
        sliver = Detection("pothole", 0.9, [100.0, 100.0, 102.0, 200.0])
        # 2. Extremely tiny box (< min_normalized_area) -> should be dropped
        tiny = Detection("tree", 0.9, [500.0, 500.0, 505.0, 505.0]) # 25 px on 7.3M px frame
        # 3. Valid pothole -> should survive
        valid_pothole = Detection("pothole", 0.88, [1000.0, 1000.0, 1040.0, 1040.0]) # 1600 px (~0.0002)

        res = FrameResult(
            frame_name="f1",
            width=self.frame_w,
            height=self.frame_h,
            detections=[sliver, tiny, valid_pothole],
        )
        filtered = self.node.filter_frame(res)
        self.assertEqual(len(filtered.detections), 1)
        self.assertEqual(filtered.detections[0].label, "pothole")
        self.assertEqual(filtered.detections[0].box_xyxy, valid_pothole.box_xyxy)

    def test_nms_and_parent_containment_no_union_bloat(self):
        # Two overlapping trees (IoU ~ 0.70)
        t1 = Detection("tree", 0.92, [100.0, 100.0, 300.0, 500.0])
        t2 = Detection("tree", 0.75, [110.0, 120.0, 310.0, 510.0])
        # A small tree nested inside t1 (containment > 0.80)
        t3 = Detection("tree", 0.70, [150.0, 200.0, 250.0, 350.0])
        # A separate tree far away
        t4 = Detection("tree", 0.89, [800.0, 100.0, 1000.0, 500.0])

        res = FrameResult(
            frame_name="f2",
            width=self.frame_w,
            height=self.frame_h,
            detections=[t1, t2, t3, t4],
        )
        filtered = self.node.filter_frame(res)
        self.assertEqual(len(filtered.detections), 2)
        boxes = [d.box_xyxy for d in filtered.detections]
        # t1 should survive with its original box - NOT bloated to union [100, 100, 310, 510]!
        self.assertIn(t1.box_xyxy, boxes)
        self.assertIn(t4.box_xyxy, boxes)

    def test_relabel_and_execution_order(self):
        # A shop nested inside a building -> building should be relabeled to commercial building
        bldg = Detection("building", 0.80, [100.0, 100.0, 800.0, 800.0])
        shop = Detection("shop", 0.85, [200.0, 500.0, 400.0, 700.0])

        res = FrameResult(
            frame_name="f3",
            width=self.frame_w,
            height=self.frame_h,
            detections=[bldg, shop],
        )
        filtered = self.node.filter_frame(res)
        labels = [d.label for d in filtered.detections]
        self.assertIn("commercial building", labels)
        self.assertIn("shop", labels)
        self.assertNotIn("building", labels)

    def test_ground_contact_depth_occlusion_protection(self):
        # Background building: [x1=100, y1=100, x2=1000, y2=800]
        bldg = Detection("building", 0.90, [100.0, 100.0, 1000.0, 800.0])
        
        # 1. Attached facade sign: small area, well within building, base y2=500 <= bldg y2=800
        # Should be dropped as an attached facade element
        facade_sign = Detection("hoarding", 0.85, [400.0, 300.0, 550.0, 450.0])

        # 2. Standalone foreground billboard: sits 5m in front of camera on sidewalk
        # Its 2D box x1..x2 is inside bldg, but its base y2=950 is significantly lower
        # than bldg y2=800 (ground contact closer to camera).
        # MUST NOT be dropped!
        foreground_billboard = Detection("hoarding", 0.92, [400.0, 200.0, 700.0, 950.0])

        res = FrameResult(
            frame_name="f4",
            width=self.frame_w,
            height=self.frame_h,
            detections=[bldg, facade_sign, foreground_billboard],
        )
        filtered = self.node.filter_frame(res)
        boxes = [d.box_xyxy for d in filtered.detections]
        self.assertNotIn(facade_sign.box_xyxy, boxes, "Facade sign should be suppressed")
        self.assertIn(foreground_billboard.box_xyxy, boxes, "Foreground billboard must be preserved!")

    def test_drainage_gutter_vs_puddle_separation(self):
        # Road: spans x=500 to x=2500, y=800 to y=1800 (width=2000)
        # Driving corridor (middle 70%): x = 800 to 2200.
        # Shoulders (outer 15% each side): x=500..800 (left) and 2200..2500 (right).
        road = Detection("road", 0.95, [500.0, 800.0, 2500.0, 1800.0])

        # 1. Road water puddle: sits in the middle of driving lane (cx=1500), low aspect ratio (120x100 -> AR=1.2)
        puddle = Detection("drainage", 0.88, [1440.0, 1200.0, 1560.0, 1300.0])

        # 2. Real roadside drainage gutter: sits at lateral shoulder (cx=580), high aspect ratio (50x600 -> AR=12.0)
        gutter = Detection("drainage", 0.85, [550.0, 900.0, 610.0, 1600.0])

        res = FrameResult(
            frame_name="f5",
            width=self.frame_w,
            height=self.frame_h,
            detections=[road, puddle, gutter],
        )
        filtered = self.node.filter_frame(res)
        labels_and_boxes = [(d.label, d.box_xyxy) for d in filtered.detections]
        
        # Puddle should be discarded
        self.assertNotIn(("drainage", puddle.box_xyxy), labels_and_boxes)
        # Gutter should be safely preserved!
        self.assertIn(("drainage", gutter.box_xyxy), labels_and_boxes)

    def test_hoarding_lower_half_filter(self):
        # Frame height = 1920 -> Midline = 960
        # 1. Elevated billboard completely in upper half: y1=100, y2=500 -> kept
        upper_hoarding = Detection("hoarding", 0.9, [100.0, 100.0, 400.0, 500.0])

        # 2. Hoarding mostly in upper half (only 20% in lower half):
        # y1=800, y2=1000, midline=960 -> lower_h = 40, total_h = 200 -> 20% in lower half -> kept
        mostly_upper = Detection("hoarding", 0.88, [500.0, 800.0, 700.0, 1000.0])

        # 3. Hoarding with >= 50% in lower half:
        # y1=900, y2=1200, midline=960 -> lower_h = 240, total_h = 300 -> 80% in lower half -> REJECTED
        mostly_lower = Detection("hoarding", 0.85, [800.0, 900.0, 1000.0, 1200.0])

        # 4. Hoarding completely on ground / lower half: y1=1100, y2=1500 -> REJECTED
        ground_hoarding = Detection("hoarding", 0.87, [200.0, 1100.0, 400.0, 1500.0])

        res = FrameResult(
            frame_name="f6",
            width=self.frame_w,
            height=self.frame_h,
            detections=[upper_hoarding, mostly_upper, mostly_lower, ground_hoarding],
        )
        filtered = self.node.filter_frame(res)
        boxes = [d.box_xyxy for d in filtered.detections]
        self.assertIn(upper_hoarding.box_xyxy, boxes)
        self.assertIn(mostly_upper.box_xyxy, boxes)
        self.assertNotIn(mostly_lower.box_xyxy, boxes)
        self.assertNotIn(ground_hoarding.box_xyxy, boxes)

    def test_hoarding_overlapping_commercial_building(self):
        # A commercial building
        comm_bldg = Detection("commercial building", 0.90, [100.0, 100.0, 1000.0, 900.0])

        # 1. Hoarding with >= 50% overlap on commercial building:
        # hoarding at [200, 200, 500, 500] (100% inside) -> REJECTED
        nested_hoarding = Detection("hoarding", 0.88, [200.0, 200.0, 500.0, 500.0])

        # 2. Hoarding with 60% overlap on commercial building:
        # hoarding box width=100, height=100 -> area=10000
        # x1=940..1040, y1=200..300 -> inter with bldg (x<=1000) is 60x100 = 6000 (60%) -> REJECTED
        sixty_pct_hoarding = Detection("hoarding", 0.87, [940.0, 200.0, 1040.0, 300.0])

        # 3. Hoarding with only 20% overlap on commercial building:
        # x1=980..1080, y1=200..300 -> inter is 20x100 = 2000 (20%) -> KEPT
        twenty_pct_hoarding = Detection("hoarding", 0.89, [980.0, 200.0, 1080.0, 300.0])

        res = FrameResult(
            frame_name="f7",
            width=self.frame_w,
            height=self.frame_h,
            detections=[comm_bldg, nested_hoarding, sixty_pct_hoarding, twenty_pct_hoarding],
        )
        filtered = self.node.filter_frame(res)
        boxes = [d.box_xyxy for d in filtered.detections]
        self.assertNotIn(nested_hoarding.box_xyxy, boxes)
        self.assertNotIn(sixty_pct_hoarding.box_xyxy, boxes)
        self.assertIn(twenty_pct_hoarding.box_xyxy, boxes)

    def test_shop_density_hoarding_suppression(self):
        # 1. Frame with 4 shops (< 5) and 1 hoarding -> hoarding is KEPT
        shops_4 = [
            Detection("shop", 0.85, [float(i * 100), 200.0, float(i * 100 + 80), 300.0])
            for i in range(4)
        ]
        hoarding_1 = Detection("hoarding", 0.90, [500.0, 100.0, 700.0, 300.0])

        res_4 = FrameResult(
            frame_name="f9_4shops",
            width=self.frame_w,
            height=self.frame_h,
            detections=shops_4 + [hoarding_1],
        )
        filtered_4 = self.node.filter_frame(res_4)
        labels_4 = [d.label for d in filtered_4.detections]
        self.assertIn("hoarding", labels_4, "Hoarding should be kept when shops < 5")

        # 2. Frame with 5 shops (>= 5) and 1 hoarding -> hoarding is REJECTED
        shops_5 = [
            Detection("shop", 0.85, [float(i * 100), 200.0, float(i * 100 + 80), 300.0])
            for i in range(5)
        ]
        res_5 = FrameResult(
            frame_name="f9_5shops",
            width=self.frame_w,
            height=self.frame_h,
            detections=shops_5 + [hoarding_1],
        )
        filtered_5 = self.node.filter_frame(res_5)
        labels_5 = [d.label for d in filtered_5.detections]
        self.assertNotIn("hoarding", labels_5, "Hoarding should be rejected when shops >= 5")

        # 3. Frame with 7 shops (>= 5) and 2 hoardings -> all hoardings REJECTED
        shops_7 = [
            Detection("shop", 0.85, [float(i * 100), 200.0, float(i * 100 + 80), 300.0])
            for i in range(7)
        ]
        hoarding_2 = Detection("hoarding", 0.92, [800.0, 100.0, 1000.0, 300.0])
        res_7 = FrameResult(
            frame_name="f9_7shops",
            width=self.frame_w,
            height=self.frame_h,
            detections=shops_7 + [hoarding_1, hoarding_2],
        )
        filtered_7 = self.node.filter_frame(res_7)
        labels_7 = [d.label for d in filtered_7.detections]
        self.assertNotIn("hoarding", labels_7, "All hoardings should be rejected when shops >= 5")


if __name__ == "__main__":
    unittest.main()
