# -*- coding: utf-8 -*-
"""Байт: главный экран и встроенный текстовый чат."""
import json
import os
import threading
import queue

from kivy.app import App
from kivy.clock import Clock
from kivy.core.window import Window
from kivy.graphics import Color, RoundedRectangle, Ellipse, Line
from kivy.metrics import dp, sp
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.button import Button
from kivy.uix.image import Image
from kivy.uix.label import Label
from kivy.uix.scrollview import ScrollView
from kivy.uix.textinput import TextInput
from kivy.uix.widget import Widget
from kivy.utils import get_color_from_hex, platform

from client import AIClient, AIClientError

Window.clearcolor = get_color_from_hex("#050B1F")
# Keep the focused input visible when Android opens the soft keyboard.
Window.softinput_mode = "resize"

PERMS = ["android.permission.RECORD_AUDIO", "android.permission.POST_NOTIFICATIONS"]
BLUE = "#1E6BFF"
RED = "#C23B4E"
PANEL = "#101A35"
TEXT = "#DCE9FF"
MUTED = "#8FA8D8"


class Droid:
    """Всё, что связано с Android, в одном месте."""

    def __init__(self):
        from jnius import autoclass
        self.autoclass = autoclass
        self.act = autoclass("org.kivy.android.PythonActivity").mActivity
        self.pkg = str(self.act.getPackageName())
        self.Intent = autoclass("android.content.Intent")
        self.Uri = autoclass("android.net.Uri")
        self.Settings = autoclass("android.provider.Settings")
        self.Context = autoclass("android.content.Context")

    def service_cls(self):
        return self.autoclass(self.pkg + ".ServiceAssistant")

    def start_service(self):
        cls = self.service_cls()
        try:
            cls.start(self.act, "icon", "Байт", "Байт работает. Скажи «Байт» или «Запуск, Байт»", "")
        except Exception:
            cls.start(self.act, "")

    def stop_service(self):
        self.service_cls().stop(self.act)

    def is_running(self):
        try:
            am = self.act.getSystemService(self.Context.ACTIVITY_SERVICE)
            lst = am.getRunningServices(100)
            for i in range(lst.size()):
                if str(lst.get(i).service.getClassName()).endswith("ServiceAssistant"):
                    return True
        except Exception:
            pass
        return False

    def can_overlay(self):
        return bool(self.Settings.canDrawOverlays(self.act))

    def open_overlay_settings(self):
        it = self.Intent(self.Settings.ACTION_MANAGE_OVERLAY_PERMISSION,
                         self.Uri.parse("package:" + self.pkg))
        self.act.startActivity(it)

    def ask_battery(self):
        try:
            pm = self.act.getSystemService(self.Context.POWER_SERVICE)
            if not pm.isIgnoringBatteryOptimizations(self.pkg):
                it = self.Intent(self.Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS,
                                 self.Uri.parse("package:" + self.pkg))
                self.act.startActivity(it)
        except Exception:
            pass

    # ---------- плавающий робот и компактный Android-чат ----------
    def _dp(self, value):
        return int(value * float(self.act.getResources().getDisplayMetrics().density))

    def _run_ui(self, callback):
        from jnius import PythonJavaClass, java_method
        droid = self
        class UiTask(PythonJavaClass):
            __javainterfaces__ = ["java/lang/Runnable"]
            __javacontext__ = "app"
            @java_method("()V")
            def run(task_self):
                callback()
        task = self._keep_java(UiTask())
        self.act.runOnUiThread(task)

    def _post_overlay(self, delay_ms, callback):
        from jnius import PythonJavaClass, java_method
        droid = self
        class OverlayTask(PythonJavaClass):
            __javainterfaces__ = ["java/lang/Runnable"]
            __javacontext__ = "app"
            @java_method("()V")
            def run(task_self):
                callback()
        task = self._keep_java(OverlayTask())
        self._overlay_handler.postDelayed(task, int(delay_ms))

    def _keep_java(self, obj):
        if not hasattr(self, "_overlay_refs"):
            self._overlay_refs = []
        self._overlay_refs.append(obj)
        return obj

    def show_floating_robot(self, app):
        """Создаёт системное Android-окно при сворачивании приложения."""
        if not self.can_overlay():
            self._overlay_error = "Нет разрешения «Поверх других окон»"
            return False
        self._overlay_app = app
        try:
            # on_pause вызывается Android/Kivy на UI-потоке. Создаём окно сразу,
            # не ставим Runnable в очередь Activity, которая уже уходит в фон.
            self._create_robot_overlay()
            self._overlay_error = None
            return True
        except Exception as exc:
            self._overlay_error = "Не удалось создать плавающее окно: {}".format(exc)
            # Если робот успел добавиться, удаляем его, чтобы следующая попытка
            # не упёрлась в уже существующее системное View.
            for attr in ("_z_view", "_robot_view"):
                view = getattr(self, attr, None)
                if view is not None and getattr(self, "_wm", None) is not None:
                    try:
                        self._wm.removeView(view)
                    except Exception:
                        pass
                setattr(self, attr, None)
            self._wm = None
            return False

    def _create_robot_overlay(self):
        if getattr(self, "_robot_view", None) is not None:
            return
        from jnius import PythonJavaClass, java_method
        View = self.autoclass("android.view.View")
        Gravity = self.autoclass("android.view.Gravity")
        WindowManager = self.autoclass("android.view.WindowManager")
        LayoutParams = self.autoclass("android.view.WindowManager$LayoutParams")
        TextView = self.autoclass("android.widget.TextView")
        LinearLayout = self.autoclass("android.widget.LinearLayout")
        GradientDrawable = self.autoclass("android.graphics.drawable.GradientDrawable")
        Color = self.autoclass("android.graphics.Color")
        Handler = self.autoclass("android.os.Handler")
        Looper = self.autoclass("android.os.Looper")
        self._overlay_refs = []
        self._overlay_handler = Handler(Looper.getMainLooper())
        self._wm = self.act.getSystemService(self.Context.WINDOW_SERVICE)
        self._robot_sleeping = False
        self._robot_last_touch = 0
        self._robot_drag = None

        robot = TextView(self.act)
        robot.setText("●  ●")
        robot.setTextColor(Color.WHITE)
        robot.setTextSize(17)
        robot.setGravity(Gravity.CENTER)
        robot.setElevation(self._dp(8))
        bg = GradientDrawable()
        bg.setColor(Color.rgb(25, 105, 245))
        bg.setCornerRadius(self._dp(28))
        bg.setStroke(self._dp(2), Color.rgb(125, 190, 255))
        robot.setBackground(bg)
        params = LayoutParams(self._dp(58), self._dp(58),
                              LayoutParams.TYPE_APPLICATION_OVERLAY,
                              LayoutParams.FLAG_NOT_FOCUSABLE | LayoutParams.FLAG_LAYOUT_IN_SCREEN,
                              self.autoclass("android.graphics.PixelFormat").TRANSLUCENT)
        params.gravity = Gravity.TOP | Gravity.RIGHT
        params.x = self._dp(14)
        params.y = self._dp(115)
        self._robot_params = params

        droid = self
        class RobotTouch(PythonJavaClass):
            __javainterfaces__ = ["android/view/View$OnTouchListener"]
            __javacontext__ = "app"
            @java_method("(Landroid/view/View;Landroid/view/MotionEvent;)Z")
            def onTouch(listener_self, view, event):
                action = event.getActionMasked()
                if action == 0:
                    droid._robot_drag = (event.getRawX(), event.getRawY(),
                                         droid._robot_params.x, droid._robot_params.y)
                    return True
                if action == 2 and droid._robot_drag is not None:
                    sx, sy, ox, oy = droid._robot_drag
                    dx, dy = event.getRawX() - sx, event.getRawY() - sy
                    if abs(dx) + abs(dy) > droid._dp(7):
                        droid._robot_params.x = max(0, int(ox - dx))
                        droid._robot_params.y = max(0, int(oy + dy))
                        try:
                            droid._wm.updateViewLayout(droid._robot_view, droid._robot_params)
                        except Exception:
                            pass
                    return True
                if action == 1:
                    dragged = False
                    if droid._robot_drag is not None:
                        sx, sy, ox, oy = droid._robot_drag
                        dragged = abs(event.getRawX()-sx) + abs(event.getRawY()-sy) > droid._dp(7)
                    droid._robot_drag = None
                    if not dragged:
                        droid.wake_robot()
                    else:
                        droid.reset_robot_idle()
                    return True
                return True
        self._keep_java(RobotTouch())
        robot.setOnTouchListener(self._overlay_refs[-1])
        self._wm.addView(robot, params)
        self._robot_view = robot

        z = TextView(self.act)
        z.setTextColor(Color.WHITE)
        z.setTextSize(15)
        z.setAlpha(0.0)
        z.setTranslationY(self._dp(0))
        zparams = LayoutParams(self._dp(58), self._dp(28),
                               LayoutParams.TYPE_APPLICATION_OVERLAY,
                               LayoutParams.FLAG_NOT_FOCUSABLE | LayoutParams.FLAG_NOT_TOUCHABLE |
                               LayoutParams.FLAG_LAYOUT_IN_SCREEN,
                               self.autoclass("android.graphics.PixelFormat").TRANSLUCENT)
        zparams.gravity = Gravity.TOP | Gravity.RIGHT
        zparams.x = params.x
        zparams.y = params.y - self._dp(22)
        self._wm.addView(z, zparams)
        self._z_view, self._z_params = z, zparams

        self._chat_panel = None
        self._chat_text = None
        self._chat_input = None
        self._robot_blink()
        self.reset_robot_idle()

    def _robot_blink(self):
        if getattr(self, "_robot_view", None) is None:
            return
        if not self._robot_sleeping:
            try:
                self._robot_view.setText("—  —")
                self._post_overlay(150, self._blink_open)
            except Exception:
                return
        self._post_overlay(3600, self._blink_tick)

    def _blink_open(self):
        if getattr(self, "_robot_view", None) is not None and not self._robot_sleeping:
            self._robot_view.setText("●  ●")

    def _blink_tick(self):
        self._robot_blink()

    def reset_robot_idle(self):
        if not hasattr(self, "_overlay_handler"):
            return
        self._robot_last_touch += 1
        token = self._robot_last_touch
        self._robot_sleeping = False
        if getattr(self, "_robot_view", None) is not None:
            self._robot_view.setText("●  ●")
        if getattr(self, "_z_view", None) is not None:
            self._z_view.setText("")
            self._z_view.setAlpha(0.0)
        self._schedule_sleep(token)

    def _schedule_sleep(self, token):
        from jnius import PythonJavaClass, java_method
        droid = self
        class SleepTask(PythonJavaClass):
            __javainterfaces__ = ["java/lang/Runnable"]
            __javacontext__ = "app"
            @java_method("()V")
            def run(task_self):
                if token == droid._robot_last_touch and getattr(droid, "_robot_view", None) is not None:
                    droid._robot_sleeping = True
                    droid._robot_view.setText("—  —")
                    droid._animate_sleep_z()
        task = self._keep_java(SleepTask())
        self._overlay_handler.postDelayed(task, 10000)

    def _animate_sleep_z(self):
        if getattr(self, "_z_view", None) is None:
            return
        try:
            self._z_view.setText("Z")
            self._z_view.setAlpha(1.0)
            self._z_view.animate().translationY(-self._dp(18)).alpha(0.15).setDuration(1300).start()
            self._post_overlay(1400, self._show_second_z)
        except Exception:
            pass

    def _show_second_z(self):
        if self._robot_sleeping and self._z_view is not None:
            self._z_view.setText("Z  z")
            self._z_view.setAlpha(1.0)
            self._z_view.setTranslationY(0)
            self._z_view.animate().translationY(-self._dp(18)).alpha(0.15).setDuration(1300).start()
            self._post_overlay(2800, self._animate_sleep_z)

    def wake_robot(self):
        if getattr(self, "_robot_view", None) is None:
            return
        self.reset_robot_idle()
        try:
            self._robot_view.setText("●  ●")
            self._robot_view.animate().scaleX(1.22).scaleY(1.22).setDuration(1500).withEndAction(
                self._wake_second_half()).start()
            self._overlay_handler.postDelayed(self._open_chat_runnable(), 3000)
        except Exception:
            self.open_compact_chat()

    def _wake_second_half(self):
        from jnius import PythonJavaClass, java_method
        droid = self
        class End(PythonJavaClass):
            __javainterfaces__ = ["java/lang/Runnable"]
            __javacontext__ = "app"
            @java_method("()V")
            def run(end_self):
                if getattr(droid, "_robot_view", None) is not None:
                    droid._robot_view.animate().scaleX(1.0).scaleY(1.0).setDuration(1500).start()
        return self._keep_java(End())

    def _open_chat_runnable(self):
        from jnius import PythonJavaClass, java_method
        droid = self
        class OpenChat(PythonJavaClass):
            __javainterfaces__ = ["java/lang/Runnable"]
            __javacontext__ = "app"
            @java_method("()V")
            def run(task_self):
                droid.open_compact_chat()
        return self._keep_java(OpenChat())

    def open_compact_chat(self):
        if getattr(self, "_robot_view", None) is None:
            return
        if getattr(self, "_chat_panel", None) is not None:
            return
        from jnius import PythonJavaClass, java_method
        LinearLayout = self.autoclass("android.widget.LinearLayout")
        TextView = self.autoclass("android.widget.TextView")
        EditText = self.autoclass("android.widget.EditText")
        Button = self.autoclass("android.widget.Button")
        ScrollView = self.autoclass("android.widget.ScrollView")
        Gravity = self.autoclass("android.view.Gravity")
        LayoutParams = self.autoclass("android.view.WindowManager$LayoutParams")
        Color = self.autoclass("android.graphics.Color")
        GradientDrawable = self.autoclass("android.graphics.drawable.GradientDrawable")
        panel = LinearLayout(self.act)
        panel.setOrientation(1)
        panel.setPadding(self._dp(10), self._dp(8), self._dp(10), self._dp(8))
        panel.setBackgroundColor(Color.rgb(10, 20, 43))
        header = LinearLayout(self.act)
        header.setOrientation(0)
        title = TextView(self.act)
        title.setText("Байт")
        title.setTextColor(Color.rgb(210, 230, 255))
        title.setTextSize(17)
        title.setGravity(Gravity.CENTER_VERTICAL)
        header.addView(title, LinearLayout.LayoutParams(0, self._dp(42), 1))
        close = Button(self.act)
        close.setText("×")
        header.addView(close, LinearLayout.LayoutParams(self._dp(46), self._dp(42)))
        panel.addView(header)
        scroll = ScrollView(self.act)
        history = TextView(self.act)
        history.setTextColor(Color.rgb(220, 233, 255))
        history.setTextSize(13)
        history.setPadding(self._dp(4), self._dp(8), self._dp(4), self._dp(8))
        scroll.addView(history)
        panel.addView(scroll, LinearLayout.LayoutParams(-1, 0, 1))
        composer = LinearLayout(self.act)
        composer.setOrientation(0)
        edit = EditText(self.act)
        edit.setSingleLine(True)
        edit.setTextSize(14)
        edit.setHint("Сообщение…")
        edit.setTextColor(Color.WHITE)
        edit.setHintTextColor(Color.LTGRAY)
        composer.addView(edit, LinearLayout.LayoutParams(0, self._dp(48), 1))
        send = Button(self.act)
        send.setText("➤")
        send.setTextSize(18)
        send.setTextColor(Color.WHITE)
        send.setAllCaps(False)
        send_bg = GradientDrawable()
        send_bg.setColor(Color.rgb(30, 107, 255))
        send_bg.setCornerRadius(self._dp(24))
        send.setBackground(send_bg)
        composer.addView(send, LinearLayout.LayoutParams(self._dp(48), self._dp(48)))
        panel.addView(composer)
        back = Button(self.act)
        back.setText("Открыть приложение")
        panel.addView(back, LinearLayout.LayoutParams(-1, self._dp(42)))
        pp = LayoutParams(self._dp(310), self._dp(390),
                          LayoutParams.TYPE_APPLICATION_OVERLAY,
                          LayoutParams.FLAG_LAYOUT_IN_SCREEN,
                          self.autoclass("android.graphics.PixelFormat").TRANSLUCENT)
        pp.gravity = Gravity.TOP | Gravity.RIGHT
        pp.x = self._dp(12)
        pp.y = self._dp(180)
        self._chat_panel, self._chat_text, self._chat_input = panel, history, edit
        self._chat_params = pp
        panel.setAlpha(0.0)
        panel.setScaleX(0.94)
        panel.setScaleY(0.94)
        self._wm.addView(panel, pp)
        panel.animate().alpha(1.0).scaleX(1.0).scaleY(1.0).setDuration(260).start()
        droid = self
        class PanelDrag(PythonJavaClass):
            __javainterfaces__ = ["android/view/View$OnTouchListener"]
            __javacontext__ = "app"
            @java_method("(Landroid/view/View;Landroid/view/MotionEvent;)Z")
            def onTouch(listener_self, view, event):
                action = event.getActionMasked()
                if action == 0:
                    droid._panel_drag_start = (event.getRawX(), event.getRawY(),
                                               droid._chat_params.x, droid._chat_params.y)
                    return True
                if action == 2 and getattr(droid, "_panel_drag_start", None) is not None:
                    sx, sy, ox, oy = droid._panel_drag_start
                    droid._chat_params.x = max(0, int(ox - (event.getRawX() - sx)))
                    droid._chat_params.y = max(0, int(oy + (event.getRawY() - sy)))
                    try:
                        droid._wm.updateViewLayout(droid._chat_panel, droid._chat_params)
                    except Exception:
                        pass
                    return True
                if action == 1:
                    droid._panel_drag_start = None
                    return True
                return True
        self._keep_java(PanelDrag())
        title.setOnTouchListener(self._overlay_refs[-1])
        class CloseClick(PythonJavaClass):
            __javainterfaces__ = ["android/view/View$OnClickListener"]
            __javacontext__ = "app"
            @java_method("(Landroid/view/View;)V")
            def onClick(listener_self, view):
                droid.close_compact_chat()
        class SendClick(PythonJavaClass):
            __javainterfaces__ = ["android/view/View$OnClickListener"]
            __javacontext__ = "app"
            @java_method("(Landroid/view/View;)V")
            def onClick(listener_self, view):
                msg = str(droid._chat_input.getText().toString()).strip()
                if msg:
                    droid._chat_input.setText("")
                    droid._overlay_app.send_overlay_message(msg)
        class MainClick(PythonJavaClass):
            __javainterfaces__ = ["android/view/View$OnClickListener"]
            __javacontext__ = "app"
            @java_method("(Landroid/view/View;)V")
            def onClick(listener_self, view):
                it = droid.act.getPackageManager().getLaunchIntentForPackage(droid.pkg)
                if it is not None:
                    it.addFlags(droid.Intent.FLAG_ACTIVITY_NEW_TASK | droid.Intent.FLAG_ACTIVITY_REORDER_TO_FRONT)
                    droid.act.startActivity(it)
        self._keep_java(CloseClick()); close.setOnClickListener(self._overlay_refs[-1])
        self._keep_java(SendClick()); send.setOnClickListener(self._overlay_refs[-1])
        self._keep_java(MainClick()); back.setOnClickListener(self._overlay_refs[-1])
        self.refresh_compact_chat()
        self.reset_robot_idle()

    def refresh_compact_chat(self):
        if getattr(self, "_chat_text", None) is None:
            return
        lines = []
        for item in self._overlay_app.chat_messages[-30:]:
            who = "Ты" if item.get("role") == "user" else "Байт"
            lines.append(who + ": " + item.get("text", ""))
        self._chat_text.setText("\n\n".join(lines) if lines else "Начни разговор с Байтом")

    def close_compact_chat(self):
        if getattr(self, "_chat_panel", None) is not None:
            try:
                self._wm.removeView(self._chat_panel)
            except Exception:
                pass
            self._chat_panel = None
            self._chat_text = None
            self._chat_input = None
            self.reset_robot_idle()

    def hide_floating_overlay(self):
        def remove():
            self.close_compact_chat()
            for attr in ("_z_view", "_robot_view"):
                view = getattr(self, attr, None)
                if view is not None:
                    try:
                        self._wm.removeView(view)
                    except Exception:
                        pass
                    setattr(self, attr, None)
        if getattr(self, "_wm", None) is not None:
            try:
                remove()
            except Exception:
                pass

    def status_text(self):
        try:
            d = str(self.act.getExternalFilesDir(None).getAbsolutePath())
            with open(os.path.join(d, "status.txt"), encoding="utf-8") as f:
                text = f.read().strip()
            if text.startswith("Ошибка"):
                try:
                    with open(os.path.join(d, "byte.log"), encoding="utf-8") as f:
                        text += "\n\n" + f.read()[-450:]
                except Exception:
                    pass
            return text
        except Exception:
            return ""


