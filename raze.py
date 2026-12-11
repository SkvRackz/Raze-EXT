import ctypes
from ctypes import wintypes
import json
import os
import sys
import math
import time
import logging
import subprocess
from vision import send_mouse, virtual_key
from owner_access import may_edit_update_log
from memory import PlayerEngine, project
from native import RobloxWindow, enable_dpi_awareness, InsertHotkey, InstanceLock
from offsets import OffsetTable, SUPPORTED_BUILD
from utilities import waypoint_page
from runtime_paths import APPLICATION_DIR, RESOURCE_DIR
from team_rules import team_allowed
from geometry import aim_point, project_box, interpolate_vector
from pathlib import Path
from dataclasses import replace
import tkinter as tk
from tkinter import colorchooser, filedialog, messagebox

BASE = APPLICATION_DIR
DATA = BASE / 'Data'
SETTINGS = DATA / 'settings.json'
BG, ROW, TEXT, MUTED = '#0b0b0e', '#15151a', '#eeeeef', '#8b8b95'
PAGES = {
    'Update Log': {'History': []},
    'Combat': {
        'Aim': [('Aim enabled', False), ('Aim method', ['CamLock', 'Mouse']), ('Team check', True), ('Dead check', True), ('Use FOV', True), ('FOV radius (px)', (40, 600, 160)), ('Show FOV', False), ('Activation key', 'Mouse 2'), ('Mode', ['Hold', 'Toggle']), ('Target bone', ['Head', 'Chest', 'Root']), ('Lock target', True), ('Respawn grace (s)', (0, 30, 10)), ('Response', ['Smooth', 'Snap']), ('Sort targets', ['Crosshair', 'Distance']), ('Smoothing', (1, 20, 6)), ('Correction gain (%)', (25, 250, 100)), ('Maximum step', (1, 60, 12)), ('Deadzone (px)', (0, 12, 2))],
        'Trigger': [('Trigger enabled', False), ('Team check', True), ('Dead check', True), ('Activation key', 'Mouse 4'), ('Delay (ms)', (0, 500, 100)), ('Cooldown (ms)', (80, 1000, 180)), ('Hit radius (px)', (0, 20, 1))],
    },
    'Visuals': {
        'Players': [('Enabled', False), ('ESP smoothing (ms)', (0, 150, 20)), ('Team check', True), ('Dead check', True), ('Boxes', True), ('Names', True), ('Health bars', True), ('Distance labels', True), ('Target marker', False), ('Target line', False)],
        'Scene': [('Crosshair', False), ('Crosshair size', (2, 30, 8)), ('Crosshair gap', (0, 20, 4))],
        'Reticle': [('Shape', ['Cross', 'T', 'X']), ('Thickness', (1, 6, 2)), ('Center dot', False), ('Dot radius', (1, 6, 2)), ('Dark outline', False), ('Rounded ends', False), ('Reticle color', ['Accent', 'White', 'Lime'])],
    },
    'Targeting': {'Filters': [('Include NPCs', True), ('Maximum distance (studs)', (50, 5000, 1500))]},
    'Movement & Misc': {
        'Movement': [('Walkspeed override', False), ('Walkspeed', (0, 100, 16)), ('Jump height override', False), ('Jump height (studs)', (0, 50, 7))],
        'Waypoints': [], 'Session': []},
    'Settings': {'Interface': [], 'Profiles': [], 'Session': [], 'Reticle slots': [], 'Status': []},
}



RETICLE_PRESETS = {
    'Compact': {'Reticle/Thickness': 1, 'Scene/Crosshair size': 5, 'Scene/Crosshair gap': 2},
    'High contrast': {'Reticle/Dark outline': True, 'Reticle/Reticle color': 'White', 'Reticle/Thickness': 3},
    'Open top': {'Reticle/Shape': 'T', 'Reticle/Center dot': True, 'Reticle/Rounded ends': True},
    'Diagonal': {'Reticle/Shape': 'X', 'Reticle/Reticle color': 'Lime', 'Scene/Crosshair gap': 6},
}


def defaults():
    values = {'version': 4, 'aim_fov_color': '#eeeeef', 'accent': '#f05270', 'topmost': True, 'opacity': 100, 'show_status_overlay': True}
    for tab, groups in PAGES.items():
        for group, fields in groups.items():
            for name, spec in fields:
                values[f'{tab}/{group}/{name}'] = spec[0] if isinstance(spec, list) else spec[2] if isinstance(spec, tuple) else spec
    return values


class DarkScrollbar(tk.Canvas):
    def __init__(self, parent, command):
        super().__init__(parent, width=8, bg='#050506', highlightthickness=0, bd=0)
        self.command = command
        self.first, self.last = 0.0, 1.0
        self.offset = 0
        self.bind('<Configure>', lambda event: self.redraw())
        self.bind('<Button-1>', self.press)
        self.bind('<B1-Motion>', self.move)

    def set(self, first, last):
        self.first, self.last = float(first), float(last)
        self.redraw()

    def redraw(self):
        self.delete('all')
        if self.last - self.first < 1:
            height = self.winfo_height()
            self.create_rectangle(1, self.first * height, 7, self.last * height, fill='#303036', outline='')

    def press(self, event):
        height = max(1, self.winfo_height())
        top, bottom = self.first * height, self.last * height
        self.offset = event.y - top if top <= event.y <= bottom else (bottom - top) / 2
        self.move(event)

    def move(self, event):
        fraction = (event.y - self.offset) / max(1, self.winfo_height())
        self.command('moveto', max(0, min(1, fraction)))


