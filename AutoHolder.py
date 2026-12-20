"""Toetshulp voor Windows. Start met Python 3 (inclusief Tkinter)."""
import ctypes as c
from ctypes import wintypes as w
import os
import sys
import time
import tkinter as tk
from tkinter import messagebox


user = c.WinDLL("user32", use_last_error=True)
kernel = c.WinDLL("kernel32", use_last_error=True)
timer = c.WinDLL("winmm")
HookProc = c.WINFUNCTYPE(c.c_ssize_t, c.c_int, w.WPARAM, w.LPARAM)
F8, ESC = 0x77, 0x1B
EXTENDED, KEYUP = 1, 2
WH_KEYBOARD_LL, INJECTED = 13, 0x10
WH_MOUSE_LL, MOUSE_INJECTED = 14, 1
# Windows-toetscode: naam, WM_*BUTTONDOWN, MOUSEEVENTF_*DOWN, MOUSEEVENTF_*UP
BUTTONS = {
    1: ("Links",  0x0201, 0x0002, 0x0004),
    4: ("Midden", 0x0207, 0x0020, 0x0040),
    2: ("Rechts", 0x0204, 0x0008, 0x0010),
}
MOUSE_MESSAGES = {spec[1] + up: ((vk, 0, 0), bool(up))
                  for vk, spec in BUTTONS.items() for up in (0, 1)}
MAX_SPEED = 1000
MAX_CATCHUP = 16


class HookKey(c.Structure):
    _fields_ = [("vk", w.DWORD), ("scan", w.DWORD), ("flags", w.DWORD),
                ("time", w.DWORD), ("extra", c.c_size_t)]


class HookMouse(c.Structure):
    _fields_ = [("point", w.POINT), ("data", w.DWORD), ("flags", w.DWORD),
                ("time", w.DWORD), ("extra", c.c_size_t)]


class Keyboard(c.Structure):
    _fields_ = [("vk", w.WORD), ("scan", w.WORD), ("flags", w.DWORD),
                ("time", w.DWORD), ("extra", c.c_size_t)]


class Mouse(c.Structure):
    _fields_ = [("x", w.LONG), ("y", w.LONG), ("data", w.DWORD),
                ("flags", w.DWORD), ("time", w.DWORD), ("extra", c.c_size_t)]


class Payload(c.Union):
    _fields_ = [("key", Keyboard), ("mouse", Mouse)]


class Input(c.Structure):
    _fields_ = [("kind", w.DWORD), ("data", Payload)]


kernel.GetModuleHandleW.argtypes = [w.LPCWSTR]
kernel.GetModuleHandleW.restype = w.HMODULE
user.SetWindowsHookExW.argtypes = [c.c_int, HookProc, w.HMODULE, w.DWORD]
user.SetWindowsHookExW.restype = w.HHOOK
user.CallNextHookEx.argtypes = [w.HHOOK, c.c_int, w.WPARAM, w.LPARAM]
user.CallNextHookEx.restype = c.c_ssize_t
user.UnhookWindowsHookEx.argtypes = [w.HHOOK]
user.SendInput.argtypes = [w.UINT, c.POINTER(Input), c.c_int]
user.GetForegroundWindow.restype = w.HWND
user.GetAncestor.argtypes = [w.HWND, w.UINT]
user.GetAncestor.restype = w.HWND
user.WindowFromPoint.argtypes = [w.POINT]
user.WindowFromPoint.restype = w.HWND
user.GetCursorPos.argtypes = [c.POINTER(w.POINT)]
user.GetKeyNameTextW.argtypes = [w.LONG, w.LPWSTR, c.c_int]


def key_name(key):
    vk, scan, extended = key
    if vk in BUTTONS:
        return "Muis " + BUTTONS[vk][0].lower()
    if vk == 32:
        return "Spatie"
    name = c.create_unicode_buffer(64)
    if user.GetKeyNameTextW((scan << 16) | (extended << 24), name, len(name)):
        return name.value
    return f"Toets {vk}"


