<!-- Copy of the training workspace's model card (C:\Projects\qcu-plate-training\MODEL_CARD.md), with the app's file names. -->

# In this app

| Item | Value |
| --- | --- |
| Model file | `models/plate_detector_v1.onnx` (same file as `results\nano640_coco\plate_nano640.onnx` in the training workspace) |
| SHA-256 | `6283bc84f9a1d3fc2c7627a161c586e52ac3f5d046e9308850d97455bb90cc41` |
| Used by | `plate_detector.py` (threshold 0.55, NMS 0.65, input 640) and `station.py` |
| YOLOX licence text | `models/LICENSE-YOLOX.txt` (Apache License 2.0) |
| Attribution required | License plate v3 dataset (Roboflow Universe), CC BY 4.0; COCO annotations (COCO Consortium), CC BY 4.0 |

---

# Model card: QCU rear plate detector, YOLOX-Nano 640 (COCO start)

Date: 29 Nov 2026. Status: **trained and evaluated offline; integrated in station.py (29 Nov 2026); not camera-tested.** One test target missed
(see section 4).

## 1. What it is

| Item | Value |
| --- | --- |
| Task | Find the whole physical **rear** licence plate (one class, `plate`) on cars and motorcycles, so EasyOCR can read it |
| Architecture | YOLOX-Nano, 0.90 M parameters, input 640 x 640 letterbox (pad 114, BGR, no normalisation) |
| Files | `results\nano640_coco\best_ckpt.pth` (PyTorch, EMA weights, epoch 139) |
| | `results\nano640_coco\plate_nano640.onnx` (opset 17, output `(1, 8400, 6)` raw head: needs YOLOX grid decode + NMS) |
| | SHA-256 of the ONNX file: `6283bc84f9a1d3fc2c7627a161c586e52ac3f5d046e9308850d97455bb90cc41` |
| Settings for use | Confidence threshold **0.55** (chosen on `valid`), NMS IoU 0.65 |
| ONNX vs PyTorch | Max absolute difference of raw outputs 0.0024 over 12 images |

## 2. Training

- Start: official YOLOX-Nano COCO weights (`yolox_nano.pth`, release 0.1.1rc0); 636 of 642 tensors loaded, class head new.
- 150 epochs on CPU (Ryzen 5 3500U), 3.4 h, batch 8, multiscale 480 to 800 px, mosaic + flip + HSV + small rotation;
  last 15 epochs without mosaic, with L1 loss. EMA 0.9998. Seed 42. Code: `scripts\train_cpu.py`, `exps\plate_nano640.py`.
- Checkpoint chosen on `valid` AP50:95: epoch 139 (AP50:95 0.900, AP50 0.987). The last epoch had AP50:95 0.878.

## 3. Data (`dataset\plate_v1`)

| Split | Images = plates | Cars | Motorcycles | Source |
| --- | --- | --- | --- | --- |
| train | 134 | 125 | 9 | 126 License plate v3, 8 own photos |
| valid | 31 | 30 | 1 | License plate v3 |
| test | 30 | 28 | 2 | License plate v3 |
| real_test | 7 | 5 | 2 | Own photos (colour, phone camera) |

Groups (one per vehicle) never cross splits. License plate v3 images are grayscale. Details: `DATASET_V1_SUMMARY.md`.

## 4. Results (scored once; `results\nano640_coco\eval\`)

Threshold 0.55 chosen on `valid` only (best F1; F1 was equal from 0.25 to 0.85, the middle was taken). A detection
counts if IoU with our box is at least 0.5.

| Split | Plates | Found | Missed | Extra boxes | Precision | Recall | Median IoU |
| --- | --- | --- | --- | --- | --- | --- | --- |
| valid | 31 | 30 | 1 | 0 | 1.000 | 0.968 | 0.949 |
| test | 30 | 30 | 0 | 3 | **0.909** | 1.000 | 0.934 |
| real_test | 7 | 7 | 0 | 0 | 1.000 | 1.000 | 0.851 |