class NeonButton(Button):
    def __init__(self, **kw):
        super().__init__(background_normal="", background_down="",
                         background_color=(0, 0, 0, 0), **kw)
        with self.canvas.before:
            self._color = Color(*get_color_from_hex(BLUE))
            self._rect = RoundedRectangle(pos=self.pos, size=self.size, radius=[dp(18)])
        self.bind(pos=self._upd, size=self._upd)

    def _upd(self, *_):
        self._rect.pos, self._rect.size = self.pos, self.size

    def set_color(self, hexcolor):
        self._color.rgba = get_color_from_hex(hexcolor)


class SendIconButton(Button):
    """Компактная круглая кнопка отправки с нарисованной иконкой."""
    def __init__(self, **kwargs):
        kwargs.setdefault("text", "")
        kwargs.setdefault("size_hint_x", None)
        kwargs.setdefault("width", dp(48))
        kwargs.setdefault("size_hint_y", None)
        kwargs.setdefault("height", dp(48))
        kwargs.setdefault("background_normal", "")
        kwargs.setdefault("background_down", "")
        kwargs.setdefault("background_color", (0, 0, 0, 0))
        super().__init__(**kwargs)
        with self.canvas.before:
            self._bg_color = Color(*get_color_from_hex(BLUE))
            self._bg_circle = Ellipse(pos=self.pos, size=self.size)
        with self.canvas.after:
            self._icon_color = Color(1, 1, 1, 1)
            self._plane_outer = Line(points=[], width=2.0, joint="round", cap="round")
            self._plane_fold = Line(points=[], width=2.0, joint="round", cap="round")
        self.bind(pos=self._update_icon, size=self._update_icon)
        self._update_icon()

    def _update_icon(self, *_):
        x, y = self.pos
        w, h = self.size
        self._bg_circle.pos = self.pos
        self._bg_circle.size = self.size
        self._plane_outer.points = [
            x + w*.24, y + h*.50,
            x + w*.79, y + h*.77,
            x + w*.64, y + h*.20,
            x + w*.24, y + h*.50,
        ]
        self._plane_fold.points = [
            x + w*.24, y + h*.50,
            x + w*.53, y + h*.49,
            x + w*.64, y + h*.20,
        ]


