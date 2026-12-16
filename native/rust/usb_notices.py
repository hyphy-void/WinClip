"""Collect local notices from the actual PyInstaller build and driver crate graph.

No package downloads. Keep absolute build paths out of the distributed report.
This inventory does not establish redistribution rights or source availability.
"""

import ast
import hashlib
import json
import os
import platform
import subprocess
import sys
from importlib import metadata
from pathlib import Path

REVISION = "9033e086dead171a1fa32ca688ec87823e36be7c"
ROOT = Path(__file__).resolve().parents[2]
BLUE = ROOT / "build/bluecaster"
NOTICES = Path(__file__).with_name("usb-notices")


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def collect(stream, title, paths, review):
    stream.write(f"\n===== {title} =====\n")
    if not paths:
        review.append(f"未找到许可原文 · {title}")
    for path in paths:
        raw = path.read_bytes()
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            review.append(f"请核对文本编码 · {title} · {path.name}")
            text = raw.decode("latin-1")
        stream.write(f"\n--- {path.name} ---\n{text}\n")


def python_notices(work, stream, review):
    # A module's import name can differ from the wheel name. Match the actual
    # source files against installed RECORD entries, including compiled modules.
    inputs = set()
    for name in ("PYZ-00", "COLLECT-00"):
        toc = ast.literal_eval((work / f"{name}.toc").read_text(encoding="utf8"))
        for _, src, _ in toc[-1]:
            if "site-packages" in Path(src).parts:
                inputs.add(Path(src))
    if not inputs:
        raise ValueError("No frozen dependencies found in PyInstaller tables")
    base = Path(sys.base_prefix)
    license_file = next(
        (
            base / n
            for n in ("LICENSE.txt", "LICENSE_PYTHON.txt")
            if (base / n).is_file()
        ),
        None,
    )
    collect(
        stream,
        f"Python {platform.python_version()}",
        [license_file] if license_file else [],
        review,
    )
    reviewed = {
        line.partition("#")[0].strip().lower().replace("_", "-")
        for line in (NOTICES / "reviewed.txt").read_text(encoding="utf8").splitlines()
    }
    count = 0
    for dist in sorted(metadata.distributions(), key=lambda d: d.name.lower()):
        files = dist.files or []
        matched = inputs.intersection(Path(f.locate()) for f in files)
        if not matched and dist.name.lower() != "pyinstaller":
            continue
        inputs -= matched
        if f"{dist.name}=={dist.version}".lower().replace("_", "-") not in reviewed:
            review.append(f"需核实新增或变更的依赖 · {dist.name} {dist.version}")
        notices = [
            Path(f.locate())
            for f in files
            if ".dist-info/" in f.as_posix()
            and f.name.lower().startswith(("licen", "copying", "notice"))
            and f.locate().is_file()
        ]
        if not notices and (dist.name.lower(), dist.version) == ("pyserial", "3.5"):
            # The 3.5 wheel omits https://github.com/pyserial/pyserial/blob/v3.5/LICENSE.txt
            notices = [NOTICES / "pyserial-3.5.txt"]
        label = dist.metadata.get("License-Expression") or dist.metadata.get("License")
        title = f"{dist.name} {dist.version} | https://pypi.org/project/{dist.name}/{dist.version}/"
        collect(
            stream,
            title + " | " + (label or "See license text").splitlines()[0],
            notices,
            review,
        )
        count += 1
    for path in sorted(inputs):
        review.append(f"未能匹配 Python 包记录 · {path.name}")
    return count


def native_inputs(work, payload, review):
    """Check shipped DLLs against the freeze, including interpreter runtime files."""
    folder = payload / "usb/_internal"
    toc = ast.literal_eval((work / "COLLECT-00.toc").read_text(encoding="utf8"))
    expected = {}
    for name, src, kind in toc[-1]:
        if kind in {"BINARY", "EXTENSION"}:
            expected[Path(name)] = Path(src)
    shipped = {
        path.relative_to(folder)
        for path in folder.rglob("*")
        if path.suffix.lower() in {".dll", ".pyd"}
    }
    for name in sorted(shipped.symmetric_difference(expected)):
        review.append(f"原生文件与冻结清单不一致 · {name.as_posix()}")

    base = Path(sys.base_prefix)
    providers = {}
    # A local Conda environment can supply additional DLLs. Record package
    # declarations without exporting absolute paths or private channel URLs.
    for record in (base / "conda-meta").glob("*.json"):
        data = json.loads(record.read_text(encoding="utf8"))
        for file in data.get("files", []):
            if Path(file).suffix.lower() in {".dll", ".pyd"}:
                providers[base / file] = (
                    f"{data['name']} {data['version']} · {data.get('license', 'unknown')}"
                )
    lines = []
    for name, src in sorted(expected.items()):
        if "site-packages" in src.parts:
            origin = "Python wheel · Python.txt"
        elif src.is_relative_to(base):
            origin = providers.get(src, f"Python {platform.python_version()} runtime")
        else:
            origin = "external"
            review.append(f"解释器目录外的原生文件 · {name.as_posix()}")
        lines.append(f"{name.as_posix()}  {origin}")
    return lines


