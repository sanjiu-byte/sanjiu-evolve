"""Optional second reading for a local Chinese screenshot. Never edits the source.

The Windows recognizer is fallible. Compare the coordinates with the actual
image; this is neither an authoritative transcript nor a pass/fail verdict.
"""
import argparse
import json
import os
import subprocess
import sys
from pathlib import Path


# The filename is passed as data only. No scripts, files or services are installed.
COMMAND = r"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false)
$p=$env:SANJIU_INPUT_IMAGE
Add-Type -AssemblyName System.Runtime.WindowsRuntime
[void][Windows.Storage.StorageFile,Windows.Storage,ContentType=WindowsRuntime]
[void][Windows.Storage.Streams.IRandomAccessStreamWithContentType,Windows.Storage.Streams,ContentType=WindowsRuntime]
[void][Windows.Graphics.Imaging.BitmapDecoder,Windows.Graphics,ContentType=WindowsRuntime]
[void][Windows.Graphics.Imaging.SoftwareBitmap,Windows.Graphics,ContentType=WindowsRuntime]
[void][Windows.Media.Ocr.OcrEngine,Windows.Foundation,ContentType=WindowsRuntime]
[void][Windows.Media.Ocr.OcrResult,Windows.Foundation,ContentType=WindowsRuntime]
$bridge = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.IsGenericMethod -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation'+[char]96+'1' } | Select-Object -First 1
function Read-SanjiuOperation($op, [type]$t) {
    $pending = $bridge.MakeGenericMethod($t).Invoke($null,@($op))
    $pending.GetAwaiter().GetResult()
}
$lang=[Windows.Media.Ocr.OcrEngine]::AvailableRecognizerLanguages | Where-Object { $_.LanguageTag -like 'zh-Hans*' -or $_.LanguageTag -eq 'zh-CN' } | Select-Object -First 1
if (-not $lang) { exit 3 }
$engine=[Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($lang)
if (-not $engine) { exit 3 }
$file=Read-SanjiuOperation ([Windows.Storage.StorageFile]::GetFileFromPathAsync($p)) ([Windows.Storage.StorageFile])
$stream=Read-SanjiuOperation ($file.OpenReadAsync()) ([Windows.Storage.Streams.IRandomAccessStreamWithContentType])
try {
    $decoder=Read-SanjiuOperation ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
    $width=[double]$decoder.PixelWidth
    $height=[double]$decoder.PixelHeight
    if ($width*$height -gt 32000000 -or $decoder.FrameCount -ne 1) { exit 4 }
    $max=[Windows.Media.Ocr.OcrEngine]::MaxImageDimension
    $factor=[Math]::Min(2.5, [Math]::Min([Math]::Sqrt(8000000/($width*$height)), $max/[Math]::Max($width,$height)))
    $transform=[Windows.Graphics.Imaging.BitmapTransform]::new()
    $transform.ScaledWidth=[uint32][Math]::Round($decoder.PixelWidth*$factor)
    $transform.ScaledHeight=[uint32][Math]::Round($decoder.PixelHeight*$factor)
    $transform.InterpolationMode=[Windows.Graphics.Imaging.BitmapInterpolationMode]::Cubic
    $bitmap=Read-SanjiuOperation ($decoder.GetSoftwareBitmapAsync([Windows.Graphics.Imaging.BitmapPixelFormat]::Bgra8, [Windows.Graphics.Imaging.BitmapAlphaMode]::Ignore, $transform, [Windows.Graphics.Imaging.ExifOrientationMode]::IgnoreExifOrientation, [Windows.Graphics.Imaging.ColorManagementMode]::DoNotColorManage)) ([Windows.Graphics.Imaging.SoftwareBitmap])
    try {
        $result=Read-SanjiuOperation ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
        $rows=foreach($line in $result.Lines) {
            $words=@($line.Words)
            if ($words.Count -lt 1) { continue }
            $r=$words[0].BoundingRect
            [pscustomobject]@{x=[int]($r.X/$factor);y=[int]($r.Y/$factor);text=($line.Text -replace '\s+','')}
        }
        ConvertTo-Json -InputObject @($rows | Sort-Object y,x) -Compress
    } finally { $bitmap.Dispose() }
} finally { $stream.Dispose() }
"""


def local_input(name):
    path = Path(name)
    if str(path).startswith(("//", "\\\\")):
        raise ValueError("只支持本机普通文件")
    path = path.resolve(strict=True)
    if str(path).startswith(("//", "\\\\")) or not path.is_file():
        raise ValueError("只支持本机普通文件")
    if path.suffix.lower() not in (".png", ".jpg", ".jpeg", ".bmp"):
        raise ValueError("请选择 PNG、JPEG 或 BMP 截图")
    if not 0 < path.stat().st_size <= 32 * 1024 * 1024:
        raise ValueError("需要非空且不超过 32 MiB 的截图")
    return path


def read_image(path):
    if os.name != "nt":
        raise ValueError("本机没有 Windows 离线识字，请回看原图")
    exe = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    result = subprocess.run(
        [str(exe), "-NoProfile", "-NonInteractive", "-Command", COMMAND],
        env=dict(os.environ, SANJIU_INPUT_IMAGE=str(path)), capture_output=True,
        timeout=40, creationflags=subprocess.CREATE_NO_WINDOW, check=False,
    )
    if result.returncode:
        reasons = {3: "本机没有可用的简体中文识别器", 4: "仅支持不超过 3200 万像素的单帧截图"}
        raise ValueError(reasons.get(result.returncode, "识别器不可用或无法读取截图"))
    return decode_rows(result.stdout)


def decode_rows(payload):
    rows = json.loads(payload.decode("utf-8-sig"))
    if not isinstance(rows, list) or not rows:
        raise ValueError("没有识别出文字")
    for row in rows:
        if not (isinstance(row, dict) and isinstance(row.get("text"), str)
                and row["text"].strip() and type(row.get("x")) is int and type(row.get("y")) is int):
            raise ValueError("识别结果不完整")
    return rows


def main():
    parser = argparse.ArgumentParser(description="仅在本机读取一张已获准的截图，用于对照原字形")
    parser.add_argument("image")
    args = parser.parse_args()
    try:
        rows = read_image(local_input(args.image))
    except (OSError, KeyError, ValueError, subprocess.SubprocessError) as error:
        message = str(error) if type(error) is ValueError else "无法完成离线识别"
        print(message + "。请直接对照原图，未核清的字保留待核。", file=sys.stderr)
        return 2
    print("以下为自动识别线索。括号内为原图首字约略坐标 x,y。空白已压缩，文字可能错漏或串栏。")
    for row in rows:
        print(f"({row['x']},{row['y']}) {row['text']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