class ByteApp(App):
    title = "Байт"

    def build(self):
        self.droid = Droid() if platform == "android" else None
        self.running = False
        self.chat_messages = []
        self.ai_client = AIClient()
        self.ai_busy = False
        self.request_queue = queue.Queue()
        self.queue_thread = None
        self.queue_lock = threading.Lock()
        self._scroll_to_bottom = True
        self.chat_file = os.path.join(self.user_data_dir, "chat_history.json")
        self.load_chat()
        self.show_home()
        Clock.schedule_interval(self.refresh, 1.5)
        Clock.schedule_once(self.refresh, 0.3)
        return self.root_widget

    # ---------- локальная история чата ----------
    def load_chat(self):
        try:
            with open(self.chat_file, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, list):
                self.chat_messages = [
                    item for item in data
                    if isinstance(item, dict) and item.get("role") in ("user", "assistant")
                    and isinstance(item.get("text"), str)
                ][-200:]
        except (OSError, ValueError, TypeError):
            self.chat_messages = []

    def save_chat(self):
        try:
            os.makedirs(os.path.dirname(self.chat_file), exist_ok=True)
            with open(self.chat_file, "w", encoding="utf-8") as f:
                json.dump(self.chat_messages[-200:], f, ensure_ascii=False, indent=2)
        except OSError:
            pass

    # ---------- общий интерфейс ----------
    def show_home(self):
        root = BoxLayout(orientation="vertical", padding=dp(26), spacing=dp(13))
        root.add_widget(Widget(size_hint_y=0.05))
        root.add_widget(Image(source="assets/icon.png", size_hint_y=0.38))
        root.add_widget(Label(text="Байт", font_size=sp(34), bold=True,
                              size_hint_y=None, height=dp(52),
                              color=get_color_from_hex("#CFE3FF")))
        self.button = NeonButton(text="ЗАПУСТИТЬ БАЙТА", font_size=sp(18), bold=True,
                                 size_hint_y=None, height=dp(66))
        self.button.bind(on_release=self.on_button)
        root.add_widget(self.button)

        chat_button = Button(text="ТЕКСТОВЫЙ ЧАТ", font_size=sp(17), bold=True,
                             size_hint_y=None, height=dp(58),
                             background_normal="", background_color=get_color_from_hex("#18345F"),
                             color=get_color_from_hex(TEXT))
        chat_button.bind(on_release=lambda *_: self.show_chat())
        root.add_widget(chat_button)

        self.status = Label(text="", font_size=sp(14), halign="center", valign="top",
                            color=get_color_from_hex(MUTED))
        self.status.bind(size=lambda w, s: setattr(w, "text_size", (s[0], None)))
        root.add_widget(self.status)
        self.root_widget = root
        if self.droid is None:
            self.status.text = "Голосовой сервис доступен на Android"
        else:
            self.refresh()

        if self.root is not None:
            self.root.clear_widgets()
            self.root.add_widget(root)
            self.root_widget = self.root
            return self.root
        return root

    def show_chat(self):
        root = BoxLayout(orientation="vertical", padding=(dp(12), dp(12)),
                         spacing=dp(9))

        header = BoxLayout(size_hint_y=None, height=dp(48), spacing=dp(8))
        back = Button(text="‹ Назад", size_hint_x=None, width=dp(92),
                      background_normal="", background_color=get_color_from_hex("#18345F"))
        back.bind(on_release=lambda *_: self.show_home())
        title = Label(text="Чат с Байтом", font_size=sp(16), bold=True,
                      color=get_color_from_hex(TEXT))
        clear = Button(text="Очистить", size_hint_x=None, width=dp(76),
                       background_normal="", background_color=get_color_from_hex("#3A263B"))
        clear.bind(on_release=lambda *_: self.clear_chat())
        header.add_widget(back)
        header.add_widget(title)
        header.add_widget(clear)
        root.add_widget(header)

        self.chat_scroll = ScrollView(do_scroll_x=False, bar_width=dp(4),
                                     scroll_type=["bars", "content"])
        self.chat_list = BoxLayout(orientation="vertical", size_hint_y=None,
                                   spacing=dp(9), padding=(dp(2), dp(8)))
        self.chat_list.bind(minimum_height=self.chat_list.setter("height"))
        self.chat_scroll.add_widget(self.chat_list)
        root.add_widget(self.chat_scroll)

        self.notice = Label(
            text="Байт подключается к ИИ-серверу через интернет.",
            size_hint_y=None, height=dp(42), font_size=sp(11),
            color=get_color_from_hex(MUTED), halign="center", valign="middle"
        )
        self.notice.bind(size=lambda w, s: setattr(w, "text_size", (s[0], None)))
        root.add_widget(self.notice)

        composer = BoxLayout(size_hint_y=None, height=dp(54), spacing=dp(6))
        self.chat_input = TextInput(
            hint_text="Напиши сообщение Байту…", multiline=False,
            font_size=sp(16), padding=(dp(12), dp(14)),
            background_normal="", background_active="",
            background_color=get_color_from_hex("#172442"),
            foreground_color=get_color_from_hex(TEXT),
            hint_text_color=get_color_from_hex("#7D91B8"),
            cursor_color=get_color_from_hex("#FFFFFF"),
            size_hint_x=1
        )
        self.chat_input.bind(on_text_validate=self.send_message)
        # Голосовой сервис для запуска приложений работает отдельно;
        # поле чата остаётся текстовым, без режима голосового диалога.
        self.send_button = SendIconButton()
        self.send_button.bind(on_release=self.send_message)
        composer.add_widget(self.chat_input)
        composer.add_widget(self.send_button)
        root.add_widget(composer)

        self.root_widget = root
        self.root.clear_widgets()
        self.root.add_widget(root)
        self.render_messages()
        return root

    def render_messages(self):
        if not hasattr(self, "chat_list"):
            return
        if hasattr(self, "chat_scroll") and self.chat_list.children:
            self._scroll_to_bottom = self.chat_scroll.scroll_y <= 0.05
        self.chat_list.clear_widgets()
        if not self.chat_messages:
            empty = Label(text="Начни разговор с Байтом", size_hint_y=None,
                          height=dp(65), color=get_color_from_hex(MUTED),
                          font_size=sp(15))
            self.chat_list.add_widget(empty)
        for item in self.chat_messages:
            is_user = item.get("role") == "user"
            bubble = BoxLayout(orientation="vertical", size_hint_y=None,
                               padding=dp(11), spacing=dp(3))
            bubble.bind(minimum_height=bubble.setter("height"))
            bubble.add_widget(Label(
                text="Ты" if is_user else "Байт", size_hint_y=None, height=dp(20),
                font_size=sp(11), bold=True,
                color=get_color_from_hex("#83B5FF" if is_user else "#8FE0C0"),
                halign="left"
            ))
            body = Label(text=item.get("text", ""), size_hint_y=None,
                         font_size=sp(15), color=get_color_from_hex(TEXT),
                         halign="left", valign="middle")
            body.bind(width=lambda w, width: setattr(w, "text_size", (width, None)))
            body.bind(texture_size=lambda w, size: setattr(w, "height", size[1] + dp(4)))
            bubble.add_widget(body)
            with bubble.canvas.before:
                Color(*get_color_from_hex("#18345F" if is_user else PANEL))
                bubble.bg = RoundedRectangle(pos=bubble.pos, size=bubble.size,
                                              radius=[dp(12)])
            bubble.bind(pos=lambda w, *_: setattr(w.bg, "pos", w.pos),
                        size=lambda w, *_: setattr(w.bg, "size", w.size))
            row = BoxLayout(size_hint_y=None, height=bubble.height + dp(4),
                            padding=(dp(2), 0))
            bubble.bind(height=lambda w, h: setattr(row, "height", h + dp(4)))
            row.add_widget(bubble)
            self.chat_list.add_widget(row)
        if hasattr(self, "chat_scroll") and self._scroll_to_bottom:
            Clock.schedule_once(lambda *_: setattr(self.chat_scroll, "scroll_y", 0), 0.08)

    def send_message(self, *_):
        if not hasattr(self, "chat_input"):
            return
        message = self.chat_input.text.strip()
        if not message:
            return
        self.chat_messages.append({"role": "user", "text": message})
        self.chat_messages = self.chat_messages[-200:]
        self.chat_input.text = ""
        self.save_chat()
        self._scroll_to_bottom = True
        self.render_messages()
        if any(word in message.lower() for word in ("погод", "температур", "дожд", "ветер")):
            self.notice.text = "Уточняю погоду…"
            threading.Thread(target=self._weather_worker, args=(message,), daemon=True).start()
            return
        with self.queue_lock:
            self.request_queue.put(message)
            self.ai_busy = True
            self.send_button.disabled = False
            self.notice.text = "Байт отвечает…"
            if self.queue_thread is None:
                self.queue_thread = threading.Thread(target=self._queue_worker, daemon=True)
                self.queue_thread.start()

    def _queue_worker(self):
        # Убираем из начального контекста вопросы, которые уже стоят в очереди.
        pending_count = self.request_queue.qsize()
        snapshot = list(self.chat_messages)
        if pending_count:
            snapshot = snapshot[:-pending_count]
        history = [
            {"role": item["role"], "content": item["text"]}
            for item in snapshot[-12:]
            if item.get("role") in ("user", "assistant")
        ]
        while True:
            try:
                message = self.request_queue.get(timeout=0.8)
            except queue.Empty:
                with self.queue_lock:
                    if self.request_queue.empty():
                        self.queue_thread = None
                        break
                continue
            history.append({"role": "user", "content": message})
            try:
                answer = self.ai_client.chat(history[-12:])
                error = None
            except AIClientError as exc:
                answer, error = None, str(exc)
            except Exception:
                answer, error = None, "Не удалось связаться с ИИ-сервером."
            final_text = answer if answer else ("Ошибка: " + error)
            history.append({"role": "assistant", "content": final_text})
            Clock.schedule_once(
                lambda dt, a=answer, e=error: self._finish_ai(a, e), 0
            )
            self.request_queue.task_done()
        Clock.schedule_once(lambda dt: self._queue_idle(), 0)

    def _queue_idle(self):
        with self.queue_lock:
            if self.queue_thread is not None or not self.request_queue.empty():
                return
        self.ai_busy = False
        if hasattr(self, "notice"):
            self.notice.text = "Готово"
        if hasattr(self, "send_button"):
            self.send_button.disabled = False

    def _finish_ai(self, answer, error):
        text = answer if answer else ("Ошибка: " + error)
        self.chat_messages.append({"role": "assistant", "text": text})
        self.chat_messages = self.chat_messages[-200:]
        self.save_chat()
        self._scroll_to_bottom = True
        self.render_messages()
        if self.droid is not None and getattr(self.droid, "_chat_panel", None) is not None:
            self.droid._run_ui(self.droid.refresh_compact_chat)
    def send_overlay_message(self, message):
        message = str(message).strip()
        if not message:
            return
        self.chat_messages.append({"role": "user", "text": message})
        self.chat_messages = self.chat_messages[-200:]
        self.save_chat()
        if self.droid is not None:
            self.droid._run_ui(self.droid.refresh_compact_chat)
        if any(word in message.lower() for word in ("погод", "температур", "дожд", "ветер")):
            threading.Thread(target=self._weather_worker, args=(message,), daemon=True).start()
            return
        with self.queue_lock:
            self.request_queue.put(message)
            self.ai_busy = True
            if self.queue_thread is None:
                self.queue_thread = threading.Thread(target=self._queue_worker, daemon=True)
                self.queue_thread.start()

    def _weather_worker(self, message):
        """Получает актуальную погоду через Open-Meteo; по умолчанию — Ташкент."""
        import re
        import urllib.parse
        import urllib.request
        try:
            match = re.search(
                r"\bв\s+([а-яёa-z -]{2,40}?)(?=\s+(?:сегодня|завтра|сейчас|какая|какой|какое|погода|температура|дождь|ветер)|[?!.,]|$)",
                message.lower(),
            )
            city = match.group(1).strip(" .,!?") if match else "Ташкент"
            city = {
                "ташкенте": "Ташкент", "самарканде": "Самарканд",
                "бухаре": "Бухара", "андижане": "Андижан",
                "фергане": "Фергана", "москве": "Москва",
                "санкт-петербурге": "Санкт-Петербург",
                "лондоне": "Лондон",
            }.get(city, city).strip() or "Ташкент"

            query = urllib.parse.urlencode({
                "name": city, "count": 1, "language": "ru", "format": "json"
            })
            with urllib.request.urlopen(
                "https://geocoding-api.open-meteo.com/v1/search?" + query, timeout=15
            ) as response:
                geo = json.loads(response.read().decode("utf-8"))
            results = geo.get("results") or []
            if not results:
                raise ValueError("Не нашёл такой город. Уточни название.")
            place = results[0]

            query = urllib.parse.urlencode({
                "latitude": place["latitude"],
                "longitude": place["longitude"],
                "current": "temperature_2m,apparent_temperature,relative_humidity_2m,wind_speed_10m,precipitation",
                "timezone": "auto",
            })
            with urllib.request.urlopen(
                "https://api.open-meteo.com/v1/forecast?" + query, timeout=15
            ) as response:
                data = json.loads(response.read().decode("utf-8"))
            current = data.get("current", {})
            answer = (
                "Погода: %s, %s\nТемпература: %s°C (ощущается как %s°C)\n"
                "Влажность: %s%%\nВетер: %s км/ч\nОсадки: %s мм"
            ) % (
                place.get("name", city), place.get("country", ""),
                current.get("temperature_2m", "—"),
                current.get("apparent_temperature", "—"),
                current.get("relative_humidity_2m", "—"),
                current.get("wind_speed_10m", "—"),
                current.get("precipitation", "—"),
            )
        except Exception as exc:
            answer = "Не удалось получить погоду: " + str(exc)
        Clock.schedule_once(lambda dt, value=answer: self._append_local_answer(value), 0)

    def _append_local_answer(self, answer):
        self.chat_messages.append({"role": "assistant", "text": answer})
        self.chat_messages = self.chat_messages[-200:]
        self.save_chat()
        self._scroll_to_bottom = True
        if hasattr(self, "chat_list"):
            self.render_messages()
        if hasattr(self, "notice"):
            self.notice.text = ("Погода получена" if not answer.startswith("Не удалось")
                                else "Ошибка погоды")
        if self.droid is not None and getattr(self.droid, "_chat_panel", None) is not None:
            self.droid._run_ui(self.droid.refresh_compact_chat)

    def clear_chat(self):
        self.chat_messages = []
        self.save_chat()
        self._scroll_to_bottom = True
        self.render_messages()

    # ---------- голосовой сервис: прежняя логика ----------
    def refresh(self, *_):
        if self.droid is None or not hasattr(self, "button"):
            return
        self.running = self.droid.is_running()
        self.button.text = "ОСТАНОВИТЬ БАЙТА" if self.running else "ЗАПУСТИТЬ БАЙТА"
        self.button.set_color(RED if self.running else BLUE)
        if self.running and hasattr(self, "status"):
            text = self.droid.status_text()
            if text:
                self.status.text = text

    def say(self, text):
        if hasattr(self, "status"):
            self.status.text = text

    def on_button(self, *_):
        if self.droid is None:
            self.say("Работает только на Android")
            return
        if self.droid.is_running():
            self.droid.stop_service()
            self.say("Байт остановлен")
            Clock.schedule_once(self.refresh, 0.8)
            return
        from android.permissions import request_permissions
        request_permissions(PERMS, lambda p, g: Clock.schedule_once(self.after_permissions, 0))

    def after_permissions(self, *_):
        from android.permissions import check_permission
        if not check_permission("android.permission.RECORD_AUDIO"):
            self.say("Нужен доступ к микрофону. Разреши его и нажми кнопку ещё раз")
            return
        if not self.droid.can_overlay():
            self.say("Разреши «Поверх других окон» для Байта, вернись и нажми кнопку ещё раз. "
                     "Без этого он не сможет открывать приложения из фона")
            self.droid.open_overlay_settings()
            return
        self.droid.start_service()
        self.say("Запускаю… можно выходить из приложения")
        self.droid.ask_battery()
        Clock.schedule_once(self.refresh, 1.0)

    def on_pause(self):
        # Системное окно создаётся до ухода Activity в фон.
        if self.droid is not None:
            self.droid.show_floating_robot(self)
        return True

    def on_resume(self):
        if self.droid is not None:
            self.droid.hide_floating_overlay()
            error = getattr(self.droid, "_overlay_error", None)
            if error and hasattr(self, "status"):
                self.status.text = error



if __name__ == "__main__":
    ByteApp().run()