def bluecaster_notices(stream, review):
    def output(*args):
        return subprocess.check_output(args, cwd=BLUE, encoding="utf-8").strip()

    rev = output("git", "rev-parse", "HEAD")
    if rev != REVISION or (BLUE / "LICENSE-MIT").read_text(encoding="utf8") != (
        ROOT / "player/LICENSE-BlueCaster.txt"
    ).read_text(encoding="utf8"):
        raise ValueError("Review the BlueCaster revision and license before packaging")
    if output("git", "status", "--porcelain", "--untracked-files=no"):
        review.append("BlueCaster 工作区有改动，请核实助手源码与构建来源。")
    collect(
        stream, f"BlueCaster {rev}", [BLUE / "LICENSE", BLUE / "LICENSE-MIT"], review
    )
    # cargo metadata for the entire workspace may need uncached GUI dependencies.
    tree = output(
        "cargo",
        "+stable",
        "tree",
        "--locked",
        "--offline",
        "-p",
        "bluecaster-driver",
        "--prefix",
        "none",
        "--format",
        "{p}|{l}",
        "--edges",
        "normal,build",
        "--target",
        "x86_64-pc-windows-msvc",
    )
    registry = (
        Path(os.environ.get("CARGO_HOME", Path.home() / ".cargo")) / "registry/src"
    )
    rows = sorted({row.removesuffix(" (*)") for row in tree.splitlines()})
    for row in rows:
        package, license_id = row.split("|")
        name, version = package.split()[:2]
        title = f"{name} {version} | {license_id}"
        if name in ("win-sys", "bluecaster-driver"):
            stream.write(f"\n{title} | BlueCaster LICENSE-MIT\n")
            continue
        if name == "nusb":
            directory = BLUE / "app/src/crates/nusb"
        else:
            hits = list(registry.glob(f"index.crates.io-*/{name}-{version[1:]}"))
            if len(hits) != 1:
                review.append(f"无法唯一定位 Cargo 缓存 · {title}")
                continue
            directory = hits[0]
        primary = directory / "LICENSE-MIT"
        if not primary.is_file():
            primary = directory / "LICENSE"
        if license_id not in {
            "MIT", "MIT OR Apache-2.0", "Apache-2.0 OR MIT", "Unlicense OR MIT",
            "(MIT OR Apache-2.0) AND Unicode-3.0",
        }:
            review.append(f"需人工核实许可选项 · {title}")
        files = [primary] if primary.is_file() else []
        if "Unicode-3.0" in license_id:
            files.append(directory / "LICENSE-UNICODE")
        files.extend(directory.glob("NOTICE*"))
        collect(stream, title, files, review)
    return len(rows)


def main(work, payload, strict=False):
    notices = payload / "usb-notices"
    notices.mkdir(exist_ok=True)
    review = []
    with (notices / "Python.txt").open("w", encoding="utf8") as stream:
        packages = python_notices(work, stream, review)
    with (notices / "BlueCaster.txt").open("w", encoding="utf8") as stream:
        crates = bluecaster_notices(stream, review)
    origins = native_inputs(work, payload, review)
    (notices / "Runtime.txt").write_text("\n".join(origins) + "\n", encoding="utf8")
    usb = payload / "usb"
    binaries = sorted(
        p
        for p in usb.rglob("*")
        if p.suffix.lower() in {".dll", ".exe", ".pyd"} and p.is_file()
    )
    hashes = [f"{sha256(p)}  {p.relative_to(payload).as_posix()}" for p in binaries]
    (notices / "SHA256SUMS.txt").write_text("\n".join(hashes) + "\n", encoding="utf8")
    findings = "\n".join(f"- {item}" for item in review) or "未检测到缺失的包许可文本。"
    (notices / "Review.md").write_text(
        f"""# WinClip USB 组件的许可核对记录

此为本地构建清单，分发授权及源码交付仍需核实。

- Python.txt 收录 Python 解释器和 {packages} 个发行包的可用许可，按 PyInstaller 的模块及收集清单匹配，另含 PyInstaller 引导程序条款。
- Runtime.txt 按冻结清单列出 {len(origins)} 个 DLL 和扩展的来源。Conda 标记是发行包声明，单个库的适用许可还要结合上游文件核对。
- BlueCaster.txt 对照 [固定版本](https://github.com/SeiyaFunaokaJP/BlueCaster/tree/{REVISION}) 的 bluecaster-driver 目标，包含 {crates} 个 Rust 包及构建依赖。双许可优先附 MIT 原文。[上游说明](https://github.com/SeiyaFunaokaJP/BlueCaster/blob/{REVISION}/THIRD_PARTY_LICENSES.md)指出完整版中的 bluecaster-core.exe 链接了限制商业使用的 BTstack。独立助手目标不含该核心程序和 BTstack。
- SHA256SUMS.txt 列出 usb 目录中的 {len(binaries)} 个原生文件。安装时另放入的 winclip-usb.exe 及外部安装的 USBip 不在此表内。

## 自动检查发现

{findings}

## 公开分发前仍需人工核实

1. 核对原生库、解释器发行版及其运行库的来源、版本、第三方声明和再分发条件，尤其是 libusb-1.0.dll、OpenSSL、VC 运行库和 Python 扩展内嵌的组件。
2. 为 libusb1、libusb 和 Qt 核实适用的 LGPL 条款、库替换方式及对应源码交付。此清单不含这些源码。
3. 确认 BlueCaster 二进制来自所列版本的独立助手目标，核对与冻结包清单不一致的文件，补齐缺少的许可及归属声明。
""",
        encoding="utf8",
    )
    print(
        f"USB notices: {packages} Python distributions, {crates} Rust packages, {len(review)} findings. See usb-notices/Review.md before distribution."
    )
    if strict and review:
        raise ValueError(f"USB dependency review required:\n{findings}")


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]), strict="--strict" in sys.argv[3:])
