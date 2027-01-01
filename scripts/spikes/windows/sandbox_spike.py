"""Spike: can the PDF parser stack run inside a Windows AppContainer with a Job Object?

Standard library only (ctypes). Everything it changes (folder access entries, the container profile, the canary file)
is removed again before it exits. Results go to results/sandbox.json.
"""

import ctypes
import json
import msvcrt
import os
import socket
import subprocess
import sys
import sysconfig
import threading
from ctypes import wintypes as w
from pathlib import Path

HERE = Path(__file__).resolve().parent
CHILD = HERE / "sandbox_child.py"
MODELS = HERE / "models"
TEMP = HERE / "tmp"
RESULTS = HERE / "results"
NAME = "docket.spike.parser"
SYSTEM32 = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"

kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
userenv = ctypes.WinDLL("userenv", use_last_error=True)
advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)


class StartupInfo(ctypes.Structure):
    _fields_ = [("cb", w.DWORD), ("lpReserved", w.LPWSTR), ("lpDesktop", w.LPWSTR), ("lpTitle", w.LPWSTR),
                ("dwX", w.DWORD), ("dwY", w.DWORD), ("dwXSize", w.DWORD), ("dwYSize", w.DWORD),
                ("dwXCountChars", w.DWORD), ("dwYCountChars", w.DWORD), ("dwFillAttribute", w.DWORD),
                ("dwFlags", w.DWORD), ("wShowWindow", w.WORD), ("cbReserved2", w.WORD),
                ("lpReserved2", ctypes.c_void_p), ("hStdInput", w.HANDLE), ("hStdOutput", w.HANDLE),
                ("hStdError", w.HANDLE)]


class StartupInfoEx(ctypes.Structure):
    _fields_ = [("StartupInfo", StartupInfo), ("lpAttributeList", ctypes.c_void_p)]


class ProcessInformation(ctypes.Structure):
    _fields_ = [("hProcess", w.HANDLE), ("hThread", w.HANDLE), ("dwProcessId", w.DWORD), ("dwThreadId", w.DWORD)]


class SecurityCapabilities(ctypes.Structure):
    _fields_ = [("AppContainerSid", ctypes.c_void_p), ("Capabilities", ctypes.c_void_p),
                ("CapabilityCount", w.DWORD), ("Reserved", w.DWORD)]


class BasicLimits(ctypes.Structure):
    _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                ("LimitFlags", w.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", w.DWORD),
                ("Affinity", ctypes.c_size_t), ("PriorityClass", w.DWORD), ("SchedulingClass", w.DWORD)]


class ExtendedLimits(ctypes.Structure):
    _fields_ = [("BasicLimitInformation", BasicLimits), ("IoInfo", ctypes.c_uint64 * 6),
                ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]


def declare(function, result, *arguments):
    function.restype, function.argtypes = result, arguments
    return function


declare(kernel32.InitializeProcThreadAttributeList, w.BOOL, ctypes.c_void_p, w.DWORD, w.DWORD,
        ctypes.POINTER(ctypes.c_size_t))
declare(kernel32.UpdateProcThreadAttribute, w.BOOL, ctypes.c_void_p, w.DWORD, ctypes.c_size_t, ctypes.c_void_p,
        ctypes.c_size_t, ctypes.c_void_p, ctypes.c_void_p)
declare(kernel32.CreateProcessW, w.BOOL, w.LPCWSTR, w.LPWSTR, ctypes.c_void_p, ctypes.c_void_p, w.BOOL, w.DWORD,
        ctypes.c_void_p, w.LPCWSTR, ctypes.c_void_p, ctypes.c_void_p)
declare(kernel32.CreateJobObjectW, w.HANDLE, ctypes.c_void_p, w.LPCWSTR)
declare(kernel32.SetInformationJobObject, w.BOOL, w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD)
declare(kernel32.QueryInformationJobObject, w.BOOL, w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD, ctypes.c_void_p)
declare(kernel32.AssignProcessToJobObject, w.BOOL, w.HANDLE, w.HANDLE)
declare(kernel32.ResumeThread, w.DWORD, w.HANDLE)
declare(kernel32.WaitForSingleObject, w.DWORD, w.HANDLE, w.DWORD)
declare(kernel32.GetExitCodeProcess, w.BOOL, w.HANDLE, ctypes.POINTER(w.DWORD))
declare(kernel32.TerminateProcess, w.BOOL, w.HANDLE, w.UINT)
declare(kernel32.CloseHandle, w.BOOL, w.HANDLE)
declare(userenv.CreateAppContainerProfile, ctypes.c_long, w.LPCWSTR, w.LPCWSTR, w.LPCWSTR, ctypes.c_void_p, w.DWORD,
        ctypes.POINTER(ctypes.c_void_p))
