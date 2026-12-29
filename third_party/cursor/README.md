# Cursor trajectory weights

The unmodified [model.onnx](https://github.com/jason-snell/humanized-cursor-trajectory-gen/blob/9759714caf8d42eb996a78e36e5172d2000a5d45/model.onnx) and [LICENSE](LICENSE) come from Jason Snell's humanized-cursor-trajectory-gen repository at commit `9759714caf8d42eb996a78e36e5172d2000a5d45` (MIT).

SHA-256 for model.onnx is `72a01a9d72aef7ac202d5317bef5f45188332684200ff3af8e7ee5bd1e6ede1e`.

The model maps two normalized cursor positions to 40 position estimates. ASE adapts the path locally for desktop swipe and drag. The model does not predict click locations, hold times or typing speed.

## Model layout

The graph reads `lstm_input` as float32 with shape [1, 2, 2]. A single LSTM with hidden size 512 reads both coordinate pairs. The last state passes through a 512 × 80 affine map and tanh, yielding `reshape` of shape [1, 40, 2]. Each inference returns the entire trajectory. There are no screen pixels, button states, time deltas or persistent hidden states in the model interface.

For example, using the upstream coordinate scale with no input noise, [150, 450] and [1000, 450] divided by 1500 yield a first prediction near [148, 443] and a final prediction near [1022, 446] after rescaling. Endpoint correction, variation of the input origin, screen bounds and scheduling are handled separately in ASE.
