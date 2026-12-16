window.GUARDSITE_FIXTURE = {
  "schema": "guardsite.synthetic.replay.v1",
  "mode": "saved_synthetic_fixture",
  "opencv_version": "4.13.0",
  "description": "Generated geometry only; no real workplace footage. These are saved outputs from actual QR computation on the bundled test frame. This page does not compute detections.",
  "frame": {
    "index": 0,
    "timestamp_seconds": 0,
    "width": 960,
    "height": 600,
    "asset": "fixture.png",
    "sha256": "d43a4895798889dcbb7a00678f549eb84e60f139a68211258f386a06724a1648",
    "pass_b_asset": "fixture-threshold.png",
    "pass_b_sha256": "b279ae63d2de8f29c7754aa2520ea56415d8aeecfd7f1769d7a8d989c78c08a2"
  },
  "claim": {
    "type": "count",
    "label": "qr",
    "count": 0
  },
  "passes": {
    "primary": [
      {
        "box": [
          0.380208,
          0.301667,
          0.589583,
          0.636667
        ],
        "provider": "OpenCV QR \u00b7 original",
        "label": "qr",
        "identifier": "SG-PALLET-042"
      }
    ],
    "verifier": [
      {
        "box": [
          0.380208,
          0.301667,
          0.589583,
          0.636667
        ],
        "provider": "OpenCV QR \u00b7 independent threshold pass",
        "label": "qr",
        "identifier": "SG-PALLET-042"
      }
    ]
  },
  "finding": {
    "status": "contradicted",
    "matched_qr": 1,
    "box": [
      0.380208,
      0.301667,
      0.589583,
      0.636667
    ],
    "box_iou": 1.0,
    "text": "At least 1 matched qr detections are visible in the first sampled frame, exceeding the claimed 0."
  },
  "limits": [
    "Only QR outputs are shown. This is not a PPE or real-world safety evaluation.",
    "Both QR passes use the same decoder with different preprocessing.",
    "Other inventory and conditions cannot be inferred from one synthetic frame."
  ]
};