declare(userenv.DeriveAppContainerSidFromAppContainerName, ctypes.c_long, w.LPCWSTR, ctypes.POINTER(ctypes.c_void_p))
declare(userenv.DeleteAppContainerProfile, ctypes.c_long, w.LPCWSTR)
declare(advapi32.ConvertSidToStringSidW, w.BOOL, ctypes.c_void_p, ctypes.POINTER(w.LPWSTR))


def need(ok, what):
    if not ok:
        raise OSError(f"{what} failed: {ctypes.WinError(ctypes.get_last_error())}")


def container_sid():
    sid = ctypes.c_void_p()
    result = userenv.CreateAppContainerProfile(NAME, NAME, NAME, None, 0, ctypes.byref(sid))
    if result & 0xFFFFFFFF == 0x800700B7:  # it already exists
        result = userenv.DeriveAppContainerSidFromAppContainerName(NAME, ctypes.byref(sid))
    if result != 0:
        raise OSError(f"cannot create the AppContainer: {result & 0xFFFFFFFF:#x}")
    text = w.LPWSTR()
    need(advapi32.ConvertSidToStringSidW(sid, ctypes.byref(text)), "ConvertSidToStringSidW")
    return sid, text.value


def icacls(path, *arguments):
    # A grant on a folder reaches its contents by inheritance; only removal walks the tree.
    walk = ["/T"] if arguments[0] == "/remove:g" else []
    done = subprocess.run([str(SYSTEM32 / "icacls.exe"), str(path), *arguments, *walk, "/C", "/Q"],
                          capture_output=True, text=True, errors="replace")
    return {"path": str(path), "arguments": arguments[0], "exit": done.returncode, "error": done.stderr[-300:]}


def arguments_for(port, canary):
    return ["-X", "utf8", "-I", str(CHILD), sysconfig.get_path("purelib"), str(MODELS), str(canary), str(port)]


def lines(raw):
    found = []
    for line in raw.decode("utf-8", "replace").splitlines():
        try:
            found.append(json.loads(line))
        except ValueError:
            pass
    return found


def sandboxed(sid, data, arguments, environment):
    stdin_read, stdin_write = os.pipe()
    stdout_read, stdout_write = os.pipe()
    log = open(RESULTS / "sandbox-stderr.log", "wb")
    handles = [msvcrt.get_osfhandle(stdin_read), msvcrt.get_osfhandle(stdout_write), msvcrt.get_osfhandle(log.fileno())]
    for handle in handles:
        os.set_handle_inheritable(handle, True)

    size = ctypes.c_size_t()
    kernel32.InitializeProcThreadAttributeList(None, 2, 0, ctypes.byref(size))
    attributes = ctypes.create_string_buffer(size.value)
    need(kernel32.InitializeProcThreadAttributeList(attributes, 2, 0, ctypes.byref(size)), "attribute list")
    capabilities = SecurityCapabilities(sid, None, 0, 0)  # no capabilities: no network
    need(kernel32.UpdateProcThreadAttribute(attributes, 0, 0x00020009, ctypes.byref(capabilities),
                                            ctypes.sizeof(capabilities), None, None), "security capabilities")
    inherited = (w.HANDLE * 3)(*handles)
    need(kernel32.UpdateProcThreadAttribute(attributes, 0, 0x00020002, inherited, ctypes.sizeof(inherited), None, None),
         "handle list")

    startup = StartupInfoEx()
    startup.StartupInfo.cb = ctypes.sizeof(startup)
    startup.StartupInfo.dwFlags = 0x100  # STARTF_USESTDHANDLES
    startup.StartupInfo.hStdInput, startup.StartupInfo.hStdOutput, startup.StartupInfo.hStdError = handles
    startup.lpAttributeList = ctypes.addressof(attributes)

    # The base interpreter, not the virtual environment's launcher, which would need a second process.
    program = getattr(sys, "_base_executable", sys.executable)
    command = ctypes.create_unicode_buffer(subprocess.list2cmdline([program, *arguments]))
    block = ctypes.create_unicode_buffer("".join(f"{k}={v}\0" for k, v in sorted(environment.items())) + "\0")
    info = ProcessInformation()
    flags = 0x00000004 | 0x00080000 | 0x00000400  # suspended, extended start-up info, unicode environment
    need(kernel32.CreateProcessW(program, command, None, None, True, flags, block, str(TEMP), ctypes.byref(startup),
                                 ctypes.byref(info)), "CreateProcessW")

    job = kernel32.CreateJobObjectW(None, None)
    limits = ExtendedLimits()
    limits.BasicLimitInformation.LimitFlags = 0x2000 | 0x200 | 0x8  # kill on close, job memory, process count
    limits.BasicLimitInformation.ActiveProcessLimit = 1
    limits.JobMemoryLimit = 12 << 30
    try:
        need(kernel32.SetInformationJobObject(job, 9, ctypes.byref(limits), ctypes.sizeof(limits)), "job limits")
        need(kernel32.AssignProcessToJobObject(job, info.hProcess), "AssignProcessToJobObject")
    except OSError:
        kernel32.TerminateProcess(info.hProcess, 1)  # never let it run outside the job
        raise
    os.close(stdin_read)
    os.close(stdout_write)
    kernel32.ResumeThread(info.hThread)

    out = []
    reader = threading.Thread(target=lambda: out.append(os.fdopen(stdout_read, "rb").read()), daemon=True)
    reader.start()

    def feed():
        try:
            with os.fdopen(stdin_write, "wb") as pipe:
                pipe.write(data)
        except OSError:
            pass

    threading.Thread(target=feed, daemon=True).start()
    timed_out = kernel32.WaitForSingleObject(info.hProcess, 900_000) != 0
    if timed_out:
        kernel32.TerminateProcess(info.hProcess, 1)
    code = w.DWORD()
    kernel32.GetExitCodeProcess(info.hProcess, ctypes.byref(code))
    kernel32.QueryInformationJobObject(job, 9, ctypes.byref(limits), ctypes.sizeof(limits), None)
    for handle in (info.hThread, info.hProcess, job):
        kernel32.CloseHandle(handle)
    reader.join(30)
    log.close()
    return {"exit": f"{code.value:#x}", "timed_out": timed_out, "peak_memory_mb": limits.PeakJobMemoryUsed >> 20,
            "checks": lines(out[0] if out else b"")}


