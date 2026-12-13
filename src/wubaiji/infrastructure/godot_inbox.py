"""Local one-shot DMXT conversion for the standalone Godot process.

One ticket publishes exactly one completed .json or .error. The caller owns
the published file. It never chooses an output directory or executable.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

from .config.settings import APP_DIR_NAME


def _inbox() -> Path:
    root = Path(os.environ.get("APPDATA", ""))
    if not root.is_absolute() or root.drive.startswith("\\"):
        raise ValueError("需要本机应用数据目录")
    base = root.resolve()
    directory = base
    for name in (APP_DIR_NAME, "Stage", "inbox"):
        directory /= name
        if directory.is_symlink() or directory.is_junction():
            raise ValueError("预览目录不能使用链接")
    directory.mkdir(parents=True, exist_ok=True)
    if directory.resolve(strict=True) != directory:
        raise ValueError("预览目录无效")
    return directory


def _convert(source: str | None, output: Path) -> str | None:
    """Return only controlled messages. Codec exceptions can include private paths."""
    import zstandard

    from .codecs.dmxt_codec import DmxtCodec
    from .godot_stage import StageCapacityError, export_preview

    path = Path(source or "")
    if path.suffix.lower() != ".dmxt" or path.drive.startswith("\\") or ":" in path.as_posix()[len(path.drive) :]:
        return "请选择本机的 .dmxt 工程文件"
    try:
        path = path.resolve(strict=True)
        if path.drive.startswith("\\") or not path.is_file() or path.suffix.lower() != ".dmxt":
            return "请选择本机的 .dmxt 工程文件"
        payload = path.read_bytes()
    except (OSError, ValueError):
        return "无法读取工程，请检查文件位置和读取权限"
    try:
        document = DmxtCodec().decode(payload).document
        del payload
    except (AttributeError, ArithmeticError, LookupError, TypeError, ValueError, zstandard.ZstdError):
        return "工程解码失败，请在工作台检查工程格式及文件完整性"
    try:
        export_preview(document, output, project_file=str(path))
    except StageCapacityError as exc:
        return str(exc)
    except ValueError as exc:
        if str(exc).startswith(("喷泉的上游设备", "供水连接", "设备编号")):
            return "请在工作台检查设备编号与供水连接"
        return "请检查场景参数、模型和贴图路径，模型请使用 GLB 或 glTF"
    return None


def _publish(source: Path, target: Path) -> None:
    # Windows rename and POSIX link both fail if the destination already exists.
    if os.name == "nt":
        source.rename(target)
    else:
        target.hardlink_to(source)


def _run_ticket(source: str | None, ticket: Path, work: Path) -> int:
    result = ticket.with_suffix(".json")
    error = ticket.with_suffix(".error")
    if os.path.lexists(result) or os.path.lexists(error):
        return 3
    output = work / "stage.json"
    message = work / "stage.error"
    try:
        try:
            reason = _convert(source, output)
        except MemoryError:
            reason = "内存不足，请关闭其他程序或拆分工程后重试"
        except OSError:
            reason = "无法生成预览，请检查模型文件、可用磁盘空间和写入权限"
        except (AttributeError, ArithmeticError, ImportError, LookupError, RuntimeError, TypeError, ValueError):
            reason = "预览转换失败，请在工作台检查工程和渲染组件"
        if reason is None:
            _publish(output, result)
            return 0
        message.write_text(reason, encoding="utf8")
        _publish(message, error)
        return 1
    finally:
        output.unlink(missing_ok=True)
        message.unlink(missing_ok=True)


def prepare_stage(source: str | None, stage_id: str | None) -> int:
    """Exit codes: success 0, conversion failure 1, bad request 2, duplicate ticket 3."""
    if not stage_id or not re.fullmatch("[a-f0-9]{32}", stage_id):
        return 2
    try:
        ticket = _inbox() / stage_id
        work = ticket.with_suffix(".work")
        # Exclusive creation prevents concurrent workers from racing to publish
        # different outcomes for a single request.
        work.mkdir()
        try:
            return _run_ticket(source, ticket, work)
        finally:
            work.rmdir()
    except FileExistsError:
        return 3
    except (OSError, ValueError):
        return 1
