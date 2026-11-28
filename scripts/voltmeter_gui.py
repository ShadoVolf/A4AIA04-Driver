#!/usr/bin/env python3
"""Многооконный GUI-вольтметр на Dear PyGui.

Окна:

* Подключение - порт, скорости, адреса, connect/disconnect, статус и ошибки;
* Вольтметр - выбор режима, крупное текущее показание, параметры усреднения;
* График - живой график U(t);
* Статистика - min/max/среднее/число замеров;
* Реле - сетка из 16 кнопок для ручного управления реле.

Все окна плавающие (многооконный режим), их можно двигать и раскладывать.
Запуск: python scripts/voltmeter_gui.py -p /dev/ttyUSB0
"""

from __future__ import annotations

import argparse
import collections
import os
import statistics
import sys
import threading
import time

import dearpygui.dearpygui as dpg

from a4aia04 import A4AIA04, ModbusRtuClient, Relay16
from a4aia04.modes import MODES

# --------------------------------------------------------------------- #
# Шрифты (Dear PyGui по умолчанию не содержит кириллицы)
# --------------------------------------------------------------------- #

FONT_CANDIDATES = [
    "C:/Windows/Fonts/segoeui.ttf",
    "C:/Windows/Fonts/arial.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    "/System/Library/Fonts/Supplemental/Arial.ttf",
]

BIG_FONT: int | None = None


def load_fonts(extra: str | None = None) -> bool:
    """Пытаемся загрузить системный шрифт с поддержкой кириллицы."""
    candidates = ([extra] if extra else []) + FONT_CANDIDATES
    path = next((p for p in candidates if p and os.path.isfile(p)), None)
    if path is None:
        return False
    global BIG_FONT
    try:
        with dpg.font_registry():
            small = dpg.add_font(path, 15)
            dpg.add_font_range_hint(small, dpg.mvFontRangeHint_Cyrillic)
            dpg.bind_font(small)
            BIG_FONT = dpg.add_font(path, 42)
            dpg.add_font_range_hint(BIG_FONT, dpg.mvFontRangeHint_Cyrillic)
        return True
    except Exception:
        BIG_FONT = None
        return False


# --------------------------------------------------------------------- #
# Надписи: русский, если найден шрифт с кириллицей, иначе английский
# --------------------------------------------------------------------- #

LABELS = {
    "ru": {
        "connect_title": "Подключение", "disconnect_title": "Подключение",
        "port": "COM-порт", "baud": "Скорость", "adc_addr": "Адрес АЦП",
        "relay_addr": "Адрес реле", "connect": "Подключить", "disconnect": "Отключить",
        "connected": "Подключено", "disconnected": "Отключено",
        "meter_title": "Вольтметр", "mode": "Режим измерения",
        "raw": "raw", "samples": "Замеров", "interval_s": "Период, с",
        "use_relay": "Переключать реле", "start": "Старт", "stop": "Стоп",
        "plot_title": "График U(t)", "stats_title": "Статистика",
        "avg": "Среднее", "min": "Минимум", "max": "Максимум", "count": "Замеров",
        "reset": "Сбросить статистику", "relay_title": "Реле (16 каналов)",
        "all_on": "Все ВКЛ", "all_off": "Все ВЫКЛ",
        "relay_hint": "Клик по кнопке переключает реле. Зелёный = замкнуто.",
        "need_connect": "Сначала подключитесь",
    },
    "en": {
        "connect_title": "Connection", "disconnect_title": "Connection",
        "port": "COM port", "baud": "Baudrate", "adc_addr": "ADC address",
        "relay_addr": "Relay address", "connect": "Connect", "disconnect": "Disconnect",
        "connected": "Connected", "disconnected": "Disconnected",
        "meter_title": "Voltmeter", "mode": "Mode",
        "raw": "raw", "samples": "Samples", "interval_s": "Interval, s",
        "use_relay": "Switch relays", "start": "Start", "stop": "Stop",
        "plot_title": "U(t) plot", "stats_title": "Statistics",
        "avg": "Average", "min": "Minimum", "max": "Maximum", "count": "Samples",
        "reset": "Reset statistics", "relay_title": "Relays (16 ch)",
        "all_on": "All ON", "all_off": "All OFF",
        "relay_hint": "Click a button to toggle the relay. Green = closed.",
        "need_connect": "Connect first",
    },
}

