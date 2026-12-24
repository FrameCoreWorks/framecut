# Face model

`face_detection_yunet_2023mar.onnx` is YuNet, a face detector of 232 KB by Shiqi Yu and others. It gives a box and five points (eyes, nose, corners of the mouth) for each face. `../framecut/fc_faces.py` runs it with onnxruntime on this machine; no picture leaves it. It finds faces and recognises nobody. What a face does (eyes, smile, lips) is read by the [expression models](../expression/README.md).

| Source | Licence | SHA-256 |
| --- | --- | --- |
| `https://huggingface.co/opencv/face_detection_yunet` at `3cc26e7f1014a5ee5d74a42acee58bafc9d0a310` (OpenCV Model Zoo), unchanged | MIT, [LICENSE](LICENSE) | `8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4` |
