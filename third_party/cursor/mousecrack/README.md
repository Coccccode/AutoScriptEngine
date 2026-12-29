# Mousecrack Standard

ASE ships a stateful ONNX export of [Mousecrack Standard](https://github.com/puffinsoft/mousecrack/tree/6c704e432f5a2e60659ba30686007f6bf0944c68), copyright 2026 ColonelParrot, under the [MIT license](LICENSE). The C++ sampler follows the upstream [inference code](https://github.com/puffinsoft/mousecrack/tree/6c704e432f5a2e60659ba30686007f6bf0944c68/inference).

The original [model.onnx](https://github.com/puffinsoft/mousecrack/blob/6c704e432f5a2e60659ba30686007f6bf0944c68/inference/public/model.onnx) has SHA-256 `93b0709e64616daf46f01d7357f40ad6d7ecccc28d65606e09297821882f210c`. The bundled `step.onnx` has SHA-256 `8765ccb817babd8abeaea809632f42a49a5a948ada7ecb04568df3004ed48e32`.

The export retains the original weights and exposes both LSTM states. Each call processes one unpadded row of five floats (previous dx, dy, dt in milliseconds, remaining x and y in pixels). State starts at zero for every gesture. The 35 outputs describe a five-component mixture over displacement and delay. ASE smooths positions, constrains the path and scales timing to the requested gesture duration.

To reproduce the export from the source repository, use Python with onnx 1.17.0, numpy and onnxruntime. These packages are only needed for conversion. The script checks the input digest and compares all output parameters against the original sequence graph before saving.

```sh
python tools/convert_mousecrack.py /path/to/model.onnx third_party/cursor/mousecrack/step.onnx
```
