"""Export the pinned Mousecrack Standard weights as a stateful, single-step ONNX graph."""
import argparse
import hashlib
from pathlib import Path

import numpy as np
import onnx
from onnx import TensorProto, helper, numpy_helper
import onnxruntime as ort

SOURCE_SHA256 = "93b0709e64616daf46f01d7357f40ad6d7ecccc28d65606e09297821882f210c"


def convert(source):
    if hashlib.sha256(source).hexdigest() != SOURCE_SHA256:
        raise ValueError("Expected the pinned Mousecrack Standard model")
    weights = {x.name: numpy_helper.to_array(x) for x in onnx.load_from_string(source).graph.initializer}
    initializers = []
    nodes = []

    def op(kind, inputs, outputs, **kwargs):
        nodes.append(helper.make_node(kind, inputs, outputs, **kwargs))

    def weight(key, name):
        initializers.append(numpy_helper.from_array(weights[key], name))
        return name

    # Input rows are never padding. Each has a remaining distance of at least 3 px.
    op("Split", ["state"], ["h1", "c1", "h2", "c2"], axis=0)
    for layer, base, offset, x in (("1", "lstm", 3, "input"), ("2", "lstm_1", 15, "H1")):
        prefix = f"Func/model/{base}/PartitionedCall/input/_"
        w, r, b = [weight(f"{prefix}{offset+i}:0", name+layer) for i, name in enumerate("wrb")]
        op("MatMul", [x, w], ["wx"+layer])
        op("MatMul", ["h"+layer, r], ["rh"+layer])
        op("Add", ["wx"+layer, "rh"+layer], ["sum"+layer])
        op("Add", ["sum"+layer, b], ["gates"+layer])
        op("Split", ["gates"+layer], [gate+layer for gate in "ifgo"], axis=1)
        for gate in "ifgo":
            op("Tanh" if gate == "g" else "Sigmoid", [gate+layer], [gate.upper()+layer])
        op("Mul", ["F"+layer, "c"+layer], ["keep"+layer])
        op("Mul", ["I"+layer, "G"+layer], ["write"+layer])
        op("Add", ["keep"+layer, "write"+layer], ["C"+layer])
        op("Tanh", ["C"+layer], ["tanh"+layer])
        op("Mul", ["O"+layer, "tanh"+layer], ["H"+layer])
    op("Concat", ["H1", "C1", "H2", "C2"], ["next_state"], axis=0)
    w = weight("model/dense/Tensordot/ReadVariableOp:0", "wd")
    b = weight("model/dense/BiasAdd/ReadVariableOp:0", "bd")
    op("MatMul", ["H2", w], ["hidden"])
    op("Add", ["hidden", b], ["dense"])

    def tensor(name, shape):
        return helper.make_tensor_value_info(name, TensorProto.FLOAT, shape)

    graph = helper.make_graph(nodes, "Mousecrack Standard step",
                              [tensor("input", [1, 5]), tensor("state", [4, 128])],
                              [tensor("dense", [1, 35]), tensor("next_state", [4, 128])], initializers)
    model = helper.make_model(graph, opset_imports=[helper.make_opsetid("", 13)], ir_version=8)
    onnx.checker.check_model(model)
    return model.SerializeToString()


def verify(source, exported):
    options = ort.SessionOptions()
    options.intra_op_num_threads = 1
    original, step = (ort.InferenceSession(data, options, providers=["CPUExecutionProvider"])
                      for data in (source, exported))
    for count, dx, dy in [(1, 3, 0), (50, 120, -245), (181, -856, 401), (500, 1840, 240)]:
        sequence = np.zeros((1, count, 5), np.float32)
        sequence[0, 1:, :3] = dx / count, dy / count, 8
        sequence[0, :, 3:] = np.linspace([dx, dy], [dx/count, dy/count], count)
        expected = original.run(None, {"input": sequence})[0][0]
        state = np.zeros((4, 128), np.float32)
        actual = []
        for row in sequence[0]:
            params, state = step.run(None, {"input": row[None], "state": state})
            actual.append(params[0])
        np.testing.assert_allclose(actual, expected, atol=1e-4, rtol=1e-5)
        print(f"{count} steps, max absolute error {np.max(np.abs(actual-expected)):.7g}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    data = args.source.read_bytes()
    result = convert(data)
    verify(data, result)
    args.output.write_bytes(result)
    print(hashlib.sha256(result).hexdigest())