class Raze:
    def __init__(self):
        enable_dpi_awareness()
        self.root = tk.Tk()
        self.root.title('Raze')
        self.root.overrideredirect(True)
        self.root.report_callback_exception = self.report_ui_error
        self.root.geometry('1000x640')
        self.root.minsize(900, 560)
        self.root.configure(bg=BG)
        self.values = defaults()
        try:
            loaded = json.loads(SETTINGS.read_text(encoding='utf-8'))
            if isinstance(loaded, dict) and loaded.get('version') == 3:
                loaded['Visuals/Players/Enabled'] = loaded.get('Visuals/Detections/Detection boxes', False)
                loaded['Visuals/Players/Target marker'] = loaded.get('Visuals/Detections/Target marker', False)
                loaded['Visuals/Players/Target line'] = loaded.get('Visuals/Detections/Target line', False)
                loaded['Targeting/Filters/Aim radius (px)'] = loaded.get('Targeting/Color/Scan radius (px)', 160)
            self.merge(loaded)
        except (OSError, ValueError):
            pass
        self.editing_updates = False
        self.update_draft = None
        self.drag_offset = None
        self.drag_handles = set()
        self.timer_started = None
        self.timer_accumulated = 0.0
        self.timer_laps = []
        self.timer_callback = None
        self.tab, self.group = 'Combat', 'Aim'
        self.hotkey = os.name == 'nt'
        self.insert_hotkey = InsertHotkey()
        self.insert_down = False
        self.mouse_down = {}
        if self.hotkey:
            ctypes.windll.user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
            ctypes.windll.user32.GetAsyncKeyState.restype = ctypes.c_short
        self.root.bind('<KeyPress>', self.keypress)
        self.page_wheel_remainder = 0
        self.root.bind('<MouseWheel>', self.scroll_page)
        self.root.bind('<ButtonPress-1>', self.begin_drag)
        self.root.bind('<B1-Motion>', self.drag_move)
        self.root.bind('<ButtonRelease-1>', self.end_drag)
        self.root.bind('<Control-Tab>', lambda event: self.cycle_tab(1))
        self.root.bind('<Control-Shift-Tab>', lambda event: self.cycle_tab(-1))
        self.root.bind('<Control-o>', lambda event: self.profile_shortcut(self.import_profile))
        self.root.bind('<Control-s>', lambda event: self.profile_shortcut(self.export))
        self.root.protocol('WM_DELETE_WINDOW', self.close)
        self.overlay = None
        self.offset_table = None
        self.offset_error = None
        try:
            self.offset_table = OffsetTable()
        except (OSError, ValueError) as error:
            self.offset_error = str(error)
        self.client = RobloxWindow()
        self.client.discover()
        self.engine = PlayerEngine()
        self.client_tick = 0
        self.visual_positions = {}
        self.last_tracking_time = 0
        self.last_result = 0
        self.reset_aim_motion()
        self.locked_target = None
        self.lock_last_seen = 0.0
        self.previous_activation = False
        self.aim_toggled = False
        self.trigger_since = None
        self.trigger_identity = None
        self.trigger_pressed = False
        self.trigger_release_at = 0
        self.last_shot = 0
        self.input_error = False
        self.detection_status = 'Hide the menu with Insert to run'

        self.build()
        self.update_overlay()
        self.poll()

    def report_ui_error(self, kind, error, traceback):
        logging.error('UI callback failed', exc_info=(kind, error, traceback))
        message = f'UI error · {type(error).__name__}: {error} · See Data/runtime.log'
        if hasattr(self, 'status'):
            try:
                self.status.configure(text=message)
            except tk.TclError:
                pass

    def merge(self, data):
        if not isinstance(data, dict):
            raise ValueError('Profile must be an object')
        data = dict(data)
        if data.get('Combat/Aim/Target bone') == 'Torso':
            data['Combat/Aim/Target bone'] = 'Chest'
        for group in ('Aim', 'Trigger'):
            data.setdefault(f'Combat/{group}/Team check', data.get('Targeting/Filters/Team check', True))
            data.setdefault(f'Combat/{group}/Dead check', data.get('Targeting/Filters/Dead check', True))
        data.setdefault('Combat/Aim/FOV radius (px)', data.get('Targeting/Filters/Aim radius (px)', 160))
        data.setdefault('Combat/Aim/Show FOV', data.get('Visuals/Scene/FOV circle', False))
        valid = defaults()
        for key, value in data.items():
            if key not in valid or type(value) is not type(valid[key]):
                continue
            valid[key] = value
        for tab, groups in PAGES.items():
            for group, fields in groups.items():
                for name, spec in fields:
                    key = f'{tab}/{group}/{name}'
                    if isinstance(spec, tuple):
                        valid[key] = max(spec[0], min(spec[1], valid[key]))
                    if isinstance(spec, list) and valid[key] not in spec:
                        valid[key] = spec[0]
        try:
            self.root.winfo_rgb(valid['accent'])
        except tk.TclError:
            valid['accent'] = '#e95a71'
        try:
            self.root.winfo_rgb(valid['aim_fov_color'])
        except tk.TclError:
            valid['aim_fov_color'] = '#eeeeef'
        valid['version'] = 4
        valid['opacity'] = max(70, min(100, valid['opacity']))
        self.values = valid

    def label(self, parent, text, color=TEXT, size=10):
        return tk.Label(parent, text=text, fg=color, bg=parent['bg'], font=('Segoe UI', size))

    def button(self, parent, text, command, selected=False):
        return tk.Button(parent, text=text, command=command, bg='#2a2a32' if selected else ROW, fg=TEXT, activebackground='#30333f', activeforeground='white', relief='flat', bd=0, padx=15, pady=6, cursor='hand2', font=('Segoe UI', 10))

    def build(self):
        if self.timer_callback is not None:
            self.root.after_cancel(self.timer_callback)
            self.timer_callback = None
        self.preview = None
        self.capture = None
        for widget in self.root.winfo_children():
            if widget is not self.overlay:
                widget.destroy()
        self.root.attributes('-topmost', self.values['topmost'])
        self.root.attributes('-alpha', self.values['opacity'] / 100)
        footer = tk.Frame(self.root, bg=BG)
        footer.pack(side='bottom', fill='x', padx=12, pady=(8, 10))
        tk.Frame(footer, height=1, bg='#25252b').pack(fill='x', pady=(0, 7))
        self.connection = self.label(footer, '', MUTED, 8)
        self.connection.pack(anchor='w')
        self.status = self.label(footer, self.detection_status, MUTED, 8)
        self.status.configure(anchor='w', justify='left', wraplength=790)
        self.status.pack(side='left', fill='x', expand=True, pady=(4, 0))
        self.label(footer, 'INSERT · MENU', MUTED, 8).pack(side='right')
        self.refresh_connection()
        main = tk.Frame(self.root, bg=BG)
        main.pack(fill='both', expand=True)
        header = tk.Frame(main, bg=BG)
        header.pack(fill='x', padx=12, pady=(12, 16))
        brand = self.label(header, 'Raze', TEXT, 21)
        brand.configure(font=('Consolas', 21, 'bold'))
        brand.pack(side='left')
        for text, action in [('Close', self.close), ('Hide', self.toggle), ('Desktop Roblox', self.open_desktop_roblox), ('Profiles', lambda: self.navigate('Settings', 'Profiles')), ('Session', lambda: self.navigate('Settings', 'Session'))]:
            button = self.button(header, text, action)
            button.configure(bg=BG, fg=MUTED, activebackground=ROW, padx=12, pady=3)
            button.pack(side='right', padx=2)
        drag_hint = self.label(header, 'Drag to move', MUTED, 8)
        drag_hint.pack(side='left', padx=16)
        for handle in (header, brand, drag_hint):
            handle.configure(cursor='fleur')
        self.drag_handles = {header, brand, drag_hint}
        self.store_client_selected = OffsetTable.packaged_installation(self.client.executable_path)
        if self.store_client_selected:
            notice = tk.Frame(main, bg=ROW)
            notice.pack(fill='x', padx=12, pady=(0, 12))
            self.button(notice, 'Open desktop client', self.open_desktop_roblox).pack(side='right', padx=8, pady=8)
            self.label(notice, 'Xbox / Store Roblox detected', TEXT, 11).pack(anchor='w', padx=12, pady=(8, 2))
            self.label(notice, 'Open desktop Roblox, then join your game there. This package supports the pinned desktop client.', MUTED, 9).pack(anchor='w', padx=12, pady=(0, 8))
        tabs = tk.Frame(main, bg=BG)
        tabs.pack(fill='x', padx=12)
        for tab in PAGES:
            slot = tk.Frame(tabs, bg=BG)
            slot.pack(side='left', fill='x', expand=True)
            button = self.button(slot, tab, lambda t=tab: self.navigate(t))
            button.configure(bg=BG, fg=TEXT if self.tab == tab else MUTED, activebackground=BG, pady=10)
            button.pack(fill='x')
            line = tk.Frame(slot, bg=TEXT if self.tab == tab else '#25252b', height=2 if self.tab == tab else 1)
            line.pack(fill='x', padx=16 if self.tab == tab else 0)
        groups = tk.Frame(main, bg=BG)
        groups.pack(fill='x', padx=12, pady=(7, 18))
        for group in PAGES[self.tab]:
            group_title = 'Trigger Bot' if self.tab == 'Combat' and group == 'Trigger' else group
            button = self.button(groups, group_title, lambda g=group: self.navigate(self.tab, g))
            selected = group == self.group
            button.configure(bg=TEXT if selected else BG, fg=BG if selected else MUTED, activebackground='#dadade', activeforeground=BG, padx=11, pady=4)
            button.pack(side='left', padx=(0, 4))
        viewport = tk.Frame(main, bg=BG)
        viewport.pack(fill='both', expand=True, padx=(12, 6))
        self.page_canvas = tk.Canvas(viewport, bg=BG, highlightthickness=0)
        scrollbar = DarkScrollbar(viewport, self.page_canvas.yview)
        scrollbar.pack(side='right', fill='y')
        self.page_canvas.pack(side='left', fill='both', expand=True)
        self.page_canvas.configure(yscrollcommand=scrollbar.set)
        content = tk.Frame(self.page_canvas, bg=BG)
        page = self.page_canvas.create_window(0, 0, anchor='nw', window=content)
        content.bind('<Configure>', lambda event: self.page_canvas.configure(scrollregion=self.page_canvas.bbox('all')))
        self.page_canvas.bind('<Configure>', lambda event: self.page_canvas.itemconfigure(page, width=event.width))
        if self.tab == 'Update Log':
            self.update_log_page(content)
        elif self.tab == 'Targeting':
            self.label(content, 'Tracks Humanoid rigs with Head and HumanoidRootPart.', MUTED).pack(anchor='w', pady=(0, 10))
            for name, spec in PAGES['Targeting']['Filters']:
                self.control(content, name, spec, f'Targeting/Filters/{name}')
        elif self.tab == 'Settings':
            self.settings_page(content)
        elif self.tab == 'Movement & Misc':
            if self.group == 'Session':
                self.session_page(content)
            elif self.group == 'Waypoints':
                waypoint_page(self, content, DATA)
            else:
                self.label(content, 'Movement overrides', size=18).pack(anchor='w', pady=(0, 12))
                for name, spec in PAGES[self.tab][self.group]:
                    self.control(content, name, spec, f'{self.tab}/{self.group}/{name}')
                self.button(content, 'Disable movement overrides', self.disable_movement).pack(anchor='w', pady=8)
                self.label(content, 'Jump height override uses height mode. Values are applied to the local Humanoid.', MUTED).pack(anchor='w', pady=12)
                movement_status = self.label(content, '', MUTED)
                movement_status.configure(wraplength=760, justify='left')
                movement_status.pack(anchor='w', pady=8)
                def update_movement_status():
                    if movement_status.winfo_exists():
                        movement_status.configure(text=self.engine.movement_message())
                        self.root.after(250, update_movement_status)
                update_movement_status()
        else:
            fields = PAGES[self.tab][self.group]
            columns = [tk.Frame(content, bg=BG), tk.Frame(content, bg=BG)]
            for index, column in enumerate(columns):
                column.grid(row=0, column=index, sticky='new', padx=(0, 8) if index == 0 else (8, 0))
                content.columnconfigure(index, weight=1, uniform='columns')
            if self.tab == 'Combat' and self.group == 'Aim':
                self.label(columns[0], 'Aim settings', MUTED).pack(anchor='w', pady=(0, 8))
                self.label(columns[1], 'FOV display', MUTED).pack(anchor='w', pady=(0, 8))
                fov_fields = {'Use FOV', 'FOV radius (px)', 'Show FOV'}
                for name, spec in fields:
                    column = columns[1] if name in fov_fields else columns[0]
                    self.control(column, name, spec, f'Combat/Aim/{name}')
                color_row = tk.Frame(columns[1], bg=BG)
                color_row.pack(fill='x', pady=8)
                self.button(color_row, 'FOV color', self.choose_fov_color).pack(side='left')
                self.label(color_row, self.values['aim_fov_color'], self.values['aim_fov_color']).pack(side='left', padx=12)
            else:
                split = (len(fields) + 1) // 2
                for index, (name, spec) in enumerate(fields):
                    self.control(columns[index // split], name, spec, f'{self.tab}/{self.group}/{name}')
            if self.tab == 'Visuals' and self.group in ('Scene', 'Reticle'):
                self.preview = tk.Canvas(content, height=120, bg='#272a30', highlightthickness=0)
                self.preview.grid(row=1, column=0, columnspan=2, sticky='ew', pady=(8, 0))
                self.preview.bind('<Configure>', self.draw_preview)
                presets = tk.Frame(content, bg=BG)
                presets.grid(row=2, column=0, columnspan=2, sticky='ew', pady=(4, 0))
                for name in RETICLE_PRESETS:
                    self.button(presets, name, lambda preset=name: self.apply_reticle_preset(preset)).pack(side='left', padx=(0, 4))
                self.button(presets, 'Reset reticle', lambda: self.apply_reticle_preset(None)).pack(side='right')
    def scroll_page(self, event):
        if isinstance(event.widget, (tk.Listbox, tk.Text)):
            return
        bounds = self.page_canvas.bbox('all')
        if bounds and bounds[3] > self.page_canvas.winfo_height():
            delta = self.page_wheel_remainder + event.delta
            steps = int(delta / 120)
            self.page_wheel_remainder = delta - steps * 120
            if steps:
                self.page_canvas.yview_scroll(-steps, 'units')

    def control(self, parent, name, spec, key):
        row = tk.Frame(parent, bg=ROW, highlightbackground=ROW, highlightthickness=0)
        row.pack(fill='x', pady=(0, 6))
        display_name = f'{self.group} activation key' if self.tab == 'Combat' and name == 'Activation key' else name
        if self.tab == 'Combat' and self.group == 'Trigger':
            display_name = display_name.replace('Trigger', 'Trigger Bot')
        self.label(row, display_name).pack(side='left', padx=12, pady=8)
        value = self.values[key]
        if isinstance(spec, bool):
            switch = tk.Canvas(row, width=38, height=22, bg=ROW, highlightthickness=0, cursor='hand2')
            switch.pack(side='right', padx=12)
            def draw_switch():
                switch.delete('all')
                enabled = self.values[key]
                color = TEXT if enabled else '#2b2b33'
                switch.create_line(11, 11, 27, 11, width=18, fill=color, capstyle='round')
                x = 27 if enabled else 11
                switch.create_oval(x-6, 5, x+6, 17, fill=BG if enabled else MUTED, outline='')
            def toggle_switch(event):
                self.change(key, not self.values[key])
                draw_switch()
            switch.configure(takefocus=True, highlightcolor=self.values['accent'], highlightbackground=ROW, highlightthickness=1)
            switch.bind('<Button-1>', toggle_switch)
            switch.bind('<space>', toggle_switch)
            switch.bind('<Return>', toggle_switch)
            for sibling in row.winfo_children():
                if isinstance(sibling, tk.Label):
                    sibling.configure(cursor='hand2')
                    sibling.bind('<Button-1>', toggle_switch)
            draw_switch()
        elif isinstance(spec, list):
            choices = tk.Frame(row, bg=ROW)
            choices.pack(side='right', padx=8)
            buttons = {}
            def choose(option):
                self.change(key, option)
                for name, button in buttons.items():
                    button.configure(bg='#2a2a32' if name == option else ROW, fg=TEXT if name == option else MUTED)
            for option in spec:
                button = self.button(choices, option, lambda option=option: choose(option), value == option)
                button.configure(padx=9, pady=4)
                button.pack(side='left', padx=1)
                buttons[option] = button
        elif isinstance(spec, tuple):
            slider = tk.Canvas(row, width=150, height=32, bg=ROW, highlightthickness=0, cursor='hand2', takefocus=True)
            slider.pack(side='right', padx=10)
            def draw_slider():
                slider.delete('all')
                fraction = (self.values[key]-spec[0])/(spec[1]-spec[0])
                x = 8 + fraction*134
                slider.create_text(142, 6, text=str(self.values[key]), fill=MUTED, anchor='e', font=('Segoe UI', 8))
                slider.create_line(8, 23, 142, 23, fill='#303440', width=3, capstyle='round')
                slider.create_line(8, 23, x, 23, fill=TEXT, width=3, capstyle='round')
                slider.create_oval(x-4, 19, x+4, 27, fill=TEXT, outline='')
            def adjust_slider(event):
                slider.focus_set()
                fraction = max(0, min(1, (event.x-8)/134))
                self.change(key, round(spec[0]+fraction*(spec[1]-spec[0])))
                draw_slider()
            def step_slider(amount):
                self.change(key, max(spec[0], min(spec[1], self.values[key]+amount)))
                draw_slider()
            slider.bind('<Button-1>', adjust_slider)
            slider.bind('<B1-Motion>', adjust_slider)
            slider.bind('<Left>', lambda event: step_slider(-1))
            slider.bind('<Right>', lambda event: step_slider(1))
            draw_slider()
        else:
            button = self.button(row, value, lambda: self.bind_key(key, button))
            button.pack(side='right', padx=8)

    @staticmethod
    def format_duration(seconds):
        minutes, remainder = divmod(int(seconds * 10), 600)
        return f'{minutes:02d}:{remainder // 10:02d}.{remainder % 10}'

    def elapsed(self):
        if self.timer_started is None:
            return self.timer_accumulated
        return self.timer_accumulated + time.monotonic() - self.timer_started

    def session_page(self, parent):
        display = self.label(parent, '', TEXT, 24)
        display.pack(anchor='w')
        def refresh():
            self.timer_callback = None
            display.configure(text=self.format_duration(self.elapsed()))
            if self.timer_started is not None:
                self.timer_callback = self.root.after(100, refresh)
        refresh()
        controls = tk.Frame(parent, bg=BG)
        controls.pack(fill='x', pady=6)
        running = self.timer_started is not None
        action = 'Pause' if running else ('Resume' if self.timer_accumulated else 'Start')
        self.button(controls, action, self.toggle_timer).pack(side='left')
        lap = self.button(controls, 'Mark lap', self.mark_lap)
        lap.pack(side='left', padx=4)
        if not running:
            lap.configure(state='disabled')
        self.button(controls, 'Copy results', self.copy_session).pack(side='left')
        self.button(controls, 'Reset timer', self.reset_timer).pack(side='right')
        history = tk.Listbox(parent, bg=ROW, fg=TEXT, selectbackground='#414454', bd=0, highlightthickness=0, height=5)
        history.pack(fill='both', expand=True, pady=6)
        for line in self.lap_lines():
            history.insert('end', line)
        history.yview_moveto(1)

    def lap_lines(self):
        previous = 0.0
        for number, total in enumerate(self.timer_laps, 1):
            yield f'Lap {number}    {self.format_duration(total - previous)} split    {self.format_duration(total)} total'
            previous = total

    def toggle_timer(self):
        if self.timer_started is None:
            self.timer_started = time.monotonic()
        else:
            self.timer_accumulated = self.elapsed()
            self.timer_started = None
        self.build()

    def mark_lap(self):
        if self.timer_started is not None:
            self.timer_laps.append(self.elapsed())
            self.build()

    def copy_session(self):
        lines = [f'Session time {self.format_duration(self.elapsed())}', *self.lap_lines()]
        self.root.clipboard_clear()
        self.root.clipboard_append(chr(10).join(lines))

    def reset_timer(self):
        self.timer_started = None
        self.timer_accumulated = 0.0
        self.timer_laps.clear()
        self.build()

    def update_log_page(self, parent):
        owner = may_edit_update_log()
        toolbar = tk.Frame(parent, bg=BG)
        toolbar.pack(fill='x', pady=(0, 10))
        self.label(toolbar, 'Update Log', TEXT, 16).pack(side='left')
        if owner:
            if self.editing_updates:
                self.button(toolbar, 'Save', self.save_update_log).pack(side='right', padx=4)
                self.button(toolbar, 'Discard', self.discard_update_log).pack(side='right')
            else:
                self.button(toolbar, 'Edit update log', self.edit_update_log).pack(side='right')
        panel = tk.Frame(parent, bg=ROW)
        panel.pack(fill='both', expand=True)
        self.update_text = tk.Text(panel, bg=ROW, fg=TEXT, insertbackground=TEXT, selectbackground='#393942', relief='flat', borderwidth=0, highlightthickness=0, padx=16, pady=14, wrap='word', height=18, font=('Segoe UI', 10), undo=True)
        scrollbar = DarkScrollbar(panel, self.update_text.yview)
        scrollbar.pack(side='right', fill='y')
        self.update_text.pack(side='left', fill='both', expand=True)
        self.update_text.configure(yscrollcommand=scrollbar.set)
        try:
            path = DATA / 'update-log.txt'
            if path.exists() and path.stat().st_size > 1024*1024:
                raise ValueError('The update log exceeds the 1 MB size limit.')
            content = path.read_text(encoding='utf-8') if path.exists() else ''
        except (OSError, ValueError) as error:
            content = f'Could not read update log. {error}'
        editing = owner and self.editing_updates
        value = self.update_draft if editing and self.update_draft is not None else content
        self.update_text.insert('1.0', value if editing or value else 'No updates published yet.')
        self.update_text.edit_modified(False)
        if editing:
            self.update_text.bind('<<Modified>>', self.capture_update_draft)
        else:
            self.update_text.configure(state='disabled')

    def capture_update_draft(self, event):
        if event.widget.edit_modified():
            self.update_draft = event.widget.get('1.0', 'end-1c')
            event.widget.edit_modified(False)

    def edit_update_log(self):
        if may_edit_update_log():
            self.editing_updates = True
            self.build()

    def discard_update_log(self):
        self.editing_updates = False
        self.update_draft = None
        self.build()

    def save_update_log(self):
        if not may_edit_update_log():
            messagebox.showerror('Update Log', 'Editing is restricted to the owner Windows account.', parent=self.root)
            return
        text = self.update_text.get('1.0', 'end-1c')
        try:
            if len(text.encode('utf-8')) > 1024*1024:
                raise ValueError('The update log exceeds the 1 MB size limit.')
            temporary = DATA / 'update-log.tmp'
            temporary.write_text(text, encoding='utf-8')
            temporary.replace(DATA / 'update-log.txt')
        except (OSError, ValueError) as error:
            messagebox.showerror('Could not save update log', str(error), parent=self.root)
            return
        self.editing_updates = False
        self.update_draft = None
        self.build()

    def settings_page(self, parent):
        if self.group == 'Interface':
            self.control(parent, 'Always on top', True, 'topmost')
            self.control(parent, 'Show status overlay', True, 'show_status_overlay')
            self.control(parent, 'Window opacity', (70, 100, 100), 'opacity')
            self.button(parent, 'Choose accent color', self.color).pack(anchor='w', pady=12)
        elif self.group == 'Session':
            self.session_page(parent)
        elif self.group == 'Reticle slots':
            for number in range(1, 4):
                path = DATA / 'Reticles' / f'slot-{number}.json'
                row = tk.Frame(parent, bg=ROW)
                row.pack(fill='x', pady=4)
                occupied = path.is_file()
                label = f'Slot {number}' if occupied else f'Slot {number} · Empty'
                self.label(row, label).pack(side='left', padx=12)
                recall = self.button(row, 'Recall', lambda path=path: self.recall_reticle(path))
                recall.pack(side='right', padx=4)
                if not occupied:
                    recall.configure(state='disabled')
                self.button(row, 'Replace' if occupied else 'Save current', lambda path=path: self.store_reticle(path)).pack(side='right')
        elif self.group == 'Profiles':
            self.label(parent, 'Export or import your complete menu configuration.', MUTED).pack(anchor='w', pady=12)
            self.button(parent, 'Save profile as…   Ctrl+S', self.export).pack(anchor='w', pady=6)
            self.button(parent, 'Open profile…   Ctrl+O', self.import_profile).pack(anchor='w', pady=6)
            self.button(parent, 'Reset settings', self.reset).pack(anchor='w', pady=6)
            self.button(parent, 'Open Raze folder', lambda: os.startfile(BASE)).pack(anchor='w', pady=6)
        else:
            self.label(parent, 'Bundled memory layout · ' + SUPPORTED_BUILD, MUTED).pack(anchor='w', pady=8)
            self.label(parent, self.offset_status(), MUTED).pack(anchor='w', pady=8)
            for text in ['Raze · Humanoid tracking and local movement overrides', 'Global Insert hotkey active' if self.insert_hotkey.registered else 'Insert polling fallback active', 'Aim and Trigger Bot run while Roblox has focus and the menu is hidden.', 'Visuals include live rig names, health, and distance.', 'Team check supports standard teams and Voxel Wars faction colors. Wall visibility remains unavailable.']:

                self.label(parent, text, MUTED).pack(anchor='w', pady=12)

    def disable_movement(self):
        self.values['Movement & Misc/Movement/Walkspeed override'] = False
        self.values['Movement & Misc/Movement/Jump height override'] = False
        self.engine.set_movement()
        self.save()
        self.build()

    def cycle_tab(self, direction):
        if not self.capture:
            tabs = list(PAGES)
            self.navigate(tabs[(tabs.index(self.tab) + direction) % len(tabs)])
        return 'break'

    def profile_shortcut(self, action):
        if not self.capture:
            action()
        return 'break'

    def navigate(self, tab, group=None):
        self.tab = tab
        self.group = group or next(iter(PAGES[tab]))
        self.build()

    def change(self, key, value):
        self.values[key] = value
        self.root.attributes('-topmost', self.values['topmost'])
        self.root.attributes('-alpha', self.values['opacity'] / 100)
        self.save()
        self.update_overlay()
        self.draw_preview()

    def save(self):
        try:
            temporary = SETTINGS.with_suffix('.tmp')
            temporary.write_text(json.dumps(self.values, indent=2), encoding='utf-8')
            temporary.replace(SETTINGS)
        except OSError as error:
            messagebox.showerror('Save failed', str(error), parent=self.root)

    def bind_key(self, key, button):
        self.capture = (key, button)
        button.configure(text='Press key…')
        self.root.focus_force()
        if self.hotkey:
            self.mouse_down = {code: bool(ctypes.windll.user32.GetAsyncKeyState(code) & 0x8000) for code in (2, 4, 5, 6)}

    def keypress(self, event):
        if self.capture:
            key, button = self.capture
            self.capture = None
            if event.keysym != 'Escape' and virtual_key(event.keysym) is not None:
                self.change(key, event.keysym)
                button.configure(text=event.keysym)
            else:
                button.configure(text=self.values[key])
        elif event.keysym == 'Insert' and not self.hotkey:
            self.toggle()

    def color(self):
        selected = colorchooser.askcolor(self.values['accent'], parent=self.root)[1]
        if selected:
            self.change('accent', selected)
            self.build()

    def profile_folder(self):
        folder = DATA / 'Profiles'
        try:
            folder.mkdir(exist_ok=True)
        except OSError as error:
            messagebox.showerror('Profiles unavailable', str(error), parent=self.root)
            return None
        return folder

    def export(self):
        folder = self.profile_folder()
        if folder is None:
            return
        path = filedialog.asksaveasfilename(parent=self.root, initialdir=folder, defaultextension='.json', filetypes=[('Raze profile', '*.json')])
        if path:
            try:
                Path(path).write_text(json.dumps(self.values, indent=2), encoding='utf-8')
                self.status.configure(text='Profile exported')
            except OSError as error:
                messagebox.showerror('Export failed', str(error), parent=self.root)

    def import_profile(self):
        folder = self.profile_folder()
        if folder is None:
            return
        path = filedialog.askopenfilename(parent=self.root, initialdir=folder, filetypes=[('Raze profile', '*.json')])
        if path:
            try:
                self.merge(json.loads(Path(path).read_text(encoding='utf-8-sig')))
                self.save()
                self.build()
                self.update_overlay()
            except (OSError, ValueError) as error:
                messagebox.showerror('Import failed', str(error), parent=self.root)

    def reset(self):
        if messagebox.askyesno('Reset settings', 'Restore all default settings?', parent=self.root):
            self.values = defaults()
            self.save()
            self.build()
            self.update_overlay()

    def store_reticle(self, path):
        appearance = {key: self.values[key] for key in self.reticle_defaults()}
        try:
            path.parent.mkdir(exist_ok=True)
            temporary = path.with_suffix('.tmp')
            temporary.write_text(json.dumps(appearance, indent=2), encoding='utf-8')
            temporary.replace(path)
        except OSError as error:
            messagebox.showerror('Could not save reticle', str(error), parent=self.root)
            return
        self.build()

    def recall_reticle(self, path):
        try:
            data = json.loads(path.read_text(encoding='utf-8'))
            appearance = self.reticle_defaults()
            if not isinstance(data, dict) or not appearance.keys() <= data.keys():
                raise ValueError('This slot is missing reticle settings.')
            for key in appearance:
                if type(data[key]) is not type(appearance[key]):
                    raise ValueError(f'Invalid setting for {key}.')
                appearance[key] = data[key]
        except (OSError, ValueError) as error:
            messagebox.showerror('Could not recall reticle', str(error), parent=self.root)
            return
        self.merge({**self.values, **appearance})
        self.save()
        self.navigate('Visuals', 'Reticle')
        self.update_overlay()

    def reticle_defaults(self):
        baseline = defaults()
        appearance = {key: value for key, value in baseline.items() if key.startswith('Visuals/Reticle/')}
        for key in ('Visuals/Scene/Crosshair size', 'Visuals/Scene/Crosshair gap'):
            appearance[key] = baseline[key]
        return appearance

    def apply_reticle_preset(self, name):
        appearance = self.reticle_defaults()
        if name is not None:
            for field, value in RETICLE_PRESETS[name].items():
                appearance['Visuals/' + field] = value
        self.values.update(appearance)
        self.save()
        self.build()
        self.update_overlay()

    def draw_preview(self, event=None):
        canvas = self.preview
        if canvas is None:
            return
        canvas.delete('all')
        width, height = canvas.winfo_width(), canvas.winfo_height()
        canvas.create_rectangle(width // 2, 0, width, height, fill='#dddfe4', outline='')
        for x in (width // 4, 3 * width // 4):
            self.draw_reticle(canvas, x, height // 2)

    def draw_reticle(self, canvas, x, y):
        scene = 'Visuals/Scene/'
        color = self.values['accent']
        size = self.values[scene + 'Crosshair size']
        gap = self.values[scene + 'Crosshair gap']
        style = 'Visuals/Reticle/'
        shape = self.values[style + 'Shape']
        ink = {'Accent': color, 'White': '#ffffff', 'Lime': '#adff36'}[self.values[style + 'Reticle color']]
        directions = [(1, 0), (-1, 0), (0, 1)]
        if shape == 'Cross':
            directions.append((0, -1))
        elif shape == 'X':
            diagonal = math.sqrt(0.5)
            directions = [(dx * diagonal, dy * diagonal) for dx in (-1, 1) for dy in (-1, 1)]
        thickness = self.values[style + 'Thickness']
        layers = [(ink, thickness)]
        if self.values[style + 'Dark outline']:
            layers.insert(0, ('#161618', thickness + 2))
        cap = 'round' if self.values[style + 'Rounded ends'] else 'butt'
        for stroke, weight in layers:
            for dx, dy in directions:
                canvas.create_line(x + dx * gap, y + dy * gap,
                                   x + dx * (gap + size), y + dy * (gap + size),
                                   fill=stroke, width=weight, capstyle=cap)
        if self.values[style + 'Center dot']:
            radius = self.values[style + 'Dot radius']
            border = '#161618' if self.values[style + 'Dark outline'] else ''
            canvas.create_oval(x-radius, y-radius, x+radius, y+radius, fill=ink, outline=border)

    def update_overlay(self):
        if self.overlay is not None:
            self.overlay.destroy()
            self.overlay = None
        scene = 'Visuals/Scene/'
        crosshair = self.values[scene + 'Crosshair']
        circle = self.values['Combat/Aim/Show FOV']
        detection_overlay = self.values['Visuals/Players/Enabled']
        tracking = self.values['Combat/Aim/Aim enabled'] or self.values['Combat/Trigger/Trigger enabled']
        if not (crosshair or circle or detection_overlay or (tracking and self.values['show_status_overlay'])):
            self.visual_positions.clear()
            return
        self.overlay = tk.Toplevel(self.root)
        self.overlay.overrideredirect(True)
        self.overlay.attributes('-topmost', True)
        transparent = '#010203'
        self.overlay.configure(bg=transparent)
        if os.name == 'nt':
            self.overlay.attributes('-transparentcolor', transparent)
        width = self.root.winfo_screenwidth()
        height = self.root.winfo_screenheight()
        self.overlay.geometry(f'{width}x{height}+0+0')
        canvas = tk.Canvas(self.overlay, bg=transparent, highlightthickness=0)
        canvas.pack(fill='both', expand=True)
        x, y = width // 2, height // 2
        color = self.values['accent']
        if circle:
            radius = self.values['Combat/Aim/FOV radius (px)']
            canvas.create_oval(x-radius, y-radius, x+radius, y+radius, outline=self.values['aim_fov_color'], width=1)
        if crosshair:
            self.draw_reticle(canvas, x, y)
        canvas.addtag_all('centered')  # Only the reticle and FOV circle exist at setup.
        # Keep Tk's two display fonts alive across actor-layer clears. Use the
        # hidden text items to measure each distinct caption once per canvas.
        from functools import lru_cache
        probes = {size: canvas.create_text(0, 0, font=('Segoe UI', size), state='hidden')
                  for size in (8, 9)}

        @lru_cache(maxsize=512)
        def label_bounds(text, size):
            probe = probes[size]
            canvas.itemconfigure(probe, text=text, state='normal')
            bounds = canvas.bbox(probe)
            canvas.itemconfigure(probe, state='hidden')
            return bounds

        self.label_bounds = label_bounds
        self.overlay_canvas = canvas
        self.overlay_size = (width, height)
        self.overlay.update_idletasks()
        if os.name == 'nt':
            user = ctypes.windll.user32
            user.GetParent.argtypes = [wintypes.HWND]
            user.GetParent.restype = wintypes.HWND
            handle = user.GetParent(self.overlay.winfo_id())
            get_style = user.GetWindowLongPtrW
            set_style = user.SetWindowLongPtrW
            get_style.argtypes = [wintypes.HWND, ctypes.c_int]
            get_style.restype = ctypes.c_ssize_t
            set_style.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
            set_style.restype = ctypes.c_ssize_t
            style = get_style(handle, -20)
            set_style(handle, -20, style | 0x20 | 0x80000 | 0x8000000 | 0x80)
        self.sync_overlay()

    def open_desktop_roblox(self):
        versions = Path(os.environ.get('LOCALAPPDATA', '')) / 'Roblox' / 'Versions'
        executable = versions / SUPPORTED_BUILD / 'RobloxPlayerBeta.exe'
        if not executable.is_file():
            messagebox.showinfo('Required Roblox build unavailable', f'This Raze build requires desktop Roblox {SUPPORTED_BUILD}. The matching installation was not found.', parent=self.root)
            return
        try:
            subprocess.Popen([str(executable)], cwd=str(executable.parent))
            self.status.configure(text='Desktop Roblox opened. Join your game in that client.')
        except OSError as error:
            logging.exception('Desktop Roblox launch failed')
            messagebox.showerror('Could not open desktop Roblox', str(error), parent=self.root)

    def offset_status(self):
        if self.offset_error:
            return 'Offset data unavailable · ' + self.offset_error
        count = self.offset_table.count
        if self.client.executable_path:
            try:
                self.offset_table.build_for(self.client.executable_path)
            except ValueError as error:
                return str(error)
        if not self.client.executable_path:
            return f'{count} pinned offsets · Waiting for a running client to check its build'
        if self.offset_table.matches(self.client.executable_path):
            return f'{count} pinned offsets · Client matches · Runtime transform checks enabled'
        try:
            self.offset_table.load_cached(self.client.executable_path)
            return f'{self.offset_table.count} cached offsets match the client · Memory layout is checked separately'
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return 'Exact-build offset download is automatic when the reader connects'

    def refresh_connection(self):
        bounds = self.client.bounds()
        state = f'Roblox window detected · PID {self.client.pid}' if bounds else 'Waiting for a Roblox client window'
        self.connection.configure(text=state + ' · Humanoid tracking')

    def sync_overlay(self):
        if self.overlay is None:
            return
        bounds = self.client.bounds()
        if not bounds or not self.client.foreground():
            self.overlay.withdraw()
            return
        x, y, width, height = bounds
        previous_width, previous_height = self.overlay_size
        self.overlay_canvas.move('centered', (width-previous_width)/2, (height-previous_height)/2)
        self.overlay_size = (width, height)
        self.overlay.geometry(f'{width}x{height}')
        if self.overlay.state() == 'withdrawn':
            self.overlay.deiconify()
        user = ctypes.windll.user32
        position = user.SetWindowPos
        position.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT]
        position.restype = wintypes.BOOL
        handle = user.GetParent(self.overlay.winfo_id())
        position(handle, wintypes.HWND(-1), x, y, width, height, 0x0010)


    def read_key_state(self, name):
        code = virtual_key(name)
        if not code:
            return 0
        if code not in self.key_states:
            self.key_states[code] = ctypes.windll.user32.GetAsyncKeyState(code)
        return self.key_states[code]

    def key_down(self, name):
        return bool(self.read_key_state(name) & 0x8000)

    def process_vision(self):
        self.key_states = {}
        bounds = self.client.bounds()
        speed = self.values['Movement & Misc/Movement/Walkspeed'] if self.values['Movement & Misc/Movement/Walkspeed override'] else None
        jump = self.values['Movement & Misc/Movement/Jump height (studs)'] if self.values['Movement & Misc/Movement/Jump height override'] else None
        self.engine.set_movement(speed if bounds else None, jump if bounds else None)
        features = self.values['Combat/Aim/Aim enabled'] or self.values['Combat/Trigger/Trigger enabled'] or self.values['Visuals/Players/Enabled'] or speed is not None or jump is not None or (self.tab == 'Movement & Misc' and self.root.state() != 'withdrawn')
        self.engine.configure(bool(bounds and features))
        active = bool(bounds and self.client.foreground() and self.root.state() == 'withdrawn')
        snapshot = self.engine.latest()
        if not active:
            self.engine.set_camera_lock()
            self.reset_aim_motion()
            self.release_trigger()
            self.aim_toggled = False
            self.locked_target = None
            self.previous_activation = False
            self.trigger_since = None
            self.trigger_identity = None
            if self.overlay is not None:
                self.overlay_canvas.delete('actors')
            message = 'Hide the menu with Insert to run' if self.root.state() != 'withdrawn' else 'Waiting for Roblox focus'
            self.status.configure(text=message + ' · Last result: ' + self.detection_status)
            self.draw_runtime_status(message)
            return
        error = snapshot.error
        if not error and time.perf_counter()-snapshot.timestamp > .2:
            error = 'Waiting for a fresh scene snapshot'
        if error:
            self.engine.set_camera_lock()
            self.reset_aim_motion()
            self.release_trigger()
            self.trigger_since = None
            self.trigger_identity = None
            self.detection_status = error
            self.status.configure(text=error)
            if time.perf_counter()-self.last_tracking_time > .3:
                self.locked_target = None
                if self.overlay is not None:
                    self.overlay_canvas.delete('actors')
            self.draw_runtime_status(error)
            return
        self.last_tracking_time = snapshot.timestamp
        state = self.read_key_state(self.values['Combat/Aim/Activation key'])
        activation = bool(state & 0x8000)
        if (state & 1) or (activation and not self.previous_activation):
            self.aim_toggled = not self.aim_toggled
        self.previous_activation = activation
        if snapshot.timestamp == self.last_result:
            return
        self.last_result = snapshot.timestamp
        width, height = bounds[2:]
        actors = self.project_actors(snapshot, width, height)
        aim_radius = self.values['Combat/Aim/FOV radius (px)'] if self.values['Combat/Aim/Use FOV'] else math.inf
        aim_active = activation if self.values['Combat/Aim/Mode'] == 'Hold' else self.aim_toggled
        target = None
        locking = aim_active and self.values['Combat/Aim/Aim enabled'] and (self.values['Combat/Aim/Aim method']=='CamLock' or self.values['Combat/Aim/Lock target'])
        combat_actors = self.combat_filter(actors, snapshot.local_team, 'Aim', snapshot.strict_team_check)
        trigger_actors = self.combat_filter(actors, snapshot.local_team, 'Trigger', snapshot.strict_team_check)
        if self.values['Combat/Aim/Team check']:
            if self.locked_target and any(item['actor'].name == self.locked_target[1] and not team_allowed(item['actor'].team, snapshot.local_team, snapshot.strict_team_check) for item in actors):
                self.locked_target = None
        if self.values['Combat/Aim/Dead check'] and self.locked_target is not None:
            locked_dead = any((item['actor'].identity, item['actor'].name) == self.locked_target and item['actor'].health <= 0 for item in actors)
            if locked_dead:
                self.locked_target = None
                self.lock_last_seen = 0.0
        now = time.perf_counter()
        waiting_for_respawn = False
        if locking and self.locked_target is not None:
            target = next((item for item in combat_actors if (item['actor'].identity, item['actor'].name) == self.locked_target), None)
            if target is None:
                same_name = [item for item in combat_actors if item['actor'].name == self.locked_target[1]]
                if len(same_name) == 1:
                    target = same_name[0]
            if target is None and self.values['Combat/Aim/Aim method']=='CamLock':
                actor=next((actor for actor in snapshot.actors if (actor.identity,actor.name)==self.locked_target and actor.health>0),None)
                if actor is not None:
                    item={'actor':actor,'onscreen':False}
                    eligible=self.combat_filter([item],snapshot.local_team,'Aim',snapshot.strict_team_check)
                    origin=snapshot.local_position or snapshot.camera[9:]
                    in_range=math.dist(origin,actor.root)<=self.values['Targeting/Filters/Maximum distance (studs)']
                    allowed_npc=not actor.npc or self.values['Targeting/Filters/Include NPCs']
                    if eligible and in_range and allowed_npc:
                        target=item
            if target is None:
                grace = self.values['Combat/Aim/Respawn grace (s)']
                waiting_for_respawn = now-self.lock_last_seen < grace
        if target is None and not waiting_for_respawn:
            candidates = [item for item in combat_actors if item['onscreen'] and item['point'] is not None and item['screen_distance'] <= aim_radius]
            sort_key = 'distance' if self.values['Combat/Aim/Sort targets'] == 'Distance' else 'screen_distance'
            target = min(candidates, key=lambda item: item[sort_key], default=None)
        if locking and target:
            self.locked_target = (target['actor'].identity, target['actor'].name)
            self.lock_last_seen = now
        elif not waiting_for_respawn:
            self.locked_target = None
        self.detection_status = f'{sum(item["onscreen"] for item in actors)} on-screen rigs · {len(snapshot.actors)} tracked · Aim ' + ('active' if aim_active and self.values['Combat/Aim/Aim enabled'] else 'idle')
        if waiting_for_respawn:
            self.detection_status += ' · Waiting for locked target to respawn'
        if snapshot.strict_team_check and snapshot.local_team is None:
            self.detection_status += ' · Waiting for team assignment'
        self.status.configure(text=self.detection_status)
        self.draw_runtime_status(self.detection_status)
        self.draw_actors(actors, target, width, height, snapshot.local_team, snapshot)
        self.input_error = False
        if target and aim_active and self.values['Combat/Aim/Aim enabled']:
            if self.values['Combat/Aim/Aim method']=='CamLock':
                self.reset_aim_motion()
                self.engine.set_camera_lock(target['actor'],self.values['Combat/Aim/Target bone'],self.values['Combat/Aim/Team check'])
                message=self.engine.camera_lock_error()
                if message:
                    self.status.configure(text=message)
                    self.draw_runtime_status(message)
            else:
                self.engine.set_camera_lock()
                self.correct_aim(target, width, height)
        else:
            self.engine.set_camera_lock()
            self.reset_aim_motion()
        trigger = self.values['Combat/Trigger/Trigger enabled'] and self.key_down(self.values['Combat/Trigger/Activation key'])
        radius = self.values['Combat/Trigger/Hit radius (px)']
        hits = [actor for actor in trigger_actors if actor['onscreen'] and actor['box'][0]-radius<=width/2<=actor['box'][2]+radius and actor['box'][1]-radius<=height/2<=actor['box'][3]+radius]
        hit = min(hits,key=lambda actor: actor['distance']) if hits and trigger else None
        now = time.perf_counter()
        identity = hit['actor'].identity if hit else None
        if identity != self.trigger_identity:
            self.trigger_identity = identity
            self.trigger_since = now if hit else None
        if hit and self.trigger_since is not None:
            delay = self.values['Combat/Trigger/Delay (ms)']/1000
            cooldown = self.values['Combat/Trigger/Cooldown (ms)']/1000
            if not self.trigger_pressed and now-self.trigger_since>=delay and now-self.last_shot>=cooldown:
                down_sent = send_mouse(flags=2)
                self.input_error = self.input_error or not down_sent
                if down_sent:
                    self.trigger_pressed = True
                    self.trigger_release_at = now + .06
                else:
                    send_mouse(flags=4)
                self.last_shot = now
        if self.input_error:
            self.status.configure(text='Windows mouse input was rejected')
            self.draw_runtime_status('Windows mouse input was rejected')

    def choose_fov_color(self):
        color = colorchooser.askcolor(self.values['aim_fov_color'], parent=self.root)[1]
        if color:
            self.change('aim_fov_color', color)
            self.build()

    def combat_filter(self, actors, local_team, group, strict_team_check=False):
        prefix = f'Combat/{group}/'
        if self.values[prefix + 'Dead check']:
            actors = [item for item in actors if item['actor'].health > 0]
        if self.values[prefix + 'Team check']:
            actors = [item for item in actors if team_allowed(item['actor'].team, local_team, strict_team_check)]
        return actors

    def reset_aim_motion(self):
        self.aim_motion_target = None
        self.aim_motion_time = None
        self.aim_remainder = (0.0, 0.0)

    def correct_aim(self, target, width, height):
        if target['point'] is None:
            self.reset_aim_motion()
            return
        identity = (target['actor'].identity, target['actor'].name, self.values['Combat/Aim/Target bone'])
        if identity != self.aim_motion_target:
            self.reset_aim_motion()
            self.aim_motion_target = identity
        now = time.perf_counter()
        elapsed = 1 / 60 if self.aim_motion_time is None else now - self.aim_motion_time
        elapsed = max(1 / 240, min(1 / 15, elapsed))
        self.aim_motion_time = now
        dx, dy = target['point'][0] - width / 2, target['point'][1] - height / 2
        if math.hypot(dx, dy) <= self.values['Combat/Aim/Deadzone (px)']:
            self.aim_remainder = (0.0, 0.0)
            return
        response = 1.0
        if self.values['Combat/Aim/Response'] == 'Smooth':
            seconds = self.values['Combat/Aim/Smoothing'] / 75
            response = -math.expm1(-elapsed / seconds)
        gain = self.values['Combat/Aim/Correction gain (%)'] / 100
        correction_x, correction_y = dx * response * gain, dy * response * gain
        maximum = self.values['Combat/Aim/Maximum step'] * elapsed * 60
        length = math.hypot(correction_x, correction_y)
        if length > maximum:
            correction_x *= maximum / length
            correction_y *= maximum / length
        correction_x += self.aim_remainder[0]
        correction_y += self.aim_remainder[1]
        move_x, move_y = math.trunc(correction_x), math.trunc(correction_y)
        self.aim_remainder = (correction_x - move_x, correction_y - move_y)
        if move_x or move_y:
            self.input_error = not send_mouse(move_x, move_y)
            if self.input_error:
                self.reset_aim_motion()

    def release_trigger(self):
        if self.trigger_pressed:
            if not send_mouse(flags=4):
                self.input_error = True
            self.trigger_pressed = False
            self.trigger_release_at = 0

    def project_actors(self, snapshot, width, height):
        projected = []
        origin = snapshot.local_position or snapshot.camera[9:]
        for actor in snapshot.actors:
            if actor.npc and not self.values['Targeting/Filters/Include NPCs']:
                continue
            distance = math.dist(origin, actor.root)
            if distance>self.values['Targeting/Filters/Maximum distance (studs)']:
                continue
            minimum = actor.bounds_min
            maximum = actor.bounds_max
            if minimum is None or maximum is None:
                minimum = (min(actor.head[0], actor.root[0])-1.5, actor.root[1]-3, min(actor.head[2], actor.root[2])-.7)
                maximum = (max(actor.head[0], actor.root[0])+1.5, max(actor.head[1]+.8, actor.root[1]+1), max(actor.head[2], actor.root[2])+.7)
            box = project_box(minimum, maximum, snapshot.camera, snapshot.fov, width, height)
            point = project(aim_point(actor, self.values['Combat/Aim/Target bone']), snapshot.camera, snapshot.fov, width, height)
            if box is None and point is None:
                continue
            onscreen = box is not None
            screen_distance = math.hypot(point[0]-width/2, point[1]-height/2) if point is not None else math.inf
            projected.append({'onscreen':onscreen,'actor':actor,'point':point,'box':box or (0,0,0,0),'distance':distance,'screen_distance':screen_distance})
        return projected

    def draw_runtime_status(self, message):
        if self.overlay is None:
            return
        canvas = self.overlay_canvas
        canvas.delete('runtime')
        if not self.values['show_status_overlay']:
            return
        panel_width = max(100, min(698, canvas.winfo_width() - 24))
        background = canvas.create_rectangle(12,12,12 + panel_width,66,fill='#101218',outline='#303440',tags='runtime')
        mode = self.values['Combat/Aim/Mode']
        key = self.values['Combat/Aim/Activation key']
        line = f'Raze · Live humanoid data · Aim {mode} / {key} · Insert opens menu'
        title = canvas.create_text(22,18,text=line,fill=TEXT,anchor='nw',width=panel_width - 20,font=('Segoe UI',9),tags='runtime')
        title_bounds = canvas.bbox(title)
        status = canvas.create_text(22,title_bounds[3] + 8,text=message,fill='#d7ac72',anchor='nw',width=panel_width - 20,font=('Segoe UI',9),tags='runtime')
        canvas.coords(background,12,12,12 + panel_width,canvas.bbox(status)[3] + 10)

    def smooth_visual_actors(self, actors, snapshot, width, height):
        milliseconds = self.values['Visuals/Players/ESP smoothing (ms)']
        if snapshot is None or milliseconds == 0:
            self.visual_positions.clear()
            return actors
        updated = {}
        visual_actors = []
        for item in actors:
            actor = item['actor']
            identity = (actor.identity, actor.name)
            previous = self.visual_positions.get(identity)
            head, root = actor.head, actor.root
            chest, minimum, maximum = actor.chest, actor.bounds_min, actor.bounds_max
            if previous is not None:
                elapsed = snapshot.timestamp - previous[0]
                if 0 < elapsed <= .2 and math.dist(actor.root, previous[3]) < 20:
                    weight = -math.expm1(-elapsed / (milliseconds / 1000))
                    head = interpolate_vector(previous[1], actor.head, weight)
                    root = interpolate_vector(previous[2], actor.root, weight)
                    if chest is not None and previous[4] is not None:
                        chest = interpolate_vector(previous[4], chest, weight)
                    if minimum is not None and previous[5] is not None:
                        minimum = interpolate_vector(previous[5], minimum, weight)
                    if maximum is not None and previous[6] is not None:
                        maximum = interpolate_vector(previous[6], maximum, weight)
            updated[identity] = (snapshot.timestamp, head, root, actor.root, chest, minimum, maximum)
            visual_actors.append(replace(actor, head=head, root=root, chest=chest, bounds_min=minimum, bounds_max=maximum))
        self.visual_positions = updated
        visual_snapshot = replace(snapshot, actors=tuple(visual_actors))
        return self.project_actors(visual_snapshot, width, height)

    def draw_actor_label(self, x, y, text, size, width, height, occupied, direction):
        canvas = self.overlay_canvas
        style = dict(text=text, font=('Segoe UI', size), tags='actors')
        x, y = round(x), round(y)
        l, t, r, b = self.label_bounds(text, size)
        left, top, right, bottom = x + l, y + t, x + r, y + b
        # Include the one-pixel shadow in both collision and viewport checks.
        initial_left, initial_top = left, top
        w, h = right - left + 1, bottom - top + 1
        if w <= width - 4 and h <= height - 4:
            left = max(2, min(left, width - 2 - w))
            top = max(2, min(top, height - 2 - h))
            for lane in (0, direction, -direction, 2 * direction, -2 * direction):
                row = top + lane * (h + 2)
                if row < 2 or row + h > height - 2:
                    continue
                if any(left < r and left + w > l and row < b and row + h > t
                       for l, t, r, b in occupied):
                    continue
                occupied.append((left, row, left + w, row + h))
                x += left - initial_left
                y += row - initial_top
                canvas.create_text(x + 1, y + 1, fill='#050609', **style)
                canvas.create_text(x, y, fill=TEXT, **style)
                return

    def draw_actors(self, actors, target, width, height, local_team=None, snapshot=None):
        if self.overlay is None:
            return
        canvas = self.overlay_canvas
        canvas.delete('actors')
        if not self.values['Visuals/Players/Enabled']:
            self.visual_positions.clear()
            return
        color = self.values['accent']
        options = self.values
        if options['Visuals/Players/Team check']:
            strict_team_check = snapshot.strict_team_check if snapshot is not None else False
            actors = [item for item in actors if team_allowed(item['actor'].team, local_team, strict_team_check)]
        if options['Visuals/Players/Dead check']:
            actors = [item for item in actors if item['actor'].health > 0]
        actors = self.smooth_visual_actors(actors, snapshot, width, height)
        if target is not None:
            identity = (target['actor'].identity, target['actor'].name)
            target = next((item for item in actors if (item['actor'].identity, item['actor'].name) == identity), None)
        names, distances = [], []
        for item in sorted(actors, key=lambda item: item['distance'], reverse=True):
            if not item['onscreen']:
                continue
            actor = item['actor']
            left,top,right,bottom = item['box']
            if options['Visuals/Players/Boxes']:
                canvas.create_rectangle(left,top,right,bottom,outline='#050609',width=3,tags='actors')
                canvas.create_rectangle(left,top,right,bottom,outline=color,width=1,tags='actors')
            if options['Visuals/Players/Names']:
                names.append(((left + right) / 2, top - 12, actor.name))
            if options['Visuals/Players/Distance labels']:
                distances.append(((left + right) / 2, bottom + 12, f"{item['distance']:.0f} studs"))
            if options['Visuals/Players/Health bars']:
                fraction=max(0,min(1,actor.health/actor.maximum_health))
                canvas.create_line(left-5,top,left-5,bottom,fill='#3a3c45',width=3,tags='actors')
                canvas.create_line(left-5,bottom,left-5,bottom-(bottom-top)*fraction,fill='#66df9a',width=3,tags='actors')
        occupied = []
        for labels, size, direction in ((names, 9, -1), (distances, 8, 1)):
            for x, y, text in reversed(labels):
                self.draw_actor_label(x, y, text, size, width, height, occupied, direction)
        if target and target['onscreen'] and target['point'] is not None:
            x,y=target['point']
            if options['Visuals/Players/Target marker']:
                canvas.create_oval(x-4,y-4,x+4,y+4,outline=color,tags='actors')
            if options['Visuals/Players/Target line']:
                canvas.create_line(width/2,height/2,x,y,fill=color,tags='actors')

    def begin_drag(self, event):
        self.drag_offset = None
        if event.widget in self.drag_handles or isinstance(event.widget, (tk.Frame, tk.Tk)):
            self.drag_offset = (event.x_root-self.root.winfo_x(), event.y_root-self.root.winfo_y())

    def drag_move(self, event):
        if self.drag_offset is None:
            return
        offset_x, offset_y = self.drag_offset
        x, y = max(0, event.x_root-offset_x), max(0, event.y_root-offset_y)
        self.root.geometry(f'+{x}+{y}')

    def end_drag(self, event):
        self.drag_offset = None

    def toggle(self):
        if self.root.state() == 'withdrawn':
            self.root.deiconify()
            self.root.lift()
        else:
            self.root.withdraw()

    def poll(self):
        if self.trigger_pressed and time.perf_counter()>=self.trigger_release_at:
            self.release_trigger()
        self.client_tick += 1
        if self.client_tick >= 60:
            self.client_tick = 0
            self.client.discover()
            if self.store_client_selected != OffsetTable.packaged_installation(self.client.executable_path):
                self.build()
            self.refresh_connection()
        if self.client_tick % 6 == 0:
            self.sync_overlay()
        if self.hotkey:
            if self.insert_hotkey.registered:
                if self.insert_hotkey.consume():
                    self.toggle()
            else:
                state = ctypes.windll.user32.GetAsyncKeyState(0x2D)
                down = bool(state & 0x8000)
                if (down and not self.insert_down) or (state & 1):
                    self.toggle()
                self.insert_down = down
            if self.capture:
                for code, name in [(2, 'Mouse 2'), (4, 'Mouse 3'), (5, 'Mouse 4'), (6, 'Mouse 5')]:
                    pressed = bool(ctypes.windll.user32.GetAsyncKeyState(code) & 0x8000)
                    if pressed and not self.mouse_down.get(code, False):
                        key, button = self.capture
                        self.capture = None
                        self.change(key, name)
                        button.configure(text=name)
                        break
                    self.mouse_down[code] = pressed
        self.process_vision()
        self.root.after(16, self.poll)

    def close(self):
        self.release_trigger()
        self.insert_hotkey.close()
        self.engine.close()
        self.save()
        self.root.destroy()

if __name__ == '__main__':
    if sys.argv[1:] == ['--verify-package']:
        table = OffsetTable()
        layout = json.loads((RESOURCE_DIR / 'memory-layout.json').read_text(encoding='utf-8'))
        owner = json.loads((RESOURCE_DIR / 'owner.json').read_text(encoding='utf-8-sig'))
        if layout['version'] != table.manifest['version'] or table.count < 1:
            raise ValueError('Bundled resources do not match')
        if not owner.get('sid_sha256', owner.get('sid')):
            raise ValueError('Update-log ownership configuration is missing')
        if APPLICATION_DIR != Path(sys.argv[0]).resolve().parent:
            raise ValueError('Application data would be stored in the wrong directory')
        raise SystemExit(0)
    DATA.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(filename=DATA / 'runtime.log', encoding='utf-8', level=logging.ERROR, format='%(asctime)s %(levelname)s %(message)s')
    instance = InstanceLock()
    if instance.acquired:
        try:
            Raze().root.mainloop()
        except Exception:
            logging.exception('Raze startup or main loop failed')
            raise
        finally:
            instance.close()
