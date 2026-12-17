"""Packaged launcher with a local startup error report for supportability."""
import os
import sys
import traceback
from pathlib import Path


def configure_dll_search():
    """Keep Qt and Paddle private binaries discoverable in frozen builds."""
    if not getattr(sys,'frozen',False) or not hasattr(os,'add_dll_directory'):return []
    root=Path(getattr(sys,'_MEIPASS',Path(sys.executable).parent))
    handles=[]
    for folder in (root/'PySide6',root/'shiboken6',root/'paddle'/'libs',root):
        if folder.is_dir():handles.append(os.add_dll_directory(str(folder)))
    return handles


def show_startup_error(log_path):
    """Make packaged startup failures visible instead of silently exiting."""
    if not getattr(sys, "frozen", False):
        return
    try:
        import ctypes
        message = (
            "私人财富管家启动失败。\n\n"
            "诊断日志已保存到：\n%s\n\n"
            "请将该日志发给开发者。" % log_path
        )
        ctypes.windll.user32.MessageBoxW(0, message, "私人财富管家", 0x10)
    except Exception:
        pass


def launch():
    dll_handles=configure_dll_search()
    try:
        from app import main
        return main()
    except BaseException:
        error_text = traceback.format_exc()
        folders=[]
        for value in (os.environ.get('LOCALAPPDATA'), os.environ.get('APPDATA')):
            if value:folders.append(Path(value)/'PrivateWealthManager')
        profile=os.environ.get('USERPROFILE')
        if profile:folders.append(Path(profile)/'Documents'/'PrivateWealthManager')
        folders.extend([Path(os.environ.get('TEMP','.'))/'PrivateWealthManager',Path(sys.executable).resolve().parent])
        log_path = "无法写入启动日志"
        for folder in folders:
            try:
                folder.mkdir(parents=True,exist_ok=True)
                path = folder/'startup-error.log'
                path.write_text(error_text,encoding='utf-8')
                log_path = str(path)
                break
            except OSError:continue
        show_startup_error(log_path)
        return 1


if __name__=='__main__':sys.exit(launch())
