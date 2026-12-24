# Voice model

DPDFNet-2 for 48 kHz separates one voice from the noise of the room. `../framecut/voice_clean.py` runs it with onnxruntime on this machine; no sound leaves it.

| File | SHA-256 | Made from | SHA-256 of the source |
| --- | --- | --- | --- |
| `dpdfnet2_48khz_hr.onnx` | `77bb6f58312686f3cd95aab449fd17fb6907dbbe41141f02cdd49e8acc899507` | `onnx/dpdfnet2_48khz_hr.onnx` | `0b399f8a58dc4d70d8cd97541f5c39869406145193b957d00a03b66070944928` |

Source: <https://huggingface.co/Ceva-IP/DPDFNet>, code <https://github.com/ceva-ip/DPDFNet>, paper [arXiv 2512.16420](https://arxiv.org/abs/2512.16420). Licence: Apache-2.0, [LICENSE](LICENSE).

Change: the weights are stored in 16 bits and cast up on loading, which halves the file. On 40 seconds of an interview the result differs from the original model's by -78 dB. FrameCut's code around the model is its own; the authors' package is not included.
