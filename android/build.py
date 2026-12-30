"""Build the Android client offline. Run with --debug for a temporary local signature."""

from __future__ import annotations

import argparse
import os
import re
import secrets
import shutil
import struct
import subprocess
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
APP = ROOT / "app" / "src" / "main"
PASSWORD = "GUIHORIZON_BUILD_PASSWORD"


def executable(name: str, folder: Path | None = None) -> str:
    path = shutil.which(name, path=str(folder) if folder else None)
    if not path:
        raise SystemExit(f"Missing {name}. Check the Android SDK and JAVA_HOME.")
    return path


def jdk(name: str) -> str:
    home = os.environ.get("JAVA_HOME")
    return executable(name, Path(home) / "bin" if home else None)


def run(*args: str | Path, env: dict[str, str] | None = None) -> None:
    subprocess.run([str(arg) for arg in args], check=True, env=env)


def sdk_paths(sdk: Path) -> tuple[Path, Path]:
    def latest(folder: str, pattern: str) -> Path:
        choices = {}
        for entry in (sdk / folder).glob("*"):
            match = re.fullmatch(pattern, entry.name)
            if match and int(match[1]) >= 34:
                choices[tuple(map(int, match.groups()))] = entry
        if not choices:
            raise SystemExit(f"Install a stable Android SDK {folder} version 34 or later.")
        return choices[max(choices)]

    return latest("build-tools", r"(\d+)\.(\d+)\.(\d+)"), latest(
        "platforms", r"android-(\d+)"
    ) / "android.jar"


def check_apk(apk: Path) -> None:
    # AAPT2 already aligns uncompressed resources. Check again after adding DEX and signing.
    with zipfile.ZipFile(apk) as archive, apk.open("rb") as stream:
        if archive.testzip() or not {
            "classes.dex",
            "AndroidManifest.xml",
            "resources.arsc",
        }.issubset(archive.namelist()):
            raise ValueError("Invalid APK contents.")
        for item in archive.infolist():
            if item.compress_type == zipfile.ZIP_STORED:
                stream.seek(item.header_offset + 26)
                names, extra = struct.unpack("<HH", stream.read(4))
                if (item.header_offset + 30 + names + extra) % 4:
                    raise ValueError("Found an unaligned resource.")


def sign(folder: Path, tools: Path, apk: Path, legacy: bool) -> Path:
    # A fresh certificate cannot update a previous build. Reuse the same APK for repeat tests.
    key, signed = folder / "temporary.p12", folder / "signed.apk"
    env = dict(os.environ, **{PASSWORD: secrets.token_hex(24)})
    run(
        jdk("keytool"),
        "-genkeypair",
        "-keystore",
        key,
        "-storetype",
        "PKCS12",
        "-storepass:env",
        PASSWORD,
        "-keypass:env",
        PASSWORD,
        "-alias",
        "local",
        "-keyalg",
        "RSA",
        "-keysize",
        "2048",
        "-validity",
        "3650",
        "-dname",
        "CN=GUIHorizon Local Debug",
        "-noprompt",
        env=env,
    )
    if legacy:
        library = tools / "apksig.jar"
        run(
            jdk("javac"),
            "-encoding",
            "UTF-8",
            "-cp",
            library,
            "-d",
            folder,
            ROOT / "tools/LocalSigner.java",
        )
        run(
            jdk("java"),
            "-cp",
            f"{library}{os.pathsep}{folder}",
            "LocalSigner",
            key,
            apk,
            signed,
            env=env,
        )
    else:
        signer = executable("apksigner", tools)
        run(
            signer,
            "sign",
            "--ks",
            key,
            "--ks-key-alias",
            "local",
            "--ks-pass",
            "env:" + PASSWORD,
            "--key-pass",
            "env:" + PASSWORD,
            "--v4-signing-enabled",
            "false",
            "--out",
            signed,
            apk,
            env=env,
        )
        run(signer, "verify", "--verbose", signed)
    return signed


def build(folder: Path, tools: Path, platform: Path, legacy: bool) -> Path:
    if not platform.is_file():
        raise SystemExit("Missing Android platform android.jar.")
    aapt = executable("aapt2", tools)
    res, apk = folder / "resources.zip", folder / "client.apk"
    generated, classes = folder / "generated", folder / "classes"
    generated.mkdir()
    classes.mkdir()
    run(aapt, "compile", "--dir", APP / "res", "-o", res)
    run(
        aapt,
        "link",
        "-I",
        platform,
        "--manifest",
        APP / "AndroidManifest.xml",
        "--java",
        generated,
        "-o",
        apk,
        res,
    )
    level = "6" if legacy else "8"
    run(
        jdk("javac"),
        "-encoding",
        "UTF-8",
        "-source",
        level,
        "-target",
        level,
        "-bootclasspath",
        platform,
        "-d",
        classes,
        *sorted((APP / "java").rglob("*.java")),
        *sorted(generated.rglob("*.java")),
    )
    dex = folder / "classes.dex"
    if legacy:
        run(
            jdk("java"),
            "-cp",
            tools / "dx.jar",
            "com.android.dx.command.Main",
            "--dex",
            f"--output={dex}",
            classes,
        )
    else:
        jar = folder / "app.jar"
        with zipfile.ZipFile(jar, "w") as archive:
            for path in sorted(classes.rglob("*.class")):
                archive.write(path, path.relative_to(classes).as_posix())
        run(executable("d8", tools), "--min-api", "26", "--lib", platform, "--output", folder, jar)
    with zipfile.ZipFile(apk, "a") as archive:
        archive.write(dex, "classes.dex", compress_type=zipfile.ZIP_DEFLATED)
    if legacy:
        return apk
    aligned = folder / "aligned.apk"
    run(executable("zipalign", tools), "-f", "4", apk, aligned)
    return aligned


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--sdk", type=Path, help="SDK Platform and Build-Tools 34+, JDK 17")
    source.add_argument(
        "--legacy-tools",
        type=Path,
        metavar="DIR",
        help="JDK 8 with a trusted directory of aapt2, android.jar (API 32+), dx.jar and apksig.jar",
    )
    parser.add_argument("--output-dir", type=Path, default=ROOT / "build")
    parser.add_argument("--debug", action="store_true", help="Sign with a new disposable local key")
    args = parser.parse_args()
    legacy = args.legacy_tools is not None
    if legacy:
        tools = args.legacy_tools.resolve()
        platform = tools / "android.jar"
    else:
        sdk = args.sdk or os.environ.get("ANDROID_HOME") or os.environ.get("ANDROID_SDK_ROOT")
        if not sdk:
            parser.error("Set ANDROID_HOME or provide --sdk.")
        tools, platform = sdk_paths(Path(sdk).resolve())
    args.output_dir.mkdir(exist_ok=True, parents=True)
    suffix = "debug" if args.debug else "unsigned"
    destination = args.output_dir / f"GUIHorizon-{suffix}.apk"
    with tempfile.TemporaryDirectory(dir=args.output_dir.resolve()) as workspace:
        work = Path(workspace)
        apk = build(work, tools, platform, legacy)
        if args.debug:
            apk = sign(work, tools, apk, legacy)
        check_apk(apk)
        apk.replace(destination)
    print(destination)


if __name__ == "__main__":
    main()
