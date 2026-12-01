"""Connect this Windows user to their ngrok account without putting a token in the command line."""
from contextlib import suppress
import os
from pathlib import Path
import re
import sys
import tempfile
import webbrowser

from bridge import dpapi


DASHBOARD = "https://dashboard.ngrok.com/get-started/your-authtoken"


def credential_path():
    return Path(os.environ["LOCALAPPDATA"]) / "Flowroom" / "managed-share.credential"


def valid_token(value):
    token = value.strip()
    if not re.fullmatch(r"[A-Za-z0-9_~.\-]{16,2048}", token):
        raise ValueError("Your Authtoken 화면에서 토큰 값만 복사해 주세요.")
    return token


def stored_authtoken():
    path = credential_path()
    try:
        sealed = path.read_bytes()
    except FileNotFoundError:
        return None
    if len(sealed) > 16384:
        raise ValueError("호스트 연결 정보를 다시 저장해 주세요.")
    try:
        return valid_token(dpapi(sealed, False).decode("ascii"))
    except (OSError, ValueError) as error:
        raise ValueError("이 Windows 사용자로 호스트 연결 정보를 다시 저장해 주세요.") from error


def save_authtoken(value):
    sealed = dpapi(valid_token(value).encode("ascii"), True)
    path = credential_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as output:
        tmp = Path(output.name)
        try:
            output.write(sealed)
            output.close()
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)


def prompt_login():
    import tkinter as tk
    from tkinter import ttk

    root = tk.Tk()
    root.title("Flowroom · 외부 접속 호스트 연결")
    root.resizable(False, False)
    frame = ttk.Frame(root, padding=20)
    frame.grid()
    ttk.Label(frame, text="호스트 PC를 ngrok에 연결", font=("맑은 고딕", 13, "bold")).grid(sticky="w")
    ttk.Label(frame, text="무료 계정으로 로그인하고 Your Authtoken의 값을 아래에 붙여넣으세요.\n"
              "토큰은 이 Windows 사용자 계정으로 암호화해 보관합니다. 팀원은 초대 코드만 사용합니다.",
              justify="left").grid(sticky="w", pady=(8, 10))
    ttk.Button(frame, text="ngrok 공식 로그인 열기", command=lambda: webbrowser.open(DASHBOARD)).grid(sticky="w")
    ttk.Label(frame, text="호스트 Authtoken").grid(sticky="w", pady=(16, 3))
    entry = ttk.Entry(frame, width=60, show="*", exportselection=False)
    entry.grid(sticky="ew")
    notice = ttk.Label(frame, text="", foreground="#9b2c2c")
    notice.grid(sticky="w", pady=4)
    saved = False

    def submit(*_):
        nonlocal saved
        try:
            save_authtoken(entry.get())
        except (ValueError, OSError) as error:
            notice.configure(text=str(error))
            return
        saved = True
        entry.delete(0, "end")
        root.destroy()

    actions = ttk.Frame(frame)
    actions.grid(sticky="e")
    ttk.Button(actions, text="취소", command=root.destroy).pack(side="left", padx=5)
    ttk.Button(actions, text="호스트 연결 정보 저장", command=submit).pack(side="left")
    root.bind("<Return>", submit)
    root.bind("<Escape>", lambda *_: root.destroy())
    entry.focus_set()
    try:
        root.mainloop()
    finally:
        with suppress(tk.TclError):
            root.destroy()
    return saved


if __name__ == "__main__":
    sys.exit(0 if prompt_login() else 1)