| Acceptance target (TRAINING_PLAN.md) | Result |
| --- | --- |
| Test recall at least 95 % | **Pass** (100 %) |
| Test precision at least 95 % | **Fail** (90.9 %, 3 extra boxes) |
| real_test: all 7 found, no extra boxes | **Pass** |
| Median IoU on test + real_test at least 0.7 | **Pass** |
| Negative clips: at most 1 % of frames with a box | **Not measured** (clips not recorded yet) |
| Speed about 79 ms per frame | **Pass**: 63.6 ms median (p90 70.4) with ONNX Runtime default threads; 79.0 ms with 2 threads; 720p frame, preprocessing included |

By vehicle (not judged, too few motorcycles): cars 63 of 63 found over all three splits; motorcycles 4 of 5 found
(the miss is in `valid`), 1 extra box.

### Errors, inspected by eye (`eval\vis\`, green = our box, red = model)

| Image | Error | What it is |
| --- | --- | --- |
| valid `lpv3_mc_e13690f1` | Missed | Small, dark, tilted motorcycle plate, grayscale |
| test `lpv3_car35_back_2` | Extra box (0.64) | A printed sign above the plate on a jeepney's rear (route/franchise sign with text) |
| test `lpv3_car38_back_1` | Extra box (0.85) | The **real plate of a parked car in the background**. Our labels only box the main vehicle, so it counts as an error |
| test `lpv3_mc_f5c5ab9a` | Extra box (0.77) | Second, overlapping box on a plate that fills the whole photo (IoU 0.75 with our box; NMS did not merge the two) |

Two of the three extra boxes are plate-like things a gate camera can also see (signs, other cars' plates). The
threshold was **not** changed after seeing `test`: that would make the test result meaningless. The negative clips and
the camera test are the place to confirm or adjust it.

## 5. Known limits

- **No real-world accuracy or distance claim.** Only 7 own photos were tested; no gate camera, lighting, night, rain or
  motion blur testing yet.
- Public training images are grayscale; the gate camera is colour. real_test (colour) passed, but it is small.
- Motorcycles: 9 training images. Expect weaker motorcycle detection.
- It may box plate-like signs and plates of vehicles behind or beside the target. The integration should pick one
  plate (for example the largest, or the one EasyOCR reads as a valid PH format).
- False detections on scenes without vehicles (people, empty lane) are unknown until the negative clips are measured.
- The small `valid` set (31) makes the epoch-139 choice partly luck.

## 6. Licences and attribution

| Component | Licence / terms |
| --- | --- |
| YOLOX code (Megvii, tag 0.3.0) | Apache License 2.0 |
| Starting weights `yolox_nano.pth` | **No licence stated by the authors.** Trained on COCO train2017. Risk documented in `LICENSING_REVIEW.md` and explicitly accepted by the project owner on 29 Nov 2026 |
| COCO annotations (via the starting weights) | CC BY 4.0, COCO Consortium. COCO images belong to their Flickr owners; COCO's terms put responsibility for image use on the user |
| License plate v3 (Roboflow Universe) | CC BY 4.0: credit required wherever the model or dataset is shared |
| Own photos (19, 15 used) | Taken by the project team; kept local, never uploaded |

A licence-clean alternative (same model trained from scratch, `exps\plate_nano640_scratch.py`) is configured but not trained.

## 7. Reproduce

```
python scripts\train_cpu.py --exp exps\plate_nano640.py --out results\nano640_coco --init coco
python scripts\evaluate_model.py --exp exps\plate_nano640.py --ckpt results\nano640_coco\best_ckpt.pth --out results\nano640_coco\eval
python scripts\export_onnx.py downloads\YOLOX-src exps\plate_nano640.py results\nano640_coco\best_ckpt.pth 640 results\nano640_coco\plate_nano640.onnx
python scripts\bench.py results\nano640_coco\plate_nano640.onnx 640 ort 0 100
```