def key_event(key, down):
    vk, scan, extended = key
    if vk in BUTTONS:
        flag = BUTTONS[vk][2 if down else 3]
        return Input(0, Payload(mouse=Mouse(0, 0, 0, flag, 0, 0)))
    flags = extended | (0 if down else KEYUP)
    return Input(1, Payload(key=Keyboard(vk, scan, flags, 0, 0)))


def send_key(key, down):
    event = key_event(key, down)
    if user.SendInput(1, c.byref(event), c.sizeof(event)) != 1:
        raise OSError("Windows heeft de invoer geblokkeerd.")


class Switch:
    """Alleen de gekozen toets of muisknop en F8 onderscheppen."""
    def __init__(self):
        self.key = (ord("W"), user.MapVirtualKeyW(ord("W"), 0), 0)
        self.armed = self.running = self.down = self.picking = False
        self.blocked = set()
        self.period = 0
        self.batch = None
        self.next_press = self.release_at = 0
        self.note = ""

    @property
    def mouse(self):
        return self.key[0] in BUTTONS

    def configure(self, repeat, rate):
        if repeat and not 1 <= rate <= MAX_SPEED:
            raise ValueError("Kies 1 t/m 1000.")
        self.period = 1 / rate if repeat else 0
        self.batch = None
        if repeat and rate > 100:
            pair = (key_event(self.key, True), key_event(self.key, False))
            self.batch = (Input * (2 * MAX_CATCHUP))(*(pair * MAX_CATCHUP))

    def burst(self, now):
        # Reken vanaf de geplande tijd. Haal alleen korte timervertragingen in.
        due = 1 + int((now - self.next_press) / self.period)
        count = min(due, MAX_CATCHUP)
        self.next_press += due * self.period
        sent = user.SendInput(2 * count, self.batch, c.sizeof(Input))
        if sent != 2 * count:
            # Een afgebroken reeks kan eindigen met een ingedrukte toets.
            self.down = bool(sent % 2)
            self.stop()
            raise OSError("Probeer een lagere snelheid.")

    def output(self, down):
        if self.down != down:
            send_key(self.key, down)
            self.down = down

    def stop(self):
        self.armed = self.picking = False
        self.note = ""
        self.pause()

    def pause(self):
        self.running = False
        self.output(False)

    def press(self, now):
        self.output(True)
        if self.period:
            self.release_at = now + min(0.035, self.period / 2)
            self.next_press = max(self.next_press + self.period, self.release_at + self.period / 4)

    def tick(self, now):
        if not self.running:
            self.output(False)
        elif self.batch is not None:
            if now >= self.next_press:
                self.burst(now)
        elif self.period:
            if self.down and now >= self.release_at:
                self.output(False)
            elif not self.down and now >= self.next_press:
                self.press(now)

    def handle(self, key, up):
        vk = key[0]
        # Windows herhaalt een fysieke aanslag zolang je de toets vasthoudt.
        if key in self.blocked:
            if up:
                self.blocked.remove(key)
            return True
        if up:
            return False
        if self.picking:
            self.blocked.add(key)
            if vk in (ESC, F8):
                self.stop()
            elif vk in (0x5B, 0x5C, 0xE7, 0xFF):
                self.note = "Kies een andere toets."
            else:
                self.key = key
                self.picking = False
                self.note = ""
            return True
        if not self.armed:
            return False
        if vk == F8:
            self.blocked.add(key)
            self.stop()
            return True
        if key != self.key:
            return False
        self.blocked.add(key)
        if self.running:
            self.pause()
        else:
            self.running = True
            self.next_press = time.perf_counter()
            if self.batch is None:
                self.press(self.next_press)
        return True


BG, INK, MUTED = "#181a20", "#f5f6fa", "#b3b8c5"
PANEL, TRACK, SELECTED = "#272a33", "#101217", "#363b47"
ACCENT, RED = "#72e2bf", "#ff9b9f"