def passed(run, stage):
    return any(item["stage"] == stage and item["ok"] for item in run["checks"])


def main():
    if os.name != "nt":
        sys.exit("this spike runs on Windows only")
    RESULTS.mkdir(exist_ok=True)
    TEMP.mkdir(exist_ok=True)
    if "--download" in sys.argv:
        from docling.utils.model_downloader import download_models

        download_models(output_dir=MODELS, progress=True, with_code_formula=False, with_picture_classifier=False)
        return

    home = Path.home().resolve()
    base = Path(sys.base_prefix).resolve()
    for folder in (HERE, base):
        if home.is_relative_to(folder):
            sys.exit(f"{folder} holds the home folder; put the spike in its own folder")
    canary = home / "docket-spike-canary.txt"
    if canary.exists():
        sys.exit(f"{canary} already exists; remove it first")

    data = (HERE / "sample.pdf").read_bytes()
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(8)
    port = listener.getsockname()[1]
    result = {"windows": sys.getwindowsversion().build, "python": sys.version, "base_prefix": str(base), "access": []}
    sid = None
    try:
        canary.write_text("outside the sandbox", encoding="utf-8")
        arguments = arguments_for(port, canary)
        environment = {key: os.environ[key] for key in ("SystemRoot", "SystemDrive", "windir", "COMSPEC")
                       if key in os.environ}
        environment.update({"PATH": str(SYSTEM32), "TEMP": str(TEMP), "TMP": str(TEMP), "HOME": str(TEMP),
                            "USERPROFILE": str(TEMP), "HF_HOME": str(TEMP / "hf"), "HF_HUB_OFFLINE": "1",
                            "TRANSFORMERS_OFFLINE": "1"})

        print("control run, outside the sandbox ...", flush=True)
        control = subprocess.run([sys._base_executable, *arguments], input=data, capture_output=True, timeout=900)
        result["control"] = {"exit": control.returncode, "checks": lines(control.stdout),
                             "error": control.stderr.decode("utf-8", "replace")[-2000:]}

        sid, text = container_sid()
        result["container"] = text
        result["access"].append(icacls(HERE, "/grant", f"*{text}:(OI)(CI)(RX)"))
        result["access"].append(icacls(TEMP, "/grant", f"*{text}:(OI)(CI)(M)"))
        result["access"].append(icacls(base, "/grant", f"*{text}:(OI)(CI)(RX)"))  # fails harmlessly in Program Files
        print("sandboxed run ...", flush=True)
        result["sandbox"] = sandboxed(sid, data, arguments, environment)
    except Exception as exc:
        result["harness_error"] = f"{type(exc).__name__}: {exc}"
    finally:
        if sid is not None:
            text = result["container"]
            for folder in (HERE, TEMP, base):
                result["access"].append(icacls(folder, "/remove:g", f"*{text}"))
            userenv.DeleteAppContainerProfile(NAME)
        canary.unlink(missing_ok=True)
        listener.close()

    run = result.get("sandbox", {"checks": []})
    plain = result.get("control", {"checks": []})
    parses = ("pdfium_text", "torch", "docling_text_layer", "docling_full_ocr")
    blocked = ("canary_read", "network_outward", "network_loopback")
    result["verdict"] = {
        "parser_works_inside": all(passed(run, stage) for stage in parses),
        "isolation_holds": passed(run, "end") and not any(passed(run, stage) for stage in blocked),
        "control_is_meaningful": all(passed(plain, stage) for stage in (*parses, "canary_read", "network_loopback")),
    }
    (RESULTS / "sandbox.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps(result["verdict"], indent=2))


if __name__ == "__main__":
    main()
