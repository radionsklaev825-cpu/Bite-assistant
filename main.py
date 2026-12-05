# -*- coding: utf-8 -*-
"""Байт: главный экран и встроенный текстовый чат."""
import json
import os
import threading
import queue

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
        from jnius import autoclass, PythonJavaClass, java_method
        from android import activity as android_activity
        self.autoclass = autoclass
        self.PythonJavaClass = PythonJavaClass
        self.java_method = java_method
        self.android_activity = android_activity
        self._activity_result_callback = None
        self._activity_result_bound = False
        self._tts = None
        self._tts_ready = False
        self._tts_pending = []
        self._tts_init_listener = None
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

    def bind_activity_result(self, callback):
        # python-for-android exposes Activity results through android.activity,
        # not through PythonActivity.bind(). Bind once to avoid duplicate calls.
        self._activity_result_callback = callback
        if not self._activity_result_bound:
            self.android_activity.bind(on_activity_result=self._dispatch_activity_result)
            self._activity_result_bound = True

    def _dispatch_activity_result(self, request_code, result_code, intent):
        callback = self._activity_result_callback
        if callback is not None:
            callback(request_code, result_code, intent)

    def start_speech_recognition(self, request_code):
        Intent = self.autoclass("android.content.Intent")
        RecognizerIntent = self.autoclass("android.speech.RecognizerIntent")
        intent = Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH)
        intent.putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL,
                       RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
        intent.putExtra(RecognizerIntent.EXTRA_LANGUAGE, "ru-RU")
        intent.putExtra(RecognizerIntent.EXTRA_LANGUAGE_PREFERENCE, "ru-RU")
        intent.putExtra(RecognizerIntent.EXTRA_MAX_RESULTS, 1)
        intent.putExtra(RecognizerIntent.EXTRA_PROMPT, "Говори, я слушаю")
        self.act.startActivityForResult(intent, request_code)

    def _init_tts(self):
        TextToSpeech = self.autoclass("android.speech.tts.TextToSpeech")
        Locale = self.autoclass("java.util.Locale")
        droid = self

        class InitListener(self.PythonJavaClass):
            __javainterfaces__ = ["android/speech/tts/TextToSpeech$OnInitListener"]
            __javacontext__ = "app"

            @self.java_method("(I)V")
            def onInit(listener_self, status):
                try:
                    if status == TextToSpeech.SUCCESS:
                        result = droid._tts.setLanguage(Locale.forLanguageTag("ru-RU"))
                        droid._tts_ready = result not in (
                            TextToSpeech.LANG_MISSING_DATA,
                            TextToSpeech.LANG_NOT_SUPPORTED,
                        )
                    else:
                        droid._tts_ready = False
                except Exception:
                    droid._tts_ready = False
                pending = list(droid._tts_pending)
                droid._tts_pending.clear()
                if droid._tts_ready:
                    for item in pending:
                        droid._speak_now(item)

        self._tts_init_listener = InitListener()
        self._tts = TextToSpeech(self.act, self._tts_init_listener)

    def _speak_now(self, text):
        TextToSpeech = self.autoclass("android.speech.tts.TextToSpeech")
        self._tts.speak(str(text), TextToSpeech.QUEUE_FLUSH, None, "byte_reply")

    def speak(self, text):
        if not text:
            return
        if self._tts is None:
            self._init_tts()
        if self._tts_ready:
            self._speak_now(text)
        else:
            self._tts_pending.append(str(text))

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
        self.request_queue = queue.Queue()
        self.queue_thread = None
        self.queue_lock = threading.Lock()
        self.voice_continuous = False
        self.voice_listening = False
        self.voice_reply_enabled = True
        self.speech_request_code = 7412
        self.tts = None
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

        composer = BoxLayout(size_hint_y=None, height=dp(58), spacing=dp(7))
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
        self.mic_button = Button(
            text="MIC", size_hint_x=None, width=dp(50), font_size=sp(13),
            background_normal="", background_color=get_color_from_hex("#18345F"),
            color=get_color_from_hex(TEXT)
        )
        self.mic_button.bind(on_release=self.toggle_voice_mode)
        self.voice_mode_button = Button(
            text="1x", size_hint_x=None, width=dp(42), font_size=sp(12),
            background_normal="", background_color=get_color_from_hex("#26324D"),
            color=get_color_from_hex(TEXT)
        )
        self.voice_mode_button.bind(on_release=self.switch_voice_mode)
        self.send_button = NeonButton(text="SEND", size_hint_x=None, width=dp(56),
                                      font_size=sp(25), bold=True)
        self.send_button.bind(on_release=self.send_message)
        composer.add_widget(self.chat_input)
        composer.add_widget(self.voice_mode_button)
        composer.add_widget(self.mic_button)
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
        if answer and getattr(self, "voice_reply_enabled", True):
            self.speak_reply(answer)
        if self.voice_continuous and self.voice_listening:
            delay = max(2.0, min(18.0, len(text) / 14.0 + 1.5))
            Clock.schedule_once(lambda dt: self._start_voice_capture(), delay)

    def switch_voice_mode(self, *_):
        self.voice_continuous = not self.voice_continuous
        self.voice_mode_button.text = "AUTO" if self.voice_continuous else "1x"
        self.notice.text = ("Режим непрерывного разговора" if self.voice_continuous
                            else "Режим одного голосового сообщения")

    def toggle_voice_mode(self, *_):
        if self.droid is None:
            self.notice.text = "Голосовой ввод доступен на Android"
            return
        if self.voice_listening:
            self.voice_listening = False
            self.mic_button.text = "MIC"
            self.notice.text = "Прослушивание остановлено"
            return
        self.voice_listening = True
        self.mic_button.text = "STOP"
        self.notice.text = ("Слушаю… говори" if self.voice_continuous
                            else "Скажи сообщение для Байта")
        self._start_voice_capture()

    def _start_voice_capture(self):
        if not self.voice_listening or self.droid is None:
            return
        try:
            from android.permissions import check_permission, request_permissions
            if not check_permission("android.permission.RECORD_AUDIO"):
                request_permissions(["android.permission.RECORD_AUDIO"],
                                     lambda p, g: Clock.schedule_once(
                                         lambda dt: self._start_voice_capture(), 0))
                return
            self.droid.bind_activity_result(self._on_speech_result)
            self.droid.start_speech_recognition(self.speech_request_code)
        except Exception as exc:
            self.notice.text = "Не удалось запустить микрофон: " + str(exc)
            self.voice_listening = False
            self.mic_button.text = "MIC"

    def _on_speech_result(self, request_code, result_code, intent):
        if request_code != self.speech_request_code:
            return
        recognized = False
        try:
            if intent is not None:
                RecognizerIntent = self.droid.autoclass("android.speech.RecognizerIntent")
                results = intent.getStringArrayListExtra(RecognizerIntent.EXTRA_RESULTS)
                if results is not None and results.size() > 0:
                    phrase = str(results.get(0)).strip()
                    if phrase:
                        recognized = True
                        self.chat_input.text = phrase
                        self.send_message()
        except Exception as exc:
            self.notice.text = "Ошибка распознавания: " + str(exc)
        if not self.voice_continuous:
            self.voice_listening = False
            self.mic_button.text = "MIC"
            if not recognized:
                self.notice.text = "Речь не распознана. Попробуй ещё раз."
        elif not recognized:
            Clock.schedule_once(lambda dt: self._start_voice_capture(), 1.5)

    def speak_reply(self, text):
        if self.droid is None:
            return
        try:
            self.droid.speak(text)
        except Exception as exc:
            if hasattr(self, "notice"):
                self.notice.text = "Не удалось озвучить ответ: " + str(exc)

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


if __name__ == "__main__":
    ByteApp().run()
