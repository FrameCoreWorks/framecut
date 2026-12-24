# Expression models

Two models from Google's MediaPipe Face Landmarker. `../framecut/fc_expression.py` runs them with onnxruntime on this machine, on the faces [YuNet](../face/README.md) found: the first gives 478 points of a face, the second turns 146 of them into 52 movements such as a closing lid or a smile. They describe a face; they recognise nobody and do not know a feeling.

**MediaPipe's own library is not used and must not be added.** Its current versions report their use to Google and offer no way to switch that off ([issue 6291](https://github.com/google-ai-edge/mediapipe/issues/6291)). The models alone send nothing.

| File | SHA-256 | Made from (inside `face_landmarker.task`) | SHA-256 of the source |
| --- | --- | --- | --- |
| `face_landmarks_detector.onnx` | `619a13c04d6768bedcbb39153c112e1c52db75c62623ce34fe46c81f9cde6be5` | `face_landmarks_detector.tflite` | `c7d54204ce0448474c7f3fa9af494787c0965cbdd6f20fc72867e43046bd43d5` |
| `face_blendshapes.onnx` | `2097069a764d799733a859fa5afa36643c9f8aef4a20fa68e8e85e7af64777d5` | `face_blendshapes.tflite` | `4f36dded049db18d76048567439b2a7f58f1daabc00d78bfe8f3ad396a2d2082` |

Source: `https://storage.googleapis.com/mediapipe-models/face_landmarker/face_landmarker/float16/1/face_landmarker.task`, SHA-256 `64184e229b263107bc2b804c6625db1341ff2bb731874b0bcc2fe6544e0bc9ff`. Licence: Apache-2.0, [LICENSE](LICENSE), as the model cards of [Face Mesh V2](https://storage.googleapis.com/mediapipe-assets/Model%20Card%20MediaPipe%20Face%20Mesh%20V2.pdf) and [Blendshape V2](https://storage.googleapis.com/mediapipe-assets/Model%20Card%20Blendshape%20V2.pdf) state.

Changes: converted with tf2onnx 1.18.0 (`python -m tf2onnx.convert --tflite FILE --opset 17`); the weights are stored in the 16 bits they came in and cast up on loading. Checked against MediaPipe's own library on 208 pictures of one speaker (2026-12-24): the lid scores differ by 0.02 on average, the smile by 0.02.
