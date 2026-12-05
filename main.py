# -*- coding: utf-8 -*-
"""Байт: главный экран и встроенный текстовый чат."""
import json
import os
import threading

from kivy.app import App
from kivy.clock import Clock
from kivy.core.window import Window
from kivy.graphics import Color, RoundedRectangle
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
            cls.start(self.act, "icon", "Байт", "Байт работает. Скажи «Запуск, Байт»", "")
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


class ByteApp(App):
    title = "Байт"

    def build(self):
        self.droid = Droid() if platform == "android" else None
        self.running = False
        self.chat_messages = []
        self.ai_client = AIClient()
        self.ai_busy = False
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
        title = Label(text="Чат с Байтом", font_size=sp(20), bold=True,
                      color=get_color_from_hex(TEXT))
        clear = Button(text="Очистить", size_hint_x=None, width=dp(82),
                       background_normal="", background_color=get_color_from_hex("#3A263B"))
        clear.bind(on_release=lambda *_: self.clear_chat())
        header.add_widget(back)
        header.add_widget(title)
        header.add_widget(clear)
        root.add_widget(header)

        self.chat_scroll = ScrollView(do_scroll_x=False, bar_width=dp(4))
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

        composer = BoxLayout(size_hint_y=None, height=dp(54), spacing=dp(7))
        self.chat_input = TextInput(
            hint_text="Напиши сообщение Байту…", multiline=False,
            font_size=sp(16), padding=(dp(12), dp(14)),
            background_normal="", background_active="",
            background_color=get_color_from_hex("#172442"),
            foreground_color=get_color_from_hex(TEXT),
            hint_text_color=get_color_from_hex("#7D91B8"),
            cursor_color=get_color_from_hex("#FFFFFF")
        )
        self.chat_input.bind(on_text_validate=self.send_message)
        self.send_button = NeonButton(text="➤", size_hint_x=None, width=dp(56),
                                      font_size=sp(22), bold=True)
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
        if hasattr(self, "chat_scroll"):
            Clock.schedule_once(lambda *_: setattr(self.chat_scroll, "scroll_y", 0), 0.05)

    def send_message(self, *_):
        if not hasattr(self, "chat_input") or self.ai_busy:
            return
        message = self.chat_input.text.strip()
        if not message:
            return
        self.chat_messages.append({"role": "user", "text": message})
        self.chat_messages = self.chat_messages[-200:]
        self.chat_input.text = ""
        self.save_chat()
        self.render_messages()
        self.ai_busy = True
        if hasattr(self, "send_button"):
            self.send_button.disabled = True
        if hasattr(self, "notice"):
            self.notice.text = "Байт думает…"
        history = [
            {"role": item["role"], "content": item["text"]}
            for item in self.chat_messages[-12:]
            if item.get("role") in ("user", "assistant")
        ]
        threading.Thread(target=self._request_ai, args=(history,), daemon=True).start()

    def _request_ai(self, history):
        try:
            answer = self.ai_client.chat(history)
            Clock.schedule_once(lambda dt: self._finish_ai(answer, None), 0)
        except AIClientError as exc:
            error_text = str(exc)
            Clock.schedule_once(lambda dt: self._finish_ai(None, error_text), 0)
        except Exception:
            Clock.schedule_once(
                lambda dt: self._finish_ai(None, "Не удалось связаться с ИИ-сервером."),
                0
            )

    def _finish_ai(self, answer, error):
        self.ai_busy = False
        if hasattr(self, "send_button"):
            self.send_button.disabled = False
        if hasattr(self, "notice"):
            self.notice.text = "Готово" if answer else "Не удалось получить ответ"
        text = answer if answer else ("Ошибка: " + error)
        self.chat_messages.append({"role": "assistant", "text": text})
        self.chat_messages = self.chat_messages[-200:]
        self.save_chat()
        self.render_messages()

    def clear_chat(self):
        self.chat_messages = []
        self.save_chat()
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


if __name__ == "__main__":
    ByteApp().run()