class Control(tk.Canvas):
    """Een knop met muis- en toetsenbordbediening."""
    def __init__(self, parent, app, w, h, action, bg=BG):
        self.px = app.px
        super().__init__(parent, bg=bg, width=self.px(w), height=self.px(h),
                         highlightthickness=0, bd=0, takefocus=True)
        self.action = action
        self.enabled = True
        self.pressed = False
        self.hover = False
        self.style = None
        self.bind("<Enter>", lambda _: self.highlight(True))
        self.bind("<Leave>", lambda _: self.highlight(False))
        self.bind("<FocusIn>", self.paint)
        self.bind("<FocusOut>", self.paint)
        self.bind("<Configure>", self.paint)
        self.bind("<ButtonPress-1>", self.press)
        self.bind("<ButtonRelease-1>", self.click)
        self.bind("<Return>", self.invoke)
        self.bind("<space>", self.invoke)

    def press(self, e):
        self.pressed = self.enabled

    def click(self, e):
        pressed, self.pressed = self.pressed, False
        if pressed and 0 <= e.x < self.winfo_width() and 0 <= e.y < self.winfo_height():
            self.invoke()

    def invoke(self, event=None):
        if self.enabled:
            self.action()
        return "break"

    def highlight(self, hover):
        self.hover = hover
        self.paint()

    def show(self, text, fill, fg, hover, enabled=True, pencil=False):
        self.enabled = enabled
        self.style = text, fill, fg, hover, pencil
        self.configure(cursor="hand2" if enabled else "arrow", takefocus=enabled)
        self.paint()

    def paint(self, event=None):
        if not self.style:
            return
        text, fill, fg, hover, pencil = self.style
        p = self.px
        w, h = self.winfo_width(), self.winfo_height()
        if w < 2:
            return
        self.delete("all")
        if self.enabled and self.hover:
            fill = hover
        outline = INK if self.enabled and self.focus_get() == self else ""
        rounded(self, w, h, p(7), fill, outline)
        width = w - p(32 if pencil else 6)
        size = 10
        item = self.create_text(w/2 - (p(7) if pencil else 0), h/2, text=text,
                                fill=fg, font=("Segoe UI", size, "bold"))
        while size > 7 and self.bbox(item)[2] - self.bbox(item)[0] > width:
            size -= 1
            self.itemconfigure(item, font=("Segoe UI", size, "bold"))
        if pencil:
            x, y = w-p(16), h/2
            self.create_line(x-p(4), y+p(4), x+p(3), y-p(3), width=p(3), fill=MUTED)
            self.create_line(x+p(4), y-p(4), x+p(5), y-p(5), width=p(3), fill=MUTED)


def rounded(canvas, w, h, r, color, outline=""):
    canvas.create_polygon(1,r, 1,1, r,1, w-r,1, w-1,1, w-1,r,
                          w-1,h-r, w-1,h-1, w-r,h-1, r,h-1, 1,h-1, 1,h-r,
                          smooth=True, fill=color, outline=outline)