T: dict[str, str] = LABELS["en"]

# --------------------------------------------------------------------- #
# Общее состояние
# --------------------------------------------------------------------- #


class AppState:
    """Состояние, общее для GUI-потока и потока измерений."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.stop_event = threading.Event()
        self.connected = False
        self.measuring = False
        self.use_relay = True
        self.mode = next(iter(MODES))
        self.samples = 5
        self.interval = 1.0
        self.last_value: float | None = None
        self.last_raw: int | None = None
        self.history: collections.deque = collections.deque(maxlen=600)
        self.stat_min: float | None = None
        self.stat_max: float | None = None
        self.stat_sum: float = 0.0
        self.stat_count: int = 0
        self.error = ""
        self.relay_states: list[bool] = [False] * 16
        self.client: ModbusRtuClient | None = None
        self.adc: A4AIA04 | None = None
        self.relay: Relay16 | None = None


# --------------------------------------------------------------------- #
# Поток измерений
# --------------------------------------------------------------------- #


def worker(app: AppState) -> None:
    """Цикл опроса АЦП в отдельном потоке."""
    while not app.stop_event.is_set():
        if not app.measuring or app.adc is None:
            time.sleep(0.05)
            continue
        sleep_t = 0.5
        try:
            mode = MODES[app.mode]
            values: list[float] = []
            raw: int | None = None
            for _ in range(max(1, app.samples)):
                reading = app.adc.read_channel(mode.adc_channel)
                values.append(reading.value * mode.multiplier)
                raw = reading.raw
            mean = statistics.fmean(values)
            with app.lock:
                app.last_value = mean
                app.last_raw = raw
                app.history.append((time.monotonic(), mean))
                app.stat_min = mean if app.stat_min is None else min(app.stat_min, mean)
                app.stat_max = mean if app.stat_max is None else max(app.stat_max, mean)
                app.stat_sum += mean
                app.stat_count += 1
                app.error = ""
            sleep_t = max(0.0, app.interval)
        except Exception as exc:
            with app.lock:
                app.error = str(exc)
        end = time.monotonic() + sleep_t
        while time.monotonic() < end and not app.stop_event.is_set():
            time.sleep(0.02)


# --------------------------------------------------------------------- #
# Темы кнопок реле
# --------------------------------------------------------------------- #


def make_button_theme(color: tuple[int, int, int]) -> int:
    with dpg.theme() as theme:
        with dpg.theme_component(dpg.mvButton):
            dpg.add_theme_color(dpg.mvThemeCol_Button, (*color, 255))
            hover = tuple(min(255, c + 40) for c in color)
            dpg.add_theme_color(dpg.mvThemeCol_ButtonHovered, (*hover, 255))
            dpg.add_theme_color(dpg.mvThemeCol_ButtonActive, (*color, 255))
    return theme


# --------------------------------------------------------------------- #
# Колбэки GUI
# --------------------------------------------------------------------- #


def set_status(text: str, color: tuple[int, int, int]) -> None:
    dpg.configure_item("txt_status", default_value=text, color=(*color, 255))


def apply_relay_button(ch: int, state: bool) -> None:
    dpg.set_value(f"btn_relay_{ch}", f"K{ch} {'ON' if state else 'off'}")
    dpg.bind_item_theme(f"btn_relay_{ch}", THEME_ON if state else THEME_OFF)


def refresh_relay_buttons(app: AppState) -> None:
    for ch in range(1, 17):
        apply_relay_button(ch, app.relay_states[ch - 1])


def switch_mode_relay(app: AppState) -> None:
    """Замкнуть реле выбранного режима, остальные разомкнуть."""
    mode = MODES[app.mode]
    relay = app.relay
    if relay is None or mode.relay == 0:
        return
    try:
        relay.all_off()
        relay.on(mode.relay)
        with app.lock:
            app.relay_states = [i == mode.relay for i in range(1, 17)]
        refresh_relay_buttons(app)
    except Exception as exc:
        with app.lock:
            app.error = str(exc)


def on_connect(sender, app_data, app: AppState) -> None:
    port = dpg.get_value("inp_port").strip()
    if not port:
        with app.lock:
            app.error = T("port") + ": ?"
        return
    try:
        client = ModbusRtuClient(
            port,
            baudrate=int(dpg.get_value("inp_baud")),
            timeout=0.5,
            retries=2,
        )
        adc = A4AIA04(client=client, address=int(dpg.get_value("inp_adc")))
        relay = Relay16(client=client, address=int(dpg.get_value("inp_relay")))
        adc.read_channel(1)  # проверка связи
        with app.lock:
            app.client, app.adc, app.relay = client, adc, relay
            app.connected = True
            app.error = ""
            try:
                app.relay_states = relay.states()
            except Exception:
                pass
        dpg.configure_item("btn_connect", enabled=False)
        dpg.configure_item("btn_disconnect", enabled=True)
        refresh_relay_buttons(app)
        set_status(T("connected"), (0, 220, 0))
    except Exception as exc:
        with app.lock:
            app.error = str(exc)
        set_status(T("disconnected"), (200, 200, 200))


def on_disconnect(sender, app_data, app: AppState) -> None:
    with app.lock:
        app.measuring = False
    dpg.configure_item("btn_start", enabled=True)
    dpg.configure_item("btn_stop", enabled=False)
    if app.client is not None:
        try:
            if app.relay is not None:
                app.relay.all_off()
        except Exception:
            pass
        try:
            app.client.close()
        except Exception:
            pass
    with app.lock:
        app.client = app.adc = app.relay = None
        app.connected = False
    dpg.configure_item("btn_connect", enabled=True)
    dpg.configure_item("btn_disconnect", enabled=False)
    set_status(T("disconnected"), (200, 200, 200))


def on_mode_change(sender, app_data, app: AppState) -> None:
    app.mode = app_data
    if app.connected and dpg.get_value("chk_relay"):
        switch_mode_relay(app)


def on_relay_checkbox(sender, app_data, app: AppState) -> None:
    app.use_relay = bool(app_data)
    if app.connected and app.use_relay:
        switch_mode_relay(app)
    elif app.connected and app.relay is not None:
        try:
            app.relay.all_off()
            with app.lock:
                app.relay_states = [False] * 16
            refresh_relay_buttons(app)
        except Exception as exc:
            with app.lock:
                app.error = str(exc)


def on_start(sender, app_data, app: AppState) -> None:
    if not app.connected:
        with app.lock:
            app.error = T("need_connect")
        return
    app.samples = max(1, int(dpg.get_value("inp_samples")))
    app.interval = max(0.0, float(dpg.get_value("inp_interval")))
    app.use_relay = bool(dpg.get_value("chk_relay"))
    if app.use_relay:
        switch_mode_relay(app)
    app.measuring = True
    dpg.configure_item("btn_start", enabled=False)
    dpg.configure_item("btn_stop", enabled=True)


def on_stop(sender, app_data, app: AppState) -> None:
    app.measuring = False
    dpg.configure_item("btn_start", enabled=True)
    dpg.configure_item("btn_stop", enabled=False)


def on_reset_stats(sender, app_data, app: AppState) -> None:
    with app.lock:
        app.stat_min = app.stat_max = None
        app.stat_sum = 0.0
        app.stat_count = 0


def on_relay_toggle(sender, app_data, user_data) -> None:
    app, ch = user_data
    relay = app.relay
    if relay is None:
        with app.lock:
            app.error = T("need_connect")
        return
    try:
        new_state = relay.toggle(ch)
        with app.lock:
            app.relay_states[ch - 1] = new_state
        apply_relay_button(ch, new_state)
    except Exception as exc:
        with app.lock:
            app.error = str(exc)


def on_all_relays(sender, app_data, user_data) -> None:
    app, state = user_data
    relay = app.relay
    if relay is None:
        with app.lock:
            app.error = T("need_connect")
        return
    try:
        if state:
            relay.all_on()
        else:
            relay.all_off()
        with app.lock:
            app.relay_states = [state] * 16
        refresh_relay_buttons(app)
    except Exception as exc:
        with app.lock:
            app.error = str(exc)


# --------------------------------------------------------------------- #
# Построение интерфейса
# --------------------------------------------------------------------- #


def build_ui(app: AppState, args: argparse.Namespace) -> None:
    # --- Окно подключения --------------------------------------------- #
    with dpg.window(tag="win_connect", label=T("connect_title"),
                    pos=(10, 35), width=330, height=245, no_collapse=True):
        dpg.add_input_text(tag="inp_port", label=T("port"), default_value=args.port)
        dpg.add_input_int(tag="inp_baud", label=T("baud"), default_value=args.baud)
        dpg.add_input_int(tag="inp_adc", label=T("adc_addr"), default_value=args.adc_address)
        dpg.add_input_int(tag="inp_relay", label=T("relay_addr"), default_value=args.relay_address)
        with dpg.group(horizontal=True):
            dpg.add_button(tag="btn_connect", label=T("connect"),
                           callback=on_connect, user_data=app, width=140)
            dpg.add_button(tag="btn_disconnect", label=T("disconnect"),
                           callback=on_disconnect, user_data=app, width=140, enabled=False)
        dpg.add_text(tag="txt_status", default_value=T("disconnected"), color=(200, 200, 200, 255))
        dpg.add_text(tag="txt_error", default_value="", color=(255, 90, 90, 255), wrap=300)

    # --- Окно вольтметра ----------------------------------------------- #
    with dpg.window(tag="win_meter", label=T("meter_title"),
                    pos=(350, 35), width=500, height=245, no_collapse=True):
        dpg.add_combo(list(MODES.keys()), tag="cmb_mode", label=T("mode"),
                      default_value=app.mode, callback=on_mode_change,
                      user_data=app, width=280)
        dpg.add_text(tag="txt_value", default_value="--.--- В")
        dpg.add_text(tag="txt_raw", default_value=f"{T('raw')}: -")
        with dpg.group(horizontal=True):
            dpg.add_input_int(tag="inp_samples", label=T("samples"),
                              default_value=5, width=140)
            dpg.add_input_float(tag="inp_interval", label=T("interval_s"),
                                default_value=1.0, width=140)
        dpg.add_checkbox(tag="chk_relay", label=T("use_relay"),
                         default_value=True, callback=on_relay_checkbox, user_data=app)
        with dpg.group(horizontal=True):
            dpg.add_button(tag="btn_start", label=T("start"),
                           callback=on_start, user_data=app, width=220)
            dpg.add_button(tag="btn_stop", label=T("stop"),
                           callback=on_stop, user_data=app, width=220, enabled=False)
        if BIG_FONT is not None:
            dpg.bind_item_font("txt_value", BIG_FONT)

    # --- Окно реле ------------------------------------------------------ #
    with dpg.window(tag="win_relay", label=T("relay_title"),
                    pos=(860, 35), width=340, height=245, no_collapse=True):
        with dpg.group(horizontal=True):
            dpg.add_button(label=T("all_on"), callback=on_all_relays,
                           user_data=(app, True), width=150)
            dpg.add_button(label=T("all_off"), callback=on_all_relays,
                           user_data=(app, False), width=150)
        for row in range(4):
            with dpg.group(horizontal=True):
                for col in range(4):
                    ch = row * 4 + col + 1
                    dpg.add_button(tag=f"btn_relay_{ch}", label=f"K{ch}",
                                   callback=on_relay_toggle, user_data=(app, ch),
                                   width=68, height=26)
        dpg.add_text(T("relay_hint"), wrap=300)

    # --- Окно графика ---------------------------------------------------- #
    with dpg.window(tag="win_plot", label=T("plot_title"),
                    pos=(10, 290), width=840, height=430, no_collapse=True):
        with dpg.plot(tag="plot", height=-1, width=-1):
            dpg.add_plot_legend()
            dpg.add_plot_axis(dpg.mvXAxis, tag="axis_x")
            with dpg.plot_axis(dpg.mvYAxis, tag="axis_y"):
                dpg.add_line_series([], [], tag="series", label="U, V")

    # --- Окно статистики -------------------------------------------------- #
    with dpg.window(tag="win_stats", label=T("stats_title"),
                    pos=(860, 290), width=340, height=200, no_collapse=True):
        dpg.add_text(tag="txt_stat_avg", default_value=f"{T('avg')}: -")
        dpg.add_text(tag="txt_stat_min", default_value=f"{T('min')}: -")
        dpg.add_text(tag="txt_stat_max", default_value=f"{T('max')}: -")
        dpg.add_text(tag="txt_stat_count", default_value=f"{T('count')}: 0")
        dpg.add_button(label=T("reset"), callback=on_reset_stats, user_data=app)


# --------------------------------------------------------------------- #
# Обновление виджетов из состояния (вызывается каждый кадр)
# --------------------------------------------------------------------- #


def frame_update(app: AppState) -> None:
    with app.lock:
        value = app.last_value
        raw = app.last_raw
        error = app.error
        hist = list(app.history)
        s_min, s_max, s_sum, s_count = app.stat_min, app.stat_max, app.stat_sum, app.stat_count

    if value is not None:
        dpg.set_value("txt_value", f"{value:.3f} V")
        dpg.set_value("txt_raw", f"{T('raw')}: {raw}")

    dpg.set_value("txt_error", error)

    if hist:
        xs = [p[0] for p in hist]
        ys = [p[1] for p in hist]
        dpg.set_value("series", [xs, ys])
        dpg.fit_axis_data("axis_x")
        dpg.fit_axis_data("axis_y")

    if s_count:
        dpg.set_value("txt_stat_avg", f"{T('avg')}: {s_sum / s_count:.3f} V")
        dpg.set_value("txt_stat_min", f"{T('min')}: {s_min:.3f} V")
        dpg.set_value("txt_stat_max", f"{T('max')}: {s_max:.3f} V")
        dpg.set_value("txt_stat_count", f"{T('count')}: {s_count}")


# --------------------------------------------------------------------- #
# Запуск
# --------------------------------------------------------------------- #


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Многооконный GUI-вольтметр A4AIA04 на Dear PyGui",
    )
    parser.add_argument("-p", "--port", default="", help="COM-порт (можно ввести в окне)")
    parser.add_argument("--baud", type=int, default=9600, help="скорость RS-485")
    parser.add_argument("--adc-address", type=int, default=1, help="Modbus-адрес АЦП")
    parser.add_argument("--relay-address", type=int, default=2, help="Modbus-адрес реле")
    parser.add_argument("--font", default=None, help="путь к TTF-шрифту с кириллицей")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)

    dpg.create_context()
    has_cyrillic = load_fonts(args.font)

    global T, THEME_ON, THEME_OFF
    T = LABELS["ru" if has_cyrillic else "en"]
    THEME_ON = make_button_theme((0, 150, 0))
    THEME_OFF = make_button_theme((80, 80, 80))

    app = AppState()
    build_ui(app, args)
    refresh_relay_buttons(app)

    threading.Thread(target=worker, args=(app,), daemon=True).start()

    dpg.create_viewport(title="A4AIA04 DC Voltmeter", width=1210, height=740)
    dpg.setup_dearpygui()
    dpg.show_viewport()

    try:
        while dpg.is_dearpygui_running():
            frame_update(app)
            dpg.render_dearpygui_frame()
    finally:
        app.stop_event.set()
        app.measuring = False
        time.sleep(0.2)
        if app.client is not None:
            try:
                if app.relay is not None:
                    app.relay.all_off()
            except Exception:
                pass
            try:
                app.client.close()
            except Exception:
                pass
        dpg.destroy_context()
    return 0


if __name__ == "__main__":
    sys.exit(main())
