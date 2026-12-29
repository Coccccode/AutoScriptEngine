# 运行包、配置与发布

## 桌面版

GitHub Release 的 desktop 包包含图形界面、Python 和 Qt。请完整解压到可写目录并保留 _internal 文件夹。Windows 双击 AutoScriptEngine.exe，Linux 运行 ./AutoScriptEngine。平台依赖见 [发布说明](RELEASE_NOTES.md)。使用 `--self-check` 可验证编辑器、原生模块和插件加载。

### 内置 OCR

2.2 的桌面包和开发包都携带 `vendor/ocr`，包含 ONNX Runtime 1.23.2 CPU 动态库和 PP-OCRv4 检测、识别两个模型。字典从模型元数据读取。C++ 引擎按需加载，多实例共享权重。它面向水平界面文字，未加入方向分类和旋转校正。解压后运行 `./ase_cli --ocr-check`（Windows 使用 `.\ase_cli.exe --ocr-check`）可单独自检。离线回放也可以使用[中文自检样例](SDK_REPLAY.md)。

在实例设置的“识别引擎”或配置文件的 `ocr.backend` 选择后端。

- `native` 是发布配置的默认值。识别完全在进程内完成。缺少依赖会报错，不调用外部服务。
- `auto` 兼容旧配置。默认地址 127.0.0.1、端口 8888、空可执行文件路径和默认中文配置且本地资源齐全时使用内置模型。其他情况使用 TCP。
- `tcp` 保留原有外部服务。主机、端口、通信超时、配置文件和自动启动仅适用于这个后端。如需脚本服务，另行安装 `rapidocr-onnxruntime`。使用 ADB 时仍需单独安装 ADB。


## 使用独立 Python 运行开发版

文件名中的 `cp310` 对应 CPython 3.10，`cp311` 对应 CPython 3.11。选择相同 CPU 架构、操作系统及 Python 小版本的包。在解压目录中执行命令，任务和资源相对该目录解析。

Linux 需要与构建环境匹配的系统 OpenCV、X11 和 XTest 动态库。Ubuntu 22.04 本地构建使用 OpenCV 4.5 系列。可安装 `libopencv-dev libxtst6 libxcomposite1 libegl1 libxkbcommon0`，用 `ldd ./ase_cli` 检查是否缺库。Windows 需要匹配的 OpenCV 运行库和 MSVC 运行库，将 OpenCV 的 bin 目录加入 PATH 并设置 OPENCV_BIN_DIR。运行包不包含 Python 解释器、第三方运行库、ADB、个人模板或真实设备配置。

1. 在下载目录执行 `sha256sum -c 文件名.tar.gz.sha256`。Windows 可使用 `Get-FileHash 文件名.zip -Algorithm SHA256` 与校验文件比对。
2. 解压并切换到运行包根目录。执行 `./ase_cli --task self_check`，Windows 执行 `.\ase_cli.exe --task self_check`。该流程只设置变量、判断分支并打印结果。无图形会话时可能出现显示连接警告。
3. 创建虚拟环境 `python -m venv .venv` 并激活。执行 `python -m pip install -r requirements.txt`，然后运行 `python task_ui.py`。只用界面可单独安装 PySide6-Essentials。内置 OCR 不依赖 Python OCR 软件包。
4. 首次使用请先调试 self_check.json。start.json、JieJieKa.json 依赖本机模板和目标环境，使用前自行配置。

## 实例隔离

- 桌面端默认使用 `configs/local/`。首次启动将旧的 config.json 和 config_instance_*.json 复制到该目录，保留原文件与原有定时设置。已有同名本地文件优先。初始化标记防止已删除实例在下次启动时被重新导入。
- 设置环境变量 `ASE_CONFIG_DIR` 可单独指定实例目录，推荐使用绝对路径。独立目录不会导入旧配置。桌面端可初始化空目录，CLI 与 Python 接口默认读取该目录的 config.json，文件缺失会报错。显式传入配置路径优先。
- 未设置环境变量且尚未初始化本地目录时，CLI 与 Python 接口沿用 `configs/config.json`。任务、模板和诊断文件仍按各自路径保存。打包脚本只从 configs/config.example.json 生成发布配置。

## 从源码生成运行包

首次构建前运行 `python tools/prepare_ocr.py`，再按 README 执行 CMake 配置和构建。脚本仅在构建时下载固定版本的 wheel 并校验 SHA-256，只提取 CPU 动态库、模型和声明文件。支持 Linux x86_64 和 Windows x64。离线构建可使用 `--wheel-dir` 指向已下载的匹配文件。运行时不联网下载模型。ONNX Runtime 头文件来自 [v1.23.2](https://github.com/microsoft/onnxruntime/tree/v1.23.2/include/onnxruntime/core/session)。

在已编译 CLI 和 Python 扩展的项目根目录，用同一个 Python 环境执行以下命令。

```bash
ctest --test-dir build -C Release --output-on-failure
python -m unittest discover -s tests -p "test_*.py" -v
python tools/validate_tasks.py
python -m pip install 'pyinstaller>=6.11,<7'
python tools/package_release.py --desktop
```

请保留 `third_party/cursor` 下的默认模型和 `mousecrack` 子目录。两套权重随源码提供，构建和打包时校验 SHA-256。解压后可以运行 `ase_cli --trajectory-check` 离线验证两个模型。

脚本支持 `--build` 和 `--output`。脚本按明确的文件清单打包，再解压到临时目录，执行 CLI 和 Python 自检，检查插件注册与调试接口。通过后写入 dist 目录，同时生成 SHA-256 文件。Linux 生成 tar.gz，Windows 生成 zip。GitHub Actions 的 CI 流程也可手动运行，两个平台各自上传归档和校验文件。手动运行时勾选 draft_release，两个平台构建和校验通过后会按 CMake 版本号创建 GitHub Release 草稿，并附加归档和校验文件。默认只上传构建产物。

省略 `--desktop` 时只生成使用外部 Python 的开发版。推送与 CMake 版本号匹配的 v 标签后，CI 会在两个系统的构建、解压自检和校验全部通过后发布对应版本。普通分支推送不发布 Release。