class App:
    def __init__(self, root):
        self.root = root
        self.switch = Switch()
        self.hook = None
        self.callback = HookProc(self.keyboard)
        self.mouse_hook = None
        self.mouse_callback = HookProc(self.mouse_event)
        self.last = None
        self.fast_timer = False
        self.mode = tk.IntVar(value=1)
        self.speed = tk.StringVar(value=str(MAX_SPEED))
        self.rate = MAX_SPEED
        scale = root.winfo_fpixels("1i") / 96
        p = self.px = lambda n: round(n * scale)
        root.title("Toetshulp")
        if hasattr(sys, "_MEIPASS"):
            root.iconbitmap(default=os.path.join(sys._MEIPASS, "key.ico"))
        root.configure(bg=BG, padx=p(18), pady=p(15))
        root.resizable(False, False)
        root.protocol("WM_DELETE_WINDOW", self.close)

        def label(parent, text):
            return tk.Label(parent, text=text, bg=BG, fg=INK, font=("Segoe UI", 10),
                            bd=0, padx=0, pady=0)

        tabs = tk.Canvas(root, bg=BG, width=p(284), height=p(40), bd=0, highlightthickness=0)
        tabs.grid(row=0, column=0, pady=(0,p(14)))
        rounded(tabs, p(284), p(40), p(9), TRACK)
        self.options = []
        for i, title in enumerate(("Vasthouden", "Autoclicker")):
            button = Control(tabs, self, 139, 34, lambda n=i: self.set_mode(n), TRACK)
            button.place(x=p(3+i*139), y=p(3))
            self.options.append(button)

        row = tk.Frame(root, bg=BG)
        row.grid(row=1, column=0, sticky="ew")
        label(row, "Toets").pack(side="left")
        self.pick = Control(row, self, 114, 34, self.choose)
        self.pick.pack(side="right")

        mouse_row = tk.Frame(root, bg=BG)
        mouse_row.grid(row=2, column=0, sticky="ew", pady=(p(8),0))
        label(mouse_row, "Muis").pack(side="left")
        group = tk.Frame(mouse_row, bg=BG)
        group.pack(side="right")
        self.mouse_buttons = {}
        for vk, width in ((1, 61), (4, 75), (2, 68)):
            button = Control(group, self, width, 34, lambda v=vk: self.select_mouse(v))
            button.pack(side="left", padx=(p(4),0))
            self.mouse_buttons[vk] = button

        self.settings = tk.Frame(root, bg=BG)
        self.settings.grid(row=3, column=0, sticky="ew", pady=(p(10),0))
        line = tk.Frame(self.settings, bg=BG)
        line.pack(fill="x")
        self.rate_label = label(line, "Aanslagen per seconde")
        self.rate_label.pack(side="left")
        self.field = tk.Canvas(line, width=p(72), height=p(34), bg=BG, bd=0, highlightthickness=0)
        self.field.pack(side="right")
        rounded(self.field, p(72), p(34), p(7), PANEL)
        self.entry = tk.Entry(self.field, textvariable=self.speed, justify="center",
                              font=("Segoe UI", 11, "bold"), bg=PANEL, fg=INK,
                              bd=0, highlightthickness=0, insertbackground=INK,
                              disabledbackground=PANEL, disabledforeground=MUTED,
                              selectbackground=ACCENT, selectforeground=BG,
                              validate="key", validatecommand=(root.register(self.valid), "%P"))
        self.entry.place(relx=.5, rely=.5, anchor="center", width=p(60))
        self.entry.bind("<FocusIn>", lambda _: root.after_idle(self.entry.select_range,0,"end"))
        self.entry.bind("<FocusOut>", self.commit)
        self.entry.bind("<Return>", lambda _: root.focus_set())
        self.entry.bind("<Up>", lambda _: self.adjust(1))
        self.entry.bind("<Down>", lambda _: self.adjust(-1))
        self.speed.trace_add("write", self.edited)
        self.slider = tk.Canvas(self.settings, width=p(284), height=p(24), bg=BG,
                                highlightthickness=0, bd=0, cursor="hand2")
        self.slider.pack(fill="x", pady=(p(5),0))
        self.slider.bind("<Configure>", self.draw_slider)
        self.slider.bind("<Button-1>", self.slide)
        self.slider.bind("<B1-Motion>", self.slide)

        self.main = Control(root, self, 284, 40, self.toggle)
        self.main.grid(row=4, column=0, sticky="ew", pady=(p(13),0))
        self.hint = label(root, "")
        self.hint.configure(font=("Segoe UI",9), fg=MUTED, wraplength=p(282))
        self.hint.grid(row=5, column=0, pady=(p(10),0))
        root.update_idletasks()
        self.hwnd = user.GetAncestor(root.winfo_id(), 2)
        try:
            dark = w.BOOL(1)
            c.windll.dwmapi.DwmSetWindowAttribute(w.HWND(self.hwnd), 20, c.byref(dark), c.sizeof(dark))
        except (OSError, AttributeError):
            pass
        self.refresh()
        self.loop()

    @staticmethod
    def valid(text):
        return not text or (len(text) <= 4 and text.isascii() and text.isdecimal())

    def edited(self, *_):
        value = self.speed.get()
        if value and 1 <= int(value) <= MAX_SPEED:
            self.rate = int(value)
            self.draw_slider()

    def commit(self, event=None):
        value = self.speed.get()
        self.rate = min(MAX_SPEED, max(1, int(value or self.rate)))
        self.speed.set(str(self.rate))

    def adjust(self, step):
        self.speed.set(str(min(MAX_SPEED, max(1, self.rate + step))))
        return "break"

    def slide(self, event):
        if self.entry["state"] == "disabled":
            return
        self.root.focus_set()
        pad = self.px(8)
        frac = (event.x - pad) / max(1, self.slider.winfo_width() - 2*pad)
        self.speed.set(str(min(MAX_SPEED, max(1, 1 + round(frac * (MAX_SPEED - 1))))))

    def draw_slider(self, event=None):
        line, p = self.slider, self.px
        left, right, y = p(8), line.winfo_width()-p(8), p(12)
        x = left + round((self.rate-1) * (right-left) / (MAX_SPEED-1))
        color = ACCENT if self.entry["state"] == "normal" else MUTED
        line.delete("all")
        line.create_line(left, y, right, y, width=p(4), capstyle="round", fill=SELECTED)
        line.create_line(left, y, x, y, width=p(4), capstyle="round", fill=color)
        line.create_oval(x-p(7), y-p(7), x+p(7), y+p(7), fill=color, outline="")

    def install(self, mouse=False):
        if not self.hook:
            self.hook = user.SetWindowsHookExW(
                WH_KEYBOARD_LL, self.callback, kernel.GetModuleHandleW(None), 0)
        if not self.hook:
            self.switch.note = "Windows kon de toetsenbordbediening niet starten."
            return False
        if mouse and not self.mouse_hook:
            self.mouse_hook = user.SetWindowsHookExW(
                WH_MOUSE_LL, self.mouse_callback, kernel.GetModuleHandleW(None), 0)
            if not self.mouse_hook:
                self.switch.note = "Windows kon de muisbediening niet starten."
                self.uninstall()
                return False
        return True

    def uninstall(self):
        if self.mouse_hook:
            user.UnhookWindowsHookEx(self.mouse_hook)
            self.mouse_hook = None
        if self.hook:
            user.UnhookWindowsHookEx(self.hook)
            self.hook = None

    def over_window(self, point=None):
        if point is None:
            point = w.POINT()
            if not user.GetCursorPos(c.byref(point)):
                return True
        return user.GetAncestor(user.WindowFromPoint(point), 2) == self.hwnd

    def mouse_event(self, code, msg, address):
        if code == 0 and msg in MOUSE_MESSAGES:
            event = HookMouse.from_address(address)
            key, up = MOUSE_MESSAGES[msg]
            s = self.switch
            if not event.flags & MOUSE_INJECTED:
                # De fysieke loslaatbeweging hoort bij de onderschepte klik,
                # ook als de muis inmiddels boven het venster staat.
                blocked = key in s.blocked
                trigger = (s.armed and key == s.key and not up
                           and (s.running or not self.over_window(event.point)))
                if blocked or trigger:
                    try:
                        if s.handle(key, up):
                            return 1
                    except OSError as err:
                        self.failed(err)
                        return 1
        return user.CallNextHookEx(self.mouse_hook, code, msg, address)

    def keyboard(self, code, msg, address):
        # Geen toetsen opslaan. Negeer kunstmatige invoer, ook die van onszelf.
        if code == 0:
            event = HookKey.from_address(address)
            if not event.flags & INJECTED:
                s = self.switch
                if s.picking and user.GetForegroundWindow() != self.hwnd:
                    s.picking = False
                key = (event.vk, event.scan, event.flags & EXTENDED)
                try:
                    if s.handle(key, bool(event.flags & 0x80)):
                        return 1
                except OSError as err:
                    self.failed(err)
                    return 1
        return user.CallNextHookEx(self.hook, code, msg, address)

    def failed(self, err):
        s = self.switch
        s.armed = s.running = s.picking = False
        s.note = str(err)

    def set_mode(self, mode):
        self.root.focus_set()
        self.mode.set(mode)
        self.refresh()

    def choose(self):
        s = self.switch
        s.note = ""
        s.picking = not s.picking and self.install()
        self.root.focus_set()
        self.refresh()

    def select_mouse(self, vk):
        self.root.focus_set()
        self.switch.key = (vk, 0, 0)
        self.switch.note = ""
        self.refresh()

    def toggle(self):
        s = self.switch
        if s.armed:
            try:
                s.stop()
            except OSError as err:
                self.failed(err)
        elif self.install(mouse=s.mouse):
            s.note = ""
            self.commit()
            s.configure(self.mode.get(), self.rate)
            s.armed = True
        self.root.focus_set()
        self.refresh()

    def refresh(self):
        s = self.switch
        mode = self.mode.get()
        state = (s.armed, s.running, s.picking, s.key, s.note, mode, s.down and not s.running)
        if state == self.last:
            return
        self.last = state
        name = key_name(s.key)
        status = "Actief" if s.running else "Klaar" if s.armed else "Uit"
        locked = s.armed or s.picking or s.down
        if mode:
            self.settings.grid()
        else:
            self.settings.grid_remove()
        self.entry.configure(state="disabled" if locked else "normal")
        self.slider.configure(cursor="arrow" if locked else "hand2")
        self.draw_slider()
        self.rate_label.configure(text="Klikken per seconde" if s.mouse else "Aanslagen per seconde")
        key_text = "Annuleren" if s.picking else "Kiezen" if s.mouse else name
        self.pick.show(key_text, PANEL, MUTED if s.mouse else ACCENT, SELECTED,
                       not s.armed and not s.down, pencil=not locked)
        for vk, button in self.mouse_buttons.items():
            active = s.key[0] == vk
            button.show(BUTTONS[vk][0], "#21453f" if active else PANEL,
                        ACCENT if active else INK, SELECTED, not locked)
        for i, title in enumerate(("Vasthouden", "Autoclicker")):
            selected = i == mode
            self.options[i].show(title, SELECTED if selected else TRACK,
                                 INK if selected else MUTED, SELECTED if selected else PANEL,
                                 not locked)
        if s.armed:
            self.main.show("Uitschakelen", RED if s.running else SELECTED, BG if s.running else INK,
                           "#ffb0b4" if s.running else "#444b5b")
        elif locked:
            self.main.show("Inschakelen", PANEL, MUTED, PANEL, False)
        else:
            self.main.show("Inschakelen", ACCENT, BG, "#8debd0")
        action = "Stoppen" if s.running else "Starten" if s.armed else "Start / stop"
        hint = "Druk op een toets    ·    Esc  Annuleren" if s.picking else f"{name}  {action}      ·      F8  Uit"
        self.hint.configure(text=s.note or hint, fg=RED if s.note else MUTED)
        self.root.title(f"Toetshulp  ·  {name}  ·  {status}")

    def set_timer(self, fast):
        if fast and not self.fast_timer:
            self.fast_timer = timer.timeBeginPeriod(1) == 0
        elif self.fast_timer and not fast:
            timer.timeEndPeriod(1)
            self.fast_timer = False

    def loop(self):
        s = self.switch
        if s.picking and user.GetForegroundWindow() != self.hwnd:
            s.picking = False
        if not (s.armed or s.picking or s.blocked):
            self.uninstall()
        try:
            # Voorkom dat de autoclicker de eigen bediening aanklikt.
            if s.running and s.mouse and s.period and self.over_window():
                s.pause()
            s.tick(time.perf_counter())
        except OSError as err:
            self.failed(err)
        self.refresh()
        self.set_timer(s.running and s.period > 0)
        delay = 10 if s.armed else 40
        if s.running and s.period:
            due = s.release_at if s.down else s.next_press
            delay = max(1, min(30, round((due - time.perf_counter()) * 1000)))
        self.root.after(delay, self.loop)

    def close(self):
        try:
            self.switch.stop()
        except OSError as err:
            self.failed(err)
            messagebox.showwarning("Toetshulp", f"Loslaten mislukt. Druk op {key_name(self.switch.key)} en laat los.")
        self.uninstall()
        self.set_timer(False)
        self.root.destroy()


if __name__ == "__main__":
    user.SetProcessDPIAware()
    window = tk.Tk()
    app = App(window)
    try:
        window.mainloop()
    finally:
        app.uninstall()
        app.set_timer(False)
        app.switch.stop()


