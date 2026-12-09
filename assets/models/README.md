# EfficientNet-B0 checkbox classifier

`efficientnet_b0.onnx` is an ONNX opset 17 export of the public SafeTensors checkpoint from [wendys-llc/checkbox-classifier](https://huggingface.co/wendys-llc/checkbox-classifier/tree/4aed93e787f4f1abcb7c0d0a47c2ab06928083a6). The conversion preserves the original weights and adds a dynamic batch axis. The preprocessing uses the model's RGB means and standard deviations. Output labels are `0 = unchecked`, `1 = checked`.

The upstream model is distributed under [Apache License 2.0](APACHE-2.0.txt). It was trained on checkbox images from [wendys-llc/chkbx](https://huggingface.co/datasets/wendys-llc/chkbx), which includes UI screenshots. Benchmark on your own forms before using it for automatic tallying.

SHA-256 `4300a0396d9eaf4d1629e5239937af61b69557ac2d6728eca19fc8578cfa4619`
